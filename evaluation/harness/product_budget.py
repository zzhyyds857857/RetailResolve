"""Exclusive, local POSIX batch journal for the standalone evaluation process."""
import asyncio
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import time

import httpx

from evaluation.retail_ledger import BudgetStopExceeded, build_budgeted_client

MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/anthropic"
VERSION = "DeepSeek-V4.1-Flash-1017"
INPUT_CAP = 1 << 20  # Round the published 1M up, even for short requests.
LIMITS = dict(requests=300, batch=500_000_000, session=250_000_000)  # 1e-8 yuan
SESSION_CNY = LIMITS["session"] / 100_000_000
TERMS = dict(model=MODEL, version=VERSION, endpoint=ENDPOINT, limits=LIMITS, inflight=1,
             tariff="2026-12-13", units_per_yuan=100_000_000, input_cap=INPUT_CAP,
             hit=4, miss=200, output=800, creation=0, formula="input_cap*miss+max_tokens*output",
             thinking="disabled", retries=0)


RETEST = "stream-retest"


def retest_payload():
    return dict(model=MODEL, max_tokens=256, stream=True, thinking={"type": "disabled"},
                messages=[dict(role="user", content="请用最多 3 条简短步骤说明 AirPods 4 与 iPhone 的配对方法，每条不超过 20 个汉字。不要添加背景介绍或额外解释。")])


class Stop(BudgetStopExceeded):
    pass


@dataclass(frozen=True)
class Provider:
    key: str = field(repr=False)
    grant: str
    phase: str


def check_wire(data, maximum, stream):
    allowed = {"model", "max_tokens", "messages", "system", "stream", "tools", "temperature",
               "thinking", "tool_choice"}
    if (set(data) - allowed or data.get("model") != MODEL or type(data.get("max_tokens")) is not int
            or data["max_tokens"] != maximum or data.get("stream", False) is not stream
            or data.get("thinking") != {"type": "disabled"} or not data.get("messages")):
        raise Stop("wire mismatch")
    for tool in data.get("tools", []):
        if (set(tool) - {"name", "description", "input_schema"}
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", tool.get("name", ""))
                or tool.get("input_schema", {}).get("type") != "object"):
            raise Stop("client tools only")
    choice = data.get("tool_choice", {"type": "auto"})
    if set(choice) - {"type", "name"} or choice.get("type") not in ("auto", "tool", "any", "none"):
        raise Stop("tool choice")

    def content(value, text_only=False):
        if isinstance(value, str):
            return
        for part in value:
            kind = part.get("type")
            if kind == "text" and set(part) == {"type", "text"} and isinstance(part["text"], str):
                continue
            if not text_only and kind == "tool_use" and set(part) == {"type", "name", "id", "input"}:
                continue
            if not text_only and kind == "tool_result" and not set(part) - {
                    "type", "tool_use_id", "content", "is_error"}:
                content(part["content"], True)
                continue
            raise Stop("unsupported content")
    content(data.get("system", ""), True)
    for msg in data["messages"]:
        if set(msg) != {"role", "content"} or msg["role"] not in ("user", "assistant"):
            raise Stop("unexpected message")
        content(msg["content"])


FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def observe(data, meta, *, retest=False):
    if data.get("type") in ("message", "message_start"):
        msg = data.get("message", data)
        if not msg.get("id") or msg.get("model") not in (MODEL, VERSION) or "message_id" in meta:
            raise Stop("unexpected provider response")
        meta.update(message_id=msg["id"], model=msg["model"])
        usage = msg.get("usage") or {}
    elif data.get("type") == "message_delta":
        usage = data.get("usage") or {}
        # A complete cumulative bill can settle even when the opening frame was lost.
        if not set(FIELDS) <= usage.keys() or ("usage" not in meta and not retest) or meta.get("final"):
            raise Stop("missing final usage")
        if "usage" in meta and any(usage[k] != meta["usage"][k] for k in FIELDS if k != "output_tokens"):
            raise Stop("stream accounting changed")
        meta["final"] = True
    else:
        return
    if (any(type(usage.get(k)) is not int or usage[k] < 0 for k in FIELDS)
            or usage["cache_creation_input_tokens"] or any((usage.get("server_tool_use") or {}).values())):
        raise Stop("unexpected usage")
    meta["usage"] = {k: usage[k] for k in FIELDS}


class ObservedStream(httpx.AsyncByteStream):
    """Inspect the provider's SSE data lines without buffering the answer or re-chunking."""
    def __init__(self, response, meta, audit=None):
        self.audit = audit
        self.response, self.meta = response, meta

    async def __aiter__(self):
        pending = b""
        terminal = None
        async for chunk in self.response.aiter_bytes():
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                if line.startswith(b"data:"):
                    data = json.loads(line[5:])
                    if self.audit:
                        self.audit(data)
                    if self.audit and data.get("type") == "message_delta" and self.meta.get("final"):
                        # Repeated identical bills fail protocol but settle once. Conflicts stay unknown.
                        if data.get("usage") != self.meta["final_usage"]:
                            self.meta["validated"] = False
                        raise Stop("repeated final event")
                    observe(data, self.meta, retest=bool(self.audit))
                    if self.audit and data.get("type") == "message_delta":
                        self.meta["validated"] = True
                        self.meta["final_usage"] = data["usage"]
                    if self.audit and data.get("type") == "message_stop" and terminal is None:
                        # SDK returns on first stop. Audit subsequent chunks through EOF first.
                        terminal = []
            if terminal is None:
                yield chunk
            else:
                terminal.append(chunk)
        if terminal is not None:
            if pending.strip():
                self.audit({"type": "incomplete_tail"})
            for chunk in terminal:
                yield chunk

    async def aclose(self):
        await self.response.aclose()


class Batch:
    def __init__(self, path, provider=None):
        self.path = Path(path)
        self.provider = provider
        self.history = ()
        self.retest = False

    def audit(self, data):
        with (self.path.parent/"wire.jsonl").open("a") as f:
            self._append(f, dict(data=data, monotonic_ns=time.monotonic_ns()))

    @classmethod
    def start(cls, path, identity, *, provider=None, **limits):
        if provider and (not provider.key or not provider.grant or provider.phase != "smoke"):
            raise Stop("missing provider grant or certified bound")
        batch = cls(path, provider)
        caps = LIMITS | limits
        if any(type(v) is not int or not 0 < v <= LIMITS[k] for k, v in caps.items()):
            raise ValueError("invalid caps")
        with batch.path.open("x") as f:
            os.fchmod(f.fileno(), 0o600)
            batch._append(f, dict(identity=identity, caps=caps, grant=provider.grant if provider else None))
        return batch

    @staticmethod
    def _append(f, row):
        f.write(json.dumps(dict(row, timestamp_ns=time.time_ns()), ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())

    @contextmanager
    def locked(self):
        import fcntl

        with self.path.open("r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            config, *events = map(json.loads, f)
            if self.provider and config["caps"] != LIMITS:
                raise Stop("budget changed")
            if config["grant"] != (self.provider.grant if self.provider else None):
                raise Stop("unverified supplier bound")
            yield f, config["caps"], [*self.history, *events]

    def halt(self, reason):
        with self.locked() as (f, _, events):
            if not any("stop" in e for e in events):
                self._append(f, dict(stop=reason))

    def check(self):
        with self.locked() as (_, _, events):
            if any("stop" in e for e in events) or (events and "paid" not in events[-1]):
                reason = next((e["stop"] for e in events if "stop" in e), "unresolved reservation")
                raise Stop(reason)

    def reserve(self, sid, stage, kwargs, local):
        with self.locked() as (f, caps, events):
            def deny(reason):
                self._append(f, dict(stop=reason))
                raise Stop(reason)

            if any("stop" in e for e in events):
                raise Stop("batch already stopped")
            if events and "paid" not in events[-1]:
                deny("unresolved reservation")
            maximum = kwargs.get("max_tokens")
            if kwargs.get("model") != MODEL or type(maximum) is not int or maximum <= 0:
                deny("unverified model or output limit")
            bound = INPUT_CAP
            if self.provider and self.provider.phase == RETEST and not self.retest:
                deny("missing retest claim")
            if self.retest:
                if (len(events) != 4 or sid != "smoke" or stage != RETEST or maximum != 256
                        or kwargs.get("stream") is not True):
                    deny("outside retest grant")
            elif self.provider:
                slots = [("smoke", False), ("stream-smoke", True)]
                index = len(events) // 2
                if self.provider.phase == "smoke":
                    if index >= 2 or sid != "smoke" or (stage, bool(kwargs.get("stream"))) != slots[index]:
                        deny("outside smoke grant")
                elif self.provider.phase != "business" or index < 2 or sid == "smoke":
                    deny("outside business grant")
            upper = bound * TERMS["miss"] + maximum * TERMS["output"]
            paid = [e for e in events if "paid" in e]
            if (len(paid) >= caps["requests"] or sum(e["paid"] for e in paid) + upper > caps["batch"]
                    or sum(e["paid"] for e in paid if e["sid"] == sid) + upper > caps["session"]):
                deny("budget exhausted")
            try:
                r = local()
            except Exception:
                self._append(f, dict(stop="local reservation rejected"))
                raise
            if (r.input_tokens_upper != bound or r.max_tokens != maximum or r.model != MODEL
                    or round(r.reserved_cny * TERMS["units_per_yuan"]) != upper
                    or any(e.get("request") == r.request_id for e in events)):
                deny("reservation mismatch")
            self._append(f, dict(sid=sid, request=r.request_id, stage=stage, upper=upper,
                                 input_cap=bound, stream=bool(kwargs.get("stream")), ledger=asdict(r)))
            return r

    def finish(self, sid, r, usage, settle, meta):
        with self.locked() as (f, _, events):
            last = events[-1]
            if last.get("request") != r.request_id or last.get("sid") != sid:
                raise Stop("mismatched or frozen reservation")
            tokens = [getattr(usage, k, None) for k in (
                "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
            if not all(type(t) is int and t >= 0 for t in tokens):
                raise Stop("usage incomplete")
            main, out, hit, write = tokens
            peak = (main + write) * TERMS["miss"] + hit * TERMS["hit"] + out * TERMS["output"]
            if ((last["stream"] and not meta.get("final")) or r.input_tokens_upper != last["input_cap"]
                    or main + hit + write > last["input_cap"]
                    or tokens != [meta["usage"][k] for k in FIELDS]
                    or out > r.max_tokens or peak > last["upper"]):
                raise Stop("usage exceeds bound")
            actual = settle()
            units = round(Decimal(str(actual)) * 100_000_000)
            if units not in (peak, peak // 2):
                raise Stop("unexpected settlement")
            # Retain peak prices for admission even if the local ledger applied a discount.
            self._append(f, dict(sid=sid, settled=r.request_id, paid=peak, local=units, tokens=tokens, provider=meta))
            return actual


class ScopedLedger:
    """All BudgetedClient.for_stage derivatives retain this adapter."""

    def __init__(self, ledger, batch, sid, trace=None):
        self.inner, self.batch, self.sid = ledger, batch, sid
        self.ticket = None
        self.meta = {}
        self.trace = trace
        self.context = {}

    def record(self, state, **fields):
        if self.trace:
            with self.trace.open("a") as out:
                self.batch._append(out, dict(self.context, sid=self.sid, state=state, **fields))

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def reserve(self, stage, kwargs, **options):
        r = self.batch.reserve(self.sid, stage, kwargs,
                               lambda: self.inner.reserve(stage, kwargs, evaluation_input_upper=INPUT_CAP, **options))
        self.ticket = r
        dispatch = options.get("web_dispatch") or {}
        self.context.update(request=r.request_id, attempt=dispatch.get("attempt_id"),
                            dispatch=dispatch.get("dispatch_id"))
        self.record("RESERVED")
        return r

    def settle_success(self, reservation, usage, latency_ms):
        actual = self.batch.finish(self.sid, reservation, usage,
                                   lambda: self.inner.settle_success(reservation, usage, latency_ms), self.meta)
        self.context["settled"] = True
        self.record("SETTLED")
        return actual

    def settle_unsent(self, reservation):
        # Only Web's failed before_transport check provides this proof.
        with self.batch.locked() as (out, _, events):
            if self.ticket != reservation or events[-1].get("request") != reservation.request_id:
                raise Stop("unproven unsent request")
            self.inner.settle_unsent(reservation)
            self.batch._append(out, dict(sid=self.sid, settled=reservation.request_id,
                                         paid=0, local=0, unsent=True, stop="authorization lost"))
        self.context["unsent"] = True
        self.record("PROVEN_NOT_SENT")

    def settle_failure(self, reservation, *args):
        if self.batch.retest and self.meta.get("final") and self.meta.pop("validated", False):
            # A truncated SSE envelope can still have a complete final bill.
            from types import SimpleNamespace
            return self.settle_success(reservation, SimpleNamespace(**self.meta["usage"]), args[-1])
        self.batch.halt("unknown transport result")
        raise Stop("unknown transport result")


class SerialClient:
    """One evaluation Web lifespan, including all sessions and derived stages."""

    def __init__(self, sdk, scoped, gate):
        self.sdk, self.scoped, self.gate = sdk, scoped, gate
        self.messages = self

    def for_stage(self, *args, **kwargs):
        return SerialClient(self.sdk.for_stage(*args, **kwargs), self.scoped, self.gate)

    async def aclose(self):
        await self.sdk.aclose()

    async def create(self, **kwargs):
        return await self._call(self.sdk.messages.create, **kwargs)

    async def stream_text(self, emit, **kwargs):
        return await self._call(self.sdk.messages.stream_text, emit, **kwargs)

    async def _call(self, method, *args, **kwargs):
        scope = self.scoped
        async with self.gate:
            scope.context = {"stage": self.sdk.stage}
            scope.meta = {}
            try:
                scope.batch.check()
                scope.record("ACQUIRED")
                result = await method(*args, **kwargs)
                scope.record("COMPLETED")
                return result
            except BaseException as exc:
                # Includes cancellation. Freeze before waking any queued stage.
                scope.batch.halt(type(exc).__name__)
                unknown = ("request" in scope.context and not scope.context.get("settled")
                           and not scope.context.get("unsent"))
                scope.record("UNKNOWN" if unknown else "STOP", error=type(exc).__name__)
                raise
            finally:
                scope.ticket = None


def client(batch, ledger, sid, handler, stage="agent", *, gate=None, trace=None, **options):
    live = batch.provider
    if (handler is None) != bool(live):
        raise Stop("no approved live configuration or proven provider bound")
    scoped = ScopedLedger(ledger, batch, sid, trace)

    target = ENDPOINT if live else "https://offline.invalid"
    inner = httpx.AsyncHTTPTransport(retries=0) if live else None

    class Transport(httpx.AsyncBaseTransport):
        async def aclose(self):
            if inner:
                await inner.aclose()

        async def handle_async_request(self, request):
            return await dispatch(request)

    async def dispatch(request):
        ticket, scoped.ticket = scoped.ticket, None
        if ticket is None or request.method != "POST" or str(request.url) != target+"/v1/messages":
            batch.halt("transport mismatch")
            raise Stop("transport mismatch")
        with batch.locked() as (_, _, events):
            if events[-1].get("request") != ticket.request_id:
                raise Stop("request no longer admitted")
        if (events[-1]["sid"] != sid or events[-1]["ledger"] != asdict(ticket)
                or request.headers.get("content-type") != "application/json"
                or request.headers.get("host") != request.url.host or "anthropic-beta" in request.headers or "content-encoding" in request.headers):
            raise Stop("wire identity mismatch")
        check_wire(json.loads(request.content), ticket.max_tokens, events[-1]["stream"])
        if batch.retest:
            payload = json.loads(request.content)
            if payload != retest_payload():
                raise Stop("unexpected retest payload")
            batch.audit(dict(state="DISPATCH_STARTED", request=ticket.request_id, payload=payload))
        scoped.record("DISPATCH_STARTED")
        response = await inner.handle_async_request(request) if live else await handler(ticket, request)
        scoped.record("RESPONSE_HEADERS", status=response.status_code)
        scoped.meta = {"request_id": response.headers.get("request-id") or response.headers.get("x-request-id")}
        if response.status_code != 200:
            await response.aclose()
            raise Stop("provider protocol error")
        if events[-1]["stream"]:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  stream=ObservedStream(response, scoped.meta, batch.audit if batch.retest else None))
        observe(json.loads(await response.aread()), scoped.meta)
        return response

    if options.get("thinking") is None:
        options["thinking"] = {"type": "disabled"}
    http = httpx.AsyncClient(transport=Transport(), trust_env=False, follow_redirects=False)
    sdk = build_budgeted_client(live.key if live else "offline", target, scoped, stage,
                                http_client=http, **options)
    return sdk if sid == "smoke" else SerialClient(sdk, scoped, gate if gate is not None else asyncio.Lock())
