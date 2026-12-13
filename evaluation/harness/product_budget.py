"""Exclusive, local POSIX batch journal for the standalone evaluation process."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
import os
from pathlib import Path
from typing import Callable
import time

import httpx

from evaluation.retail_ledger import BudgetStopExceeded, build_budgeted_client

MODEL = "deepseek-flash"
# Offline test contract only. No assumption about the supplier's tokenizer.
FIXTURE_INPUT_LIMIT = 32768
LIMITS = dict(requests=300, batch=500_000_000, session=25_000_000)  # 1e-8 yuan


class Stop(BudgetStopExceeded):
    pass


@dataclass(frozen=True)
class Provider:
    """Only the trusted evaluation launcher can supply a verified bound function.

    No live grant or provider token bound is bundled with this candidate.
    """
    key: str
    grant: str
    input_bound: Callable[[dict], int]


class Batch:
    def __init__(self, path, provider=None):
        self.path = Path(path)
        self.provider = provider

    @classmethod
    def start(cls, path, identity, *, provider=None, **limits):
        if provider and (not provider.key or not provider.grant or not callable(provider.input_bound)):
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
            if config["grant"] != (self.provider.grant if self.provider else None):
                raise Stop("unverified supplier bound")
            yield f, config["caps"], events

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
            bound = FIXTURE_INPUT_LIMIT
            if self.provider:
                if any(t.get("type", "custom") != "custom" for t in kwargs.get("tools", [])):
                    deny("unsupported billable tool")
                try:
                    bound = self.provider.input_bound(kwargs)
                except Exception:
                    deny("cannot prove input bound")
                if type(bound) is not int or bound <= 0:
                    deny("cannot prove input bound")
            upper = bound * 200 + maximum * 800
            paid = [e for e in events if "paid" in e]
            if (len(paid) >= caps["requests"] or sum(e["paid"] for e in paid) + upper > caps["batch"]
                    or sum(e["paid"] for e in paid if e["sid"] == sid) + upper > caps["session"]):
                deny("budget exhausted")
            try:
                r = local()
            except Exception:
                self._append(f, dict(stop="local reservation rejected"))
                raise
            self._append(f, dict(sid=sid, request=r.request_id, stage=stage, upper=upper,
                                 input_cap=bound, stream=bool(kwargs.get("stream")), ledger=asdict(r)))
            return r

    def finish(self, sid, r, usage, settle):
        with self.locked() as (f, _, events):
            last = events[-1]
            if last.get("request") != r.request_id or last.get("sid") != sid:
                raise Stop("mismatched or frozen reservation")
            tokens = [getattr(usage, k, None) for k in (
                "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
            if not all(type(t) is int and t >= 0 for t in tokens):
                raise Stop("usage incomplete")
            main, out, hit, write = tokens
            peak = (main + write) * 200 + hit * 4 + out * 800
            if (main + hit + write > min(last["input_cap"], r.input_tokens_upper)
                    or out > r.max_tokens or peak > last["upper"]):
                raise Stop("usage exceeds bound")
            actual = settle()
            units = round(Decimal(str(actual)) * 100_000_000)
            if units not in (peak, peak // 2):
                raise Stop("unexpected settlement")
            # Retain peak prices for admission even if the local ledger applied a discount.
            self._append(f, dict(sid=sid, settled=r.request_id, paid=peak, local=units, tokens=tokens))
            return actual


class ScopedLedger:
    """All BudgetedClient.for_stage derivatives retain this adapter."""

    def __init__(self, ledger, batch, sid):
        self.inner, self.batch, self.sid = ledger, batch, sid
        self.ticket = None

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def reserve(self, stage, kwargs, **options):
        r = self.batch.reserve(self.sid, stage, kwargs,
                               lambda: self.inner.reserve(stage, kwargs, **options))
        self.ticket = r
        return r

    def settle_success(self, reservation, usage, latency_ms):
        return self.batch.finish(self.sid, reservation, usage,
                                 lambda: self.inner.settle_success(reservation, usage, latency_ms))

    def settle_failure(self, reservation, *args):
        self.batch.halt("unknown transport result")
        raise Stop("unknown transport result")


def client(batch, ledger, sid, handler, stage="agent", **options):
    live = batch.provider
    if (handler is None) != bool(live):
        raise Stop("no approved live configuration or proven provider bound")
    scoped = ScopedLedger(ledger, batch, sid)

    target = "https://api.deepseek.com/anthropic" if live else "https://offline.invalid"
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
        if live:
            payload = json.loads(request.content)
            if (payload.get("model") != MODEL or payload.get("max_tokens") != ticket.max_tokens
                    or bool(payload.get("stream")) != events[-1]["stream"]
                    or any(t.get("type", "custom") != "custom" for t in payload.get("tools", []))):
                raise Stop("wire mismatch")
            bound = live.input_bound(payload)
            if type(bound) is not int or not 0 < bound <= events[-1]["input_cap"]:
                raise Stop("unverified wire bound")
            return await inner.handle_async_request(request)
        return await handler(ticket, request)

    http = httpx.AsyncClient(transport=Transport(), trust_env=False, follow_redirects=False)
    return build_budgeted_client(live.key if live else "offline", target, scoped, stage,
                                 http_client=http, **options)
