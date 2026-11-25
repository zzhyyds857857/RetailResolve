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
