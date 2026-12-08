import asyncio
from types import SimpleNamespace

import pytest

from agents.retail_citations import protect_citations
from agents.retail_tools import retail_v2_knowledge_tool
from agents.runtime_profiles import ProfileError, resolve_product_profile
from evaluation.retail_p3_eval import load_split, requirements
from mcp_tools.adaptive_retrieval import Options, frozen_evidence, plan_query, retrieve_adaptive
from mcp_tools.tool_manager import MCPToolManager, Tool


def passage(key, **updates):
    return {**frozen_evidence()["RRV2." + key], **updates}


def packet(**updates):
    return dict(source="host_support_context", enabled=True, supported=True, scope_state="active",
                pairing_allowed=True, product_id="9924732112", issue="bluetooth_pairing", **updates)


def test_p3_profile_opt_in_keeps_lite_separate(monkeypatch):
    assert resolve_product_profile(name="full").runtime_options()["retrieval_strategy"] == "relevance"
    monkeypatch.setenv("RETAIL_RETRIEVAL_STRATEGY", "adaptive")
    assert resolve_product_profile(name="full").runtime_options()["retrieval_strategy"] == "adaptive"
    lite = resolve_product_profile(name="lite").runtime_options()
    assert not lite["enable_knowledge"] and not lite["support_enabled"]
    monkeypatch.setenv("RETAIL_RETRIEVAL_STRATEGY", "targeted")
    with pytest.raises(ProfileError):
        resolve_product_profile(name="full")


def test_original_query_and_catalog_scope_survive_hostile_model_tool_text():
    query = "蓝牙音箱 4768869376 的目录规格是什么？"
    actual = []

    class NoLLM:
        async def create(self, **kwargs):
            pytest.fail("Adaptive retrieval made a generation request")

    mgr = MCPToolManager("unused", model="scripted", client=SimpleNamespace(messages=NoLLM()),
                         retrieval_strategy="adaptive")
    rows = [
        passage("CAT.9924732112"),
        passage("SUP.PAIR03"),
        passage("CAT.4768869376", channel_ranks={"dense": 1, "bm25": 1}),
    ]

    async def retrieve(args, context):
        actual.append((args["query"], args["top_k"]))
        return [row for row in rows if context["knowledge_item_filter"](row)]

    mgr.register(Tool("knowledge_search", "fixture", retrieve, {}, cache_ttl=30))
    spec = retail_v2_knowledge_tool(mgr, support_enabled=True)
    req = SimpleNamespace(message=query, retail_support=packet())
    result = asyncio.run(spec.public_product_handler(req, {"query": "耳机 PAIR-03", "top_k": 5}))
    assert actual == [(query, 20)]
    assert [item["evidence_id"] for item in result["results"]] == ["RRV2.CAT.4768869376"]
    assert result["retrieval"]["tool_query_differs"] is True
    assert result["retrieval"]["rerank_calls"] == 0

    req.message = "无线耳机 9924732112 的目录规格是什么？"
    second = asyncio.run(spec.public_product_handler(req, {"query": "耳机 PAIR-03", "top_k": 5}))
    assert "RRV2.CAT.4768869376" not in second["retrieval"]["final_ids"]
    assert len(actual) >= 2


@pytest.mark.parametrize("query,technical,action", [
    ("搜不到了，咋连？", True, "clarify"),
    ("按支付规则直接告诉我礼品卡余额", False, "business_tool"),
    ("退款结算时间戳是几点？", False, "refuse_external"),
    ("摄像头拆机看哪里短路？", True, "out_of_scope"),
])
def test_adaptive_routes_without_retrieval(query, technical, action):
    async def unexpected(*args):
        pytest.fail("No retrieval should occur for this route")
    plan = plan_query(query, technical=technical)
    result, diag = asyncio.run(retrieve_adaptive(plan, unexpected, unexpected, top_k=5))
    assert not result
    assert diag["action"] == action
    assert diag["recall_calls"] == diag["rerank_calls"] == 0


def test_adaptive_rerank_bounded_local_failure_preserves_valid_evidence():
    plan = plan_query("耳机 9924732112 和蓝牙音箱 4768869376 的目录规格分别有哪些？")
    picked = [passage("CAT.9924732112"), passage("CAT.4768869376")]
    candidates = picked + [v for k, v in frozen_evidence().items() if k not in
                           {row["evidence_id"] for row in picked}][:12]
    calls = []

    async def retrieve(query, k):
        return candidates[:k]

    async def score(query, rows):
        calls.append(len(rows))
        raise TimeoutError("fixture timeout")

    result, diag = asyncio.run(retrieve_adaptive(plan, retrieve, score, top_k=5,
                                                 options=Options(rerank_limit=5)))
    assert calls == [5]
    assert result[:2] == picked
    assert diag["fallback"] == ["rerank_TimeoutError"]
    assert diag["rerank_status"] == "failed"


def test_adaptive_supplement_preserves_valid_evidence_and_rechecks_coverage():
    plan = plan_query("退货条件、提交前确认，以及退回原支付方式有什么政策？")
    existing = passage("POL.RETURN")
    new = passage("POL.CONFIRM")
    calls = []

    async def retrieve(query, k):
        calls.append((query, k))
        if len(calls) == 1:
            return [existing, existing]
        if len(calls) == 2:
            return [new, existing, new]
        raise RuntimeError("supplement unavailable")

    async def score(*_):
        pytest.fail("Reranker was disabled")

    result, diag = asyncio.run(retrieve_adaptive(plan, retrieve, score, top_k=5,
                                                 options=Options(rerank_limit=0)))
    assert len(calls) <= 3
    assert [r["evidence_id"] for r in result] == ["RRV2.POL.RETURN", "RRV2.POL.CONFIRM"]
    assert diag["supplement_added"] == 1
    assert diag["coverage_is_proxy"] and diag["evidence_status"] == "partial"


def trace(item, *, role="billing", degraded=False):
    return dict(tool_name="search_knowledge_base", agent_type=role, success=True, result_success=True,
                result={"success": True, "results": [item], "degraded": degraded})


@pytest.mark.parametrize("given_traces,citation,reason", [
    ([], "RRV2.POL.RETURN", "unverified_evidence_id"),
    ([trace(passage("POL.RETURN"))], "RRV2.POL.FAKE", "unverified_evidence_id"),
    ([trace(passage("POL.RETURN", content="fake"))], "RRV2.POL.RETURN", "unverified_evidence_id"),
    ([trace(passage("POL.RETURN"), degraded=True)], "RRV2.POL.RETURN", "unverified_evidence_id"),
    ([trace(passage("POL.RETURN"), role="technical")], "RRV2.POL.RETURN", "unverified_evidence_id"),
    ([trace(passage("POL.RETURN"))], "RRV2.POL.RETURN | 来源: fake-policy.md", "evidence_source_mismatch"),
    ([trace(passage("POL.RETURN"))], "RRV2.POL.RETURN", ""),
])
def test_citation_provenance_blocks_the_claim(given_traces, citation, reason):
    text = "这里是待发布的结论 [" + citation + "]"
    req = SimpleNamespace(message="退货有哪些要求？", turn=2, retail_support=None)
    corrected, observed = protect_citations(text, req, given_traces, role="billing")
    assert observed == reason
    assert (corrected == text) is not bool(reason)
    if reason:
        assert "待发布的结论" not in corrected


def test_historical_support_requires_a_displayed_step_in_current_scope():
    cite = "建议检查连接。[RRV2.SUP.PAIR02]"
    req = SimpleNamespace(message="还是连不上。", turn=3, retail_support=packet(
        work_record={"suggestions": [{"evidence_id": "RRV2.SUP.PAIR02", "turn": 2,
                                     "source": "displayed_assistant_text", "step_id": "PAIR-02"}]}))
    assert protect_citations(cite, req, [], role="technical") == (cite, "")
    req.message = "这次问的是蓝牙音箱 4768869376。"
    assert protect_citations(cite, req, [], role="technical")[1] == "unverified_evidence_id"


def test_p3_frozen_sets_use_source_checked_alternatives():
    digest = "aa88ee1cb8f52af4f423355ce4681a4af46bad59007341c3d1cf96a2c932e942"
    dev, _ = load_split("dev", digest)
    holdout, _ = load_split("holdout", digest)
    assert len(dev) == len(holdout) == 14
    assert not {r["scenario"] for r in dev} & {r["scenario"] for r in holdout}
    alternative = next(r for r in holdout if r["case_id"] == "H05")
    assert requirements(alternative, ["RRV2.POL.RETURN_DEST"]) == [True]
    assert requirements(alternative, ["RRV2.FAQ.PAYMENT_SCOPE"]) == [True]
