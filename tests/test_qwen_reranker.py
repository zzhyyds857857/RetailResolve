"""重排评分协议、完整排序与异常回退回归。"""
import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

from evaluation.retail_budget import BudgetStopExceeded, TurnRequestLimitExceeded

from mcp_tools.qwen_embedding import QwenEmbeddingFunction
from mcp_tools.qwen_reranker import QwenReranker, validate_scores, passage_text
from mcp_tools.tool_manager import MCPToolManager


@pytest.mark.parametrize("scores", [[0.1], [True, 0.2], [float("nan"), 0], [float("inf"), 0], [-1, 0], [1.1, 0], None])
def test_reject_invalid_scores(scores):
    with pytest.raises(ValueError):
        validate_scores(scores, 2)


def test_local_scores_preserve_metadata_and_ties():
    class Local:
        def score(self, query, items):
            return [0.1, 0.9, 0.9]

    manager = MCPToolManager("test", model="test", client=SimpleNamespace(), reranker=Local())
    items = [{"evidence_id": str(i), "content": str(i), "source_refs": [{"id": "source"}]} for i in range(3)]
    diag = {}
    result, applied = asyncio.run(manager._rerank("政策", items, 2, diag))
    assert applied and [i["evidence_id"] for i in result] == ["1", "2"]
    assert result[0]["source_refs"] == items[1]["source_refs"]
    assert "rerank_score" not in items[1]
    assert diag["rerank_complete"] and diag["rerank_order"] == [1, 2, 0]


def test_model_support_rerank_applies_min_score_threshold_and_candidate_cap():
    from mcp_tools.tool_manager import RERANK_MAX_CANDIDATES, RERANK_MODEL_SUPPORT_MIN_SCORE

    seen_counts = []

    class LowScoreReranker:
        def score(self, query, items):
            seen_counts.append(len(items))
            return [0.12 for _ in items]

    manager = MCPToolManager("test", model="test", client=SimpleNamespace(), reranker=LowScoreReranker())
    items = [
        {"evidence_id": f"RRCN.K2.M0F4S{i % 3}", "scope": "model_support", "content": f"doc {i}"}
        for i in range(RERANK_MAX_CANDIDATES + 4)
    ]
    diag = {}
    result, applied = asyncio.run(manager._rerank("AirPods 4 能戴着潜水吗", items, 5, diag))
    assert applied is True
    assert seen_counts == [RERANK_MAX_CANDIDATES]
    assert result == []
    assert diag["rerank_min_score"] == RERANK_MODEL_SUPPORT_MIN_SCORE
    assert diag["rerank_filtered_out"] == 5


def test_model_support_rerank_anchors_to_original_customer_query():
    from agents.tools import build_shared_rag_tools
    from mcp_tools.tool_manager import Tool

    seen_queries = []

    class AnchorReranker:
        def score(self, query, items):
            seen_queries.append(query)
            return [0.12 if "OpenWrt" in query else 0.99 for _ in items]

    class NoRewriteMessages:
        async def create(self, **kwargs):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="[]")])

    manager = MCPToolManager(
        "test",
        model="test",
        client=SimpleNamespace(messages=NoRewriteMessages()),
        reranker=AnchorReranker(),
        retrieval_strategy="relevance",
    )

    async def fake_recall(params, context):
        return [
            {"id": "RRCN.K2.M5F10S2", "evidence_id": "RRCN.K2.M5F10S2", "scope": "model_support", "content": "固件提醒"},
            {"id": "RRCN.K1.M5F2S0", "evidence_id": "RRCN.K1.M5F2S0", "scope": "model_support", "content": "管理页排查"},
        ]

    manager.register(Tool("knowledge_search", "fixture", fake_recall, {}, cache_ttl=0))
    spec = build_shared_rag_tools(manager)["search_knowledge_base"]
    req = SimpleNamespace(message="请问 Archer AX73 怎么刷入 OpenWrt 第三方开源固件并配置插件？")
    # Even if the agent retries with a broadened fallback query, reranking scores against req.message
    res = asyncio.run(spec.handler(req, {"query": "家用路由器 固件 升级 排障", "top_k": 5}))
    assert seen_queries == [req.message]
    assert res["success"] is True and res["reranked"] is True and res["results"] == []


def test_local_failure_never_calls_paid_model():
    class Local:
        def score(self, query, items):
            raise TimeoutError("test timeout")

    manager = MCPToolManager("test", model="test", client=SimpleNamespace(), reranker=Local())
    items = [{"content": str(i)} for i in range(3)]
    diag = {}
    result, applied = asyncio.run(manager._rerank("政策", items, 2, diag))
    assert result == items[:2] and not applied
    assert diag["rerank_status"] == "failed"


@pytest.mark.parametrize("order", [[0, 0, 1], [0, 1], [True, 1, 2], [0, 1, 4], [0, 1, 2, 3], [0, 1, "2"]])
def test_llm_partial_duplicate_and_invalid_orders_fall_back(order):
    import json

    class Messages:
        async def create(self, **kwargs):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(order))])

    manager = MCPToolManager("test", model="test", client=SimpleNamespace(messages=Messages()))
    items = [{"content": str(i)} for i in range(3)]
    diag = {}
    result, applied = asyncio.run(manager._rerank("政策", items, 2, diag))
    assert result == items[:2] and not applied
    assert diag["rerank_raw_order"] == order and not diag["rerank_complete"]


def test_complete_llm_order_and_empty_inputs():
    class Messages:
        async def create(self, **kwargs):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="[2, 1, 0]")])

    manager = MCPToolManager("test", model="test", client=SimpleNamespace(messages=Messages()))
    items = [{"content": str(i)} for i in range(3)]
    result, applied = asyncio.run(manager._rerank("政策", items, 2, {}))
    assert applied and result == [items[2], items[1]]
    local = QwenReranker()
    try:
        assert local.score("政策", []) == []
        with pytest.raises(ValueError):
            local.score("", items)
        with pytest.raises(ValueError):
            local.score("政策", [{"title": "没有正文"}])
        assert local._process is None
        assert passage_text({"title": "标题", "content": "正文"}) == "标题\n正文"
    finally:
        local.close()


def test_default_hybrid_and_explicit_retrieval_modes(monkeypatch):
    from dataclasses import replace
    from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime

    assert RetailRuntimeConfig.__dataclass_fields__["retrieval_mode"].default == "hybrid"
    assert RetailRuntimeConfig.__dataclass_fields__["reranker_model"].default == "qwen"
    for name, value in {"ANTHROPIC_API_KEY": "test", "LLM_MODEL": "test",
                        "RETAIL_INPUT_CNY_PER_MTOK": "1", "RETAIL_OUTPUT_CNY_PER_MTOK": "1",
                        "RETAIL_SUPPORT_ENABLED": "false"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RETAIL_RETRIEVAL_MODE", raising=False)
    monkeypatch.delenv("RETAIL_RERANKER_MODEL", raising=False)
    config = RetailRuntimeConfig.from_env()
    assert config.retrieval_mode == "hybrid"
    assert config.reranker_model == "qwen"
    with pytest.raises(ValueError, match="RETAIL_RERANKER_MODEL"):
        build_retail_runtime(replace(config, reranker_model="invalid"))
    monkeypatch.setenv("RETAIL_RETRIEVAL_MODE", "dense")
    monkeypatch.setenv("RETAIL_RERANKER_MODEL", "llm")
    assert RetailRuntimeConfig.from_env().retrieval_mode == "dense"
    assert RetailRuntimeConfig.from_env().reranker_model == "llm"


def test_reranker_timeout_closes_worker():
    local = QwenReranker(timeout=0.001)
    process = SimpleNamespace(terminated=False,
                              stdin=SimpleNamespace(write=lambda x: None, flush=lambda: None, close=lambda: None),
                              stdout=SimpleNamespace(close=lambda: None), poll=lambda: None, wait=lambda timeout: None)
    process.terminate = lambda: setattr(process, "terminated", True)
    local._process = process
    with pytest.raises(TimeoutError):
        local.score("政策", [{"content": "正文"}])
    assert local._closed and process.terminated


def test_embedding_worker_exit_preserves_original_pipe_error():
    def broken_pipe():
        raise BrokenPipeError("worker exited")

    closed = []
    local = QwenEmbeddingFunction()
    local._process = SimpleNamespace(
        stdin=SimpleNamespace(write=lambda value: None, flush=broken_pipe, close=broken_pipe),
        stdout=SimpleNamespace(close=lambda: closed.append(True)),
        poll=lambda: 1,
        wait=lambda timeout: None,
    )

    with pytest.raises(RuntimeError, match="未回退") as exc_info:
        local.encode_query("查询")
    assert isinstance(exc_info.value.__cause__, BrokenPipeError)
    assert local._closed and closed == [True]


def test_reranker_missing_model_never_downloads(tmp_path):
    from mcp_tools.qwen_reranker import verify_model

    with pytest.raises(RuntimeError, match="缓存缺失"):
        verify_model(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_reranker_missing_environment_fails_and_stays_closed(tmp_path):
    local = QwenReranker(python=tmp_path / "missing.exe")
    with pytest.raises(RuntimeError, match="独立推理环境"):
        local.score("政策", [{"content": "正文"}])
    assert local._closed
    with pytest.raises(RuntimeError, match="已关闭"):
        local.score("政策", [{"content": "正文"}])


def test_runtime_start_failure_closes_both_local_models():
    from agents.retail_runtime import RetailRuntime

    seen = []

    async def close_mcp():
        seen.append("mcp")

    async def close_client():
        seen.append("client")

    def broken_score(query, items):
        raise RuntimeError("模型启动失败")

    runtime = RetailRuntime.__new__(RetailRuntime)
    runtime._closed, runtime._started = False, False
    runtime.config = SimpleNamespace(enable_knowledge=True, embedding_model="qwen")
    runtime.knowledge_base = SimpleNamespace(_embedding_function=lambda texts: None,
                                            close=lambda: seen.append("embedding"))
    runtime.tool_manager = SimpleNamespace(_reranker=SimpleNamespace(score=broken_score, close=lambda: seen.append("reranker")))
    runtime.mcp_client = SimpleNamespace(close=close_mcp)
    runtime.memory = None
    runtime.client = SimpleNamespace(aclose=close_client)
    with pytest.raises(RuntimeError, match="模型启动失败"):
        asyncio.run(runtime.start())
    assert runtime._closed and seen == ["mcp", "embedding", "reranker", "client"]


@pytest.mark.parametrize("error_type", [BudgetStopExceeded, TurnRequestLimitExceeded])
def test_retrieval_hard_stop_is_propagated(error_type):
    stop = error_type("fixture hard stop")

    class Messages:
        async def create(self, **kwargs):
            raise stop

    manager = MCPToolManager("test", model="test", client=SimpleNamespace(messages=Messages()))
    candidates = [{"content": "片段甲"}, {"content": "片段乙"}]
    for operation in (manager.rewrite_query("查询"), manager._rerank("查询", candidates, 1)):
        with pytest.raises(error_type) as captured:
            asyncio.run(operation)
        assert captured.value is stop


@pytest.mark.skipif(os.name != "posix", reason="venv launcher symlink test requires POSIX")
def test_qwen_runtime_preserves_venv_launcher(monkeypatch, tmp_path):
    from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime

    executable = tmp_path / "system-python"
    executable.touch()
    launcher = tmp_path / "venv-python"
    launcher.symlink_to(executable)
    for name, value in {
        "ANTHROPIC_API_KEY": "fixture", "LLM_MODEL": "fixture",
        "RETAIL_INPUT_CNY_PER_MTOK": "1", "RETAIL_OUTPUT_CNY_PER_MTOK": "1",
        "RETAIL_ENABLE_KNOWLEDGE": "true", "RETAIL_EMBEDDING_MODEL": "qwen",
        "RETAIL_SUPPORT_ENABLED": "false", "RETAIL_QWEN_PYTHON": str(launcher),
        "RETAIL_QWEN_MODEL_DIR": str(tmp_path / "models"),
    }.items():
        monkeypatch.setenv(name, value)
    config = RetailRuntimeConfig.from_env()
    assert config.qwen_python == launcher
    assert config.qwen_python.resolve() == executable

    def capture(cfg, encoder, *, client_factory):
        try:
            assert encoder.python == launcher
            assert encoder.model_path == tmp_path / "models/qwen3-embedding-0.6b"
        finally:
            encoder.close()

    monkeypatch.setattr("agents.retail_runtime._build_retail_runtime", capture)
    build_retail_runtime(config)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux RSS/PSS sampling")
def test_linux_memory_peak_with_optional_smaps(monkeypatch):
    from pathlib import Path
    from io import StringIO
    from mcp_tools.qwen_reranker import memory_peak

    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: StringIO("Rss: 2048 kB\nPss: 1024 kB\n"))
    stats = memory_peak()
    assert stats["rss_mib"] == 2
    assert stats["pss_mib"] == 1
    assert stats["rss_peak_mib"] > 0

    def unavailable(*args, **kwargs):
        raise PermissionError("optional smaps unavailable")

    monkeypatch.setattr(Path, "open", unavailable)
    assert set(memory_peak()) == {"rss_peak_mib"}


def test_reranker_runtime_config_defaults_and_env_validation(monkeypatch):
    from mcp_tools.qwen_reranker import (
        ALLOWED_DTYPES,
        compute_identity,
        longest_common_prefix_length,
        resolve_runtime_config,
    )

    for key in ("RETAIL_QWEN_DTYPE", "RETAIL_QWEN_THREADS", "RETAIL_QWEN_BATCH_SIZE", "RETAIL_QWEN_PREFIX_KV"):
        monkeypatch.delenv(key, raising=False)
    default_cfg = resolve_runtime_config()
    assert default_cfg["dtype"] == "float32"
    assert default_cfg["attn"] == "sdpa"
    assert default_cfg["batch_size"] == 8
    assert default_cfg["prefix_kv"] is True
    assert 1 <= default_cfg["threads"] <= 16
    assert ALLOWED_DTYPES == ("float32", "bfloat16")

    custom = resolve_runtime_config({
        "RETAIL_QWEN_DTYPE": "bfloat16",
        "RETAIL_QWEN_THREADS": "6",
        "RETAIL_QWEN_BATCH_SIZE": "4",
        "RETAIL_QWEN_PREFIX_KV": "false",
    })
    assert custom == {"dtype": "bfloat16", "attn": "sdpa", "threads": 6, "batch_size": 4, "prefix_kv": False}
    assert compute_identity(custom) != compute_identity(default_cfg)

    with pytest.raises(ValueError, match="RETAIL_QWEN_DTYPE"):
        resolve_runtime_config({"RETAIL_QWEN_DTYPE": "int8"})
    with pytest.raises(ValueError, match="RETAIL_QWEN_THREADS"):
        resolve_runtime_config({"RETAIL_QWEN_THREADS": "0"})
    with pytest.raises(ValueError, match="RETAIL_QWEN_THREADS"):
        resolve_runtime_config({"RETAIL_QWEN_THREADS": "abc"})
    with pytest.raises(ValueError, match="RETAIL_QWEN_BATCH_SIZE"):
        resolve_runtime_config({"RETAIL_QWEN_BATCH_SIZE": "99"})
    with pytest.raises(ValueError, match="RETAIL_QWEN_PREFIX_KV"):
        resolve_runtime_config({"RETAIL_QWEN_PREFIX_KV": "maybe"})

    # Longest common token prefix stops at least 1 token before shortest sequence end
    assert longest_common_prefix_length([[1, 2, 3, 4], [1, 2, 3, 9, 10]]) == 3
    assert longest_common_prefix_length([[1, 2, 3], [1, 2, 3]]) == 2
    assert longest_common_prefix_length([[1, 2, 3]]) == 0
    assert longest_common_prefix_length([]) == 0
