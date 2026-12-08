"""三层对话记忆。

工作记忆使用 Redis，情景记忆和用户画像使用 ChromaDB。压缩原子保留
最新消息并登记待写的情景记忆，后续会话活动负责重试 Chroma 持久化。
"""
import asyncio
import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4
from weakref import WeakValueDictionary

import chromadb
import redis.asyncio as redis
from anthropic import AsyncAnthropic
from chromadb.errors import (
    InvalidArgumentError,
    InvalidCollectionException,
    InvalidDimensionException,
    NotFoundError,
    UniqueConstraintError,
)
from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

from redis.exceptions import RedisError

from core.llm_utils import extract_text_content
from evaluation.retail_budget import BudgetExceeded, TurnRequestLimitExceeded
from memory.profile_validation import InvalidProfile, parse_profile, serialize_profile
from memory.redis_protocol import (
    APPEND,
    COMPRESS,
    MAX_PENDING_EPISODES,
    MEMORY_TTL_SECONDS,
    RECENT_AFTER_COMPRESSION,
)

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_EMBEDDING_CACHE = _PROJECT_ROOT / "data" / "chroma_cache"


class _MemoryEmbeddingFunction(ONNXMiniLM_L6_V2):
    """把 ONNX 模型缓存放在项目内，而不是用户目录。"""

    DOWNLOAD_PATH = (
        Path(
            os.getenv("CHROMA_EMBEDDING_CACHE") or str(_DEFAULT_EMBEDDING_CACHE)
        )
        .expanduser()
        .resolve()
        / "onnx_models"
        / ONNXMiniLM_L6_V2.MODEL_NAME
    )


class MsgRole(Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


@dataclass
class Message:
    role: MsgRole
    content: str
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryContext:
    """单次请求传给 Agent 的记忆数据。"""

    recent_messages: List[Message]
    relevant_history: List[str]
    user_profile: Dict[str, Any]
    summary: str

    @staticmethod
    def _clean(text: str) -> str:
        """构造 prompt 前移除代理项字符。"""
        return text.encode("utf-8", errors="ignore").decode("utf-8")

    def to_prompt_text(self, *, deduplicate: bool = False) -> str:
        """把记忆上下文格式化为 prompt 文本。"""
        parts = []
        if self.summary:
            parts.append(f"[会话摘要]\n{self._clean(self.summary)}")
        history = self.relevant_history
        if deduplicate:
            seen = {self._clean(self.summary).strip()}
            seen.update(self._clean(message.content).strip() for message in self.recent_messages[-8:])
            history = [episode for episode in history if self._clean(episode).strip() not in seen]
        if history:
            parts.append(
                "[相关历史]\n"
                + "\n".join(f"- {self._clean(h)}" for h in history[:3])
            )
        if self.user_profile:
            parts.append(
                f"[用户画像]\n{json.dumps(self.user_profile, ensure_ascii=True)}"
            )
        if self.recent_messages:
            parts.append("[最近对话]")
            for message in self.recent_messages[-8:]:
                parts.append(f"{message.role.value}: {self._clean(message.content)}")
        return "\n\n".join(parts)


class _ProfileReadError(RuntimeError):
    """Chroma did not return an authoritative profile result."""


@dataclass(frozen=True)
class _StoredProfile:
    data: Dict[str, Any]
    write_id: Optional[str]


class MemoryManager:
    """Redis 工作记忆，加上 ChromaDB 情景记忆与用户画像。"""

    WORKING_MAX = 20
    COMPRESS_AT = 15
    HISTORY_TOP_K = 5
    SUMMARY_MAX_CHARS = 800

    def __init__(
        self,
        redis_url: str = "redis://localhost:6379/0",
        chroma_host: str = "localhost",
        chroma_port: int = 8000,
        chroma_path: str = "./data/chroma",
        api_key: str = "",
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        client: Optional[AsyncAnthropic] = None,
        key_prefix: str = "",
        collection_suffix: str = "",
        cross_conv_history: bool = True,
        profile_enabled: bool = True,
        require_server: bool = False,
    ):
        if not model:
            raise ValueError("model is required")

        kwargs: Dict[str, Any] = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        # 零售模式注入受预算保护的客户端；旧调用保持原构造行为。
        self._client = client or AsyncAnthropic(**kwargs)
        self._model = model
        self._key_prefix = self._validate_identity(key_prefix)
        self._collection_suffix = self._validate_identity(collection_suffix)
        self._cross_conv_history = bool(cross_conv_history)
        self._profile_enabled = bool(profile_enabled)
        # Single writer runtime per namespace. Idle user locks are reclaimed.
        self._profile_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._uncertain_profile_writes: dict[str, str] = {}

        self._redis = redis.from_url(redis_url, decode_responses=True)

        self._use_server = False
        try:
            chroma = chromadb.HttpClient(
                host=chroma_host,
                port=chroma_port,
                settings=chromadb.Settings(anonymized_telemetry=False),
            )
            chroma.heartbeat()
            self._use_server = True
            logger.info(f"ChromaDB 已连接: {chroma_host}:{chroma_port}")
        except Exception:
            if require_server:
                raise
            logger.info(f"ChromaDB 服务不可用，使用本地嵌入式模式: {chroma_path}")
            chroma = chromadb.PersistentClient(
                path=chroma_path,
                settings=chromadb.Settings(anonymized_telemetry=False),
            )

        target = ["http", chroma_host, chroma_port] if self._use_server else [
            "persistent", str(Path(chroma_path).resolve())
        ]
        self._episode_target = json.dumps(target, separators=(",", ":"))
        namespace = self._identity()
        collection_id = hashlib.sha256(namespace.encode("ascii")).hexdigest()[:48]
        embedding_function = _MemoryEmbeddingFunction()
        self._episodic = self._open_collection(chroma, f"memory-v2-e-{collection_id}", namespace, embedding_function)
        self._profile = self._open_collection(chroma, f"memory-v2-p-{collection_id}", namespace, embedding_function)

    @staticmethod
    def _open_collection(chroma, name, namespace, embedding_function):
        try:
            collection = chroma.get_collection(name, embedding_function=embedding_function)
        except (InvalidCollectionException, NotFoundError):
            try:
                collection = chroma.create_collection(
                    name, metadata={"memory_namespace": namespace}, embedding_function=embedding_function,
                )
            except UniqueConstraintError:
                collection = chroma.get_collection(name, embedding_function=embedding_function)
        if (collection.metadata or {}).get("memory_namespace") != namespace:
            raise RuntimeError("Chroma memory namespace mismatch")
        return collection

    async def add_message(
        self,
        user_id: str,
        conv_id: str,
        role: MsgRole,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
        *,
        compact: bool = True,
    ) -> None:
        """Append and advance the session version atomically."""
        session_key = self._session_key(user_id, conv_id)
        payload = json.dumps({
            "role": role.value,
            "content": self._safe_text(content),
            "ts": datetime.now().isoformat(),
            "metadata": {
                self._safe_text(key): self._safe_metadata_value(value)
                for key, value in (metadata or {}).items()
            },
        })
        count = await self._redis.eval(
            APPEND, 2, f"{session_key}:wm", f"{session_key}:version",
            payload, uuid4().hex, MEMORY_TTL_SECONDS,
        )
        # Retry existing entries before compression so a recovered Chroma frees capacity.
        await self._flush_episodic(session_key)
        if compact and count >= self.COMPRESS_AT:
            await self._compress(user_id, conv_id, session_key)

    async def update_profile(self, user_id: str, conv_id: str, *, profile_user_id: Optional[str] = None) -> None:
        """Serialize read, extraction and persistence for this user."""
        if not self._profile_enabled:
            return
        user_id = self._validate_identity(user_id)
        profile_id = user_id if profile_user_id is None else self._validate_identity(profile_user_id)
        lock = self._profile_locks.setdefault(profile_id, asyncio.Lock())
        async with lock:
            try:
                messages = await self._get_working_memory(user_id, conv_id)
                if not messages:
                    return
                current = await self._read_profile(profile_id)
                pending = self._uncertain_profile_writes.get(profile_id)
                if pending:
                    if current is None or current.write_id != pending:
                        logger.warning("Profile update deferred while an earlier write is unconfirmed")
                        return
                    self._uncertain_profile_writes.pop(profile_id)

                text = self._safe_text(
                    "\n".join(f"{message.role.value}: {message.content}" for message in messages[-10:])
                )
                profile_ctx = json.dumps(current.data if current else {}, ensure_ascii=False)
                prompt = f"""从以下对话和已有用户画像中提炼或更新用户偏好和关键实体，返回 JSON。
对话:
{text}

已有画像:
{profile_ctx}

返回格式: {{"preferences": ["..."], "entities": {{"产品": [], "问题类型": []}}}}"""
                prompt = self._safe_text(prompt)
                response = await self._client.messages.create(
                    model=self._model,
                    max_tokens=2048,
                    temperature=0.0,
                    messages=[{"role": "user", "content": prompt}],
                )
                profile = parse_profile(extract_text_content(response.content))
                document = serialize_profile(profile)
                await self._finish_profile_write(profile_id, conv_id, document)
            except (BudgetExceeded, TurnRequestLimitExceeded):
                raise
            except _ProfileReadError as ex:
                logger.warning("Profile update skipped after read failure: %s", ex)
            except InvalidProfile as ex:
                logger.warning("Profile update skipped because the document is invalid: %s", ex)
            except Exception as ex:
                logger.warning("Profile update failed: %s", ex)

    async def _finish_profile_write(self, user_id: str, conv_id: str, document: str) -> None:
        # Cancelling an await on to_thread does not cancel the synchronous write.
        # Keep the user lock until both the write and any readback have finished.
        write = asyncio.create_task(self._write_profile(user_id, conv_id, document))
        cancelled = False
        try:
            while True:
                try:
                    await asyncio.shield(write)
                    return
                except asyncio.CancelledError:
                    if write.cancelled():
                        raise
                    cancelled = True
        finally:
            if cancelled:
                raise asyncio.CancelledError

    async def _write_profile(self, user_id: str, conv_id: str, document: str) -> None:
        write_id = uuid4().hex
        try:
            await asyncio.to_thread(
                self._profile.upsert,
                ids=[self._profile_doc_id(user_id)],
                documents=[document],
                metadatas=[{
                    "user_id": user_id,
                    "conv_id": conv_id,
                    "updated_at": datetime.now().isoformat(),
                    "profile_write_id": write_id,
                }],
            )
        except (InvalidArgumentError, InvalidCollectionException, InvalidDimensionException, NotFoundError) as ex:
            logger.warning("Chroma rejected the profile write: %s", ex)
        except Exception as ex:
            self._uncertain_profile_writes[user_id] = write_id
            try:
                stored = await self._read_profile(user_id)
            except (_ProfileReadError, InvalidProfile):
                stored = None
            if stored is not None and stored.write_id == write_id:
                self._uncertain_profile_writes.pop(user_id)
                logger.info("Profile write %s confirmed by readback after an error", write_id)
            else:
                logger.warning("Profile write %s is unconfirmed. Updates to this user are paused: %s", write_id, ex)

    async def get_context(
        self,
        user_id: str,
        conv_id: str,
        query: str = "",
        *,
        recall_episodic: bool = True,
        include_profile: bool = True,
        profile_user_id: Optional[str] = None,
    ) -> MemoryContext:
        """构造一次 Agent 请求使用的记忆上下文。"""
        session_key = self._session_key(user_id, conv_id)
        query = self._safe_text(query)
        raws, summary, _ = await self._snapshot(session_key, self.WORKING_MAX - 1)
        recent = self._decode_messages(raws)
        await self._flush_episodic(session_key)
        history = await self._search_episodic(
            user_id,
            conv_id,
            query or (recent[-1].content if recent else ""),
        ) if recall_episodic else []
        profile = (
            await self._get_profile(user_id if profile_user_id is None else profile_user_id)
            if include_profile and getattr(self, "_profile_enabled", True)
            else {}
        )

        return MemoryContext(
            recent_messages=recent,
            relevant_history=history,
            user_profile=profile,
            summary=summary,
        )

    async def _snapshot(self, session_key: str, end: int = -1) -> tuple[list[str], str, Optional[str]]:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.lrange(f"{session_key}:wm", 0, end)
            pipe.get(f"{session_key}:summary")
            pipe.get(f"{session_key}:version")
            raws, summary, version = await pipe.execute()
        return raws, summary or "", version

    async def _compress(self, user_id: str, conv_id: str, session_key: str) -> None:
        """Summarize outside Redis and commit only if the snapshot is still current."""
        raws, old_summary, version = await self._snapshot(session_key)
        if not version or len(raws) < self.COMPRESS_AT:
            return
        outbox_key = f"{session_key}:outbox"
        if await self._redis.hlen(outbox_key) >= MAX_PENDING_EPISODES:
            logger.warning("Memory compression deferred because the outbox is full")
            return
        to_compress = self._decode_messages(raws[RECENT_AFTER_COMPRESSION:])
        text = self._safe_text(
            "\n".join(
                f"{message.role.value}: {message.content}" for message in to_compress
            )
        )
        prompt = self._safe_text(f"用 2-3 句话总结以下对话的关键信息：\n{text}")
        try:
            resp = await self._client.messages.create(
                model=self._model,
                # 中文摘要按字符计长，768 可避免长对话摘要被截断。
                max_tokens=768,
                temperature=0.0,
                messages=[{"role": "user", "content": prompt}],
            )
            summary = self._safe_text(extract_text_content(resp.content)).strip()
        except (BudgetExceeded, TurnRequestLimitExceeded):
            raise
        except Exception as ex:
            logger.warning(f"生成摘要失败，保留工作记忆: {ex}")
            return

        if not summary:
            logger.warning("生成摘要为空，保留工作记忆")
            return

        new_summary = await self._merge_summary(old_summary, summary)
        batch_id = uuid4().hex
        episode = json.dumps({
            "target": self._episode_target,
            "document": summary,
            "metadata": {
                "user_id": user_id,
                "conv_id": conv_id,
                "ts": datetime.now().isoformat(),
                "full_text": text[:500],
            },
        })
        committed = await self._redis.eval(
            COMPRESS, 4, f"{session_key}:wm", f"{session_key}:summary",
            f"{session_key}:version", outbox_key,
            version, old_summary, len(raws), new_summary, batch_id, episode,
            MEMORY_TTL_SECONDS, MAX_PENDING_EPISODES, RECENT_AFTER_COMPRESSION,
        )
        if committed == 1:
            await self._flush_episodic(session_key)
        elif committed == 0:
            logger.debug("Memory compression discarded a stale snapshot")
        else:
            logger.warning("Memory compression deferred because the outbox is full")

    async def _get_working_memory(self, user_id: str, conv_id: str) -> List[Message]:
        raws = await self._redis.lrange(self._wm_key(user_id, conv_id), 0, self.WORKING_MAX - 1)
        return self._decode_messages(raws)

    @staticmethod
    def _decode_messages(raws: list[str]) -> List[Message]:
        messages = []
        for raw in reversed(raws):
            data = json.loads(raw)
            messages.append(
                Message(
                    role=MsgRole(data["role"]),
                    content=data["content"],
                    timestamp=datetime.fromisoformat(data["ts"]),
                    metadata=data.get("metadata", {}),
                )
            )
        return messages

    async def _search_episodic(
        self,
        user_id: str,
        conv_id: str,
        query: str,
    ) -> List[str]:
        """先检索当前会话，再检索同一用户的历史记录。"""
        query_text = self._safe_text(query).strip()
        if not query_text:
            return []
        try:
            results = await self._query_episodic(
                query_text,
                n_results=self.HISTORY_TOP_K,
                where={
                    "$and": [
                        {"user_id": user_id},
                        {"conv_id": conv_id},
                    ]
                },
            )
            docs = self._extract_docs(results)
            if getattr(self, "_cross_conv_history", True) and len(docs) < self.HISTORY_TOP_K:
                fallback = await self._query_episodic(
                    query_text,
                    n_results=self.HISTORY_TOP_K,
                    where={"user_id": user_id},
                )
                docs.extend(self._extract_docs(fallback))
            return self._dedupe_texts(docs)[: self.HISTORY_TOP_K]
        except Exception as ex:
            logger.warning(f"情景记忆检索失败: {ex}")
            return []

    async def _flush_episodic(self, session_key: str) -> None:
        """Upsert committed episodes and acknowledge only the corresponding batch."""
        outbox_key = f"{session_key}:outbox"
        try:
            pending = await self._redis.hgetall(outbox_key)
        except RedisError as ex:
            logger.warning("Could not read the memory outbox: %s", ex)
            return

        for batch_id, raw in pending.items():
            try:
                episode = json.loads(raw)
                if episode["target"] != self._episode_target:
                    continue
                await asyncio.to_thread(
                    self._episodic.upsert,
                    ids=[batch_id],
                    documents=[episode["document"]],
                    metadatas=[episode["metadata"]],
                )
                await self._redis.hdel(outbox_key, batch_id)
            except Exception as ex:
                logger.warning("Memory episode remains pending: %s", ex)
                break

    async def _get_profile(self, user_id: str) -> Dict[str, Any]:
        """Read profile context without interrupting a conversation on storage errors."""
        try:
            profile = await self._read_profile(user_id)
        except _ProfileReadError as ex:
            logger.warning("Could not read profile context: %s", ex)
        except InvalidProfile as ex:
            logger.warning("Ignoring damaged stored profile: %s", ex)
        else:
            return profile.data if profile else {}
        return {}

    async def _read_profile(self, user_id: str) -> Optional[_StoredProfile]:
        doc_id = self._profile_doc_id(user_id)
        try:
            result = await asyncio.to_thread(
                self._profile.get, ids=[doc_id], include=["documents", "metadatas"],
            )
        except Exception as ex:
            raise _ProfileReadError(str(ex)) from ex
        if not isinstance(result, dict):
            raise InvalidProfile("invalid profile response")
        ids, docs, metadata = (result.get(key) for key in ("ids", "documents", "metadatas"))
        if ids == docs == metadata == []:
            return None
        if (ids != [doc_id] or not isinstance(docs, list) or len(docs) != 1
                or not isinstance(metadata, list) or len(metadata) != 1):
            raise InvalidProfile("incomplete profile record")
        if metadata[0] is not None and not isinstance(metadata[0], dict):
            raise InvalidProfile("invalid profile metadata")
        write_id = (metadata[0] or {}).get("profile_write_id")
        if write_id is not None and not isinstance(write_id, str):
            raise InvalidProfile("invalid profile write ID")
        return _StoredProfile(parse_profile(docs[0]), write_id)

    async def close(self) -> None:
        """关闭异步 Redis 连接。"""
        await self._redis.aclose()

    @staticmethod
    def _validate_identity(value: str) -> str:
        if not isinstance(value, str):
            raise TypeError("Memory identities must be strings")
        if "\x00" in value:
            raise ValueError("Memory identities cannot contain NUL")
        value.encode("utf-8")
        return value

    def _identity(self, *parts: str) -> str:
        # Empty strings are literal identities. Preserve Unicode code points exactly.
        return json.dumps(
            [getattr(self, "_key_prefix", ""), getattr(self, "_collection_suffix", ""),
             *(self._validate_identity(part) for part in parts)],
            ensure_ascii=True,
            separators=(",", ":"),
        )

    def _session_key(self, user_id: str, conv_id: str) -> str:
        return f"memory:v2:session:{self._identity(user_id, conv_id)}"

    def _wm_key(self, user_id: str, conv_id: str) -> str:
        return f"{self._session_key(user_id, conv_id)}:wm"

    def _profile_doc_id(self, user_id: str) -> str:
        return f"memory:v2:profile:{self._identity(user_id)}"

    @staticmethod
    def _safe_text(value: Any) -> str:
        """把值转换为 Redis 和 ChromaDB 可接受的纯 UTF-8 文本。"""
        if value is None:
            return ""
        if not isinstance(value, str):
            value = str(value)
        return value.encode("utf-8", errors="ignore").decode("utf-8")

    @classmethod
    def _safe_metadata_value(cls, value: Any) -> Any:
        """递归清理元数据中的字符串。"""
        if isinstance(value, str):
            return cls._safe_text(value)
        if isinstance(value, dict):
            return {
                cls._safe_text(key): cls._safe_metadata_value(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [cls._safe_metadata_value(item) for item in value]
        return value

    async def _query_episodic(
        self,
        query_text: str,
        n_results: int,
        where: Dict[str, Any],
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(
            self._episodic.query,
            query_texts=[query_text],
            n_results=n_results,
            where=where,
        )

    @staticmethod
    def _extract_docs(results: Dict[str, Any]) -> List[str]:
        docs = results.get("documents") or []
        if not docs:
            return []
        first = docs[0] if isinstance(docs[0], list) else docs
        return [doc for doc in first if isinstance(doc, str) and doc.strip()]

    @staticmethod
    def _dedupe_texts(values: List[str]) -> List[str]:
        seen = set()
        deduped: List[str] = []
        for value in values:
            text = value.strip()
            if not text or text in seen:
                continue
            seen.add(text)
            deduped.append(text)
        return deduped

    async def _merge_summary(self, old_summary: str, new_summary: str) -> str:
        old_summary = self._safe_text(old_summary).strip()
        new_summary = self._safe_text(new_summary).strip()
        if not old_summary:
            return new_summary[: self.SUMMARY_MAX_CHARS]
        if not new_summary:
            return old_summary[: self.SUMMARY_MAX_CHARS]

        prompt = self._safe_text(
            f"""你是对话摘要器。请把下面两段摘要合并为一段不超过 {self.SUMMARY_MAX_CHARS} 个中文字符的摘要。
保留：用户偏好、关键实体、待办事项、约束条件、未解决问题。
只输出摘要正文，不要编号，不要解释。

旧摘要:
{old_summary}

新增摘要:
{new_summary}
"""
        )
        try:
            resp = await self._client.messages.create(
                model=self._model,
                # 摘要合并可能包含较多上下文，1024 可稳定输出完整摘要。
                max_tokens=1024,
                temperature=0.0,
                messages=[{"role": "user", "content": prompt}],
            )
            merged = self._safe_text(extract_text_content(resp.content)).strip()
            if merged:
                return merged[: self.SUMMARY_MAX_CHARS]
        except (BudgetExceeded, TurnRequestLimitExceeded):
            raise
        except Exception as ex:
            logger.warning(f"合并摘要失败，回退为截断拼接: {ex}")

        merged = self._safe_text(f"{old_summary}\n{new_summary}").strip()
        return merged[-self.SUMMARY_MAX_CHARS :]
