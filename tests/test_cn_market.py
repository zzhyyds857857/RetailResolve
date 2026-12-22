"""Check offline contracts without switching an active server's currency."""
import pytest
from mcp_tools import retail_market as market
from mcp_tools.retail_domain import DomainError, _money_tree, apply_write
from agents.retail_response_guard import _repair_currency


def test_precision_and_currency(monkeypatch):
    monkeypatch.setattr(market, "CN", True)
    assert _money_tree({"balance": 3.01}) == {"balance": 301}
    with pytest.raises(DomainError):
        _money_tree({"price": 0.001})
    with pytest.raises(DomainError):
        apply_write("cancel", {}, {"currency": "USD"}, {}, {})
    for amount in ("USD 18", "123.45 元", "¥1000", "9.99 CNY"):
        findings = []
        assert amount not in _repair_currency(amount, {}, False, findings)
        assert findings


def test_wrong_environment(tmp_path):
    seed = tmp_path / "seed"
    seed.write_bytes(b"{}")
    with pytest.raises(ValueError):
        market.verify({"currency": "EUR"}, seed)


def test_closed_public_turn(monkeypatch):
    from types import SimpleNamespace
    from agents import public_pairing as public

    monkeypatch.setattr(market, "CN", True)
    token = public.delivery.set(lambda text: None)
    try:
        req = SimpleNamespace(message="", retail_citation_guard=None)
        ctx = dict(turn=1, model_support=True, request=req, pending_before=[])
        for text in ("AirPods Pro 2连接失败，退款呢", "AirPods Pro 2 连接失败 #W9800001",
                     "AirPods 4 配对失败 电话13800000000", "确认AirPods 4连不上",
                     "Archer AX550 无线掉线", "AirPods 4和AirPods Pro 2连不上"):
            req.message = text
            assert not public.eligible(ctx, "zh")
        req.message = "我的AirPods Pro 2 配对失败，怎么办？"
        assert public.eligible(ctx, "zh")
        assert not public.eligible(dict(ctx, pending_before=[{}]), "zh")
        rows, kind = public.model_request(ctx)
        text = rows[0]["content"]
        ctx["model_advice"] = (rows, kind, text)
        assert public.published_case(ctx, "changed") is None
        case = public.published_case(ctx, text)
        assert not case["taken"] and len(case["suggested"]) == 1
        req.message = "下一步呢？"
        assert not public.eligible(dict(ctx, turn=2), "zh")
        ctx.update(turn=2, support_record={"model_case": case})
        assert public.eligible(ctx, "zh")
        assert not public.eligible(dict(ctx, turn=3), "zh")
    finally:
        public.delivery.reset(token)


def test_cn_language_is_server_bound(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    pytest.importorskip("psycopg")
    pytest.importorskip("langgraph.checkpoint.postgres")
    from api.postgres_web import PostgresSessionManager

    monkeypatch.setattr(market, "CN", True)
    with pytest.raises(HTTPException) as error:
        asyncio.run(PostgresSessionManager.create(None, "multi", "en", profile="lite", principal=None, registry=None))
    assert error.value.status_code == 422


@pytest.mark.parametrize("quote", [
    "商品价格是 999 欧元。", "商品价格是 999 港元。", "商品价格是 GBP 999。", "商品价格是九百元。",
    "售价 888", "单价为三千五百块钱", "￥1,299.00", "商品价格是 123 CNY", "€99", "HKD 500",
])
def test_unsupported_quote(monkeypatch, quote):
    from agents.retail_response_guard import constrain_response

    monkeypatch.setattr(market, "CN", True)
    result = constrain_response(quote, traces=[], events=[], pending_before=[], pending_after=[],
                                turn=1, bound_user_id=None)
    assert result.record["candidate_text"] == quote
    assert result.record["findings"] and result.text != quote


def test_price_scope(monkeypatch):
    monkeypatch.setattr(market, "CN", True)
    item = {"item_id": "67890", "price": 1299}
    order = {"currency": "CNY", "items": [item]}
    orders = {"#W123": order, "#W456": {"currency": "CNY", "items": [dict(item, item_id="78901")]}}
    valid = "订单 #W123 商品 67890 单价为 1,299.00 元。"
    for line in (valid, "订单 #W123 商品 67890 价格：￥1299",
                 "AirPods 4、AirPods Pro 2、HomePod 2、Archer AX55，5GHz、Wi-Fi 6、30W、30 秒、5000mAh、3 个排障步骤"):
        assert _repair_currency(line, orders, False, []) == line
    for old, new in (("1,299", "1,298"), ("1,299", "12,99"), ("#W123", "#W1234"),
                     ("67890", "678901"), ("67890", "167890"), ("67890", "78901"),
                     ("#W123", "#W456 #W123"), ("67890", "67890 和 78901"), ("元", "欧元")):
        line = valid.replace(old, new)
        assert _repair_currency(line, orders, False, []) != line
    for invalid in (dict(order, items=[item, item]), dict(order, currency="USD"), {}):
        assert _repair_currency(valid, {"#W123": invalid}, False, []) != valid


def test_cn_rag_applicable_rows_supports_k4_and_rejects_negatives(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from agents import public_pairing as public
    from agents.retail_tools import retail_v2_knowledge_tool
    from mcp_tools.model_knowledge import ROWS
    from mcp_tools.tool_manager import MCPToolManager, ToolResult

    monkeypatch.setattr(market, "CN", True)
    manager = MCPToolManager(api_key="offline", model="offline", retrieval_strategy="relevance")

    async def fake_search(tool_name, query, top_k=5, item_filter=None, **kwargs):
        kept = [r for r in ROWS if item_filter is None or item_filter(r)]
        return ToolResult(success=bool(kept), data=kept[:top_k], tool_name=tool_name)

    manager.search_with_rewrite = fake_search
    tool = retail_v2_knowledge_tool(manager, support_enabled=True)

    # K4 frozen holdout prompt must retrieve RRCN.K1.M4F0* via search_knowledge_base (NOT direct_public)
    k4_msg = "Archer AX55 无线经常断开，能从资料中找出排查顺序并标出依据吗？"
    req_k4 = SimpleNamespace(message=k4_msg, turn=1, retail_support=None, retail_citation_guard=None)
    token = public.delivery.set(lambda text: None)
    try:
        assert not public.eligible(dict(turn=1, model_support=True, request=req_k4, pending_before=[]), "zh")
    finally:
        public.delivery.reset(token)

    res_k4 = asyncio.run(tool.handler(req_k4, {"query": k4_msg, "top_k": 5}))
    ids_k4 = [r["evidence_id"] for r in res_k4["results"]]
    assert all(r["model"] == "Archer AX55" for r in res_k4["results"])
    assert {"RRCN.K1.M4F0S0", "RRCN.K1.M4F0S1", "RRCN.K1.M4F0S2"}.issubset(set(ids_k4))

    # Unlisted / ambiguous / missing model queries must return 0 model_support rows deterministically
    for neg in (
        "AirPods Pro 3 配对失败",
        "耳机连不上",
        "Archer AX550 无线掉线怎么办",
        "AirPods 4 和 AirPods Pro 2 蓝牙连不上怎么办",
        "AirPods 4 和 AirPods Pro 3 哪个降噪更强",
    ):
        req_neg = SimpleNamespace(message=neg, turn=1, retail_support=None, retail_citation_guard=None)
        res_neg = asyncio.run(tool.handler(req_neg, {"query": neg, "top_k": 5}))
        assert res_neg["results"] == [], f"unexpected retrieval for negative query: {neg}"


def test_cn_and_lite_policy_questions_do_not_trigger_v2_policy_refusal(monkeypatch):
    import asyncio
    from agents.retail_agent import RetailService
    from agents.retail_tools import retail_v2_knowledge_tool
    from mcp_tools.tool_manager import MCPToolManager

    manager = MCPToolManager(api_key="offline", model="offline", retrieval_strategy="relevance")
    v2_tool = retail_v2_knowledge_tool(manager, support_enabled=True)

    class _DummyAgent:
        def __init__(self, tools):
            self._tools = tools

        def get_tools(self):
            return self._tools

    class _DummyStore:
        language = "zh"

        def list_events(self, *a, **kw):
            return []

        def begin_turn(self, *a, **kw):
            return 1

        def active_pending(self, *a, **kw):
            return []

        def bound_user_id(self, *a, **kw):
            return None

        def load_support_state(self, *a, **kw):
            return None

        def visible_history(self, *a, **kw):
            return []

        def recent_events(self, *a, **kw):
            return []

        def confirmation_decision(self, *a, **kw):
            return None

        def last_response_guard(self, *a, **kw):
            return {}

    def prepare(cn: bool, has_v2_tool: bool, msg: str) -> str:
        monkeypatch.setattr(market, "CN", cn)
        tools = {"search_knowledge_base": v2_tool} if has_v2_tool else {}
        svc = RetailService(
            store=_DummyStore(),
            agent=_DummyAgent(tools),
            language="zh",
            support_enabled=has_v2_tool,
            support_v2=has_v2_tool,
        )
        ctx = asyncio.run(svc._prepare_turn(msg, "u1", "c1"))
        return ctx["request"].retail_policy_topic

    # Lite (CN or USD) and cn-v1 Full must NOT trigger RRV2.POL.* policy short-circuit
    assert prepare(cn=True, has_v2_tool=False, msg="退货政策是什么？") == ""
    assert prepare(cn=True, has_v2_tool=True, msg="退货政策是什么？") == ""
    assert prepare(cn=True, has_v2_tool=True, msg="取消订单有什么规则？") == ""
    assert prepare(cn=False, has_v2_tool=False, msg="退货政策是什么？") == ""
    # USD Full retains the bounded RRV2 policy gate
    assert prepare(cn=False, has_v2_tool=True, msg="退货政策是什么？") == "return"
    assert prepare(cn=False, has_v2_tool=True, msg="取消订单有什么规则？") == "cancel"


def test_cn_support_uses_rr_cn_k1_guidance_without_legacy_earbuds_block(monkeypatch):
    from agents.retail_multi_agent import RetailGeneralAgent, RetailTechnicalAgent
    from agents.retail_support import analyze_v2_support_turn

    airpods_q = "我的 AirPods 4 蓝牙连接不稳定，经常连不上，能先帮我排查一下吗？"

    # Under cn-v1, AirPods 4 troubleshooting must NOT be blocked by the legacy 9924732112 sandbox
    monkeypatch.setattr(market, "CN", True)
    cn_analysis = analyze_v2_support_turn(airpods_q, None, "u_cn", has_pending=False)
    assert cn_analysis.scope_state == "inactive" and cn_analysis.relevant is False

    cn_general = RetailGeneralAgent(None, "mock", language="zh", support_enabled=True)
    cn_tech = RetailTechnicalAgent(None, "mock", language="zh", support_enabled=True)
    for role in (cn_general, cn_tech):
        assert "RR-CN-K2" in role.system_prompt
        assert "9924732112" not in role.system_prompt
        assert "PAIR-01" not in role.system_prompt

    # Under USD (CN=False), legacy Wireless Earbuds (9924732112) sandbox behavior stays intact
    monkeypatch.setattr(market, "CN", False)
    usd_analysis = analyze_v2_support_turn(airpods_q, None, "u_usd", has_pending=False)
    assert usd_analysis.scope_state == "ambiguous" and usd_analysis.relevant is True
    usd_general = RetailGeneralAgent(None, "mock", language="zh", support_enabled=True)
    assert "9924732112" in usd_general.system_prompt
    assert "PAIR-01" in usd_general.system_prompt


def test_rr_cn_k2_corpus_integrity_and_offline_bm25_rrf_disambiguation():
    from evaluation.cn_rag_ablation import run_ablation
    from evaluation.cn_rag_qwen_ablation import load_cn_rag_benchmark
    from mcp_tools.hybrid_retrieval import BM25Index, reciprocal_rank_fusion
    from mcp_tools.model_knowledge import CORPUS_ID, MODELS, ROWS, applicable_rows, corpus

    # RR-CN-K2 preserves all 6 models and all 66 legacy RRCN.K1.* IDs while expanding to 6 x 32 = 192 rows
    assert CORPUS_ID == "RR-CN-K2"
    assert len(MODELS) == 6
    assert len(ROWS) == 192
    assert sum(1 for r in ROWS if r["evidence_id"].startswith("RRCN.K1.")) == 66
    assert sum(1 for r in ROWS if r["evidence_id"].startswith("RRCN.K2.")) == 126
    assert all(150 <= len(r["content"]) <= 300 for r in ROWS)
    combined, digest = corpus([])
    assert len(combined) == 192 and len(digest) == 64

    # Frozen CN-RAG-72 manifest integrity
    queries, manifest = load_cn_rag_benchmark()
    assert manifest["benchmark_id"] == "CN-RAG-72" and len(queries) == 72

    # Frozen CN-RAG-30-ZERO zero-overlap stress manifest & programmatic lexical overlap check
    from evaluation.cn_rag_qwen_ablation import (
        ZERO_OVERLAP_MANIFEST_PATH,
        ZERO_OVERLAP_QUERIES_PATH,
        compute_lexical_overlap_summary,
    )

    zero_queries, zero_manifest = load_cn_rag_benchmark(ZERO_OVERLAP_QUERIES_PATH, ZERO_OVERLAP_MANIFEST_PATH)
    assert zero_manifest["benchmark_id"] == "CN-RAG-30-ZERO" and len(zero_queries) == 30
    zero_overlap = compute_lexical_overlap_summary(zero_queries, ROWS)
    assert zero_overlap["zero_title_symptom_overlap_count"] == 30
    assert zero_overlap["avg_title_symptom_bigram_overlap"] == 0.0
    assert zero_overlap["avg_full_doc_bigram_overlap"] < 0.05
    assert zero_overlap == zero_manifest["lexical_overlap"]

    # Model-only coarse filtering exposes all 32 candidates of the matched model (no fault-keyword pruning)
    positives = [
        ("我的 AirPods4 蓝牙连不上，麻烦帮我排查下", "AirPods 4", {"RRCN.K1.M0F0S0", "RRCN.K1.M0F0S1", "RRCN.K1.M0F0S2"}),
        ("AirPods Pro 2 只有一边响怎么处理", "AirPods Pro 2", {"RRCN.K1.M1F1S0", "RRCN.K1.M1F1S1"}),
        ("AirPods 4 充不进电怎么排查", "AirPods 4", {"RRCN.K1.M0F2S0", "RRCN.K1.M0F2S1", "RRCN.K1.M0F2S2"}),
        ("AirPods Pro 2 降噪没效果怎么办", "AirPods Pro 2", {"RRCN.K1.M1F3S0", "RRCN.K1.M1F3S1", "RRCN.K1.M1F3S2"}),
        ("HomePod mini 断网了连不上无线网", "HomePod mini", {"RRCN.K1.M2F0S0", "RRCN.K1.M2F0S1"}),
        ("HomePod第二代没反应怎么办", "HomePod 2", {"RRCN.K1.M3F1S0", "RRCN.K1.M3F1S1", "RRCN.K1.M3F1S2"}),
        ("HomePod mini 隔空播放失败怎么办", "HomePod mini", {"RRCN.K1.M2F2S0", "RRCN.K1.M2F2S1", "RRCN.K1.M2F2S2"}),
        ("HomePod 2 嘿Siri不响应怎么排查", "HomePod 2", {"RRCN.K1.M3F3S0", "RRCN.K1.M3F3S1", "RRCN.K1.M3F3S2"}),
        ("Archer AX55 频繁断网，无线经常断开", "Archer AX55", {"RRCN.K1.M4F0S0", "RRCN.K1.M4F0S1", "RRCN.K1.M4F0S2"}),
        ("Archer AX73 WiFi干扰信号太弱", "Archer AX73", {"RRCN.K1.M5F1S0", "RRCN.K1.M5F1S1"}),
        ("Archer AX55 管理界面打不开进不去后台", "Archer AX55", {"RRCN.K1.M4F2S0", "RRCN.K1.M4F2S1", "RRCN.K1.M4F2S2"}),
        ("Archer AX73 无线测速慢下载太慢", "Archer AX73", {"RRCN.K1.M5F3S0", "RRCN.K1.M5F3S1", "RRCN.K1.M5F3S2"}),
    ]
    bm25 = BM25Index(ROWS)

    for query, model, expected_ids in positives:
        scoped = applicable_rows(query)
        assert len(scoped) == 32
        assert all(r["model"] == model for r in scoped)
        assert expected_ids.issubset({r["evidence_id"] for r in scoped})

        allowed_ids = {r["evidence_id"] for r in scoped}
        lexical = bm25.search(query, top_k=5, allowed=allowed_ids)
        fused = reciprocal_rank_fusion(list(scoped), lexical, top_k=5)
        assert expected_ids & {r["evidence_id"] for r in fused}
        assert all(r["model"] == model for r in fused)

    # Sibling-model confusion, mixed known+unlisted models, unknown models, and missing models must yield empty scope
    negatives = [
        "AirPods 4 和 AirPods Pro 2 都连不上蓝牙",
        "HomePod mini 与 HomePod 2 离线了",
        "Archer AX55 和 Archer AX73 无线掉线",
        "AirPods 4 和 AirPods Pro 3 哪个更好",
        "AirPods 5 连不上蓝牙",
        "AirPods Max 没声音",
        "Archer AX550 无线掉线",
        "Archer BE800 管理页进不去",
        "我的路由器老掉线怎么办",
    ]
    for neg in negatives:
        assert applicable_rows(neg) == [], f"expected empty scope for negative/ambiguous query: {neg}"

    # Verify deterministic CI offline ablation over CN-RAG-72 confirms zero cross-model leak & high recall
    report = run_ablation()["results"]
    unfiltered = report["bm25_unfiltered"]
    scoped_bm25 = report["bm25_scoped"]
    hybrid_rrf = report["hybrid_rrf_scoped"]
    assert unfiltered["cross_model_leakage_rate"] > 0.3
    assert unfiltered["negative_model_scope_rejection_rate"] == 0.0
    assert scoped_bm25["cross_model_leakage_rate"] == 0.0
    assert scoped_bm25["negative_model_scope_rejection_rate"] == 1.0
    assert hybrid_rrf["cross_model_leakage_rate"] == 0.0
    assert hybrid_rrf["negative_model_scope_rejection_rate"] == 1.0
    assert hybrid_rrf["recall_at_3"] >= 0.95


def test_rrf_dual_channel_floor_protects_top8_rerank_pool_against_lexical_noise():
    from mcp_tools.hybrid_retrieval import reciprocal_rank_fusion

    # Simulate zero-overlap colloquial query: gold doc is Dense #4, absent from BM25 top-12,
    # while 8 noisy docs rank in BM25 top-8 and mediocre Dense positions 6-13.
    dense = [{"evidence_id": f"D{i}"} for i in range(1, 6)] + [{"evidence_id": f"N{i}"} for i in range(1, 10)]
    lexical = [{"evidence_id": f"N{i}"} for i in range(1, 10)] + [{"evidence_id": "D1"}, {"evidence_id": "D2"}]

    # Without channel floor (plain equal RRF), noisy N1..N8 crowd out D4/D5 from top-8!
    plain = reciprocal_rank_fusion(dense, lexical, top_k=10, dense_floor=0, lexical_floor=0)
    assert "D4" not in [r["evidence_id"] for r in plain[:8]]

    # With default dual-channel floor (Dense Top-5 + BM25 Top-3), D1..D5 and N1..N3 are guaranteed in top-8!
    protected = reciprocal_rank_fusion(dense, lexical, top_k=10)
    top8 = [r["evidence_id"] for r in protected[:8]]
    assert len(top8) == 8
    assert {"D1", "D2", "D3", "D4", "D5"}.issubset(top8)
    assert {"N1", "N2", "N3"}.issubset(top8)
    # Within top-8, items remain sorted by descending RRF score.
    scores = [r["rrf_score"] for r in protected[:8]]
    assert scores == sorted(scores, reverse=True)


def test_upsert_evidence_batches_large_corpus_and_remains_idempotent():
    from mcp_tools.knowledge_base import KnowledgeBase

    stored: dict[str, tuple[str, dict]] = {}
    batch_sizes: list[int] = []

    class FakeCollection:
        def get(self, ids, include):
            found_ids = [i for i in ids if i in stored]
            return {
                "ids": found_ids,
                "documents": [stored[i][0] for i in found_ids],
                "metadatas": [stored[i][1] for i in found_ids],
            }

        def upsert(self, ids, documents, metadatas):
            batch_sizes.append(len(ids))
            for i, d, m in zip(ids, documents, metadatas):
                stored[i] = (d, m)

    kb = KnowledgeBase.__new__(KnowledgeBase)
    kb._collection = FakeCollection()
    passages = [
        {"evidence_id": f"E{i:03d}", "doc_id": "D1", "title": f"T{i}", "content": f"内容段落 {i}"}
        for i in range(110)
    ]
    added = kb.upsert_evidence(passages)
    assert added == 110
    assert batch_sizes == [48, 48, 14]
    # Re-running with identical passages must be a 0-upsert idempotent no-op
    assert kb.upsert_evidence(passages) == 0
    assert batch_sizes == [48, 48, 14]


def test_session_model_inheritance_supports_followup_and_model_switching():
    from mcp_tools.model_knowledge import applicable_rows, resolve_session_model

    hist = [
        {"role": "user", "content": "我的 HomePod mini 隔空播放失败、AirPlay 连不上，能先按资料给我排查建议吗？"},
        {"role": "assistant", "content": "请先核实手机和音箱在同一局域网。"},
    ]
    # Model-less follow-up inherits HomePod mini
    assert resolve_session_model("这些排查步骤我都按顺序试过了，还是放不出声音，没有解决。", hist) == ("HomePod mini", True)
    rows = applicable_rows("这些排查步骤我都按顺序试过了，还是放不出声音，没有解决。", hist)
    assert len(rows) == 32 and all(r["model"] == "HomePod mini" for r in rows)
    # Explicit switch to another supported model overrides history
    assert resolve_session_model("顺便问下我的 Archer AX55 管理页进不去怎么排查？", hist) == ("Archer AX55", False)
