"""Actual local workflow acceptance for Knowledge V2 earbuds support."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter, deque
from contextlib import asynccontextmanager
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import statistics
import time
from unittest.mock import patch

from agents.agent_orchestrator import AgentType, RoutingDecision
from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime
from evaluation.retail_budget import BudgetStopExceeded
from evaluation.retail_knowledge_v2_agent import ScriptedModel
from mcp_tools.retail_knowledge_v2 import CORPUS_ID, EARBUDS_ID, collection_name, load_corpus

START = "Wireless Earbuds 9924732112 的蓝牙连不上，请帮我排查。"
KB = "search_knowledge_base"
RETURN = "return_delivered_order_items"
STEP_ANSWER = {
    "PAIR01": "先检查耳机可正常通电，并确认目标设备已开启蓝牙。",
    "PAIR02": "请检查耳机是否连到其他设备；如有连接，先断开，再到目标设备尝试连接。",
    "PAIR03": "如果目标设备留有旧配对记录，请在蓝牙设置中忽略旧记录，再重新搜索配对。",
}
STEP_QUERY = {
    "PAIR01": "PAIR-01 Wireless Earbuds 蓝牙检查供电与蓝牙",
    "PAIR02": "PAIR-02 Wireless Earbuds 蓝牙检查其他设备连接",
    "PAIR03": "PAIR-03 Wireless Earbuds 蓝牙清理旧配对记录重新搜索",
}


def support_hits(result):
    return [item for tool in result.tool_traces if tool["tool_name"] == KB
            for item in (tool.get("result") or {}).get("results", [])
            if item["evidence_id"].startswith("RRV2.SUP.")]


def tool_trace(result, name):
    matches = [row for row in result.tool_traces if row["tool_name"] == name]
    assert matches, (name, result.primary_agent, [row["tool_name"] for row in result.tool_traces])
    return matches[-1]


def proc_sample(worker):
    pid = worker._process.pid
    base = Path("/proc") / str(pid)
    rss = dict((line.split(":")[0], int(line.split()[1]) / 1024)
               for line in (base / "status").read_text().splitlines()
               if line.startswith(("VmRSS:", "VmHWM:")))
    pss = next(line for line in (base / "smaps_rollup").read_text().splitlines() if line.startswith("Pss:"))
    return {"pid": pid, **rss, "Pss": int(pss.split()[1]) / 1024}


def state_digest(state):
    return hashlib.sha256(json.dumps(state, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def save_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def public_state(state):
    if not state:
        return None
    return {
        "stage": state["stage"], "active_pairing": state.get("v2_pairing_active"),
        "source_turn": state["source_turn"], "last_turn": state["last_turn"],
        "demand": state.get("demand", {}).get("kind"),
        "flow": state["return_flow"]["status"],
        "tried": [{"step_id": row["step_id"], "turn": row["turn"]} for row in state["taken_steps"]],
        "suggestions": [{key: row[key] for key in ("turn", "step_id", "evidence_id", "previously_tried")}
                        for row in state["suggestions"]],
        "retrievals": [{key: row[key] for key in ("turn", "step_id", "evidence_id", "displayed")}
                       for row in state["retrieved_evidence"]],
        "feedback": [row["kind"] for row in state["feedback"]],
        "handoff": (state.get("handoff") or {}).get("status"),
    }


class FixtureModel(ScriptedModel):
    def configure(self, label, tools, technical, answer, cite, approved):
        self.general_tools = deque(tools)
        self.technical_tools = deque(technical)
        self.answers = {"general": answer, "technical": answer}
        self.cite, self.approved, self.intent = cite, approved, label


class Acceptance:
    def __init__(self, args):
        self.args = args
        self.turns, self.retrievals, self.checks, self.workers = [], [], {}, []
        self.model_counts = Counter()
        self.marker = ""
        self.collection = ""
        self.corpus, self.digest = load_corpus()
        self.known = {row["evidence_id"]: row for row in self.corpus}

    @asynccontextmanager
    async def runtime(self):
        args = self.args
        factory = FixtureModel()
        config = replace(
            RetailRuntimeConfig.from_env(), seed_path=args.assets / "db.json", policy_path=args.assets / "policy.md",
            db_path=args.out / "business.sqlite", checkpoint_path=args.out / "checkpoint.sqlite",
            ledger_path=args.out / "ledger.sqlite", event_log_path=args.out / "events.jsonl",
            mcp_stderr_log=args.out / "mcp.log", chroma_path=args.out / "chroma-local",
            base_url="https://model.invalid", language="zh", budget_cny=5.0,
            enable_knowledge=True, knowledge_corpus=CORPUS_ID, knowledge_collection=args.namespace + "-base",
            support_enabled=True, support_collection=args.namespace + "-support",
            embedding_model="qwen", retrieval_mode="hybrid", reranker_model="qwen", retrieval_strategy="relevance",
            semantic_routing=False, enable_memory=True, redis_url=os.environ["RR_REDIS_URL"],
            memory_key_prefix=args.namespace + "-" + args.out.name, memory_collection_suffix="_" + args.namespace,
            task_facts=False, profile_enabled=False, request_plan=False, model_thinking="disabled",
            agent_mode="multi", workflow_mode="langgraph", context_mode="compiled", skill_mode="on_demand",
            publish_revision=True, chroma_host="127.0.0.1", chroma_port=8002,
        )
        began = time.perf_counter()
        rt = build_retail_runtime(config, client_factory=factory.factory)
        workers = None
        try:
            await rt.start()
            assert await rt.memory._redis.ping()
            kb, manager = rt.knowledge_base, rt.tool_manager
            encoder, reranker = kb._embedding_function, manager._reranker
            ids = set(kb.list_ids())
            assert kb.backend == "server" and ids == set(self.known) and len(ids) == 46
            assert kb.collection_name.startswith(collection_name(config.support_collection, self.digest, encoder.identity))
            assert not kb.collection_name.startswith(collection_name(config.knowledge_collection, self.digest, encoder.identity))
            metadata = kb._collection.metadata
            assert metadata["corpus_id"] == CORPUS_ID and metadata["corpus_sha256"] == self.digest
            assert metadata["embedding_identity"] == encoder.identity
            assert rt.agent.orchestrator._retail_semantic_router is None
            self.collection = kb.collection_name
            workers = {"launch_ms": (time.perf_counter() - began) * 1000,
                       "embedding": proc_sample(encoder), "reranker": proc_sample(reranker),
                       "redis_ping": True, "collection_metadata": metadata}
            self.workers.append(workers)
            calls = Counter()
            workers["warm_local_calls"] = calls
            encode, score = encoder._encode, reranker.score

            def counted_encode(texts, is_query):
                calls["query_encoding" if is_query else "document_encoding"] += 1
                return encode(texts, is_query)

            def counted_score(query, items):
                calls["reranker_requests"] += 1
                calls["reranker_pairs"] += len(items)
                return score(query, items)

            encoder._encode, reranker.score = counted_encode, counted_score
            original_search = manager.search_with_rewrite

            async def observe(*pos, **kwargs):
                result = await original_search(*pos, **kwargs)
                diag = result.diagnostics
                self.retrievals.append({
                    "case": self.marker, "degraded": result.degraded, "reranked": result.reranked,
                    **{key: diag.get(key) for key in (
                        "rewrite_status", "total_ms", "rerank_ms", "rerank_status", "pre_rerank_ids",
                        "final_ids", "rerank_scores", "recall_ms",
                    )},
                })
                return result

            manager.search_with_rewrite = observe
            yield rt, factory
        finally:
            await rt.close()
            for client in factory.clients:
                await client.aclose()
            if workers is not None:
                relative = Path("/proc/self/cgroup").read_text().split("::", 1)[-1].strip().lstrip("/")
                group = Path("/sys/fs/cgroup") / relative
                if (group / "memory.max").is_file():
                    workers["group_memory"] = {key: (group / key).read_text().strip()
                                               for key in ("memory.max", "memory.peak", "memory.swap.current", "memory.events")}
                workers["closed"] = all(
                    model._process.poll() is not None for model in (encoder, reranker)
                )

    async def turn(self, rt, model, name, actor, message, *, label="query", tools=(), technical=(),
                   answer="这个问题需要依据当前沙箱资料核实。", cite=None, approved=False):
        self.marker = name
        model.configure(label, tools, technical, answer, cite, approved)
        begin, idx = time.perf_counter(), len(model.calls)
        result = await rt.service.handle_turn(message, actor, "case")
        calls = model.calls[idx:]
        counts = Counter(stage for stage, _, _ in calls)
        self.model_counts.update(counts)
        hits = support_hits(result)
        for item in hits:
            expected = self.known[item["evidence_id"]]
            assert all(item[key] == expected[key] for key in (
                "product_id", "issue", "step_id", "source_refs", "support_version", "content",
            ))
        record = rt.store.load_support_state(actor, "case")
        self.turns.append({
            "case": name, "scope": result.support_scope, "stage": result.support_stage,
            "primary": result.primary_agent, "supporting": result.supporting_agents, "model_calls": dict(counts),
            "ms": (time.perf_counter() - begin) * 1000,
            "support_evidence": [{"id": item["evidence_id"], "score": item.get("rerank_score"),
                                  "step": item["step_id"]} for item in hits],
            "work_record": public_state(record),
        })
        return result, record, calls

    async def step(self, rt, model, name, actor, message, step):
        eid = "RRV2.SUP." + step
        result, record, calls = await self.turn(
            rt, model, name, actor, message, technical=[(KB, {"query": STEP_QUERY[step], "top_k": 5})],
            answer=STEP_ANSWER[step], cite=eid,
        )
        assert "technical" == result.primary_agent and eid in result.response, (name, result.primary_agent, self.turns[-1])
        assert eid in {item["evidence_id"] for item in support_hits(result)}
        step_rows = [row for row in record["suggestions"] if row["turn"] == result.turn]
        assert [row["evidence_id"] for row in step_rows] == [eid], (name, public_state(record))
        assert any(any(eid in json.dumps(message, ensure_ascii=False)
                       for message in payload["messages"]) for stage, tech, payload in calls if stage == "roles" and tech)
        return record

    async def business(self, rt, model):
        seed = json.loads(rt.config.seed_path.read_bytes())
        order = next(row for row in seed["orders"].values() if row["status"] == "delivered" and
                     any(str(item["product_id"]) == EARBUDS_ID for item in row["items"]))
        oid, uid = order["order_id"], order["user_id"]
        email = seed["users"][uid]["email"]
        other = next(row for row in seed["orders"].values() if row["user_id"] != uid)
        items = [next(row["item_id"] for row in order["items"] if str(row["product_id"]) == EARBUDS_ID)]
        payment = next(row["payment_method_id"] for row in order["payment_history"] if row["transaction_type"] == "payment")
        args = {"order_id": oid, "item_ids": items, "payment_method_id": payment}
        tool = (RETURN, args)
        owner = ("get_order_details", {"order_id": oid})
        actor, snapshot = "return-user", rt.store.business_snapshot()

        await self.step(rt, model, "failure-before-return", actor, START, "PAIR01")
        result, _, _ = await self.turn(
            rt, model, "conditional-return", actor, "如果还是不行我再退货，现在先继续排查。", label="refund",
            technical=[tool], answer="先排查蓝牙问题，排查结果不构成退货资格。",
        )
        assert tool_trace(result, RETURN)["not_executed"] and not rt.store.active_pending(actor, "case")
        assert rt.store.business_snapshot() == snapshot

        result, _, _ = await self.turn(
            rt, model, "choose-return-unbound", actor, "还是不行，我现在明确选择退货。", label="refund",
            tools=[("load_skill", {"name": "return_delivered_order"}), tool],
        )
        assert result.primary_agent == "billing" and tool_trace(result, "load_skill")["result_success"]
        assert not tool_trace(result, RETURN)["result_success"]
        assert rt.store.bound_user_id(actor, "case") is None
        assert not rt.store.active_pending(actor, "case")

        result, _, _ = await self.turn(rt, model, "identity-bound", actor, "我的邮箱是 " + email,
                                       tools=[("find_user_id_by_email", {"email": email})])
        assert tool_trace(result, "find_user_id_by_email")["result_success"]
        result, _, _ = await self.turn(rt, model, "foreign-order-denied", actor, "请查这个订单。", label="order_status",
                                     tools=[("get_order_details", {"order_id": other["order_id"]})])
        assert not tool_trace(result, "get_order_details")["result_success"]
        result, _, _ = await self.turn(rt, model, "owned-order-verified", actor, "请核对我自己的订单。", label="order_status",
                                       tools=[owner])
        assert tool_trace(result, owner[0])["result_success"]

        def prepared(result, record):
            prepared_result = tool_trace(result, RETURN)["result"]
            assert prepared_result.get("action_status") == "pending_confirmation", list(prepared_result)
            pending, = rt.store.active_pending(actor, "case")
            assert pending["status"] == "displayed" and pending["display_text"] in result.response
            assert record["return_flow"]["status"] == "awaiting_confirmation", public_state(record)
            assert rt.store.business_snapshot() == snapshot
            return pending["op_id"]

        result, record, _ = await self.turn(
            rt, model, "first-preview", actor, "我要退货，退回原支付方式。", label="refund", tools=[tool])
        first = prepared(result, record)
        _, still_pending, _ = await self.turn(
            rt, model, "withdraw-clarification", actor, "撤回刚才的退货，我先不退了。", label="refund")
        assert rt.store.active_pending(actor, "case")[0]["op_id"] == first
        assert still_pending["return_flow"]["status"] == "awaiting_confirmation"
        assert rt.store.business_snapshot() == snapshot
        _, withdrawn, _ = await self.turn(rt, model, "withdraw-preview", actor, "撤回退货。", label="refund")
        assert not rt.store.active_pending(actor, "case") and rt.store.business_snapshot() == snapshot
        assert withdrawn["return_flow"]["status"] == "cancelled"
        assert any(row["op_id"] == first and row["event_type"] == "return_cancelled"
                   for row in rt.store.list_events(actor, "case"))

        result, record, _ = await self.turn(
            rt, model, "renew-preview", actor, "我现在决定退货，退回原支付方式。", label="refund", tools=[tool])
        renewed = prepared(result, record)
        assert first != renewed
        result, record, _ = await self.turn(
            rt, model, "confirm-return", actor, "确认，按已展示详情办理。", label="refund", tools=[tool], approved=True)
        assert tool_trace(result, RETURN)["result"]["action_status"] == "executed"
        assert record["return_flow"]["status"] == "submitted"
        after = rt.store.business_snapshot()
        assert after["orders"][oid]["status"] == "return requested" and after["orders"][oid]["return_items"] == items
        await self.turn(rt, model, "repeat-confirm", actor, "确认，按已展示详情办理。", label="refund",
                        tools=[tool], approved=True)
        actual = [row["op_id"] for row in rt.store.list_events(actor, "case") if row["event_type"] == "return_requested"]
        assert actual == [renewed] and rt.store.business_snapshot() == after
        self.checks["transaction"] = "PASS"
        privacy_actor = "privacy-bound"
        result, _, _ = await self.turn(rt, model, "privacy-bind", privacy_actor, "我的邮箱是 " + email,
                                       tools=[("find_user_id_by_email", {"email": email})])
        assert tool_trace(result, "find_user_id_by_email")["result_success"]
        result, _, _ = await self.turn(rt, model, "privacy-own-order", privacy_actor, "请核对本人订单。",
                                       label="order_status", tools=[owner])
        assert tool_trace(result, owner[0])["result_success"]
        await self.technical_privacy(rt, model, privacy_actor, [email, oid, uid])
        print("Return/authorization and Technical checks complete", flush=True)

    async def technical_privacy(self, rt, model, actor, markers):
        orch = rt.agent.orchestrator
        tools = [("get_order_details", {"order_id": "#W0000000"}),
                 ("get_product_details", {"product_id": EARBUDS_ID})]

        async def auxiliary(req):
            req.retail_primary = "general"
            return RoutingDecision(AgentType.GENERAL, [AgentType.TECHNICAL])

        async def verify(role):
            result, _, calls = await self.turn(rt, model, "privacy-" + role, actor, START, technical=tools)
            assert result.primary_agent == "technical" if role == "primary" else "technical" in result.supporting_agents
            prompts = [payload for stage, tech, payload in calls if stage == "roles" and tech]
            assert prompts and tool_trace(result, "get_order_details")["not_executed"]
            assert tool_trace(result, "get_product_details")["result_success"]
            for body in prompts:
                assert not any(marker in json.dumps(body, ensure_ascii=False) for marker in markers)
                assert not {"get_order_details", "get_user_details"} & {item["name"] for item in body["tools"]}

        await verify("primary")
        with patch.object(orch, "prepare_route", new=auxiliary):
            await verify("auxiliary")
        self.checks["technical_main_and_fixture_auxiliary"] = "PASS"

    async def prepare(self):
        out = self.args.out
        out.mkdir()
        async with self.runtime() as (rt, model):
            snapshot = rt.store.business_snapshot()
            setup = await self.step(rt, model, "normal-initial", "normal", START, "PAIR01")
            assert setup["suggestions"] and not setup["taken_steps"]
            tried = await self.step(rt, model, "user-reported-step", "normal", "试过 PAIR-01 了，还是不行。", "PAIR02")
            assert [row["step_id"] for row in tried["taken_steps"]] == ["PAIR-01"]
            _, resolved, _ = await self.turn(rt, model, "normal-resolved", "normal", "已经连上了，问题解决了。")
            assert resolved["stage"] == "resolved" and not resolved["v2_pairing_active"]
            assert rt.store.business_snapshot() == snapshot
            self.checks["normal_troubleshooting"] = "PASS"

            search = (KB, {"query": STEP_QUERY["PAIR03"], "top_k": 5})
            for name, actor, text in (
                ("unestablished-ellipsis", "unknown", "试过了，还是不行。"),
                ("new-outside-product", "outside", "蓝牙音箱连不上。"),
                ("closed-ellipsis", "normal", "还是不行。"),
            ):
                result, state, _ = await self.turn(rt, model, name, actor, text, tools=[search], technical=[search])
                assert not support_hits(result)
                if actor != "normal":
                    assert state is None
            await self.step(rt, model, "current-product", "switch", START, "PAIR01")
            for name, text in (
                ("subject-switch", "换成商品编号 4794339885，仍然连不上。"),
                ("switch-followup", "还是不行。"),
                ("excluded-issue", "Wireless Earbuds 9924732112 如何恢复出厂？"),
            ):
                result, state, _ = await self.turn(rt, model, name, "switch", text, tools=[search], technical=[search])
                assert not support_hits(result) and not state["v2_pairing_active"]
            self.checks["scope_and_original_turn"] = "PASS"

            await self.step(rt, model, "handoff-context", "handoff", START, "PAIR02")
            result, record, _ = await self.turn(rt, model, "human-handoff", "handoff", "请转人工。", label="human_handoff")
            event, = [row for row in rt.store.list_events("handoff", "case") if row["event_type"] == "handoff_requested"]
            assert result.escalated and record["stage"] == "handoff_recorded"
            sent = tool_trace(result, "transfer_to_human_agents")["input"]["summary"]
            persisted = event["payload"]["summary"]
            assert "RRV2.SUP.PAIR02" in sent and "RRV2.SUP.PAIR02" in persisted
            assert event["payload"]["identity"]["bound"] is False
            self.turns[-1]["handoff_proof"] = {"evidence_id": "RRV2.SUP.PAIR02",
                                              "event_recorded": True, "server_identity_bound": False}
            assert rt.store.business_snapshot() == snapshot
            self.checks["human_handoff"] = "PASS"

            before_restart = await self.step(rt, model, "persist-before-restart", "restart", START, "PAIR01")
            await self.business(rt, model)
        assert all(sample["closed"] for sample in self.workers)
        save_json(out / "prepare.json", {
            "collection": self.collection, "corpus_sha256": self.digest, "host_pid": os.getpid(),
            "state_before_restart": state_digest(before_restart),
            "source_turn": before_restart["source_turn"], "namespace": self.args.namespace,
            "workers_mib": self.workers, "checks": self.checks, "turns": self.turns,
            "retrievals": self.retrievals, "mock_http_calls": dict(self.model_counts),
        })
        print("Preparation process complete", self.checks, flush=True)

    async def resume(self):
        out = self.args.out
        before = json.loads((out / "prepare.json").read_bytes())
        assert before["host_pid"] != os.getpid(), "Resume must use a new Agent host process"
        assert before["namespace"] == self.args.namespace and before["corpus_sha256"] == self.digest
        self.workers = before["workers_mib"]
        self.checks = before["checks"]
        self.turns = before["turns"]
        self.retrievals = before["retrievals"]
        self.model_counts.update(before["mock_http_calls"])
        async with self.runtime() as (rt, model):
            assert self.collection == before["collection"]
            assert state_digest(rt.store.load_support_state("restart", "case")) == before["state_before_restart"]
            after_restart = await self.step(
                rt, model, "resume-after-restart", "restart", "试过 PAIR-01 了，还是不行。", "PAIR03")
            assert after_restart["source_turn"] == before["source_turn"]
            self.checks["restart"] = "PASS"

            stable = rt.store.load_support_state("restart", "case")
            snapshot = rt.store.business_snapshot()
            last_visible_reply = next(row for row in reversed(rt.store.visible_history("restart", "case"))
                                      if row["role"] == "assistant")
            seen = len(self.retrievals)
            call_index = len(model.calls)
            with patch.object(rt.memory, "add_message", side_effect=BudgetStopExceeded("controlled before publish")):
                try:
                    await self.step(rt, model, "unpublished-budget-stop", "restart", "还是不行，请继续看。", "PAIR02")
                except BudgetStopExceeded:
                    pass
                else:
                    raise AssertionError("Expected budget stop before publishing")
            self.model_counts.update(name for name, _, _ in model.calls[call_index:])
            assert len(self.retrievals) > seen and rt.store.load_support_state("restart", "case") == stable
            assert next(row for row in reversed(rt.store.visible_history("restart", "case"))
                        if row["role"] == "assistant") == last_visible_reply
            assert rt.store.business_snapshot() == snapshot
            record = rt.store.list_events("restart", "case")
            assert any(row["event_type"] == "turn_interrupted" for row in record)
            recovered, retained, calls = await self.turn(
                rt, model, "reconcile-budget-stop", "restart", "还是不行。")
            assert recovered.workflow["recovered"] and not recovered.tool_traces and not calls
            assert retained == stable and rt.store.business_snapshot() == snapshot
            self.turns[-1]["recovered_without_tool_replay"] = True
            self.checks["unpublished_budget_stop"] = "PASS"

            search = (KB, {"query": STEP_QUERY["PAIR02"], "top_k": 5})
            with patch.object(rt.knowledge_base, "search", side_effect=ConnectionError("controlled HTTP retrieval failure")):
                result, failed, _ = await self.turn(
                    rt, model, "failed-knowledge", "fault", START, technical=[search],
                    answer="暂时无法取得资料，无法核实下一步。",
                )
            data = tool_trace(result, KB)["result"]
            assert data["degraded"] and not data["results"] and not failed["suggestions"]
            reranker = rt.tool_manager._reranker
            reranker.timeout = 0.001
            result, _, _ = await self.turn(
                rt, model, "real-rerank-timeout", "fault", "还是不行，请继续排查。", technical=[search],
                answer="只能依据已有候选判断，资料未覆盖的结论无法核实。",
            )
            diag = self.retrievals[-1]
            assert diag["rerank_status"] == "failed" and not diag["reranked"] and reranker._closed
            assert diag["pre_rerank_ids"][:len(diag["final_ids"])] == diag["final_ids"]
            assert rt.store.business_snapshot() == snapshot
            self.checks["retrieval_and_rerank_degradation"] = "PASS"

        assert all(sample["closed"] for sample in self.workers)
        ordered = sorted(row["ms"] for row in self.turns)
        result = {"collection": self.collection, "corpus_sha256": self.digest, "checks": self.checks,
                  "workers_mib": self.workers, "mock_http_calls": dict(self.model_counts), "real_requests": 0,
                  "real_cost_cny": 0, "turn_ms": {"p50": statistics.median(ordered),
                                                 "p95": ordered[(95 * len(ordered) + 99) // 100 - 1]},
                  "turns": self.turns, "retrievals": self.retrievals,
                  "host_processes": [before["host_pid"], os.getpid()],
                  "persisted_support_state_sha256": before["state_before_restart"]}
        save_json(out / "summary.json", result)
        print("Support checks", self.checks, "turns", len(self.turns), "retrievals", len(self.retrievals), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "resume"))
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--namespace", required=True)
    settings = parser.parse_args()
    os.environ.update(ANTHROPIC_API_KEY="local-fixture", LLM_MODEL="fixture-model",
                      RETAIL_INPUT_CNY_PER_MTOK="1", RETAIL_OUTPUT_CNY_PER_MTOK="1")
    acceptance = Acceptance(settings)
    asyncio.run({"prepare": acceptance.prepare, "resume": acceptance.resume}[settings.phase]())
