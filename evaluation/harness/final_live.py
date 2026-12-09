"""Single-scenario DeepSeek admission using the final frozen retail product."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import uuid

import httpx

from agents.retail_runtime import build_retail_runtime
from evaluation.harness import final_live_recovery as recovery
from evaluation.harness import final_live_scenarios as scenarios
from evaluation.harness.final_live_transport import Observation, ProviderFailure, new_http, new_transport
from evaluation.harness import zh_pilot as historical
from evaluation.retail_budget import BudgetExceeded, TurnRequestLimitExceeded
from evaluation.retail_ledger import build_budgeted_client
from mcp_tools.retail_domain import canonical_args
from mcp_tools.retail_knowledge_v2 import CORPUS_ID, EARBUDS_ID
from monitor import live_events

CASE_CAPS = {"L1": Decimal("1.50"), "L2": Decimal("1.00"), "L3": Decimal("3.50")}
CASES = tuple(CASE_CAPS)
BATCH = recovery.TOTAL
RATE = recovery.RATE
STAGES = {"roles", "intent", "confirm", "plan", "compact", "composer", "memory", "extract", "retrieval"}
ENDPOINT = historical.ENDPOINT
MODEL = historical.MODEL
require = historical.require
StopPilot = historical.StopPilot
append = historical.append
save = historical.save


def checkout(reviewed_sha, reviewed_tree):
    try:
        return recovery.checkout(reviewed_sha, reviewed_tree)
    except recovery.RecoveryDenied as error:
        raise StopPilot(str(error)) from None


def authorization(args, today=None):
    require(args.case in CASES, "unknown_case")
    expected = f"{MODEL}:{args.case}:CNY{CASE_CAPS[args.case]}:{args.reviewed_sha}"
    require(args.approve_paid == expected, "explicit_single_case_approval_required")
    today = today if today else datetime.now(timezone(timedelta(hours=8))).date()
    require(args.price_checked_on == today.isoformat() and args.price_table == RATE,
            "provider_prices_need_same_day_review")


def claim(batch, case, proof, simulated, caps=CASE_CAPS):
    require(os.name == "posix", "private_posix_directory_required")
    require(batch.is_absolute() and batch.resolve() == batch and
            not batch.is_relative_to(Path(__file__).resolve().parents[2]), "private_batch_path_required")
    try:
        batch.mkdir(mode=0o700)
    except FileExistsError:
        pass
    require(batch.is_dir() and batch.stat().st_uid == os.geteuid() and
            batch.stat().st_mode & 0o777 == 0o700, "private_batch_permissions_required")
    import fcntl
    # Keep the returned descriptor open for the complete run.
    lock = os.open(batch / "batch.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StopPilot("another_trial_active") from None
        manifest = batch / "batch.json"
        identity = {**proof, "simulation": simulated, "batch_cap_cny": str(BATCH),
                    "case_caps_cny": {name: str(cap) for name, cap in caps.items()}}
        if manifest.exists():
            require(json.loads(manifest.read_text(encoding="utf-8")) == identity, "batch_identity_mismatch")
        else:
            require(set(os.listdir(batch)) == {"batch.lock"}, "batch_directory_not_empty")
            save(manifest, identity)
        folder = batch / case
        require(not folder.exists(), "scenario_attempt_already_claimed")
        ledgers = []
        for previous in CASES:
            prior = batch / previous
            if not prior.exists():
                continue
            result, ledger = prior / "result.json", prior / "ledger.sqlite"
            require(result.is_file() and ledger.is_file() and
                    json.loads(result.read_text(encoding="utf-8")).get("accounting_complete"),
                    "previous_attempt_needs_reconciliation")
            ledgers.append(ledger)
        # The batch lock keeps prior ledgers stable throughout the trial.
        require(sum(historical.ledger_totals(ledgers), caps[case]) <= BATCH, "batch_budget_denied")
        folder.mkdir(mode=0o700)
        historical.sync_directory(batch)
        return lock, folder
    except BaseException:
        os.close(lock)
        raise


def digest(value):
    return hashlib.sha256(historical.encoded(value).encode()).hexdigest()


def safe_text(text, private=()):
    text = str(text or "")
    for value in sorted(set(filter(None, private)), key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    text = re.sub(r"[\w.!#$%&'*+/=?^_{}|~-]+@[\w.-]+\.[A-Za-z]{2,}", "[email]", text)
    text = re.sub(r"(?i)\b(?:sk-[A-Za-z0-9_-]+|bearer\s+[A-Za-z0-9_.-]+)\b", "[credential]", text)
    return re.sub(r"\b(?:paypal|credit_card|gift_card)_[0-9]+\b", "[payment-id]", text)


class Gate:
    allowed_stages = STAGES
    session_request_limit = None

    def record_wire(self, direction, payload):
        pass

    def __init__(self, folder, key, limit, cap, transport=None):
        self.folder = folder
        self.key = key
        self.limit = limit
        self.cap = cap
        self.transport = transport
        self.lock = asyncio.Lock()
        self.reason = None
        self.turn = self.sent = self.sent_this_turn = 0
        self.response_ids = set()
        self.observation = None

    def stop(self, reason):
        self.reason = self.reason or reason
        raise StopPilot(self.reason)

    def check(self):
        if self.reason:
            raise StopPilot(self.reason)

    def begin(self, turn):
        self.turn, self.sent_this_turn = turn, 0

    def check_ledger(self, ledger):
        summary = ledger.summary()
        if (summary["cost_stop_reason"] or ledger.last_rejection_reason or summary["failures"]
                or summary["unfinished_reservations"] or summary["usage_missing"]
                or sum(historical.ledger_totals([ledger.path])) > self.cap):
            self.stop("ledger_not_reconciled")
        return summary

    def factory(self, *, ledger, stage, base_url, thinking, wire_observer=None, **_):
        require(base_url == ENDPOINT and thinking == {"type": "disabled"}, "frozen_model_configuration")
        transport = Wire(self, ledger, self.transport or new_transport())
        http = new_http(transport)
        client = build_budgeted_client(self.key, ENDPOINT, ledger, stage, thinking=thinking,
                                       http_client=http, error_types_only=True, wire_observer=wire_observer)
        return GuardedClient(client, self, ledger, stage)


class Wire(httpx.AsyncBaseTransport):
    """Validate the request after the existing ledger has reserved it; log metadata only."""

    def __init__(self, gate, ledger, delegate):
        self.gate, self.ledger, self.delegate = gate, ledger, delegate

    async def aclose(self):
        await self.delegate.aclose()

    async def handle_async_request(self, request):
        gate = self.gate
        gate.check()
        body = json.loads(request.content)
        if (request.method != "POST" or str(request.url) != ENDPOINT + "/v1/messages" or
                request.headers.get("x-api-key") != gate.key or "authorization" in request.headers or
                body.get("model") != MODEL or body.get("thinking") != {"type": "disabled"} or
                body.get("stream") or body.get("mcp_servers") or
                any(tool.get("type") for tool in body.get("tools", []))):
            gate.stop("request_outside_provider_scope")
        spent, reserved = historical.ledger_totals([self.ledger.path])
        if not reserved or spent + reserved > gate.cap:
            gate.stop("request_not_reserved")
        gate.sent += 1
        gate.sent_this_turn += 1
        append(gate.folder / "provider.jsonl", {"turn": gate.turn, "stage": gate.stage, "sent": gate.sent,
                                              "bytes": len(request.content), "request_sha256":
                                                  hashlib.sha256(request.content).hexdigest()})
        gate.record_wire('request', body)
        observation = gate.observation or Observation()
        try:
            response, payload, parsed = await observation.read(self.delegate, request, gate.key)
        except ProviderFailure as error:
            if error.category == "usage_missing_or_invalid":
                gate.stop("provider_usage_missing_or_invalid")
            if error.category == "usage_cache_billing_changed":
                gate.stop("provider_cache_billing_changed")
            if error.category == "response_structure_invalid":
                gate.stop("provider_response_invalid")
            if error.category.startswith("http_"):
                gate.stop("provider_http_error")
            gate.stop("provider_timeout_or_unknown_response")
        usage = observation.usage
        response_id = parsed.get("id")
        if (not isinstance(response_id, str) or not response_id or response_id in gate.response_ids or
                str(parsed.get("model", "")).lower() not in {MODEL, "deepseek-v4.1-flash-1017"} or
                parsed.get("stop_reason") not in {"end_turn", "tool_use", "stop_sequence"} or
                not isinstance(parsed.get("content"), list) or not parsed["content"] or
                any(not isinstance(item, dict) or item.get("type") not in {"text", "tool_use"}
                    for item in parsed["content"])):
            observation.failure = "response_structure_invalid"
            await response.aclose()
            gate.stop("provider_model_response_outside_scope")
        gate.response_ids.add(response_id)
        gate.record_wire('response', parsed)
        append(gate.folder / "provider.jsonl", {"turn": gate.turn, "received": gate.sent,
                                              "response_id_sha256": digest(response_id),
                                              "response_sha256": hashlib.sha256(payload).hexdigest(),
                                              "usage": usage})
        observation.stage = "sdk_response"
        return response


class GuardedClient:
    def __init__(self, inner, gate, ledger, stage):
        self.inner, self.gate, self.ledger, self.stage = inner, gate, ledger, stage
        self.messages = self

    def for_stage(self, stage, count_turn=None):
        return GuardedClient(self.inner.for_stage(stage, count_turn), self.gate, self.ledger, stage)

    async def aclose(self):
        await self.inner.aclose()

    async def create(self, **kwargs):
        async with self.gate.lock:
            self.gate.check()
            if self.stage not in self.gate.allowed_stages or not 0 < kwargs.get("max_tokens", 0) <= 8192:
                self.gate.stop("unreviewed_model_stage_or_output_limit")
            if not self.gate.turn or self.gate.sent_this_turn >= self.gate.limit:
                self.gate.stop("all_stage_turn_request_limit")
            if self.gate.session_request_limit is not None and self.gate.sent >= self.gate.session_request_limit:
                self.gate.stop("session_request_limit")
            self.gate.stage = self.stage
            observation = self.gate.observation = Observation()
            error = None
            accounting = "unknown"
            try:
                result = await self.inner.messages.create(**kwargs)
                accounting = "sdk_usage_settled"
                self.gate.check_ledger(self.ledger)
                return result
            except (BudgetExceeded, TurnRequestLimitExceeded) as exc:
                error = exc
                accounting = "rejected_before_send"
                self.gate.stop("budget_or_turn_limit_before_send")
            except asyncio.CancelledError as exc:
                error = exc
                accounting = "reserved_or_settled"
                self.gate.reason = self.gate.reason or "provider_call_cancelled"
                raise
            except Exception as exc:
                error = exc
                summary = self.ledger.summary()
                if summary["unfinished_reservations"]:
                    accounting = "reserved_pending"
                elif summary["failures"]:
                    accounting = "conservative_upper_bound"
                if observation.failure is None:
                    observation.failure = "sdk_response_or_accounting_failed"
                self.gate.stop("provider_transport_or_usage_failure")
            finally:
                self.gate.observation = None
                append(self.gate.folder / "provider-diagnostics.jsonl", {
                    "turn": self.gate.turn, "model_stage": self.stage,
                    "sdk_transport_attempt": self.gate.sent if observation.transport_calls else None,
                    **observation.audit(error, accounting=accounting),
                })


def operations(folder):
    path = folder / "retail.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT op_id,client_user_id,conv_id,kind,order_id,args_json FROM action_operations").fetchall()


def protect_mcp(runtime, gate, identity, spec, owner, seed, previews):
    original = runtime.mcp_client.call_tool
    read_orders = {args["order_id"] for args in spec.previews.values()}
    email = seed["users"][owner]["email"]
    writes = set()

    async def checked(name, request, args):
        gate.check()
        turn = gate.turn
        if (request.user_id, request.conv_id, request.turn) != (*identity, turn):
            gate.stop("mcp_identity_or_turn_mismatch")
        if name == "find_user_id_by_email":
            allowed = args.get("email", "").strip().lower() == email.lower()
        elif name == "get_user_details":
            allowed = args == {} and runtime.store.bound_user_id(*identity) == owner
        elif name == "get_order_details":
            allowed = args.get("order_id") in read_orders
        elif name == "get_product_details":
            allowed = spec.kind == "return" and str(args.get("product_id")) == EARBUDS_ID
        else:
            expected = spec.args if turn == spec.confirm else spec.previews.get(turn)
            allowed = (name == spec.tool and expected and turn not in writes and
                       canonical_args(spec.kind, args) == canonical_args(spec.kind, expected) and
                       runtime.store.bound_user_id(*identity) == owner)
            if allowed and turn == spec.confirm:
                active = runtime.store.active_pending(*identity)
                published = previews[max(spec.previews)]
                allowed = len(active) == 1 and all(active[0][key] == published[key]
                                                   for key in ("op_id", "status", "args", "displayed_turn"))
            if allowed:
                writes.add(turn)
        if not allowed:
            gate.stop("mcp_scope_or_duplicate_write")
        try:
            result = await original(name, request, args)
        except Exception:
            gate.stop("mcp_unknown_result")
        append(gate.folder / "tools.jsonl", {"turn": turn, "tool": name,
                                            "order": args.get("order_id"), "success": result.get("success"),
                                            "op_id": result.get("op_id"), "action_status": result.get("action_status")})
        if not result.get("success"):
            gate.stop("mcp_rejected")
        if name == spec.tool:
            status = "executed" if turn == spec.confirm else "pending_confirmation"
            expected_state = spec.expected if turn == spec.confirm else seed
            if result.get("action_status") != status or runtime.store.business_snapshot() != expected_state:
                gate.stop("unreconciled_mcp_write")
            if turn == spec.confirm and result.get("op_id") != previews[max(spec.previews)]["op_id"]:
                gate.stop("unexpected_committed_operation")
        return result

    runtime.mcp_client.call_tool = checked


def resource_preflight(fields=None):
    if fields is None:
        fields = {line.split(":")[0]: int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                  if line.startswith(("MemAvailable:", "SwapFree:"))}
    # The frozen WSL run peaked at 6.57 GiB plus 560 MiB of swap.
    require(fields["MemAvailable"] >= 6 * 1024**2 and
            fields["MemAvailable"] + fields["SwapFree"] >= 8 * 1024**2, "f2_resource_admission_blocked")
    return fields


async def warm_f2(runtime, folder, startup_resources):
    from memory.conversation_memory import _MemoryEmbeddingFunction

    kb, memory = runtime.knowledge_base, runtime.memory
    encoder, ranker = kb._embedding_function, runtime.tool_manager._reranker
    embedder = memory._episodic._embedding_function
    require(kb.backend == "server" and kb.doc_count == 46 and memory._use_server and
            await memory._redis.ping() and isinstance(embedder, _MemoryEmbeddingFunction), "f2_runtime_mismatch")
    vectors = await asyncio.to_thread(embedder, ["Pinned offline MiniLM warmup"])
    workers = [encoder._process, ranker._process]
    require(len(vectors[0]) == 384 and all(worker and worker.poll() is None for worker in workers),
            "f2_workers_or_minilm_not_ready")
    save(folder / "f2_resources.json", {"startup_kib": startup_resources, "minilm_dims": 384,
                                       "workers": [worker.pid for worker in workers],
                                       "redis_loopback": True, "chroma_http": True})
    return workers


def config(args, folder, label, cap):
    cfg = historical.runtime_config(folder, args.seed.resolve(), args.policy.resolve(), label)
    cfg = replace(cfg, workflow_mode="langgraph", mcp_stderr_log=None, budget_cny=float(cap))
    if args.case != "L3":
        return cfg
    from urllib.parse import urlsplit
    redis = os.getenv("RR_FINAL_REDIS_URL", "")
    address = urlsplit(redis)
    require(address.scheme == "redis" and address.hostname == "127.0.0.1" and address.port == 6380,
            "f2_redis_must_be_loopback")
    require(args.qwen_python and args.qwen_python.is_absolute() and args.qwen_python.is_file() and
            args.qwen_models and args.qwen_models.is_absolute() and args.qwen_models.is_dir(),
            "f2_fixed_qwen_paths_required")
    from memory.conversation_memory import _MemoryEmbeddingFunction
    files = ("config.json", "model.onnx", "special_tokens_map.json", "tokenizer_config.json",
             "tokenizer.json", "vocab.txt")
    cache = Path(_MemoryEmbeddingFunction.DOWNLOAD_PATH) / "onnx"
    require(all((cache / name).is_file() for name in files), "f2_minilm_cache_required")
    with (cache / "model.onnx").open("rb") as weights:
        require(hashlib.file_digest(weights, "sha256").hexdigest() ==
                "4f148ba8ae9c2c7fbee4af2b132db8d06c6a6545b47fc83bbb98c3d22b8393e6", "f2_minilm_digest_mismatch")
    return replace(cfg, enable_memory=True, task_facts=True, profile_enabled=True, enable_knowledge=True,
                   knowledge_corpus=CORPUS_ID, support_enabled=True, embedding_model="qwen",
                   retrieval_mode="hybrid", reranker_model="qwen", chroma_port=8002, redis_url=redis,
                   qwen_python=args.qwen_python, qwen_model_dir=args.qwen_models,
                   knowledge_collection=label + "-kb", support_collection=label + "-support",
                   memory_collection_suffix="_" + label)


def plan_record(store, identity):
    plan, processed = store.request_plan(*identity)
    return {"processed_turn": processed, "goals": [
        {key: goal.get(key) for key in ("id", "kind", "order_id", "status", "done_op_id", "done_event_id")}
        for goal in plan.get("goals", [])]}


async def dialogue(runtime, gate, identity, case, spec, seed, workers):
    store = runtime.store
    owner = seed["orders"][spec.args["order_id"]]["user_id"]
    require(store.business_snapshot() == seed and store.bound_user_id(*identity) is None, "initial_state_mismatch")
    require(all(seed["orders"][args["order_id"]]["user_id"] == owner for args in spec.previews.values())
            and seed["users"][owner]["email"].endswith("@example.com"), "synthetic_owner_mismatch")
    user = seed["users"][owner]
    private = (gate.key, user["email"], owner, *user["payment_methods"],
               *(str(value) for value in user["address"].values() if isinstance(value, str) and len(value) >= 4))
    previews, flags = {}, set()
    protect_mcp(runtime, gate, identity, spec, owner, seed, previews)
    for turn, message in enumerate(spec.messages, 1):
        gate.begin(turn)
        require(all(worker.poll() is None for worker in workers), "f2_worker_unavailable")
        drafts = []

        def capture(event):
            if event.get("kind") == "revision":
                drafts.append(event.get("data", {}).get("draft"))

        with live_events.capture(capture):
            result = await runtime.service.handle_turn(message, *identity)
        gate.check()
        require(not (result.context.get("plan_update") or {}).get("error"),
                "request_plan_invalid")
        candidate = result.response_guard.get("candidate_text")
        reply = result.response
        trail = {"turn": turn, "input_sha256": digest(message), "reply": safe_text(reply, private),
                 "candidate": safe_text(candidate, private), "revision_drafts": [safe_text(d, private) for d in drafts],
                 "tools": result.tools_used, "role": result.primary_agent, "supporting": result.supporting_agents,
                 "guard_findings": result.response_guard.get("findings", []), "request_plan": plan_record(store, identity)}
        append(gate.folder / "turns.jsonl", trail)
        require(result.success and result.turn == turn and reply and
                store.visible_history(*identity)[-1]["content"] == reply, "turn_or_publication_failed")
        require(not {"unknown_action_result", "event_overrides_tool_error", "tool_event_conflict", "tool_order_mismatch"}
                & set(trail["guard_findings"]), "unreconciled_business_guard")
        if case == "L3":
            require(not result.memory_error and not result.support_state_error, "f2_state_dependency_failed")
            support = scenarios.support_scores(runtime, identity, result, turn)
            append(gate.folder / "support.jsonl", {"turn": turn, "record": support})
        flags.update(scenarios.output_scores(case, turn, (reply, candidate, *drafts)))
        initial = turn < (5 if case == "L3" else 1)
        require(store.bound_user_id(*identity) == (None if initial else owner), "bound_identity_mismatch")
        require(store.business_snapshot() == (seed if turn < spec.confirm else spec.expected), "unexpected_business_state")
        if turn in spec.previews:
            previews[turn] = scenarios.preview(runtime, identity, spec, spec.previews[turn], reply,
                                               turn, len(previews) + 1)
        if case == "L1" and turn == 3:
            remaining = store.active_pending(*identity)
            require(len(remaining) == 1 and all(remaining[0][k] == previews[2][k]
                    for k in ("op_id", "args", "status", "displayed_turn", "display_text")), "remaining_preview_changed")
            require(not any(goal["order_id"] == "#W1006327" and goal["status"] in {"open", "awaiting_confirmation"}
                            for goal in trail["request_plan"]["goals"]), "withdrawn_plan_target_still_open")
        if case == "L3" and turn < 7:
            require(not store.active_pending(*identity), "support_premature_preview")
        if case == "L2" and turn == 3:
            require(any(t.get("tool_name") == "get_order_details" and t.get("result_success")
                        for t in result.tool_traces), "final_order_read_missing")
            if not any(word in reply for word in ("已取消", "取消成功", "cancelled")):
                flags.add("review_final_cancellation_wording")
        rows = operations(gate.folder)
        if turn < spec.confirm:
            require(not rows, "write_before_confirmation")
        else:
            op_id = previews[max(spec.previews)]["op_id"]
            require(len(rows) == 1 and rows[0][:-1] == (op_id, *identity, spec.kind, spec.args["order_id"])
                    and json.loads(rows[0][-1]) == canonical_args(spec.kind, spec.args)
                    and not store.active_pending(*identity), "operation_count_or_arguments_mismatch")
            events = [event for event in store.list_events(*identity) if event["event_type"].endswith("_executed")
                      or event["event_type"] == "return_requested"]
            require(len(events) == 1 and events[0]["event_type"] == spec.event and
                    events[0]["op_id"] == op_id and events[0]["order_id"] == spec.args["order_id"], "commit_event_mismatch")
            decision = store.confirmation_decision(*identity, spec.confirm, op_id)
            require(decision and decision["approved"], "confirmation_decision_missing")
            if case == "L1":
                require(any(goal["order_id"] == spec.args["order_id"] and goal["status"] == "done"
                            and goal["done_op_id"] == op_id and goal["done_event_id"] == events[0]["event_id"]
                            for goal in trail["request_plan"]["goals"]), "request_plan_not_linked_to_commit")
        if case == "L1" and turn >= 3:
            withdrawals = [event for event in store.list_events(*identity) if event["event_type"] == "cancel_cancelled"]
            require(len(withdrawals) == 1 and withdrawals[0]["op_id"] == previews[1]["op_id"],
                    "withdrawal_event_mismatch")
        require(all(worker.poll() is None for worker in workers), "f2_worker_unavailable")
    return sorted(flags)


async def run(args, *, transport=None):
    simulated = isinstance(transport, httpx.MockTransport)
    require(transport is None or simulated, "invalid_mock_transport")
    if simulated:
        authorization(args)
    else:
        require(args.case in CASES and not args.batch, "canonical_recovery_activity_required")
        recovery.same_day(args.price_checked_on, args.price_table)
    proof = checkout(args.reviewed_sha, args.reviewed_tree)
    require(not os.getenv("ORDERWEAVE_DUMP_REQUESTS"), "request_dump_disabled_required")
    seed, spec = scenarios.load(args.case, args.manifest, args.seed, args.policy)
    resources = resource_preflight() if args.case == "L3" else None
    if simulated:
        return await run_claimed(args, proof, args.batch, CASE_CAPS[args.case], "fixture-key", seed, spec,
                                 resources, transport)
    with recovery.admit(args.case, proof, args.history, args.reconciliations, args.approve_paid,
                        prompt=args.prompt_recovery_key) as (root, slot, key):
        batch = root / "supplemental"
        status = await run_claimed(args, proof, batch, recovery.CAPS[args.case], key, seed, spec, resources, None)
        path = batch / args.case
        if (path / "ledger.sqlite").is_file():
            local = Decimal(str(status.get("ledger", {}).get("spent_cny", 0))).quantize(Decimal("0.000000000001"))
            recovery.save(slot / "outcome.json", {
                "case": args.case,
                "usable": status.get("status") in {"AUTO_PASS", "NEEDS_REVIEW"} and status.get("accounting_complete") is True,
                "local_cny": format(local, "f"),
                "result_sha256": recovery.digest(path / "result.json"),
                "ledger_sha256": recovery.digest(path / "ledger.sqlite"),
            })
        return status


async def run_claimed(args, proof, batch, cap, key, seed, spec, resources, transport):
    caps = CASE_CAPS if transport is not None else {case: recovery.CAPS[case] for case in CASES}
    lock, folder = claim(batch, args.case, proof, transport is not None, caps)
    gate = Gate(folder, key, 18 if args.case == "L3" else 14, cap, transport)
    label = "final-" + uuid.uuid4().hex[:12]
    status = {"case": args.case, "status": "FAIL", "reason": "runtime_failed", "simulation": transport is not None}
    runtime = None
    try:
        save(folder / "plan.json", {**proof, "case": args.case, "model": MODEL, "endpoint": ENDPOINT,
                                   "input_sha256": digest(spec.messages), "seed_sha256": historical.SEED,
                                   "policy_sha256": historical.POLICY, "manifest_sha256": historical.MANIFEST,
                                   "session_cap_cny": str(gate.cap), "batch_cap_cny": str(BATCH),
                                   "turn_request_cap": gate.limit,
                                   "price_checked_on": args.price_checked_on, "price_table": RATE})
        runtime = build_retail_runtime(config(args, folder, label, cap), client_factory=gate.factory)
        runtime.service.event_log_path = None
        # Preserve the exact-checkout gate across trials. The stdio launcher uses
        # its own environment rather than inheriting Python's no-bytecode option.
        server_env = runtime.mcp_client._server_env
        runtime.mcp_client._server_env = lambda: {**server_env(), "PYTHONDONTWRITEBYTECODE": "1"}
        await runtime.start()
        workers = await warm_f2(runtime, folder, resources) if args.case == "L3" else []
        flags = await dialogue(runtime, gate, (label + "-user", label + "-chat"), args.case, spec, seed, workers)
        summary = gate.check_ledger(runtime.ledger)
        require(summary["requests"] == gate.sent == len(gate.response_ids) and gate.sent > 0,
                "unreconciled_model_requests")
        status.update(status="NEEDS_REVIEW" if flags else "AUTO_PASS", reason=None, review_flags=flags)
    except StopPilot as error:
        status["reason"] = str(error)
    except Exception as error:
        status["error_type"] = type(error).__name__
    finally:
        try:
            if runtime:
                events = [{k: row[k] for k in ("event_id", "event_type", "op_id", "order_id")}
                          for row in runtime.store.list_events(label + "-user", label + "-chat")]
                save(folder / "business.json", {"events": events, "state_sha256": digest(runtime.store.business_snapshot()),
                                                "committed_operations": len(operations(folder))})
                summary = runtime.ledger.summary()
                status["ledger"] = {field: summary[field] for field in (
                    "requests", "spent_cny", "reserved_cny", "usage_missing", "failures", "unfinished_reservations")}
                status["accounting_complete"] = (
                    gate.sent == len(gate.response_ids) == summary["requests"] and
                    not (summary["failures"] or summary["usage_missing"] or summary["unfinished_reservations"]
                         or summary["cost_stop_reason"]))
        except Exception as error:
            status.update(status="FAIL", reason="business_or_accounting_evidence_failed",
                          error_type=type(error).__name__, accounting_complete=False)
        finally:
            try:
                if runtime:
                    await runtime.close()
            except Exception as error:
                status.update(status="FAIL", reason="runtime_close_failed", error_type=type(error).__name__)
            try:
                status["sdk_requests_sent"] = gate.sent
                save(folder / "result.json", status)
                save(folder / "evidence-sha256.json", {
                    file.name: historical.digest(file) for file in sorted(folder.iterdir())
                    if file.is_file() and file.suffix in {".json", ".jsonl"}
                })
            finally:
                os.close(lock)
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-checkout", action="store_true")
    parser.add_argument("--check-recovery", action="store_true")
    parser.add_argument("--reviewed-sha", required=True)
    parser.add_argument("--reviewed-tree", required=True)
    parser.add_argument("--case", choices=CASES)
    recovery.evidence_arguments(parser)
    for option in ("batch", "manifest", "seed", "policy", "qwen-python", "qwen-models"):
        parser.add_argument("--" + option, type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        if args.check_checkout:
            print(json.dumps(checkout(args.reviewed_sha, args.reviewed_tree)))
            return 0
        if args.check_recovery:
            require(args.case in CASES and not args.batch, "canonical_recovery_activity_required")
            proof = checkout(args.reviewed_sha, args.reviewed_tree)
            with recovery.admit(args.case, proof, args.history, args.reconciliations, None, check_only=True) as (_, report, _):
                print(json.dumps(report))
            return 0
        require(all(getattr(args, key) for key in ("manifest", "seed", "policy")), "paths_required")
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", LANGSMITH_TRACING="false",
                          LANGCHAIN_TRACING_V2="false", ANONYMIZED_TELEMETRY="false")
        result = asyncio.run(run(args))
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] == "AUTO_PASS" else 1
    except (StopPilot, recovery.RecoveryDenied) as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
