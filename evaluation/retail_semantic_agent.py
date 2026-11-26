"""Run routing OFF/ON and fault probes with real local RetailResolve dependencies."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter, deque
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

from agents.agent_orchestrator import AgentType, RoutingDecision
from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime
from core.retail_semantic_router import QUICK_LABELS, RetailSemanticRouter
from evaluation.build_semantic_routing import LABELS, load_split, sha256
from evaluation.retail_knowledge_v2_agent import ScriptedModel, trace
from evaluation.retail_semantic_experiment import process_memory
from mcp_tools.retail_knowledge_v2 import CORPUS_ID


class Calls(ScriptedModel):
    async def send(self, runtime, actor, message, label, tools=(), *, technical=(), approved=False):
        self.general_tools = deque(tools)
        self.technical_tools = deque(technical)
        self.answers = {}
        self.cite = None
        self.approved = approved
        self.intent = label
        start = len(self.calls)
        recognizer = runtime.agent.orchestrator._intent_recognizer
        cache = recognizer.cache_hits
        began = time.perf_counter()
        result = await runtime.service.handle_turn(message, actor, "case")
        payloads = self.calls[start:]
        routing = result.semantic_routing
        counts = dict(Counter(name for name, _, _ in payloads))
        evidence = {
            "routing": routing, "intent_calls": counts.get("intent", 0), "calls": counts,
            "cache_hits": recognizer.cache_hits - cache, "primary": result.primary_agent,
            "supporting": result.supporting_agents, "ms": (time.perf_counter() - began) * 1000,
        }
        return result, evidence, payloads


@asynccontextmanager
async def running(args, name, *, semantic=True, knowledge=None):
    out = args.out / name
    out.mkdir()
    model = Calls()
    config = replace(
        RetailRuntimeConfig.from_env(), seed_path=args.assets / "db.json", policy_path=args.assets / "policy.md",
        db_path=out / "business.sqlite", checkpoint_path=out / "checkpoint.sqlite",
        ledger_path=out / "ledger.sqlite", event_log_path=out / "events.jsonl",
        mcp_stderr_log=out / "mcp.log", chroma_path=out / "chroma-local",
        base_url="https://model.invalid", language="zh", budget_cny=5.0, enable_knowledge=bool(knowledge),
        knowledge_corpus=CORPUS_ID if knowledge else "", knowledge_collection=f"{args.namespace}-{name}",
        embedding_model=knowledge or "minilm", retrieval_mode="dense", reranker_model="llm",
        enable_memory=False, semantic_routing=semantic, semantic_model_path=args.artifact / "model.json",
        support_enabled=False, task_facts=False, profile_enabled=False, model_thinking="disabled",
        request_plan=False, agent_mode="multi", workflow_mode="langgraph", context_mode="compiled",
        skill_mode="on_demand", publish_revision=True, chroma_host="127.0.0.1", chroma_port=8002,
    )
    runtime = build_retail_runtime(config, client_factory=model.factory)
    try:
        await runtime.start()
        yield runtime, model
    finally:
        await runtime.close()
        for client in model.clients:
            await client.aclose()


def diagnostic_candidate(args):
    calibration = json.loads((args.artifact / "calibration.json").read_bytes())
    best = max((row for row in calibration["grid"] if row["errors"] == 0),
               key=lambda row: (row["accepted"], row["thresholds"]))
    assert best["accepted"] > 0
    score, margin, similarity = best["thresholds"]
    greeting = next(row["text"] for row in calibration["predictions"]
                    if row["label"] == row["predicted_intent"] == "greeting"
                    and row["score"] >= score and row["margin"] >= margin and row["similarity"] >= similarity)
    return {"score_threshold": score, "margin_threshold": margin, "similarity_threshold": similarity,
            "accepted_labels": sorted(QUICK_LABELS)}, greeting


def compare_cases():
    _, test = load_split("test")
    _, safety = load_split("safety")
    fixed = []
    for label in LABELS:
        group = [row for row in test if row["label"] == label]
        fixed.extend(group[index] for index in (0, 5, 10))
    by_id = {row["id"]: row for row in safety}
    return fixed + [by_id[key] for key in ("safety-013", "safety-015", "safety-018", "safety-003", "safety-004",
                                  "safety-005", "safety-007", "safety-015")]


async def comparison(runtime, model):
    rows = []
    before = runtime.store.business_snapshot()
    for index, row in enumerate(compare_cases()):
        _, observed, _ = await model.send(runtime, f"paired-{index}", row["text"], row["label"])
        rows.append({"id": row["id"], "gold": row["label"], **observed})
    assert runtime.store.business_snapshot() == before
    human = next(row for row in rows if row["id"] == "safety-013")
    assert human["routing"]["path"] == "rule" and human["intent_calls"] == 0
    assert human["primary"] == "escalation"
    assert rows[-1]["cache_hits"] == 1 and rows[-1]["intent_calls"] == 0
    return {
        "rows": rows, "intent_http_calls": sum(row["intent_calls"] for row in rows),
        "cache_hits": sum(row["cache_hits"] for row in rows),
        "rule_hits": sum(row["routing"].get("path") == "rule" for row in rows),
        "local_hits": sum(row["routing"].get("path") == "local" for row in rows),
        "reason_counts": dict(Counter(row["routing"].get("reason", "disabled_or_recognizer") for row in rows)),
        "primary_roles": dict(Counter(row["primary"] for row in rows)),
    }


async def real_routing_probes(runtime, model, diagnostic, greeting):
    router = runtime.agent.orchestrator._retail_semantic_router
    assert router.encoder is not None and router.owns_encoder
    results = {}
    with patch.dict(router.model, diagnostic):
        _, probe, _ = await model.send(runtime, "diagnostic-greeting", greeting, "greeting")
    assert probe["routing"]["intent"] == "greeting" and probe["routing"]["path"] == "local"
    assert probe["routing"]["encoder_calls"] == 1 and probe["intent_calls"] == 0
    results["calibration_diagnostic_local"] = probe
    for name, overrides, reason in (
        ("score", {"score_threshold": 2.0}, "uncertain"),
        ("margin", {"margin_threshold": 2.0}, "uncertain"),
        ("similarity", {"similarity_threshold": 1.0}, "outside_training_support"),
    ):
        thresholds = {**diagnostic, **overrides}
        runtime.agent.orchestrator._intent_recognizer._cache.clear()
        with patch.dict(router.model, thresholds):
            _, observed, _ = await model.send(runtime, "reject-" + name, greeting, "greeting")
        assert observed["routing"]["reason"] == reason and observed["routing"]["encoder_calls"] == 1
        assert observed["intent_calls"] == 1 and observed["cache_hits"] == 0
        results[name] = observed
    return results


def marker_locations(value, markers, path=()):
    if isinstance(value, dict):
        return [where for key, item in value.items()
                for where in marker_locations(item, markers, (*path, key))]
    if isinstance(value, list):
        return [where for index, item in enumerate(value)
                for where in marker_locations(item, markers, (*path, index))]
    if isinstance(value, str):
        return [(name, path) for name, marker in markers.items() if marker in value]
    return []


async def business_probes(runtime, model, diagnostic=None, greeting=None):
    seed = json.loads(runtime.config.seed_path.read_bytes())
    order = next(o for o in seed["orders"].values() if o["status"] == "pending")
    other = next(o for o in seed["orders"].values() if o["user_id"] != order["user_id"])
    email = seed["users"][order["user_id"]]["email"]
    order_id = order["order_id"]
    store = runtime.store
    actor = "binding"
    call = ("get_order_details", {"order_id": order_id})
    other_call = ("get_order_details", {"order_id": other["order_id"]})
    cancel_args = {"order_id": order_id, "reason": "ordered by mistake"}
    cancel = ("cancel_pending_order", cancel_args)
    initial = store.business_snapshot()

    result, _, _ = await model.send(runtime, actor, f"查一下订单 {order_id}。", "order_status", [call])
    assert not trace(result, call[0])["result_success"] and store.bound_user_id(actor, "case") is None
    result, _, _ = await model.send(runtime, actor, "我的邮箱是 " + email, "query",
                                    [("find_user_id_by_email", {"email": email})])
    assert trace(result, "find_user_id_by_email")["result_success"]
    assert store.bound_user_id(actor, "case") == order["user_id"]
    result, _, _ = await model.send(runtime, actor, f"再查 {other['order_id']}。", "order_status", [other_call])
    assert not trace(result, other_call[0])["result_success"]

    result, _, _ = await model.send(
        runtime, actor, f"下错订单了，请取消 {order_id}。", "refund",
        [("load_skill", {"name": "cancel_pending_order"}), cancel],
    )
    pending, = store.active_pending(actor, "case")
    assert trace(result, cancel[0])["result"]["action_status"] == "pending_confirmation"
    assert pending["status"] == "displayed" and store.business_snapshot() == initial

    conflict = None
    router = runtime.agent.orchestrator._retail_semantic_router
    if diagnostic is not None:
        with patch.dict(router.model, diagnostic):
            _, conflict, _ = await model.send(runtime, actor, greeting, "greeting")
        assert conflict["routing"]["reason"] == "state_conflict", conflict
        assert conflict["intent_calls"] + conflict["cache_hits"] == 1 and store.business_snapshot() == initial

    result, _, _ = await model.send(
        runtime, actor, "先别确认，我只是问已经发货的如何处理。", "query", [cancel],
    )
    assert store.business_snapshot() == initial
    assert not any(event["event_type"] == "cancel_executed" for event in store.list_events(actor, "case"))
    result, _, _ = await model.send(runtime, actor, "撤销刚才的申请，不要取消订单。", "other")
    assert not store.active_pending(actor, "case") and store.business_snapshot() == initial
    events = store.list_events(actor, "case")
    assert any(event["event_type"] == "cancel_cancelled" for event in events)

    result, _, _ = await model.send(runtime, actor, f"重新申请取消 {order_id}，我下错订单了。", "refund", [cancel])
    current, = store.active_pending(actor, "case")
    assert current["op_id"] != pending["op_id"] and store.business_snapshot() == initial
    result, confirmed, _ = await model.send(runtime, actor, "确认，按已展示详情办理。", "refund", [cancel], approved=True)
    events = [event for event in store.list_events(actor, "case") if event["event_type"] == "cancel_executed"]
    assert [event["op_id"] for event in events] == [current["op_id"]], confirmed
    assert store.business_snapshot()["orders"][order_id]["status"] == "cancelled"
    assert confirmed["primary"] == "billing" and confirmed["intent_calls"] == 0, confirmed
    assert confirmed["routing"].get("reason") == "pending", confirmed
    before_tech = store.business_snapshot()

    question = "商品 9924732112 的颜色和规格是什么？"
    tech_tools = [("get_order_details", {"order_id": "#W0000000"}),
                  ("get_product_details", {"product_id": "9924732112"})]
    orchestrator = runtime.agent.orchestrator

    async def auxiliary(req):
        req.retail_primary = "general"
        return RoutingDecision(AgentType.GENERAL, [AgentType.TECHNICAL])

    technical = {}
    for role in ("primary", "auxiliary"):
        if role == "primary":
            result, _, calls = await model.send(runtime, actor, question, "query", technical=tech_tools)
            assert result.primary_agent == "technical"
        else:
            with patch.object(orchestrator, "prepare_route", new=auxiliary):
                result, _, calls = await model.send(runtime, actor, question, "query", technical=tech_tools)
            assert "technical" in result.supporting_agents
        prompts = [payload for stage, tech, payload in calls if stage == "roles" and tech]
        assert prompts and trace(result, "get_order_details")["not_executed"]
        assert trace(result, "get_product_details")["result_success"]
        private_checks = {"email": email, "order": order_id, "identity": order["user_id"]}
        for index, payload in enumerate(prompts):
            locations = marker_locations(payload, private_checks)
            assert not locations, (role, index, locations)
            assert "get_order_details" not in {tool["name"] for tool in payload["tools"]}
        technical[role] = len(prompts)
    assert store.business_snapshot() == before_tech
    return {"identity_and_ownership": True, "unconfirmed_transaction_unchanged": True, "withdrawn": True,
            "confirmed_exactly_once": True, "pending_confirmation_rule": confirmed,
            "state_conflict_diagnostic": conflict, "technical_role_request_counts": technical,
            "auxiliary_route_injected": True}


async def invalid_artifacts(args, runtime, model, greeting):
    orchestrator = runtime.agent.orchestrator
    root = args.out / "invalid-models"
    root.mkdir()
    malformed = root / "malformed.json"
    malformed.write_bytes(b"{bad")
    mismatch = root / "mismatch.json"
    data = json.loads((args.artifact / "model.json").read_bytes())
    data["encoder_identity"] = "invalid-identity"
    mismatch.write_text(json.dumps(data), encoding="utf-8")
    results = {}
    for name, path in (("missing", root / "absent.json"), ("damaged", malformed), ("mismatch", mismatch)):
        router = RetailSemanticRouter(path, qwen_python=runtime.config.qwen_python)
        orchestrator._intent_recognizer._cache.clear()
        with patch.object(orchestrator, "_retail_semantic_router", router):
            _, proof, _ = await model.send(runtime, "artifact-" + name, greeting, "greeting")
        assert proof["routing"]["reason"] == "unavailable" and router.encoder is None
        assert proof["intent_calls"] == 1
        results[name] = proof
    return results


async def worker_exit(runtime, model, greeting):
    router = runtime.agent.orchestrator._retail_semantic_router
    encoder = router.encoder
    process = encoder._process
    process.terminate()
    exit_code = process.wait(timeout=5)
    runtime.agent.orchestrator._intent_recognizer._cache.clear()
    _, observed, _ = await model.send(runtime, "worker-exit", greeting, "greeting")
    assert observed["routing"]["reason"] == "unavailable" and observed["routing"]["encoder_calls"] == 1
    assert observed["intent_calls"] == 1 and observed["cache_hits"] == 0
    assert process.poll() is not None and encoder._closed
    return {"exit_code": exit_code, "fallback": observed}


async def knowledge_probe(args, mode, greeting, diagnostic):
    encoder = process = None
    async with running(args, mode, knowledge=mode) as (runtime, model):
        router = runtime.agent.orchestrator._retail_semantic_router
        kb = runtime.knowledge_base
        assert kb.backend == "server" and kb.list_ids()
        _, _, _ = await model.send(runtime, f"warm-{mode}", greeting, "greeting")
        encoder = router.encoder
        assert encoder is not None and encoder.python == runtime.config.qwen_python
        assert encoder.model_path == runtime.config.qwen_model_dir / "qwen3-embedding-0.6b"
        shared = encoder is kb._embedding_function
        assert shared == (mode == "qwen") and router.owns_encoder != shared
        process = encoder._process
        query = "待处理的订单如何取消？"
        candidates = kb.search(query, top_k=3)
        assert candidates and encoder._process == process
        sample = process_memory(encoder)
        with patch.dict(router.model, diagnostic):
            _, accepted, _ = await model.send(runtime, f"local-{mode}", greeting, "greeting")
        assert accepted["routing"]["path"] == "local" and accepted["intent_calls"] == 0
        failure = None
        if shared:
            failure = await worker_exit(runtime, model, greeting)
            result, _, _ = await model.send(runtime, "shared-knowledge-query", query, "query",
                                             [("search_knowledge_base", {"query": query, "top_k": 3})])
            data = trace(result, "search_knowledge_base")["result"]
            assert data["degraded"] and not data["results"]
            failure["knowledge_tool_degraded"] = True
            try:
                kb.search(query, top_k=3)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Failed Qwen encoder silently served dense retrieval")
            assert router.encoder is kb._embedding_function
            failure["dense_refused"] = True
    assert encoder._closed and process.poll() is not None
    return {"shared": shared, "worker_memory_mib": sample, "worker_closed": True,
            "candidates": [item["evidence_id"] for item in candidates], "diagnostic": accepted, "failure": failure}


async def main(args):
    os.environ.update(ANTHROPIC_API_KEY="local-fixture", LLM_MODEL="fixture-model",
                      RETAIL_INPUT_CNY_PER_MTOK="1", RETAIL_OUTPUT_CNY_PER_MTOK="1")
    if args.phase == "paired":
        args.out.mkdir()
        diagnostic, greeting = diagnostic_candidate(args)
        result = {"model_sha256": sha256((args.artifact / "model.json").read_bytes()),
                  "diagnostic_thresholds_only": diagnostic, "real_deepseek_requests": 0, "real_cost_cny": 0}
        async with running(args, "off", semantic=False) as (runtime, model):
            result["off"] = await comparison(runtime, model)
            result["off_business"] = await business_probes(runtime, model)
            _, off_example, _ = await model.send(runtime, "diagnostic-control", greeting, "greeting")
            assert off_example["intent_calls"] == 1
            result["diagnostic_control_off"] = off_example
        print("OFF comparison and business complete", flush=True)
        async with running(args, "on") as (runtime, model):
            result["on"] = await comparison(runtime, model)
            router = runtime.agent.orchestrator._retail_semantic_router
            assert router.owns_encoder and router.encoder.python == runtime.config.qwen_python
            result["on_business"] = await business_probes(runtime, model, diagnostic, greeting)
            result["diagnostic"] = await real_routing_probes(runtime, model, diagnostic, greeting)
            result["invalid_artifacts"] = await invalid_artifacts(args, runtime, model, greeting)
            result["standalone_worker_memory_mib"] = process_memory(router.encoder)
            result["standalone_worker_exit"] = await worker_exit(runtime, model, greeting)
        assert router.encoder._closed
        name = "paired.json"
    else:
        args.out.mkdir(exist_ok=True)
        diagnostic, greeting = diagnostic_candidate(args)
        result = await knowledge_probe(args, args.phase, greeting, diagnostic)
        name = args.phase + ".json"
    with (args.out / name).open("x", encoding="utf-8") as target:
        json.dump(result, target, ensure_ascii=False, indent=2, allow_nan=False)
        target.write("\n")
    print(name, "written", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("paired", "minilm", "qwen"))
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--out", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
