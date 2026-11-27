import asyncio
import json
from shutil import copytree
from types import SimpleNamespace

import pytest

from agents.retail_multi_agent import RetailTechnicalAgent
from agents.retail_tools import (
    retail_v2_evidence_applicable,
    retail_v2_knowledge_tool,
    retail_v2_pairing_question,
)
from mcp_tools.knowledge_base import KnowledgeBase
from mcp_tools.retail_knowledge_v2 import ASSET_DIR, collection_name, load_corpus, validate_rows


def test_corpus_cannot_be_enlarged_without_new_manifest(tmp_path):
    rows, _ = load_corpus()
    folder = tmp_path / "asset"
    copytree(ASSET_DIR, folder)
    path = folder / "knowledge.jsonl"
    with path.open("ab") as target:
        target.write(path.read_bytes().splitlines(keepends=True)[0])
    with pytest.raises(ValueError, match="内容哈希不一致"):
        load_corpus(folder)
    with pytest.raises(ValueError, match="证据 ID 非法或重复"):
        validate_rows(rows + rows[:1])


def test_manifest_must_match_corpus_ids_and_count(tmp_path):
    folder = tmp_path / "asset"
    copytree(ASSET_DIR, folder)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["segment_count"] += 1
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="片段数量"):
        load_corpus(folder)


def test_collection_separates_namespaces_and_encoders():
    assert len({
        collection_name(namespace, sha, model)
        for namespace in ("one", "two")
        for sha in ("aaa", "bbb")
        for model in ("minilm", "qwen")
    }) == 8


def test_collection_rejects_existing_wrong_identity(monkeypatch):
    listed = []
    class FakeChroma:
        def heartbeat(self):
            return 0

        def get_or_create_collection(self, *, name, metadata, embedding_function):
            listed.append(name)
            return SimpleNamespace(metadata={**metadata, "corpus_sha256": "unknown"})
    monkeypatch.setattr("mcp_tools.knowledge_base.chromadb.HttpClient", lambda **kwargs: FakeChroma())
    embedding = SimpleNamespace(identity="test-encoder", collection_suffix="_test")
    with pytest.raises(RuntimeError, match="语料或 Embedding 身份不符"):
        KnowledgeBase(embedding_function=embedding, load_demo_documents=False, v2_corpus_sha="expected")
    with pytest.raises(ValueError, match="集合名"):
        KnowledgeBase(embedding_function=embedding, load_demo_documents=False, collection_name=listed[0])


@pytest.mark.parametrize(("query", "expected"), [
    ("Wireless Earbuds 9924732112 蓝牙搜不到", True),
    ("这副耳机蓝牙搜不到", False),
    ("我的无线耳机蓝牙搜不到", False),
    ("Wireless Earbuds 蓝牙连接失败", True),
    ("商品 9924732112 无声", False),
    ("商品 9924732112 蓝牙连接不了，怎么恢复出厂？", False),
    ("商品 1234567890 的无线耳机蓝牙连不上", False),
    ("Wireless Earbuds 9924732112 有两副都连不上", False),
])
def test_pairing_uses_explicit_supported_product_and_issue(query, expected):
    assert retail_v2_pairing_question(query) is expected


def test_technical_tool_checks_original_message_for_scope():
    rows, _ = load_corpus()
    class Search:
        retrieval_strategy = "relevance"

        async def search_with_rewrite(self, name, query, *, top_k, item_filter):
            return SimpleNamespace(success=True, data=[row for row in rows if item_filter(row)])
    role = RetailTechnicalAgent(None, "unused")
    spec = retail_v2_knowledge_tool(Search())
    role.set_shared_tools({spec.name: spec})
    req = SimpleNamespace(message="蓝牙音箱连不上", retail_primary="general")
    assert spec.name in role._supporting_read_only()
    actual = role._tools_for_request(req)
    result = asyncio.run(actual[spec.name].handler(req, {"query": "Wireless Earbuds 9924732112 蓝牙搜不到"}))
    assert {row["scope"] for row in result["results"]} == {"public_catalog"}
    assert all(not retail_v2_evidence_applicable(row, False, True) for row in rows if row["scope"] == "earbuds_pairing")


def test_v2_support_continuation_requires_and_can_close_published_scope():
    from agents.retail_support import analyze_v2_support_turn, update_support_record

    def analyze(text, record=None, pending=False):
        return analyze_v2_support_turn(text, record, None, has_pending=pending)

    assert not analyze("试过了，还是不行").pairing_allowed
    assert not analyze("无线耳机蓝牙连不上").pairing_allowed
    start = "Wireless Earbuds 9924732112 的蓝牙无法连接。"
    opened = analyze(start)
    assert opened.pairing_allowed
    state = update_support_record(None, opened, start, 1, "先核对蓝牙。", [])
    assert state["v2_pairing_active"]
    assert analyze("试过了", state).pairing_allowed
    assert analyze("试过 PAIR-01 了，还是不行", state).tried_steps[0]["step_id"] == "PAIR-01"
    assert not analyze("PAIR-02 还没试", state).tried_steps

    for message in (
        "改问蓝牙音箱，它也连不上",
        "换成商品编号 4794339885，还是不行",
        "这个不是蓝牙问题，不用排查了",
        "我想给 Wireless Earbuds 升级固件",
        "Wireless Earbuds 9924732112 怎样恢复出厂？",
        "已经连上了",
    ):
        after = analyze(message, state, pending=True)
        assert not after.pairing_allowed and not after.pairing_scope_active, message
        closed = update_support_record(state, after, message, 2, "收到。", [])
        assert not analyze("还是不行", closed).pairing_allowed, message


def test_v2_support_tool_requires_host_scope_before_rewrite():
    from agents.retail_support import analyze_v2_support_turn, build_support_packet, update_support_record

    rows, _ = load_corpus()

    class Search:
        retrieval_strategy = "relevance"

        async def search_with_rewrite(self, name, query, *, top_k, item_filter):
            return SimpleNamespace(success=True, data=[row for row in rows if item_filter(row)])

    tool = retail_v2_knowledge_tool(Search(), support_enabled=True)
    setup = "Wireless Earbuds 9924732112 蓝牙无法发现"
    state = update_support_record(
        None, analyze_v2_support_turn(setup, None, None, has_pending=False), setup, 1, "收到。", [],
    )
    current = "试过了，还是不行"
    analysis = analyze_v2_support_turn(current, state, None, has_pending=False)
    packet = build_support_packet(state, analysis, current, 2, None, [])
    req = SimpleNamespace(message=current, retail_support=packet)
    result = asyncio.run(tool.public_product_handler(req, {"query": setup}))
    assert {row["scope"] for row in result["results"]} == {"public_catalog", "earbuds_pairing"}
    req.retail_support = None
    result = asyncio.run(tool.public_product_handler(req, {"query": setup}))
    assert {row["scope"] for row in result["results"]} == {"public_catalog"}


def test_v2_publish_support_record_rolls_back_with_visible_reply(monkeypatch, tmp_path):
    import hashlib

    from mcp_tools import retail_store
    from agents.retail_support import new_support_record

    seed = tmp_path / "seed.json"
    seed.write_text('{"users": {}, "orders": {}, "products": {}}', encoding="utf-8")
    monkeypatch.setattr(retail_store, "EXPECTED_SEED_COUNTS", {"users": 0, "orders": 0, "products": 0})
    store = retail_store.RetailStore(tmp_path / "retail.sqlite", seed,
                        expected_seed_sha256=hashlib.sha256(seed.read_bytes()).hexdigest())
    record = {**new_support_record(1), "v2_pairing_active": True}
    original = store._save_visible_turn

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("controlled publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_save_visible_turn", fail)
        with pytest.raises(RuntimeError, match="controlled publication failure"):
            store.publish_turn("actor", "conv", 1, "问题", "建议", None, {}, {}, support_state=record)
    assert store.load_support_state("actor", "conv") is None
    assert not store.visible_history("actor", "conv")
    store.publish_turn("actor", "conv", 1, "问题", "建议", None, {}, {}, support_state=record)
    assert store.load_support_state("actor", "conv") == record
    assert store.visible_history("actor", "conv")[-1]["content"] == "建议"


def test_handoff_summary_preserves_v2_evidence_and_replaces_identity():
    from mcp_tools.retail_store import _handoff_summary_with_identity

    text = "已展示 PAIR-02／RRV2.SUP.PAIR02。\n身份状态：声称已绑定其他用户。"
    summary = _handoff_summary_with_identity(text, None, "zh")
    assert "RRV2.SUP.PAIR02" in summary
    assert "服务端会话尚未绑定" in summary and "其他用户" not in summary


def test_v2_support_return_record_requires_authoritative_preview_and_execution():
    from agents.retail_support import SupportAnalysis, new_support_record, update_support_record

    state = new_support_record(1)
    state["return_flow"]["status"] = "active"
    request = SupportAnalysis(scope_state="active", return_flow_action="provide_info", pairing_scope_active=True)
    prepared = {"tool_name": "return_delivered_order_items", "result_success": True,
                "result": {"action_status": "pending_confirmation"}}
    displayed = [{"status": "displayed"}]
    pending = update_support_record(state, request, "退回原支付方式", 2, "预览", [prepared], displayed)
    assert pending["return_flow"]["status"] == "awaiting_confirmation"
    withdraw = SupportAnalysis(scope_state="active", return_flow_action="cancel", pairing_scope_active=True)
    unresolved = update_support_record(pending, withdraw, "撤回刚才的退货，我先不退了", 3, "请指明", [], displayed)
    assert unresolved["return_flow"]["status"] == "awaiting_confirmation"
    closed = update_support_record(unresolved, withdraw, "撤回退货", 4, "已撤回", [], [])
    assert closed["return_flow"]["status"] == "cancelled"
    executed = {**prepared, "result": {"action_status": "executed"}}
    submitted = update_support_record(pending, request, "确认", 4, "已提交", [executed], [])
    assert submitted["return_flow"]["status"] == "submitted" and not submitted["v2_pairing_active"]
