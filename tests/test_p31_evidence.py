import asyncio
from types import SimpleNamespace

import pytest

from agents.retail_citations import protect_citations
from mcp_tools.adaptive_retrieval import Options, frozen_evidence, plan_query, product_scope, retrieve_adaptive
from mcp_tools.retail_evidence import ORDER, policy_topic, requirements, unmet


def passage(id):
    return dict(frozen_evidence()["RRV2." + id])


def packet():
    return dict(source="host_support_context",enabled=True,supported=True,
                scope_state="active",product_id="9924732112",issue="bluetooth_pairing",
                pairing_allowed=True)


def test_billing_followup_retains_product_and_four_required_groups():
    q = "清理旧配对还是连不上。如果最后要退货，需要什么条件？"
    plan = plan_query(q, packet(), allow_pairing=True)
    assert plan.products == {"9924732112"}
    assert [r.key for r in plan.required] == ["return_conditions","return_destination","confirmation","support_boundary"]
    assert product_scope("耳机先不问了，现在改问空气净化器 3821016478",packet()) == {"3821016478"}


@pytest.mark.parametrize("available,expected,coverage", [
    (["POL.RETURN","POL.RETURN_DEST","POL.CONFIRM","SUP.LIMITS"], "complete", 4),
    (["POL.RETURN","FAQ.PAYMENT_SCOPE","FAQ.PREVIEW_CHANGE"], "partial", 3),
    (["SUP.PAIR03","CAT.9924732112"], "insufficient", 0),
])
def test_typed_groups_cannot_be_covered_by_auxiliary(available, expected, coverage):
    q = "耳机连不上，如果退货要符合什么条件？"
    plan = plan_query(q, packet(), allow_pairing=True)

    async def recall(*_):
        return [passage(e) for e in available]

    rows, details = asyncio.run(retrieve_adaptive(plan, recall, None, top_k=5, options=Options(rerank_limit=0)))
    assert details["evidence_status"] == expected
    assert len(details["covered_groups"]) == coverage
    assert bool(rows) == bool(coverage)


def test_typed_missing_groups_prioritize_supplement_and_preserve_lower_rank_policy():
    plan = plan_query("无线耳机蓝牙失败，怎么退货？有什么资格限制？",packet(),allow_pairing=True)
    queries = []

    async def recall(query, k):
        queries.append(query)
        if len(queries)==1:
            return [passage(e) for e in ("SUP.PAIR01","SUP.PAIR02","SUP.PAIR03","SUP.SCOPE",
                                         "CAT.9924732112","SUP.LIMITS","POL.RETURN")]
        if "退款去向" in query:
            return [passage("FAQ.PAYMENT_SCOPE")]
        return [passage("POL.CONFIRM")]

    rows, data = asyncio.run(retrieve_adaptive(plan,recall,None,top_k=5,options=Options(rerank_limit=0)))
    assert len(queries)==3 and data["supplement_added"]==2 and data["supplement_helped"]
    assert data["evidence_status"]=="complete" and not data["required_missing"]
    assert {r["evidence_id"] for r in rows} >= {"RRV2.POL.RETURN","RRV2.SUP.LIMITS",
                                                "RRV2.FAQ.PAYMENT_SCOPE","RRV2.POL.CONFIRM"}


def test_order_facts_never_come_from_policy_or_catalog():
    p=plan_query("请查一下我的订单 #W0000000 当前状态。")
    assert p.action=="business_tool"
    assert ORDER in p.required and unmet(p.required,{"RRV2.POL.RETURN"})==(ORDER,)
    async def forbidden(*_):
        pytest.fail("Private order facts require a business tool")
    result, diag=asyncio.run(retrieve_adaptive(p,forbidden,None,top_k=5))
    assert not result and diag["evidence_status"]=="unknown"
    assert diag["required_missing"]==["order_facts"]
    inquiry = plan_query("这笔订单符合什么退货条件？")
    assert inquiry.mixed and ORDER in inquiry.required


def trace(ids, *, role="billing", degraded=False):
    return {"tool_name":"search_knowledge_base","agent_type":role,"success":True,
            "result_success":bool(ids),"result":{"success":bool(ids),"degraded":degraded,
            "retrieval":{"required_groups":[g.key for g in requirements("return")],
                         "evidence_status":"partial"},
            "results":[passage(e) for e in ids]}}


def req(text="已送达商品一般有哪些退货条件？", support=None):
    return SimpleNamespace(message=text,turn=3,retail_support=support)


@pytest.mark.parametrize("draft,expected", [
    ("只有已送达订单才可办理退货。[RRV2.POL.RETURN]", "只有已送达"),
    ("已处理订单也能退货。[RRV2.POL.RETURN]", "只有已送达"),
    ("所有订单都能退货，可以退到朋友的礼品卡。[RRV2.POL.RETURN_DEST]","本人已有礼品卡"),
    ("已有退货政策所以无需确认。[RRV2.POL.RETURN]","后续消息中明确确认"),
    ("这笔订单符合退货条件，退款今天一定到账。[RRV2.POL.RETURN]","具体订单是否适用"),
])
def test_verified_policy_citations_do_not_authorize_unsupported_conclusions(draft,expected):
    text, reason=protect_citations(draft,req(),[trace(["POL.RETURN","POL.RETURN_DEST","POL.CONFIRM"])],
                                   role="billing")
    assert expected in text and "保证到账" not in text and "今天一定到账" not in text
    assert "已处理订单也能退" not in text and "朋友" not in text and "无需确认" not in text
    assert reason=="policy_grounded"


def test_missing_confirmation_produces_partial_grounded_text():
    text, reason=protect_citations("可以直接提交。[RRV2.POL.RETURN]",req(),[trace(["POL.RETURN"])],
                                  role="billing")
    assert "只有已送达" in text and "其他条件缺少" in text
    assert "直接提交" not in text and "RRV2.POL.CONFIRM" not in text
    assert reason=="policy_grounded"


@pytest.mark.parametrize("data,cite", [
    ([trace(["POL.RETURN"])],"RRV2.POL.FORGED"),
    ([], "RRV2.POL.RETURN"),
    ([trace(["POL.RETURN"],role="technical")],"RRV2.POL.RETURN"),
    ([trace(["POL.RETURN"],degraded=True)],"RRV2.POL.RETURN"),
])
def test_guard_withdraws_conclusions_with_unverified_citations(data,cite):
    text,reason=protect_citations(f"可按宣传办理 [{cite}]",req(),data,role="billing")
    assert "宣传" not in text and reason=="unverified_evidence_id"


def test_true_id_cannot_prove_bank_settlement_in_unrelated_question():
    text,reason=protect_citations("已证实银行机构款项到账。[RRV2.CAT.3821016478]",
                                 req("空气净化器 3821016478 目录规格？"),
                                 [trace(["CAT.3821016478"])],role="billing")
    assert "已证实" not in text and reason=="unverified_high_risk_claim"


def test_no_answer_refuses_realtime_bank_status():
    text,reason=protect_citations("已经到银行卡了。",req("我这笔退款已经到银行卡了吗？"),[])
    assert "无法核实" in text and reason=="unverified_high_risk_claim"
    assert policy_topic("请按之前确认的预览执行退货")== ""


def test_adaptive_policy_consultation_does_not_open_a_return_flow():
    from agents.retail_support import analyze_v2_support_turn, update_support_record

    first = "Wireless Earbuds 9924732112 蓝牙搜不到，我怎么检查旧配对？"
    active = analyze_v2_support_turn(first, None, None, has_pending=False)
    record = update_support_record(None, active, first, 1, "请查看旧配对。", [])
    message = "旧记录重配后仍失败，我想先了解退货的规则和条件。"
    baseline = analyze_v2_support_turn(message, record, None, has_pending=False)
    assert baseline.return_flow_action == "start"
    consultation = analyze_v2_support_turn(message, record, None, has_pending=False, policy_only=True)
    assert consultation.return_flow_action == "conditional_return" and consultation.pairing_allowed
    other = analyze_v2_support_turn("改问空气净化器 3821016478 的退货条件", record, None,
                                    has_pending=False, policy_only=True)
    assert not other.pairing_allowed
    catalog = plan_query("现在改问空气净化器 3821016478，它的目录规格有哪些？")
    assert not catalog.mixed and [g.key for g in catalog.required] == ["product_3821016478"]


def test_public_policy_answer_with_no_retrieval_is_not_published():
    request = req()
    request.retail_citation_guard = protect_citations
    text, reason = protect_citations("任何状态都允许退，规则已确认。", request, [])
    assert "不足" in text and reason == "policy_evidence_missing"


@pytest.mark.parametrize("strategy", ["relevance", "adaptive"])
@pytest.mark.parametrize("available", [True, False])
def test_public_policy_gate_bounded_and_source_grounded(strategy, available):
    from agents.retail_citations import collect_policy_evidence
    from agents.retail_tools import retail_v2_knowledge_tool
    from mcp_tools.retail_evidence import public_policy_topic
    from mcp_tools.tool_manager import MCPToolManager, ToolResult

    manager = MCPToolManager(api_key="offline", model="offline", retrieval_strategy=strategy)
    queries = []

    async def call(name, params, context, *, use_cache):
        assert name == "knowledge_search" and not use_cache
        queries.append(params["query"])
        rows = [passage(e) for e in ("POL.RETURN", "POL.RETURN_DEST", "POL.CONFIRM", "SUP.LIMITS")]
        return ToolResult(success=available, data=rows if available else [], tool_name=name)

    manager.call = call
    message = "旧配对已经删了，依然搜不到。如果最后需要退货，要满足哪些条件？"
    request = SimpleNamespace(message=message, turn=2, retail_support=packet(),
                              retail_policy_topic=public_policy_topic(message))
    assert request.retail_policy_topic == "return"
    tool = retail_v2_knowledge_tool(manager, support_enabled=True)
    text, trace = asyncio.run(collect_policy_evidence(request, tool, "billing"))
    assert len(trace) == 1 and trace[0]["source"] == "policy_evidence_gate"
    assert queries[0] == message and 1 <= len(queries) <= 4
    diag = trace[0]["result"]["retrieval"]
    assert diag["configured_strategy"] == strategy and diag["rewrite_calls"] == 0
    assert diag["strategy"] == ("adaptive" if strategy == "adaptive" else "bounded_policy_evidence")
    assert len(diag["covered_groups"]) == (4 if available else 0)
    assert ("[RRV2.POL.RETURN]" in text) is available
    assert "已经到账" not in text


@pytest.mark.parametrize("message", [
    "请给我准备退货预览，退款原支付方式。",
    "确认，按上面详情办理。",
    "确认取消订单。",
    "我想查询原支付方式。",
    "请撤回这笔退货。",
    "先继续排查，下一步怎么做？",
    "退货条件明白了，直接提交退货。",
])
def test_policy_gate_keeps_actions_and_other_intents_separate(message):
    from mcp_tools.retail_evidence import public_policy_topic

    assert not public_policy_topic(message)
