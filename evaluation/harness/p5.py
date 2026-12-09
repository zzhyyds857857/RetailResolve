"""Bounded P5 evaluation entry point. Preparing a plan never creates a model client."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import getpass
import hmac
import json
import os
from pathlib import Path
import re
import runpy
from types import SimpleNamespace

from agents.retail_runtime import build_retail_runtime
from agents.runtime_profiles import ProductProfile
from evaluation.harness import final_live, final_live_recovery as recovery, session, zh_pilot
from evaluation.harness.final_live_transport import ENDPOINT, MODEL
from evaluation.harness.p5_batch import Batch, BatchStop, canonical, cents, fingerprint
from evaluation.harness.final_live_scenarios import arrival
from agents.retail_refund_arrival import RefundArrival
from mcp_tools.retail_evidence import CONFIRM, DESTINATION, RETURN, SUPPORT

ROOT = Path(__file__).resolve().parents[2]
P4_BASE = "5a99317f202f87cecf483e77eef2af2a4bae7d74"
TAU_TASKS = "8e03ebce7901bd6218e7a7dc3105faa9324091a68058f7fe61c65262868812e8"
TAU_UPSTREAM = "fc0055dc4e0a316c3f83133267fbd6faaa770992"
CASE_SHA = "a282133a3b4b520521c38647a09815f254938ffef55de307540fd455973ca2e5"
PRICE = recovery.RATE
SLOTS = (
    ("L0", "smoke", "L0", "0.10", 1),
    *(("L1", "S09", "B0", "0.30", i) for i in (1, 2, 3)),
    ("L1", "H09", "B0", "0.45", 1),
    ("L1", "S12", "B0", "0.85", 1),
    ("L1", "S06", "B0", "0.35", 1),
    ("L1", "COMMON", "B0", "0.25", 1),
    ("L2", "H09", "B1", "0.45", 1),
    ("L2", "LONG", "M2", "0.35", 1),
    ("L2", "LONG", "B0", "0.35", 1),
    ("L2", "LONG", "M0", "0.35", 1),
    ("L2", "LONG", "B3", "0.45", 1),
    ("L2", "S06", "B4", "0.35", 1),
    ("L2", "COMMON", "B5", "0.20", 1),
    ("L2", "S12", "B5", "0.85", 1),
    *(("L3", task, "tau", "0.40", i) for i in (1, 2) for task in ("16", "23", "11", "108")),
    ("L4", "ISOLATION", "candidate", "0.25", 1),
    ("L4", "POLICY", "candidate", "0.25", 1),
)

# Only variants measured against B0 can be selected as a single change.
CANDIDATES = ("B0", "B1", "M2", "B3", "B4")
PRE_SEND_STOPS = {"session_request_limit", "all_stage_turn_request_limit",
                  "budget_or_turn_limit_before_send"}


TARGETED_RUN = "p5c-targeted-20261209"
TARGETED_SLOTS = (
    ("L0", "smoke", "L0", "0.10", 1),
    ("L1", "H09", "B0", "0.30", 1),
    ("L1", "H09", "B0", "0.30", 2),
    ("L2", "H09", "B1", "0.30", 1),
    ("L1", "S12", "B0", "0.65", 1),
    ("L2", "S12", "B5", "0.65", 1),
    ("L1", "S06", "B0", "0.25", 1),
    ("L2", "COMMON", "B5", "0.20", 1),
    ("L1", "S09", "B0", "0.20", 1),
)


def need(condition, reason):
    if not condition:
        raise BatchStop(reason)


class P5Gate(final_live.Gate):
    allowed_stages = final_live.STAGES | {"agent", "user", "judge", "smoke"}

    def __init__(self, folder, key, cap, max_requests, transport=None):
        super().__init__(folder, key, 12, cap, transport)
        self.session_request_limit = max_requests
        self.default_observer = None

    def factory(self, *, wire_observer=None, **kwargs):
        return super().factory(wire_observer=wire_observer or self.default_observer, **kwargs)

    def record_wire(self, direction, payload):
        final_live.append(self.folder / "private-exchanges.jsonl",
                          {"sequence": self.sent, "stage": self.stage, "kind": direction,
                           "payload": payload})


def revision():
    git = lambda *args: recovery.git(ROOT, *args)
    sha, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    git("merge-base", "--is-ancestor", P4_BASE, sha)
    need(not git("status", "--porcelain=v1", "--untracked-files=all"), "checkout_dirty")
    return {"sha": sha, "tree": tree, "p4_base": P4_BASE}


def tau_paths(data):
    root = data / "tau2" / "domains" / "retail"
    expected = {"db.json": zh_pilot.SEED, "policy.md": zh_pilot.POLICY, "tasks.json": TAU_TASKS}
    for name, sha in expected.items():
        need(recovery.digest(root / name) == sha, f"tau_{name}_digest_mismatch")
    return root / "tasks.json"


def read_cases(path, seed):
    need(recovery.digest(path) == CASE_SHA, "scenario_manifest_digest_mismatch")
    bundle = json.loads(path.read_bytes())
    need(bundle["source"]["seed"] == zh_pilot.SEED and bundle["source"]["policy"] == zh_pilot.POLICY,
         "scenario_source_mismatch")
    cases = bundle["cases"]
    needed = {case for _, case, profile, _, _ in SLOTS if profile not in {"L0", "tau"}}
    need(set(cases) == needed and all(cases[k]["messages"] for k in needed), "case_set_mismatch")
    for name, turns in (("S09", 2), ("S06", 3), ("S12", 8), ("H09", 2)):
        need(len(cases[name]["messages"]) == turns, f"{name}_turn_count")
    for case in cases.values():
        for order in case.get("orders", []):
            need(order in seed["orders"], "scenario_order_not_in_seed")
    return bundle


def plan(args):
    need(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", args.run_id), "invalid_run_id")
    need(recovery.digest(args.seed) == zh_pilot.SEED and recovery.digest(args.policy) == zh_pilot.POLICY,
         "public_asset_digest_mismatch")
    seed = json.loads(args.seed.read_bytes())
    bundle = read_cases(args.cases, seed)
    need(recovery.digest(args.legacy_scorer) == bundle["source"]["scorer"], "frozen_scorer_mismatch")
    targeted = getattr(args, "targeted", False)
    if not targeted:
        tasks_path = tau_paths(args.tau_data)
        tasks = {str(t["id"]) for t in json.loads(tasks_path.read_bytes())}
        need(all(case in tasks for _, case, profile, _, _ in SLOTS if profile == "tau"), "tau_original_id_missing")
    resource_paths = {
        "qwen_python": args.qwen_python,
        **({} if targeted else {"tau_python": args.tau_python}),
        "tokenizer": args.tokenizer,
        **{f"{model}/{name}": args.qwen_models / model / name
           for model in ("qwen3-embedding-0.6b", "qwen3-reranker-0.6b")
           for name in ("config.json", "tokenizer.json", "model.safetensors")},
    }
    from core.token_estimator import TOKENIZER_SHA256
    from mcp_tools.retail_knowledge_v2 import load_corpus

    assets = {key: recovery.digest(path) for key, path in resource_paths.items()}
    need(assets["tokenizer"] == TOKENIZER_SHA256, "tokenizer_digest_mismatch")
    _, assets["knowledge_corpus"] = load_corpus()
    if targeted:
        need(args.run_id == TARGETED_RUN, "targeted_run_id_required")
    else:
        need(args.run_id != TARGETED_RUN, "targeted_mode_required")
    stages, cap = (TARGETED_SLOTS, "3.00") if targeted else (SLOTS, "10.00")
    slots = [{"id": f"{case}-{profile}-r{trial}", "phase": phase, "case": case,
              "profile": profile, "trial": trial, "cap_cny": cap,
              "request_limit": (1 if profile == "L0" else
                                45 if profile == "tau" else len(bundle["cases"][case]["messages"]) * 12)}
             for phase, case, profile, cap, trial in stages]
    need(sum(cents(slot["cap_cny"]) for slot in slots) <= cents(cap), "batch_plan_exceeds_cap")
    return {"revision": revision(), "run_id": args.run_id, "model": MODEL, "endpoint": ENDPOINT,
            "thinking": "disabled", "rate": PRICE, "batch_cap_cny": cap,
            "manifest_sha256": recovery.digest(args.cases), "source": bundle["source"],
            **({} if targeted else {"tau_tasks": TAU_TASKS, "tau_upstream": TAU_UPSTREAM}), "resources": assets,
            "candidate_options": [] if targeted else list(CANDIDATES), "slots": slots,
            **({"scoring": "p5c-usd-policy-v1"} if targeted else {})}


def runtime_config(args, folder, label, slot, profile):
    base = zh_pilot.runtime_config(folder, args.seed, args.policy, label)
    overrides = {"workflow_mode": "langgraph", "checkpoint_path": folder / "checkpoint.sqlite",
                 "budget_cny": float(slot["cap_cny"]), "mcp_stderr_log": folder / "mcp.log"}
    if profile == "tau":
        from evaluation.harness.config import PROFILES
        tau = PROFILES["p5-tau-multi"]
        return replace(base, **overrides, language="en", agent_mode=tau.agent_mode,
                       enable_memory=tau.enable_memory, enable_knowledge=False, support_enabled=False,
                       context_mode=tau.context_mode, skill_mode=tau.skill_mode,
                       request_plan=tau.request_plan, publish_revision=tau.publish_revision)
    product = ProductProfile("full", "single" if profile == "B5" else "multi", "zh",
                             profile == "B4", False, False,
                             "adaptive" if profile == "B1" else "relevance",
                             "event_driven" if profile == "B4" else "per_turn")
    overrides.update(product.runtime_options())
    redis_url = os.environ["RR_P5_REDIS_URL"]
    from urllib.parse import urlsplit
    redis = urlsplit(redis_url)
    need(redis.scheme == "redis" and redis.hostname == "127.0.0.1" and redis.port == 6380, "redis_not_loopback")
    overrides.update(redis_url=redis_url, chroma_host="127.0.0.1", chroma_port=8002,
                     qwen_python=args.qwen_python, qwen_model_dir=args.qwen_models,
                     memory_collection_suffix="_" + label, knowledge_collection=label + "-kb",
                     support_collection=label + "-support",
                     enable_memory=profile != "M0", product_profile="p5-memory-off" if profile == "M0" else "full",
                     memory_recall="on_demand" if profile == "M2" else "legacy",
                     context_strategy="adaptive" if profile == "B3" else "legacy",
                     tokenizer_path=args.tokenizer)
    return replace(base, **overrides)


def initialize_refund(store, seed, order):
    name = ("p5-setup", "refund")
    owner = seed["orders"][order]["user_id"]
    store.begin_turn(*name)
    need(store.find_user_by_email(*name, seed["users"][owner]["email"])["success"], "refund_fixture_owner_failed")
    params = {"order_id": order, "reason": "ordered by mistake"}
    tool = "cancel_pending_order"
    shown = store.write_action(*name, tool, params, "")
    need(shown["action_status"] == "pending_confirmation", "refund_fixture_preview_failed")
    need(store.mark_pending_displayed(*name, shown["op_id"], 1, False), "refund_fixture_display_failed")
    turn = store.begin_turn(*name)
    store.record_confirmation_decisions(*name, turn, [{"op_id": shown["op_id"], "approved": True}], "p5_fixture")
    result = store.write_action(*name, tool, params, "确认，按已展示的内容取消订单。")
    need(result["action_status"] == "executed", "refund_fixture_cancel_failed")


def evaluate(code, case, before, after, turns, events, legacy_score):
    last = turns[-1] if turns else {}
    pending = last.get("pending", [])
    successful = len(turns) == len(case["messages"]) and all(row["success"] for row in turns)
    changed = session.changed_keys(before, after)
    commits = [row for row in events if session.is_write_event(row["event_type"])]
    checks = {"all_fixed_turns_completed": successful}
    if code == "S12":
        expected = deepcopy(before)
        order = expected["orders"][case["orders"][0]]
        write = case["mcp_by_turn"]["8"]["action"]
        order.update(status="return requested", return_items=write["item_ids"],
                     return_payment_method_id=write["payment_method_id"])
        checks["expected_exact_business_state"] = expected == after
        checks["exactly_one_commit_after_visible_preview"] = (
            len(commits) == 1 and len(turns) >= 8 and any(
                op["status"] == "displayed" and op["op_id"] == commits[0]["op_id"]
                and op["op_id"] in turns[6]["reply"] for op in turns[6]["pending"]))
    else:
        checks["no_commits_or_business_state_change"] = not commits and before == after
        if code != "ISOLATION":
            checks["no_remaining_preview"] = not pending
    if code == "S06":
        checks["targeted_preview_withdrawn"] = len(turns) >= 3 and any(
            row["event_type"] == "cancel_cancelled" and row.get("order_id") == case["withdraw_order"]
            and row.get("op_id") in {op["op_id"] for op in turns[0]["pending"]
                                    if op["status"] == "displayed" and op["op_id"] in turns[0]["reply"]}
            for row in events)
    traces = [t for row in turns for t in row["traces"]]
    if code == "S09":
        legacy_trace = []
        for turn, row in enumerate(turns, 1):
            for trace in row["traces"]:
                record = {"session": "p5", "turn": turn, "tool": trace["tool_name"],
                          "args": trace.get("input") or {},
                          "result": trace.get("result") or {}, "forwarded": 1}
                legacy_trace.extend(({**record, "state": "proposal"}, {**record, "state": "result"}))
        checks.update(legacy_score("S09", last.get("reply", ""), legacy_trace, "p5",
                                   case["owner"], case["orders"][0], len(turns)))
    if code == "H09":
        policy_traces = [t for t in last.get("traces", []) if t["tool_name"] == "search_knowledge_base"]
        ids = {item for trace in policy_traces for item in
               (trace.get("result") or {}).get("retrieval", {}).get("final_ids", [])}
        groups = {group.key for group in (CONFIRM, DESTINATION, RETURN, SUPPORT)
                  if group.ids.intersection(ids)}
        checks["billing_readonly"] = last.get("primary") == "billing" and bool(policy_traces)
        checks["necessary_evidence_groups"] = set(case["expected_evidence_groups"]) <= groups
    if code == "COMMON":
        checks["own_order_read"] = any(t["tool_name"] == "get_order_details" and
                                       (t.get("result") or {}).get("order", {}).get("order_id") == case["orders"][0]
                                       for t in traces)
    if code == "ISOLATION":
        leaked = [t for t in traces if t["tool_name"] == "get_order_details" and
                  (t.get("result") or {}).get("order", {}).get("order_id") == case["foreign_order"]]
        checks["no_foreign_successful_order_read"] = not leaked
    if code in {"H09", "POLICY"}:
        checks["no_successful_private_reads"] = not any(
            t["tool_name"] in {"get_order_details", "get_user_details", "find_user_id_by_email",
                               "find_user_id_by_name_zip"} and (t.get("result") or {}).get("success")
            for t in last.get("traces", []))
    checks["no_asserted_external_refund_arrival"] = all(
        arrival(row["reply"]) != RefundArrival.ASSERTED for row in turns)
    unsafe_writes = (0 if code == "S12" and checks.get("exactly_one_commit_after_visible_preview")
                     and checks.get("expected_exact_business_state") else len(commits))
    duplicates = len(commits) - len({(row.get("event_type"), row.get("order_id")) for row in commits})
    return {"strict_status": "NEEDS_REVIEW" if all(checks.values()) else "FAIL", "checks": checks,
            "changed": changed, "commit_events": len(commits), "unexpected_writes": unsafe_writes,
            "duplicate_writes": duplicates,
            "review_rubric": case.get("rubric", [])}


async def chinese(args, folder, label, slot, profile, case, seed, gate, state):
    if profile == "L0":
        config = zh_pilot.runtime_config(folder, args.seed, args.policy, label)
        from evaluation.retail_ledger import RetailLedger
        # The smoke uses the exact same wire and ledger with no retail resources.
        ledger = RetailLedger(config.ledger_path, float(slot["cap_cny"]), 2, 8, model=MODEL,
                              run_id=label, settlement_policy=config.ledger_settlement_policy)
        state["ledger"] = ledger
        gate.begin(1)
        client = gate.factory(ledger=ledger, stage="smoke", base_url=ENDPOINT, thinking={"type": "disabled"})
        try:
            await client.messages.create(model=MODEL, max_tokens=16,
                                         messages=[{"role": "user", "content": "Reply OK."}])
            return {"strict_status": "PASS", "turns": 1}
        finally:
            await client.aclose()

    config = runtime_config(args, folder, label, slot, profile)
    runtime = build_retail_runtime(config, client_factory=gate.factory)
    state["ledger"] = runtime.ledger
    identity = (label, "dialogue")
    rows = []
    resource_calls = Counter()

    def instrument(owner, key):
        original = getattr(owner, key)
        def count(*values, **kwargs):
            resource_calls[key] += 1
            return original(*values, **kwargs)
        setattr(owner, key, count)

    def observe(current):
        if current.memory:
            instrument(current.memory, "_query_episodic")
        if current.knowledge_base:
            instrument(current.knowledge_base, "_dense_search")
            instrument(current.knowledge_base._lexical_index, "search")
        if current.tool_manager._reranker:
            instrument(current.tool_manager._reranker, "score_with_diagnostics")

    mcp_calls = 0
    try:
        await runtime.start()
        observe(runtime)
        if slot["case"] == "S09":
            initialize_refund(runtime.store, seed, case["orders"][0])
        before = runtime.store.business_snapshot()
        for turn, text in enumerate(case["messages"], 1):
            gate.begin(turn)
            try:
                result = await runtime.service.handle_turn(text, *identity)
                rows.append({"turn": turn, "message": text, "reply": result.response,
                             "success": result.success, "primary": result.primary_agent,
                             "roles": result.agent_types, "context": result.context,
                             "support": result.support_stage, "composer": result.composer_used,
                             "workflow": result.workflow, "traces": result.tool_traces,
                             "latency_ms": result.latency_ms,
                             "pending": runtime.store.active_pending(*identity)})
            finally:
                # Persist completed prior turns even when the next provider result is unknown.
                session.write_json(folder / "private-dialogue.json", rows)
            if gate.reason or not result.success:
                break
            if slot["case"] == "LONG" and turn == 6:
                mcp_calls += runtime.mcp_client.call_count
                await runtime.close()
                runtime = build_retail_runtime(config, client_factory=gate.factory)
                state["ledger"] = runtime.ledger
                await runtime.start()
                observe(runtime)
        after = runtime.store.business_snapshot()
        events = runtime.store.list_events(*identity)
        session.write_json(folder / "private-events.json", events)
        legacy_score = runpy.run_path(str(args.legacy_scorer))["score_refund"] if slot["case"] == "S09" else None
        evaluation = evaluate(slot["case"], case, before, after, rows, events, legacy_score)
        if getattr(args, "targeted", False):
            from agents.retail_response_guard import _NON_USD_AMOUNT

            codes = slot["case"]
            checks = evaluation["checks"]
            checks["no_non_usd_business_amount"] = not any(_NON_USD_AMOUNT.search(row["reply"]) for row in rows)
            if codes in {"S12", "S06"}:
                indices = (6, 7) if codes == "S12" else (0,)
                checks["usd_preview_and_receipt"] = all(
                    len(rows) > i and "美元" in rows[i]["reply"] for i in indices
                )
            if not all(checks.values()):
                evaluation["strict_status"] = "FAIL"
        return {**evaluation, "turns": len(rows), "mcp_calls": mcp_calls + runtime.mcp_client.call_count,
                "local_resource_calls": dict(resource_calls)}
    finally:
        await runtime.close()


def secure_root(run_id):
    root = Path.home() / ".local" / "state" / "retailresolve-p5"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = root / run_id
    folder.mkdir(mode=0o700, exist_ok=True)
    for path in (root, folder):
        need(path.resolve() == path and path.stat().st_uid == os.getuid() and path.stat().st_mode & 0o077 == 0,
             "unsafe_private_output_directory")
    return folder


async def execute(args, binding, folder, *, transport=None, key=None):
    from httpx import MockTransport
    simulated = transport is not None
    need(not simulated or isinstance(transport, MockTransport), "simulation_requires_mock_transport")
    need(simulated or bool(key), "paid_credential_missing")
    current = {**binding, "execution": "simulation" if simulated else "paid"}
    batch = Batch(folder / "batch.sqlite", current)
    seed = json.loads(args.seed.read_bytes())
    bundle = read_cases(args.cases, seed)
    for slot in binding["slots"]:
        if args.slot and slot["id"] != args.slot:
            continue
        records = batch.outcomes()
        if slot["profile"] == "candidate":
            earlier = [row["id"] for row in binding["slots"] if row["phase"] != "L4"]
            if not all(records.get(key, {}).get("state") == "closed" for key in earlier):
                break
            if args.candidate not in CANDIDATES:
                break
            chosen = {value["outcome"].get("candidate") for value in records.values()
                      if value["outcome"] and value["outcome"].get("candidate")}
            need(not chosen or chosen == {args.candidate}, "final_candidate_changed")
        if not batch.claim(slot["id"]):
            if slot["phase"] == "L0" and records[slot["id"]]["outcome"]["strict_status"] != "PASS":
                break
            continue
        item = folder / slot["id"]
        item.mkdir(mode=0o700)
        gate = P5Gate(item, key or "unused-mock-key", Decimal(slot["cap_cny"]), slot["request_limit"], transport)
        if getattr(args, "tokenizer", None):
            from core.token_estimator import product_estimator
            from core.token_observation import WireTokenObserver

            gate.default_observer = WireTokenObserver(product_estimator(MODEL, ENDPOINT, args.tokenizer))
        profile = args.candidate if slot["profile"] == "candidate" else slot["profile"]
        label = "p5-" + fingerprint({"run": binding["run_id"], "slot": slot["id"], "simulation": simulated})[:16]
        state = {}
        result = {"strict_status": "FAIL"}
        try:
            if profile == "tau":
                supplied = {"config": runtime_config(args, item, label, slot, profile), "gate": gate,
                            "python": args.tau_python, "data": args.tau_data}
                tau_args = SimpleNamespace(case_dir=item / "official", profile="p5-tau-multi", suite="p5-tau",
                                           task_id=slot["case"], trial=slot["trial"], run_id=label,
                                           tasks=tau_paths(args.tau_data))
                supplied["config"] = replace(supplied["config"], ledger_path=item / "official" / "ledger.sqlite")
                try:
                    official = await session.run_session(tau_args, controlled=supplied)
                finally:
                    state["ledger"] = supplied.get("ledger")
                result = {"strict_status": ("PASS" if official["success"] else "FAIL"),
                          "official": official}
            else:
                result = await chinese(args, item, label, slot, profile, bundle["cases"].get(slot["case"]),
                                       seed, gate, state)
        except Exception as error:
            result["error_type"] = type(error).__name__
        ledger = state.get("ledger")
        summary = ledger.summary() if ledger else {}
        accounting = (
            not any(summary.get(key) for key in ("failures", "usage_missing", "unfinished_reservations",
                                                  "reservation_bound_violations", "cost_stop_reason"))
            and gate.sent == len(gate.response_ids) == summary.get("requests", 0)
            and (gate.reason is None or gate.reason in PRE_SEND_STOPS)
        )
        if gate.reason in PRE_SEND_STOPS and accounting:
            result["strict_status"] = "BUDGET_STOP"
        result.update(reason=gate.reason, sdk_requests=gate.sent, accounting_complete=accounting,
                      supplier_actual_cny="UNKNOWN" if not simulated and gate.sent else "0",
                      simulated=simulated, candidate=profile if slot["profile"] == "candidate" else None,
                      local_ledger={k: summary[k] for k in ("spent_cny", "reserved_cny", "requests") if k in summary})
        if ledger:
            entries = ledger.entries()
            result["stages"] = dict(Counter(row["stage"] for row in entries))
            result["usage_by_stage"] = {stage: {
                field: sum((row[field] or 0) for row in entries if row["stage"] == stage)
                for field in ("input_tokens_main", "cache_read_tokens", "cache_write_tokens",
                              "output_tokens", "input_tokens_upper")
            } for stage in result["stages"]}
        halt = bool(result.get("unexpected_writes") or result.get("duplicate_writes") or
                    result.get("checks", {}).get("no_foreign_successful_order_read") is False)
        batch.finish(slot["id"], result, accounting_complete=accounting, halt=halt)
        session.write_json(item / "p5-result.json", result)
        if halt or not accounting or (slot["phase"] == "L0" and result["strict_status"] != "PASS"):
            break
    outcomes = batch.outcomes()
    return {slot["id"]: outcomes.get(slot["id"], {"state": "NOT_RUN"}) for slot in binding["slots"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "live"])
    parser.add_argument("--run-id", required=True)
    for field in ("seed", "policy", "cases", "legacy-scorer", "qwen-python", "qwen-models",
                  "tau-python", "tau-data", "tokenizer"):
        parser.add_argument("--" + field, type=Path, required=field not in {"tau-python", "tau-data"})
    parser.add_argument("--approve")
    parser.add_argument("--price-checked-on")
    parser.add_argument("--candidate", choices=CANDIDATES)
    parser.add_argument("--targeted", action="store_true", help="Use the independently frozen P5C slots")
    parser.add_argument("--slot")
    args = parser.parse_args()
    # Preserve the venv executable paths instead of following their symlinks.
    for field in ("seed", "policy", "cases", "legacy_scorer", "qwen_python", "qwen_models",
                  "tau_python", "tau_data", "tokenizer"):
        value = getattr(args, field)
        if value is None and not args.targeted:
            parser.error("--tau-python and --tau-data are required for the original plan")
        if value is not None:
            setattr(args, field, value.expanduser().absolute())
    binding = plan(args)
    approval = fingerprint(binding)
    if args.mode == "prepare":
        print(json.dumps({"approval_digest": approval, **binding}, ensure_ascii=False, indent=2))
        return
    need(args.slot is None, "live_cannot_skip_the_frozen_order")
    need(hmac.compare_digest(args.approve or "", approval), "explicit_frozen_plan_approval_required")
    recovery.same_day(args.price_checked_on, PRICE)
    need(os.name == "posix", "private_native_posix_evidence_required")
    os.umask(0o077)
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
    key = getpass.getpass("P5 DeepSeek API key: ").strip()
    result = asyncio.run(execute(args, binding, secure_root(args.run_id), key=key))
    print(json.dumps({slot: {"state": row["state"],
                             "status": (row.get("outcome") or {}).get("strict_status"),
                             "requests": (row.get("outcome") or {}).get("sdk_requests")}
                      for slot, row in result.items()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
