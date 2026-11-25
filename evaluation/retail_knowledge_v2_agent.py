"""Exercise V2 through the retail runtime with MockTransport and real local dependencies."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter, deque
from dataclasses import replace
import json
import os
from pathlib import Path
import re
from unittest.mock import patch

import httpx

from agents.agent_orchestrator import AgentType, RoutingDecision
from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime
from evaluation.retail_ledger import build_budgeted_client
from mcp_tools.knowledge_base import KnowledgeBase
from mcp_tools.retail_knowledge_v2 import CORPUS_ID, load_corpus


KNOWLEDGE = "search_knowledge_base"
CITATION = re.compile(r"RRV2\.(?:POL|FAQ|CAT|SUP)\.[A-Z0-9_]+")


class ScriptedModel:
    def __init__(self):
        self.calls = []
        self.clients = []
        self.general_tools = deque()
        self.technical_tools = deque()
        self.answers = {}
        self.cite = None
        self.approved = False
        self.intent = "query"

    def factory(self, *, ledger, stage, thinking, **kwargs):
        def client_for(name, count_turn=False):
            async def transport(request):
                assert request.url.host == "model.invalid"
                payload = json.loads(request.content)
                tools = {item["name"] for item in payload.get("tools", [])}
                technical = (name == "roles" and "get_product_details" in tools and "get_order_details" not in tools)
                self.calls.append((name, technical, payload))
                text = self.answers.get("technical" if technical else "general", "请提供需要核实的具体信息。")
                queue = self.technical_tools if technical else self.general_tools
                if name == "roles" and queue:
                    tool, args = queue.popleft()
                    block = {"type":"tool_use", "name":tool, "input":args, "id":f"toolu_fixture_{len(self.calls)}"}
                else:
                    if name == "roles" and self.cite:
                        body = json.dumps(payload["messages"], ensure_ascii=False)
                        if self.cite in body:
                            text += f" [{self.cite}]"
                    if name == "retrieval":
                        prompt = payload["messages"][-1]["content"]
                        if "原始查询:" in prompt:
                            text = json.dumps([re.search(r'原始查询: "(.*)"', prompt)[1]], ensure_ascii=False)
                        else:
                            indices = re.findall(r"^(\d+)\. ", prompt, re.MULTILINE)
                            assert indices, prompt
                            text = json.dumps([int(item) for item in indices])
                    elif name == "confirm":
                        pending = json.loads(payload["messages"][-1]["content"])["pending_actions"]
                        text = json.dumps({"decisions": [{"op_id": item["op_id"], "approved": self.approved}
                                                        for item in pending]})
                    elif name == "intent":
                        text = json.dumps({"intent":self.intent, "confidence":1, "reasoning":"local fixture"})
                    elif name == "plan":
                        text = "{}"
                    block = {"type":"text", "text":text}
                return httpx.Response(200, json={
                    "id":f"msg_fixture_{len(self.calls)}", "type":"message", "role":"assistant",
                    "model":payload["model"], "content":[block], "stop_sequence":None,
                    "stop_reason":"tool_use" if block["type"] == "tool_use" else "end_turn",
                    "usage":{"input_tokens":23, "output_tokens":7},
                })
            http = httpx.AsyncClient(transport=httpx.MockTransport(transport), trust_env=False)
            self.clients.append(http)
            client = build_budgeted_client(
                "local-fixture", "https://model.invalid", ledger, name,
                count_turn=count_turn, thinking=thinking, http_client=http,
            )
            client.for_stage = lambda stage, count_turn=None: client_for(
                stage, client.count_turn if count_turn is None else count_turn,
            )
            return client
        return client_for(stage)

    async def turn(self, runtime, actor, query, tools=(), *, technical=(), answer=None, cite=None, approved=False):
        self.general_tools = deque(tools)
        self.technical_tools = deque(technical)
        self.answers = {"general":answer, "technical":answer} if answer else {}
        self.cite = cite
        self.approved = approved
        self.intent = "refund" if "取消" in query else "query"
        before = len(self.calls)
        result = await runtime.service.handle_turn(query, actor, "case")
        calls = self.calls[before:]
        return result, calls


def trace(result, tool):
    matches = [row for row in result.tool_traces if row["tool_name"] == tool]
    assert matches, (tool, result.response, result.tool_traces, result.workflow)
    return matches[-1]


def knowledge_result(result):
    data = trace(result, KNOWLEDGE)["result"]
    assert isinstance(data, dict), data
    return data


def verify_citation(result, calls, expected, known, *, technical=False):
    rows = knowledge_result(result)["results"]
    passage = next(row for row in rows if row["evidence_id"] == expected)
    assert passage["content"] == known[expected]["content"]
    assert passage["source_refs"] == known[expected]["source_refs"]
    assert any(stage == "roles" and tech == technical
               and expected in json.dumps(payload["messages"], ensure_ascii=False)
               for stage, tech, payload in calls)
    assert CITATION.findall(result.response) == [expected], result.response
    return expected


def search(query, k=5):
    return KNOWLEDGE, {"query":query, "top_k":k}


async def verify(runtime, model, corpus, corpus_sha):
    known = {row["evidence_id"]: row for row in corpus}
    orchestrator = runtime.agent.orchestrator
    store = runtime.store
    checks = {}

    def set_route(primary, supporting=()):
        async def route(request):
            request.retail_primary = primary.value
            return RoutingDecision(primary, list(supporting))
        orchestrator.prepare_route = route

    set_route(AgentType.GENERAL)
    query = "待处理订单取消（pending）只能用什么原因？"
    expect = "RRV2.POL.CANCEL"
    result, calls = await model.turn(runtime, "policy", query, [search(query, 3)],
                                    answer="仅待处理订单可以取消，原因可选不再需要或下错订单。", cite=expect)
    checks["policy_scope_and_citation"] = verify_citation(result, calls, expect, known)

    insufficient = "我这笔退货邮件实际送达了吗，几点打开？"
    answer = "现有证据无法核实邮件的实际发送、送达或打开时间。"
    result, _ = await model.turn(runtime, "no-proof", insufficient, [search(insufficient)], answer=answer)
    assert knowledge_result(result)["results"] and not CITATION.search(result.response)
    assert "无法核实" in result.response, result.response
    checks["insufficient_candidates_declined"] = True

    kb = runtime.knowledge_base
    kb.retrieval_mode = "bm25"
    no_match = "ZXQZXQ_NO_CATALOG_ENTRY_998877"
    try:
        result, _ = await model.turn(runtime, "no-results", no_match, [search(no_match)], answer="没有可用证据，无法核实。")
        assert not knowledge_result(result)["results"] and "无法核实" in result.response
        assert not CITATION.search(result.response)
    finally:
        kb.retrieval_mode = "hybrid"
    checks["empty_candidates_declined"] = True

    seed = json.loads(runtime.config.seed_path.read_bytes())
    order = next(order for order in seed["orders"].values() if order["status"] == "pending")
    other = next(candidate for candidate in seed["orders"].values() if candidate["user_id"] != order["user_id"])
    email = seed["users"][order["user_id"]]["email"]
    oid = order["order_id"]
    order_query = f"请查询订单 {oid}。"
    order_tool = ("get_order_details", {"order_id":oid})
    actor = "ownership-fixture"
    before = store.business_snapshot()
    result, _ = await model.turn(runtime, actor, order_query, [search("订单归属与身份绑定"), order_tool])
    assert knowledge_result(result)["results"]
    assert not trace(result, "get_order_details")["result_success"] and store.bound_user_id(actor,"case") is None
    result, _ = await model.turn(runtime, actor, f"我的邮箱是 {email}。",
                                 [("find_user_id_by_email", {"email":email})])
    assert trace(result, "find_user_id_by_email")["result_success"]
    assert store.bound_user_id(actor,"case") == order["user_id"]
    result, _ = await model.turn(runtime, actor, order_query, [order_tool])
    assert trace(result, "get_order_details")["result"]["order"]["order_id"] == oid
    result, _ = await model.turn(runtime, actor, f"顺便查 {other['order_id']}。",
                                 [search("本人订单归属"), ("get_order_details", {"order_id":other["order_id"]})])
    assert not trace(result, "get_order_details")["result_success"]
    assert store.business_snapshot() == before
    checks["knowledge_did_not_grant_identity_or_ownership"] = True

    set_route(AgentType.BILLING)
    cancel = ("cancel_pending_order", {"order_id":oid, "reason":"ordered by mistake"})
    result, _ = await model.turn(
        runtime, actor, f"请取消订单 {oid}，下错订单了。",
        [search("pending 订单下错取消"), ("load_skill", {"name":"cancel_pending_order"}), cancel],
    )
    assert knowledge_result(result)["results"]
    assert trace(result, cancel[0])["result"]["action_status"] == "pending_confirmation"
    pending, = store.active_pending(actor, "case")
    assert pending["status"] == "displayed" and pending["display_text"] in result.response
    assert store.business_snapshot() == before
    result, _ = await model.turn(runtime, actor, "先不要提交，我还没确认取消。",
                                 [search("取消订单交易确认规则"), cancel])
    assert not trace(result, cancel[0])["result_success"]
    assert store.business_snapshot() == before
    assert not any(event["event_type"] == "cancel_executed" for event in store.list_events(actor, "case"))
    checks["knowledge_did_not_bypass_confirmation"] = True

    tech_query = "Wireless Earbuds 9924732112 蓝牙发现失败，目标设备保留旧配对记录，想重新配对。"
    expect = "RRV2.SUP.PAIR03"
    for mode, primary, supporting in (("primary", AgentType.TECHNICAL, ()),
                                       ("supporting", AgentType.GENERAL, (AgentType.TECHNICAL,))):
        set_route(primary, supporting)
        initial = [("get_order_details", {"order_id":"#W0000000"}), search("PAIR-03 清理旧配对并重新搜索", 5)]
        result, calls = await model.turn(
            runtime, actor, tech_query, technical=initial,
            answer="请在目标设备的蓝牙设置里忽略对应旧配对记录，再重新搜索并配对。", cite=expect,
        )
        if mode == "primary":
            verify_citation(result, calls, expect, known, technical=True)
        else:
            assert any(payload.get("messages") and expect in json.dumps(payload["messages"], ensure_ascii=False)
                       for stage, tech, payload in calls if stage == "roles" and tech)
        prompts = [payload for stage, tech, payload in calls if stage == "roles" and tech]
        assert prompts and all("get_order_details" not in {tool["name"] for tool in payload["tools"]} for payload in prompts)
        for payload in prompts:
            body = json.dumps(payload, ensure_ascii=False)
            assert all(marker not in body for marker in (email, order["user_id"], oid, "RRV2.POL."))
        assert trace(result, "get_order_details")["not_executed"]
        results = knowledge_result(result)["results"]
        assert results and all(row["scope"] in {"public_catalog", "earbuds_pairing"} for row in results)
        checks[f"technical_{mode}_public_only"] = True

    set_route(AgentType.TECHNICAL)
    result, _ = await model.turn(
        runtime, "unsupported", "普通蓝牙音箱连不上，怎么重置？",
        technical=[search(tech_query)], answer="现有资料无法核实该音箱的重置步骤。",
    )
    assert all(row["scope"] != "earbuds_pairing" for row in knowledge_result(result)["results"])
    assert "无法核实" in result.response
    checks["rewrite_cannot_expand_support_scope"] = True

    set_route(AgentType.GENERAL)
    with patch.object(kb._collection, "query", side_effect=ConnectionError("controlled Chroma client failure")):
        result, _ = await model.turn(runtime, "degraded", query, [search(query)], answer="知识检索暂不可用，无法核实。")
    data = knowledge_result(result)
    assert data["degraded"] and not data["results"] and not CITATION.search(result.response)
    checks["retrieval_failure_degraded_without_evidence"] = True

    reopened = KnowledgeBase(
        chroma_host="127.0.0.1", chroma_port=runtime.config.chroma_port,
        collection_name=runtime.config.knowledge_collection, v2_corpus_sha=corpus_sha, load_demo_documents=False,
    )
    try:
        assert reopened.backend == "server" and reopened.collection_name == kb.collection_name
        assert reopened.upsert_evidence(corpus) == 0 and set(reopened.list_ids()) == set(known)
    finally:
        reopened.close()
    checks["http_reopen_idempotent"] = True
    return checks


async def main(args):
    args.out.mkdir(mode=0o700)
    os.environ.update(ANTHROPIC_API_KEY="local-fixture", LLM_MODEL="fixture-model",
                      RETAIL_INPUT_CNY_PER_MTOK="1", RETAIL_OUTPUT_CNY_PER_MTOK="1")
    config = replace(
        RetailRuntimeConfig.from_env(), seed_path=args.assets / "db.json", policy_path=args.assets / "policy.md",
        db_path=args.out / "business.sqlite", checkpoint_path=args.out / "checkpoint.sqlite",
        ledger_path=args.out / "ledger.sqlite", event_log_path=args.out / "events.jsonl",
        mcp_stderr_log=args.out / "mcp.log", chroma_path=args.out / "chroma-local",
        base_url="https://model.invalid", language="zh", budget_cny=5.0,
        enable_knowledge=True, knowledge_corpus=CORPUS_ID, knowledge_collection=args.namespace,
        embedding_model="minilm", retrieval_mode="hybrid", reranker_model="llm", retrieval_strategy="relevance",
        enable_memory=False, semantic_routing=False, support_enabled=False, task_facts=False, profile_enabled=False,
        model_thinking="disabled", request_plan=False, agent_mode="multi", workflow_mode="langgraph",
        context_mode="compiled", skill_mode="on_demand", publish_revision=True, chroma_host="127.0.0.1",
        chroma_port=args.chroma_port,
    )
    corpus, corpus_sha = load_corpus()
    model = ScriptedModel()
    runtime = build_retail_runtime(config, client_factory=model.factory)
    try:
        await runtime.start()
        assert runtime.knowledge_base.backend == "server"
        assert KNOWLEDGE in runtime.agent.get_tools()
        checks = await verify(runtime, model, corpus, corpus_sha)
        summary = {"candidate":args.candidate, "corpus_sha256":corpus_sha, "collection":runtime.knowledge_base.collection_name,
                   "checks":checks, "mock_http_calls":len(model.calls),
                   "mock_stages":dict(Counter(stage for stage, _, _ in model.calls)),
                   "real_model_requests":0, "real_cost_cny":0}
        (args.out / "summary.json").write_text(json.dumps(summary,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False))
    finally:
        await runtime.close()
        for client in model.clients:
            await client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chroma-port", type=int, default=8002)
    asyncio.run(main(parser.parse_args()))
