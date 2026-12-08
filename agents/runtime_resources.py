"""应用持有的 Full 公共资源。会话只借用索引及推理 Worker。"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from agents.runtime_profiles import ProfileError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublicKnowledge:
    encoder: Any
    reranker: Any
    index: Any


class PublicRetailResources:
    """串行提交资源初始化，应用退出时释放已经成功构造的资源。"""

    def __init__(self):
        self._lock = Lock()
        self._workers = {}
        self._indexes = {}
        self._warmed_rankers = set()
        self._closed = False

    async def acquire(self, config) -> PublicKnowledge:
        return await asyncio.to_thread(self._acquire, config)

    def _acquire(self, config) -> PublicKnowledge:
        from agents import retail_runtime as runtime
        from memory.conversation_memory import _MemoryEmbeddingFunction
        from mcp_tools import qwen_embedding, qwen_reranker

        with self._lock:
            if self._closed:
                raise ProfileError("Full 公共资源已关闭。")
            models = (config.qwen_model_dir or runtime._PROJECT_ROOT / "data/models").resolve()
            encoder, reranker = runtime.QwenEmbeddingFunction, runtime.QwenReranker
            embedding_path = models / "qwen3-embedding-0.6b"
            ranking_path = models / "qwen3-reranker-0.6b"
            python = config.qwen_python or runtime._PROJECT_ROOT / "data/embedding-env/bin/python"
            if not config.chroma_host or config.chroma_port <= 0:
                raise ProfileError("Full 需要可用的 HTTP Chroma 服务。")
            # 保留 venv 入口路径。真实文件路径单独加入资源身份。
            python = python.absolute()
            if not python.is_file() or not os.access(python, os.X_OK):
                raise ProfileError("Full 缺少可执行的 Qwen 环境。请配置 RETAIL_QWEN_PYTHON。")
            namespace = ("http", config.chroma_host, config.chroma_port, config.support_collection)
            embedding_key = (encoder.identity, python, python.resolve(), embedding_path.resolve())
            ranking_key = (reranker.identity, python, python.resolve(), ranking_path.resolve())
            try:
                material = runtime._knowledge_material(config, True)
            except Exception as ex:
                raise ProfileError("Full 的公开 Knowledge V2 语料未通过校验。") from ex
            key = (namespace, embedding_key, ranking_key, material[1], config.retrieval_mode)
            cached = self._indexes.get(key)
            adaptive = config.retrieval_strategy == "adaptive"
            if cached is not None:
                if not adaptive and ranking_key not in self._warmed_rankers:
                    cached.reranker.score("模型预热", [{"content": "政策帮助"}])
                    self._warmed_rankers.add(ranking_key)
                return cached

            cache = Path(_MemoryEmbeddingFunction.DOWNLOAD_PATH) / "onnx"
            required = ("config.json", "model.onnx", "special_tokens_map.json",
                        "tokenizer_config.json", "tokenizer.json", "vocab.txt")
            if not all((cache / name).is_file() for name in required):
                raise ProfileError("Full 缺少本地 Memory MiniLM 缓存，请配置 CHROMA_EMBEDDING_CACHE。")

            staged = {}
            index = None
            try:
                if embedding_key not in self._workers:
                    qwen_embedding.verify_model(embedding_path)
                    staged[embedding_key] = encoder(python=python, model_path=embedding_path)
                    staged[embedding_key](["模型预热"])
                if ranking_key not in self._workers:
                    staged[ranking_key] = reranker(python=python, model_path=ranking_path)
                embedding = self._workers.get(embedding_key) or staged[embedding_key]
                ranking = self._workers.get(ranking_key) or staged[ranking_key]
                if not adaptive and ranking_key not in self._warmed_rankers:
                    qwen_reranker.verify_model(ranking_path)
                    ranking.score("模型预热", [{"content": "政策帮助"}])
            except Exception as ex:
                self._close_all(staged.values())
                raise ProfileError("Full 的 Qwen Worker 启动失败。请检查已锁定的本地权重及运行环境。") from ex
            try:
                index = runtime._prepare_knowledge(config, embedding, True, material, shared=True)
            except Exception as ex:
                self._close_all(staged.values())
                raise ProfileError("Full 公共索引初始化失败。请检查 Chroma 服务及固定语料和集合身份。") from ex

            acquired = PublicKnowledge(embedding, ranking, index)
            self._workers.update(staged)
            if not adaptive:
                self._warmed_rankers.add(ranking_key)
            self._indexes[key] = acquired
            return acquired

    @staticmethod
    def _close_all(resources) -> None:
        for resource in resources:
            try:
                resource.close()
            except Exception:
                logger.exception("关闭 Full 公共资源失败")

    async def close(self) -> None:
        await asyncio.to_thread(self._close)

    def _close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._close_all(item.index for item in self._indexes.values())
            self._close_all(self._workers.values())
            self._indexes.clear()
            self._warmed_rankers.clear()
            self._workers.clear()
