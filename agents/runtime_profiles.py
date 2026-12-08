"""产品能力的解析入口。评测继续使用各自的显式 RetailRuntimeConfig。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

from mcp_tools.retail_knowledge_v2 import CORPUS_ID


class ProfileError(RuntimeError):
    """可安全返回到 Web 的配置错误。"""


def load_product_env(path) -> None:
    load_dotenv(path, override=False)
    # 保留 Web 既有的 SDK 凭据来源约束。
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)


@dataclass(frozen=True)
class ProductProfile:
    name: str
    agent_mode: str
    language: str
    task_facts: bool
    profile_enabled: bool
    semantic_routing: bool
    retrieval_strategy: str = "relevance"
    task_facts_mode: str = "per_turn"

    @property
    def full(self) -> bool:
        return self.name == "full"

    def runtime_options(self) -> dict:
        return {
            "agent_mode": self.agent_mode, "language": self.language,
            "workflow_mode": "langgraph", "context_mode": "compiled", "skill_mode": "on_demand",
            "request_plan": True, "publish_revision": True,
            "enable_memory": self.full, "enable_knowledge": self.full, "support_enabled": self.full,
            "knowledge_corpus": CORPUS_ID if self.full else "",
            "embedding_model": "qwen", "retrieval_mode": "hybrid",
            "reranker_model": "qwen", "retrieval_strategy": self.retrieval_strategy,
            "task_facts": self.task_facts, "task_facts_mode": self.task_facts_mode,
            "profile_enabled": self.profile_enabled,
            "semantic_routing": self.semantic_routing,
        }


_BOOL = {"1": True, "true": True, "yes": True, "on": True,
         "0": False, "false": False, "no": False, "off": False}


def _text(key: str) -> str:
    return os.getenv(key, "").strip().lower()


def _flag(key: str) -> bool | None:
    value = _text(key)
    if value and value not in _BOOL:
        raise ProfileError(f"{key} 应设置为 true 或 false。")
    return _BOOL.get(value)


def task_facts_setting() -> tuple[bool, str]:
    value = _text("RETAIL_TASK_FACTS")
    if value == "event_driven":
        return True, value
    if value == "per_turn":
        return True, value
    return bool(_flag("RETAIL_TASK_FACTS")), "per_turn"


def resolve_product_profile(
    *, name: str | None = None, agent_mode: str | None = None, language: str | None = None
) -> ProductProfile:
    name = name if name is not None else _text("RETAIL_RUNTIME_PROFILE") or "lite"
    agent_mode = agent_mode if agent_mode is not None else _text("RETAIL_AGENT_MODE") or "multi"
    language = language if language is not None else _text("RETAIL_LANGUAGE") or "zh"
    if name not in {"lite", "full"}:
        raise ProfileError("RETAIL_RUNTIME_PROFILE 应设置为 lite 或 full。")
    if agent_mode not in {"multi", "single"}:
        raise ProfileError("RETAIL_AGENT_MODE 应设置为 multi 或 single。")
    if language not in {"zh", "en"}:
        raise ProfileError("RETAIL_LANGUAGE 应设置为 zh 或 en。")
    if name == "full" and language != "zh":
        raise ProfileError("Full 使用中文 Knowledge V2，请选择中文。英文会话可用 Lite。")

    retrieval = _text("RETAIL_RETRIEVAL_STRATEGY") if name == "full" else ""
    if retrieval not in {"", "relevance", "adaptive"}:
        raise ProfileError("Full RETAIL_RETRIEVAL_STRATEGY 只支持 relevance 或 adaptive。")
    task_facts, task_facts_mode = task_facts_setting()
    profile = ProductProfile(
        name, agent_mode, language,
        task_facts, bool(_flag("RETAIL_PROFILE_ENABLED")),
        bool(_flag("RETAIL_SEMANTIC_ROUTING")), retrieval or "relevance", task_facts_mode,
    )
    required_flags = {
        "RETAIL_REQUEST_PLAN": True,
        "RETAIL_PUBLISH_REVISION": True,
        "RETAIL_ENABLE_MEMORY": profile.full,
        "RETAIL_ENABLE_KNOWLEDGE": profile.full,
        "RETAIL_SUPPORT_ENABLED": profile.full,
    }
    required_values = {
        "RETAIL_WORKFLOW_MODE": "langgraph",
        "RETAIL_CONTEXT_MODE": "compiled",
        "RETAIL_SKILL_MODE": "on_demand",
    }
    if profile.full:
        required_values.update(
            RETAIL_KNOWLEDGE_CORPUS=CORPUS_ID,
            RETAIL_EMBEDDING_MODEL="qwen", RETAIL_RETRIEVAL_MODE="hybrid",
            RETAIL_RERANKER_MODEL="qwen", RETAIL_RETRIEVAL_STRATEGY=profile.retrieval_strategy,
        )
    conflicts = [key for key, wanted in required_flags.items()
                 if (value := _flag(key)) is not None and value != wanted]
    conflicts.extend(key for key, wanted in required_values.items() if _text(key) not in {"", wanted})
    if conflicts:
        raise ProfileError(
            f"{profile.name.upper()} 与旧配置 {', '.join(conflicts)} 冲突。"
            "请删除冲突项，由 RETAIL_RUNTIME_PROFILE 决定固定能力。"
        )
    if profile.profile_enabled and not profile.full:
        raise ProfileError("RETAIL_PROFILE_ENABLED 需要 Full Memory。")
    if profile.semantic_routing and (not profile.full or profile.agent_mode != "multi"):
        raise ProfileError("RETAIL_SEMANTIC_ROUTING 需要中文 Full Multi Agent。")
    return profile
