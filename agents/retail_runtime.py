"""零售模式的运行时装配。

API 与 CLI 共用同一条装配路径：固定公开种子、独立 SQLite、隔离的记忆键与
Chroma 集合、仅含冻结证据的知识集合、受预算账本约束的客户端，以及按需
协作的零售角色。旧客服模式不经过本模块。
"""
from __future__ import annotations

from mcp_tools import retail_market as market
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from anyio import CancelScope

from agents.agent_orchestrator import AgentOrchestrator, ResponseComposer
from agents.retail_agent import RetailAgent, RetailService
from agents.retail_multi_agent import (
    RetailBillingAgent,
    RetailEscalationAgent,
    RetailGeneralAgent,
    RetailMultiAgent,
    RetailTechnicalAgent,
)
from agents.retail_tools import (
    retail_knowledge_tool,
    retail_tool_scope,
    retail_tools,
    retail_v2_knowledge_tool,
)
from core.intent_recognizer import IntentRecognizer
from evaluation.retail_ledger import (
    BudgetedClient,
    RetailLedger,
    build_budgeted_client,
)
from mcp_tools.knowledge_base import KnowledgeBase
from mcp_tools.model_knowledge import CORPUS_ID as MODEL_CORPUS_ID, corpus as load_model_corpus
from mcp_tools.qwen_embedding import QwenEmbeddingFunction
from mcp_tools.qwen_reranker import QwenReranker
from mcp_tools.retail_client import RetailMCPClient
from mcp_tools.retail_store import RetailStore
from mcp_tools.tool_manager import MCPToolManager, Tool
from memory.conversation_memory import MemoryManager

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_POLICY_SHA256 = (
    "2c9652afbce57d6e087768d37cda64d31c53d50b3e3225cfdb791bac66466467"
)
EXPECTED_KNOWLEDGE_SHA256 = (
    "e7360f9d22531ed836da12fe34d90c971a9300a3ed943031d75f8f6dc3b734c0"
)
EXPECTED_KNOWLEDGE_SEGMENTS = 29
DEFAULT_SUPPORT_COLLECTION = "retail_cn_k2_v1"
RETRIEVAL_TOP_K = 5

_COLLECTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,61}[A-Za-z0-9]$")


def validate_retail_mode() -> None:
    """在正式入口识别仍指向已退出业务模式的历史配置。"""
    raw = os.getenv("RETAIL_MODE", "").strip().lower()
    if raw and raw not in {"1", "true", "yes", "on"}:
        raise RuntimeError(
            f"RETAIL_MODE={raw!r} 无效。旧通用客服模式已退出，请删除 RETAIL_MODE "
            "或设为 true。零售单 Agent 使用 RETAIL_AGENT_MODE=single。"
        )


def _env_text(name: str, default: str = "") -> str:
    raw = os.getenv(name, "")
    return raw.strip() if raw.strip() else default


def _redis_url() -> str:
    configured = _env_text("REDIS_URL")
    if configured:
        return configured
    from dotenv import dotenv_values

    # Keep the original local demo default in its tracked configuration example.
    example = dotenv_values(_PROJECT_ROOT / ".env.example", interpolate=False)
    return example.get("REDIS_URL") or ""


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name, "").strip()
    path = Path(raw).expanduser() if raw else default
    return path.resolve()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_positive_float(name: str) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        raise RuntimeError(
            f"未配置 {name}。真实运行前必须核对当前官方模型价格并显式写入；"
            "无法核实时不要启动付费运行。"
        )
    try:
        value = float(raw)
    except ValueError as ex:
        raise RuntimeError(f"{name} 不是有效数字: {raw!r}") from ex
    if value <= 0:
        raise RuntimeError(f"{name} 必须大于 0")
    return value


def _env_positive_seconds(name: str, default: float) -> float:
    """MCP 超时必须有限且为正数。"""
    raw = _env_text(name, str(default))
    try:
        value = float(raw)
    except ValueError as ex:
        raise RuntimeError(f"{name} 不是有效数字: {raw!r}") from ex
    if value <= 0:
        raise RuntimeError(f"{name} 必须大于 0")
    return value


def _env_optional_path(name: str, *, follow_symlinks: bool = True) -> Optional[Path]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path.resolve() if follow_symlinks else path.absolute()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_collection_name(name: str, env_name: str) -> str:
    value = str(name or "").strip()
    if not _COLLECTION_RE.match(value):
        raise RuntimeError(
            f"{env_name} 不是合法的 Chroma 集合名: {value!r}；"
            "只允许字母、数字、点、下划线、短横线，长度 3-63。"
        )
    return value


def _memory_suffix(name: str) -> str:
    """把外部配置压成 Chroma 集合可用的后缀。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(name or "").strip())
    cleaned = re.sub(r"^[^A-Za-z0-9]+", "_", cleaned)
    return cleaned or "_retail"


def _load_knowledge(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except json.JSONDecodeError as ex:
                raise RuntimeError(
                    f"知识文件第 {line_number} 行不是合法 JSON: {ex}"
                ) from ex
            if not isinstance(row, dict):
                raise RuntimeError(f"知识文件第 {line_number} 行必须是对象")
            rows.append(row)
    if len(rows) != EXPECTED_KNOWLEDGE_SEGMENTS:
        raise RuntimeError(
            "冻结知识片段数量不符: "
            f"{len(rows)} != {EXPECTED_KNOWLEDGE_SEGMENTS}"
        )
    return rows


def _register_knowledge_tool(
    tool_manager: MCPToolManager,
    knowledge_base: KnowledgeBase,
) -> None:
    """注册零售使用的唯一检索入口，沿用既有改写与重排链路。"""

    def knowledge_fallback(
        params: Dict[str, Any],
        context: Optional[Dict[str, Any]],
        error: str,
    ) -> List[Dict[str, Any]]:
        query = params.get("query", "")
        return [
            {
                "title": "知识库降级结果",
                "content": (
                    f"知识库暂时不可用，未能完成对“{query}”的语义检索。"
                    "请说明无法核实该政策，并建议用户稍后重试。"
                ),
                "score": 0.0,
                "fallback": True,
                "error": error,
            }
        ]

    tool_manager.register(
        Tool(
            name="knowledge_search",
            description="检索冻结零售知识集合",
            handler=knowledge_base.search_handler,
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "top_k": {"type": "integer"},
                },
                "required": ["query"],
            },
            cache_ttl=0.0,
            supports_rerank=True,
            fallback=knowledge_fallback,
        )
    )


# 专门负责读取环境变量和保存配置
@dataclass(frozen=True)
class RetailRuntimeConfig:
    db_path: Path
    seed_path: Path
    policy_path: Path
    knowledge_path: Path
    knowledge_collection: str
    ledger_path: Path
    event_log_path: Path
    budget_cny: float
    input_price_cny_per_mtok: float
    output_price_cny_per_mtok: float
    model: str
    base_url: str
    redis_url: str
    chroma_host: str
    chroma_port: int
    chroma_path: Path
    case_id: str
    run_id: str
    profile_enabled: bool
    memory_key_prefix: str
    memory_collection_suffix: str
    max_tokens: int
    max_message_chars: int
    max_context_chars: int
    mcp_timeout_seconds: float
    mcp_stderr_log: Optional[Path]
    # 正式英文对照关闭旧中文记忆与 RAG，保证两组可见信息一致。
    agent_mode: str = "multi"
    enable_memory: bool = True
    enable_knowledge: bool = True
    language: str = "zh"
    support_enabled: bool = False
    support_collection: str = DEFAULT_SUPPORT_COLLECTION
    embedding_model: str = "qwen"
    retrieval_mode: str = "hybrid"
    reranker_model: str = "qwen"
    retrieval_strategy: str = "relevance"
    workflow_mode: str = "langgraph"
    checkpoint_path: Optional[Path] = None
    existing_web_bundle: Any = None
    postgres: Any = field(default=None, repr=False)
    # 评测按供应商缓存分价结算；生产默认沿用统一单价上界。
    ledger_settlement_policy: str = "legacy"
    # 供应商思考模式：disabled 时所有阶段请求统一关闭，空值沿用供应商默认。
    model_thinking: str = ""
    # compiled：完整消息日志＋上下文编排；window：旧两轮可见窗口（消融对照）。
    context_mode: str = "compiled"
    context_budget_tokens: int = 32000
    # on_demand：政策动作章节拆为按需加载的 Skill 并绑定写工具；inline：整份政策常驻提示词。
    skill_mode: str = "on_demand"
    # 发布前用守卫不变量检查草稿，有问题时反馈给模型修订一次。
    publish_revision: bool = True
    # 会话请求清单：每轮抽取用户提出的写操作请求，进度由业务事件推出（需 compiled 上下文）。
    request_plan: bool = True
    knowledge_corpus: str = ""
    qwen_python: Optional[Path] = None
    qwen_model_dir: Optional[Path] = None
    product_profile: str = ""
    memory_recall: str = "legacy"

    @classmethod
    def from_env(cls, *, product=None, entry=None) -> "RetailRuntimeConfig":
        """读取通用资源参数，显式产品 Profile 覆盖固定能力。"""
        validate_retail_mode()
        entry = dict(entry or {})

        product_options = product.runtime_options() if product is not None else {}

        def entry_setting(field, parse):
            return entry[field] if field in entry else parse()

        api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("未设置 ANTHROPIC_API_KEY")
        model = (
            _env_text("LLM_MODEL")
            or _env_text("ANTHROPIC_MODEL")
        )
        if not model:
            raise RuntimeError("未设置 LLM_MODEL")
        collection = _validate_collection_name(
            _env_text("RETAIL_COLLECTION", "retail_knowledge_v1"),
            "RETAIL_COLLECTION",
        )
        suffix = _memory_suffix(
            _env_text("RETAIL_MEMORY_COLLECTION_SUFFIX", "_api" if product is not None else "_retail")
        )
        agent_mode = product.agent_mode if product is not None else _env_text("RETAIL_AGENT_MODE", "multi").lower()
        if agent_mode not in {"single", "multi"}:
            raise RuntimeError(
                "RETAIL_AGENT_MODE 只能是 single 或 multi: " + agent_mode
            )
        language = product.language if product is not None else _env_text("RETAIL_LANGUAGE", "zh").lower()
        if language not in {"zh", "en"}:
            raise RuntimeError("RETAIL_LANGUAGE 只能是 zh 或 en: " + language)
        support_enabled = product.full if product is not None else _env_bool("RETAIL_SUPPORT_ENABLED", False)
        support_collection = _validate_collection_name(
            _env_text("RETAIL_SUPPORT_COLLECTION", DEFAULT_SUPPORT_COLLECTION),
            "RETAIL_SUPPORT_COLLECTION",
        )
        enable_knowledge = product.full if product is not None else _env_bool("RETAIL_ENABLE_KNOWLEDGE", True)
        if support_enabled:
            if language != "zh":
                raise RuntimeError(
                    "RETAIL_SUPPORT_ENABLED 只支持中文零售 profile（RETAIL_LANGUAGE=zh）"
                )
            if not enable_knowledge:
                raise RuntimeError(
                    "RETAIL_SUPPORT_ENABLED=true 需要 RETAIL_ENABLE_KNOWLEDGE=true"
                )
            if support_collection == collection:
                raise RuntimeError(
                    "RETAIL_SUPPORT_COLLECTION 不能与 RETAIL_COLLECTION 同名"
                )
        fields = dict(
            db_path=_env_path(
                "RETAIL_DB_PATH", _PROJECT_ROOT / "data" / "retail" / "retail.db"
            ),
            seed_path=_env_path(
                "RETAIL_SEED_PATH",
                _PROJECT_ROOT / "evaluation" / "data" / "retail_sandbox" / "db.json",
            ),
            policy_path=_env_path(
                "RETAIL_POLICY_PATH",
                _PROJECT_ROOT / "evaluation" / "data" / "retail_sandbox" / "policy.md",
            ),
            knowledge_path=_env_path(
                "RETAIL_KNOWLEDGE_PATH",
                _PROJECT_ROOT
                / "evaluation"
                / "data"
                / "retail_sandbox"
                / "knowledge.jsonl",
            ),
            knowledge_collection=collection,
            ledger_path=_env_path(
                "RETAIL_BUDGET_LEDGER",
                _PROJECT_ROOT / "data" / "retail" / "budget_ledger.db",
            ),
            event_log_path=_env_path(
                "RETAIL_EVENT_LOG",
                _PROJECT_ROOT / "data" / "retail" / "events.jsonl",
            ),
            budget_cny=entry_setting("budget_cny", lambda: float(_env_text("RETAIL_BUDGET_CNY", "5"))),
            input_price_cny_per_mtok=entry_setting(
                "input_price_cny_per_mtok", lambda: _env_positive_float("RETAIL_INPUT_CNY_PER_MTOK")
            ),
            output_price_cny_per_mtok=entry_setting(
                "output_price_cny_per_mtok", lambda: _env_positive_float("RETAIL_OUTPUT_CNY_PER_MTOK")
            ),
            model=model,
            base_url=_env_text("ANTHROPIC_BASE_URL"),
            redis_url=_redis_url(),
            chroma_host=_env_text("CHROMA_HOST", "127.0.0.1"),
            chroma_port=int(_env_text("CHROMA_PORT", "8002")),
            chroma_path=_env_path(
                "CHROMA_PERSIST_DIRECTORY", _PROJECT_ROOT / "data" / "chroma"
            ),
            case_id=_env_text("RETAIL_CASE_ID"),
            run_id=_env_text("RETAIL_RUN_ID"),
            profile_enabled=_env_bool("RETAIL_PROFILE_ENABLED", False),
            memory_key_prefix=_env_text(
                "RETAIL_MEMORY_KEY_PREFIX", "api-retail:" if product is not None else "retail:"
            ),
            memory_collection_suffix=suffix,
            max_tokens=max(256, int(_env_text("RETAIL_AGENT_MAX_TOKENS", "2048"))),
            max_message_chars=entry_setting(
                "max_message_chars", lambda: max(200, int(_env_text("RETAIL_MAX_MESSAGE_CHARS", "4000")))
            ),
            max_context_chars=max(
                2000, int(_env_text("RETAIL_MAX_CONTEXT_CHARS", "12000"))
            ),
            mcp_timeout_seconds=entry_setting(
                "mcp_timeout_seconds", lambda: _env_positive_seconds("RETAIL_MCP_TIMEOUT_SECONDS", 30.0)
            ),
            mcp_stderr_log=(
                _env_optional_path("RETAIL_MCP_STDERR_LOG")
                or _PROJECT_ROOT / "data" / "retail" / "mcp_stderr.log"
            ),
            agent_mode=agent_mode,
            workflow_mode=_env_text("RETAIL_WORKFLOW_MODE", "langgraph"),
            checkpoint_path=_env_optional_path("RETAIL_CHECKPOINT_PATH"),
            model_thinking=_env_text("RETAIL_MODEL_THINKING").lower(),
            context_mode=_env_text("RETAIL_CONTEXT_MODE", "compiled").lower(),
            skill_mode=_env_text("RETAIL_SKILL_MODE", "on_demand").lower(),
            memory_recall=_env_text("RETAIL_MEMORY_RECALL", "legacy").lower(),
            publish_revision=_env_bool("RETAIL_PUBLISH_REVISION", True),
            request_plan=_env_bool("RETAIL_REQUEST_PLAN", True),
            context_budget_tokens=max(2000, int(_env_text("RETAIL_CONTEXT_BUDGET_TOKENS", "32000"))),
            enable_memory=_env_bool("RETAIL_ENABLE_MEMORY", True),
            enable_knowledge=enable_knowledge,
            embedding_model=_env_text("RETAIL_EMBEDDING_MODEL", "qwen").lower(),
            retrieval_mode=_env_text("RETAIL_RETRIEVAL_MODE", "hybrid").lower(),
            knowledge_corpus=_env_text("RETAIL_KNOWLEDGE_CORPUS"),
            # Executing the resolved target of a venv symlink would bypass the venv.
            qwen_python=_env_optional_path("RETAIL_QWEN_PYTHON", follow_symlinks=False),
            qwen_model_dir=_env_optional_path("RETAIL_QWEN_MODEL_DIR"),
            reranker_model=_env_text("RETAIL_RERANKER_MODEL", "qwen").lower(),
            retrieval_strategy=_env_text("RETAIL_RETRIEVAL_STRATEGY", "relevance").lower(),
            language=language,
            support_enabled=support_enabled,
            support_collection=support_collection,
        )
        fields.update(entry)
        fields.update(product_options)
        if product is not None:
            fields.update(product_profile=product.name)
        return cls(**fields)

    @classmethod
    def from_product_env(cls, *, name=None, agent_mode=None, language=None, entry=None):
        from agents.runtime_profiles import ProfileError, resolve_product_profile

        try:
            validate_retail_mode()
        except RuntimeError as ex:
            raise ProfileError(str(ex)) from ex
        profile = resolve_product_profile(name=name, agent_mode=agent_mode, language=language)
        if not os.getenv("ANTHROPIC_API_KEY", "").strip() or not (
            _env_text("LLM_MODEL") or _env_text("ANTHROPIC_MODEL")
        ):
            raise ProfileError("实时会话需要 ANTHROPIC_API_KEY 和 LLM_MODEL。")
        return cls.from_env(product=profile, entry=entry)


@dataclass
class RetailRuntime:
    config: RetailRuntimeConfig
    ledger: RetailLedger
    client: BudgetedClient
    store: RetailStore
    memory: Optional[MemoryManager]
    tool_manager: Optional[MCPToolManager]
    knowledge_base: Optional[KnowledgeBase]
    skill_manager: Any
    agent: Any
    service: RetailService
    mcp_client: RetailMCPClient
    borrows_public_knowledge: bool = False
    _started: bool = False
    _closed: bool = False

    async def start(self) -> None:
        """启动工具子进程并在同一事件循环内装入 MCP 工具白名单。

        失败时关闭本次已打开的资源；未启动时不会回退到进程内直调。
        """
        if self._closed:
            raise RuntimeError("零售运行时已关闭，不能重新启动")
        if self._started:
            return
        try:
            if not self.borrows_public_knowledge and self.config.enable_knowledge and self.config.embedding_model == "qwen":
                await asyncio.to_thread(self.knowledge_base._embedding_function, ["模型预热"])
            if (not self.borrows_public_knowledge and self.tool_manager is not None
                    and self.tool_manager._reranker is not None):
                await asyncio.to_thread(self.tool_manager._reranker.score, "模型预热", [{"content": "政策帮助"}])
            await self.mcp_client.start()
            discovered = self.mcp_client.tools()
            expected = set(retail_tool_scope(has_knowledge=False))
            if set(discovered) != expected:
                raise RuntimeError(
                    "MCP 工具白名单不一致: "
                    f"{sorted(discovered)} != {sorted(expected)}"
                )
            # RAG 仍在主程序原链路执行，其余九个业务工具只通过 MCP 调用。
            # 正式英文对照关闭 RAG，两组都只保留同样的九个业务工具。
            tools = dict(discovered)
            if self.config.enable_knowledge:
                if self.tool_manager is None:
                    raise RuntimeError("启用知识检索但未构建工具管理器")
                if self.config.knowledge_corpus == MODEL_CORPUS_ID:
                    tools["search_knowledge_base"] = retail_v2_knowledge_tool(self.tool_manager, self.config.support_enabled)
                else:
                    tools["search_knowledge_base"] = retail_knowledge_tool(
                        self.tool_manager, support_enabled=self.config.support_enabled,
                    )
            if self.service.skill_library is not None:
                # load_skill 在主进程本地执行，不经 MCP；只返回政策与流程文本。
                spec = self.service.skill_library.tool_spec()
                tools[spec.name] = spec
            self.agent.set_shared_tools(tools)
            # 初始化 LangGraph
            if self.service.workflow is not None:
                await self.service.workflow.start()
        except (Exception, asyncio.CancelledError):
            await self.close()
            raise
        self._started = True

    async def close(self) -> None:
        """关闭工具、记忆、向量进程与模型客户端，单步失败不跳过后续清理。"""
        if self._closed:
            return
        self._closed = True
        self._started = False
        # A failed stdio task may have cancelled this task through its AnyIO scope.
        with CancelScope(shield=True):
            workflow = getattr(getattr(self, "service", None), "workflow", None)
            if workflow is not None:
                try:
                    await workflow.close()
                except Exception:
                    logger.exception("关闭工作图 checkpoint 失败")
        try:
            await self.mcp_client.close()
        except Exception:
            logger.exception("关闭 MCP 工具服务失败")
        if self.memory is not None:
            try:
                await self.memory.close()
            except Exception:
                logger.exception("关闭记忆服务失败")
        if self.knowledge_base is not None and not self.borrows_public_knowledge:
            try:
                await asyncio.to_thread(self.knowledge_base.close)
            except Exception:
                logger.exception("关闭知识向量进程失败")
        if not self.borrows_public_knowledge and self.tool_manager is not None and self.tool_manager._reranker is not None:
            try:
                await asyncio.to_thread(self.tool_manager._reranker.close)
            except Exception:
                logger.exception("关闭重排进程失败")
        try:
            await self.client.aclose()
        except Exception:
            logger.exception("关闭模型客户端失败")


def build_retail_runtime(
    config: Optional[RetailRuntimeConfig] = None,
    *,
    client_factory=None,
    public_knowledge=None,
    startup_cleanup=None,
) -> RetailRuntime:
    """按环境配置构造零售运行时；不会自动重置已有业务库。"""
    config = config or RetailRuntimeConfig.from_env()
    if config.memory_recall not in {"legacy", "on_demand"}:
        raise ValueError("RETAIL_MEMORY_RECALL must be legacy or on_demand")
    if config.context_mode not in {"compiled", "window"}:
        raise ValueError("RETAIL_CONTEXT_MODE 只能是 compiled 或 window: " + config.context_mode)
    if config.workflow_mode not in {"langgraph", "legacy"}:
        raise ValueError("RETAIL_WORKFLOW_MODE 只能是 langgraph 或 legacy")
    if config.embedding_model not in {"qwen", "minilm"}:
        raise ValueError("RETAIL_EMBEDDING_MODEL 只能是 qwen 或 minilm")
    if config.retrieval_mode not in {"dense", "bm25", "hybrid"}:
        raise ValueError("RETAIL_RETRIEVAL_MODE 只能是 dense、bm25 或 hybrid")
    if config.reranker_model not in {"llm", "qwen"}:
        raise ValueError("RETAIL_RERANKER_MODEL 只能是 llm 或 qwen")
    if config.retrieval_strategy != "relevance":
        raise ValueError("未知RETAIL_RETRIEVAL_STRATEGY")
    if config.knowledge_corpus not in {"", MODEL_CORPUS_ID}:
        raise ValueError(f"RETAIL_KNOWLEDGE_CORPUS 只能为留空或 {MODEL_CORPUS_ID}")
    if config.enable_knowledge and config.knowledge_corpus == MODEL_CORPUS_ID:
        if config.language != "zh":
            raise ValueError("RR-CN-K2 只支持中文零售 profile")
    encoder = public_knowledge.encoder if public_knowledge is not None else None
    if encoder is None and config.enable_knowledge and config.embedding_model == "qwen":
        model_dir = config.qwen_model_dir or _PROJECT_ROOT / "data/models"
        encoder = QwenEmbeddingFunction(python=config.qwen_python, model_path=model_dir / "qwen3-embedding-0.6b")
    try:
        if public_knowledge is None and startup_cleanup is None:
            return _build_retail_runtime(config, encoder, client_factory=client_factory)
        return _build_retail_runtime(
            config, encoder, client_factory=client_factory, public_knowledge=public_knowledge,
            startup_cleanup=startup_cleanup,
        )
    except Exception:
        if encoder is not None and public_knowledge is None:
            encoder.close()
        raise


def _knowledge_material(config, use_cn_corpus):
    knowledge_rows = []
    corpus_sha = None
    if use_cn_corpus:
        knowledge_rows, corpus_sha = load_model_corpus()
    elif config.enable_knowledge:
        knowledge_sha = _sha256_file(config.knowledge_path)
        if knowledge_sha != EXPECTED_KNOWLEDGE_SHA256:
            raise RuntimeError(
                f"冻结知识哈希不一致: {knowledge_sha} != {EXPECTED_KNOWLEDGE_SHA256}"
            )
        knowledge_rows = _load_knowledge(config.knowledge_path)
    return knowledge_rows, corpus_sha, []


def _prepare_knowledge(config, encoder, use_cn_corpus, material, *, shared=False):
    knowledge_rows, corpus_sha, _ = material
    collection_name = (
        config.support_collection
        if config.support_enabled
        else config.knowledge_collection
    )
    expected_segments = len(knowledge_rows) if use_cn_corpus else EXPECTED_KNOWLEDGE_SEGMENTS
    knowledge_base = KnowledgeBase(
        chroma_host=config.chroma_host,
        chroma_port=config.chroma_port,
        chroma_path=str(config.chroma_path),
        collection_name=collection_name,
        load_demo_documents=False,
        embedding_function=encoder,
        **({"v2_corpus_sha": corpus_sha} if use_cn_corpus else {}),
        **({"require_server": True, "owns_embedding": False} if shared else {}),
    )
    if use_cn_corpus:
        expected_ids = {row["evidence_id"] for row in knowledge_rows}
        if not set(knowledge_base.list_ids()) <= expected_ids:
            raise RuntimeError("RR-CN-K2 集合包含未登记的证据 ID")
    incoming_rows = list(knowledge_rows)
    added = knowledge_base.upsert_evidence(incoming_rows)
    knowledge_base.configure_retrieval(incoming_rows, config.retrieval_mode)
    total = knowledge_base.doc_count
    if total != expected_segments:
        raise RuntimeError(
            "零售知识集合数量不符: "
            f"{total} != {expected_segments}；"
            f"请为新运行使用独立集合，不自动清理已有集合 {collection_name}。"
        )
    if config.support_enabled:
        expected_ids = {
            str(row.get("evidence_id") or "") for row in incoming_rows
        }
        actual_ids = set(knowledge_base.list_ids())
        if actual_ids != expected_ids:
            missing = sorted(expected_ids - actual_ids)
            extra = sorted(actual_ids - expected_ids)
            raise RuntimeError(
                "支持集合证据 ID 不完整或包含额外片段；不自动清理。"
                f" 缺少={missing} 额外={extra}"
            )
    logger.info(
        "零售知识集合 %s: %s 个片段，本次写入 %s 个",
        collection_name,
        total,
        added,
    )
    return knowledge_base


def _build_retail_runtime(config: RetailRuntimeConfig, encoder, *, client_factory=None,
                          public_knowledge=None, startup_cleanup=None) -> RetailRuntime:

    if config.support_enabled:
        if str(config.language).lower() != "zh":
            raise RuntimeError("有限支持只支持中文零售 profile")
        if not config.enable_knowledge:
            raise RuntimeError("有限支持需要启用知识检索")
        if config.support_collection == config.knowledge_collection:
            raise RuntimeError("支持集合不能与旧知识集合同名")
        _validate_collection_name(
            config.support_collection, "RETAIL_SUPPORT_COLLECTION"
        )

    required_files = [
        (config.seed_path, "公开种子"),
        (config.policy_path, "固定政策"),
    ]
    use_cn_corpus = config.enable_knowledge and config.knowledge_corpus == MODEL_CORPUS_ID
    if config.enable_knowledge and not use_cn_corpus:
        required_files.append((config.knowledge_path, "冻结知识"))
    for path, label in required_files:
        if not path.is_file():
            raise RuntimeError(f"{label}文件不存在: {path}")

    policy_sha = _sha256_file(config.policy_path)
    expected_policy = market.POLICY if market.CN else EXPECTED_POLICY_SHA256
    if policy_sha != expected_policy:
        raise RuntimeError(
            f"固定政策哈希不一致: {policy_sha} != {expected_policy}"
        )
    material = _knowledge_material(config, use_cn_corpus) if public_knowledge is None else None

    bundle = config.existing_web_bundle
    postgres = config.postgres
    if (bundle or postgres) and config.workflow_mode != "langgraph":
        raise RuntimeError("Persisted Web sessions require the LangGraph workflow")
    ledger_class, ledger_args = RetailLedger, {}
    if postgres is not None:
        from evaluation.postgres_ledger import PostgresLedger

        ledger_class = PostgresLedger
        ledger_args = {"pool": postgres.budget, "session_id": postgres.session_id}
    ledger = ledger_class(
        path=config.ledger_path, existing_database=bundle.ledger if bundle else None,
        budget_cny=config.budget_cny,
        input_price_cny_per_mtok=config.input_price_cny_per_mtok,
        output_price_cny_per_mtok=config.output_price_cny_per_mtok,
        run_id=config.run_id,
        model=config.model,
        settlement_policy=config.ledger_settlement_policy,
        **ledger_args,
    )
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if client_factory is None and not api_key:
        raise RuntimeError("未设置 ANTHROPIC_API_KEY")
    client = (client_factory or build_budgeted_client)(
        api_key=api_key,
        base_url=config.base_url or None,
        ledger=ledger,
        stage="agent",
        thinking={"type": config.model_thinking} if config.model_thinking in {"enabled", "disabled"} else None,
    )

    if startup_cleanup is not None:
        startup_cleanup.push_async_callback(client.aclose)

    if postgres is not None:
        from mcp_tools.postgres_retail_store import PostgresRetailStore

        store = PostgresRetailStore(postgres.business, config.seed_path, language=config.language)
    else:
        store = RetailStore(
            config.db_path, config.seed_path, language=config.language,
            existing_database=bundle.store if bundle else None,
        )
    language = store.language
    mcp_client = RetailMCPClient(
        db_path=config.db_path,
        seed_path=config.seed_path,
        language=language,
        expected_specs=retail_tools(
            store, None, language=language, support_enabled=config.support_enabled
        ),
        project_root=_PROJECT_ROOT,
        python_executable=sys.executable,
        startup_timeout=config.mcp_timeout_seconds,
        call_timeout=config.mcp_timeout_seconds,
        stderr_log_path=config.mcp_stderr_log,
        existing_database=bundle.store if bundle else None,
        postgres_dsn=postgres.dsn if postgres is not None else None,
    )
    memory = None
    if config.enable_memory:
        memory = MemoryManager(
            redis_url=config.redis_url,
            chroma_host=config.chroma_host,
            chroma_port=config.chroma_port,
            chroma_path=str(config.chroma_path),
            client=client.for_stage("memory"),
            model=config.model,
            key_prefix=config.memory_key_prefix,
            collection_suffix=config.memory_collection_suffix,
            cross_conv_history=False,
            profile_enabled=config.profile_enabled,
            **({"require_server": True} if config.product_profile == "full" else {}),
        )
        if startup_cleanup is not None:
            startup_cleanup.push_async_callback(memory.close)

    knowledge_base = None
    tool_manager = None
    if config.enable_knowledge:
        if public_knowledge is not None:
            knowledge_base, reranker = public_knowledge.index, public_knowledge.reranker
        else:
            knowledge_base = _prepare_knowledge(config, encoder, use_cn_corpus, material)
            reranker = None
            if config.reranker_model == "qwen":
                model_dir = config.qwen_model_dir or _PROJECT_ROOT / "data/models"
                reranker = QwenReranker(python=config.qwen_python, model_path=model_dir / "qwen3-reranker-0.6b")
        tool_manager = MCPToolManager(
            api_key=api_key,
            base_url=config.base_url or None,
            model=config.model,
            client=client.for_stage("retrieval"),
            reranker=reranker,
            retrieval_strategy=config.retrieval_strategy,
        )
        _register_knowledge_tool(tool_manager, knowledge_base)

    policy_text = config.policy_path.read_text(encoding="utf-8")
    if config.skill_mode not in {"on_demand", "inline"}:
        raise ValueError("RETAIL_SKILL_MODE 只能是 on_demand 或 inline: " + config.skill_mode)
    skill_library = None
    if config.skill_mode == "on_demand":
        from core.retail_skills import RetailSkillLibrary

        # 自进化候选通过独立目录加载，评测不改动仓库内 Skill。
        skills_dir = os.getenv("ORDERWEAVE_RETAIL_SKILLS_DIR", "").strip()
        skill_library = RetailSkillLibrary(policy_text, Path(skills_dir) if skills_dir else None, language=language)
        policy_text = skill_library.base_policy()
    skill_manager = None
    if config.agent_mode == "multi":
        # 四个角色、识别与 Composer 共用同一预算客户端，并按阶段计数。
        # 多 Agent 组织与路由
        orchestrator = AgentOrchestrator(
            client=client.for_stage("roles", count_turn=True),
            model=config.model,
            intent_recognizer=IntentRecognizer(
                model=config.model,
                client=client.for_stage("intent", count_turn=True),
                language=language,
            ),
            composer=ResponseComposer(
                client.for_stage("composer", count_turn=True),
                config.model,
                language=language,
            ),
            language=language,
            policy_text=policy_text,
            retail_role_classes={
                "general": RetailGeneralAgent,
                "technical": RetailTechnicalAgent,
                "billing": RetailBillingAgent,
                "escalation": RetailEscalationAgent,
            },
            retail_support_enabled=config.support_enabled,
        )
        # 把整个多 Agent 系统包装成一个统一入口
        agent = RetailMultiAgent(
            orchestrator,
            ledger=ledger,
            turn_label=config.case_id or ledger.run_id or "B",
            max_requests_per_turn=32,
            language=language,
        )
    else:
        agent = RetailAgent(
            client=client.for_stage("agent"),
            model=config.model,
            store=store,
            tool_manager=tool_manager,
            skill_manager=None,
            policy_text=policy_text,
            policy_source=(
                f"{config.policy_path} "
                f"sha256={expected_policy}"
            ),
            max_tokens=config.max_tokens,
            language=language,
            support_enabled=config.support_enabled,
        )

    context_engine = None
    if config.context_mode == "compiled":
        from core.context_engine import ContextEngine, make_llm_summarizer

        projection_ceiling = getattr(client, "input_projection_ceiling", None)
        preserve_history = type(projection_ceiling) is int and projection_ceiling > 0
        summarizer = None if preserve_history else make_llm_summarizer(
            client.for_stage("compact", count_turn=True), config.model, language=language)
        context_engine = ContextEngine(
            store, language=language, budget_tokens=config.context_budget_tokens,
            summarizer=summarizer, preserve_history=preserve_history,
        )

    # 负责协调把很多不同的组件组合到了一起
    service = RetailService(
        store=store,
        agent=agent,
        memory=memory,
        event_log_path=str(config.event_log_path) if postgres is None else None,
        case_id=config.case_id,
        run_id=ledger.run_id,
        ledger_summary=ledger.summary,
        profile_enabled=config.profile_enabled,
        product_runtime=bool(config.product_profile),
        max_message_chars=config.max_message_chars,
        max_context_chars=config.max_context_chars,
        language=language,
        support_enabled=config.support_enabled,
        support_v2=use_cn_corpus and config.support_enabled,
        workflow_mode=config.workflow_mode,
        checkpoint_path=config.checkpoint_path,
        existing_checkpoint=bundle.checkpoint if bundle else None,
        existing_thread_id=postgres.thread_id if postgres is not None else bundle.thread_id if bundle else None,
        checkpointer=postgres.saver if postgres is not None else None,
        public_client=client.for_stage("public_pairing", count_turn=True),
        confirmation_client=client.for_stage("confirm", count_turn=True),
        confirmation_model=config.model,
        context_engine=context_engine,
        skill_library=skill_library,
        memory_recall=config.memory_recall,
        publish_revision=config.publish_revision,
        plan_client=(client.for_stage("plan", count_turn=True)
                     if config.request_plan and config.context_mode == "compiled" else None),
    )

    return RetailRuntime(
        config=config,
        ledger=ledger,
        client=client,
        store=store,
        memory=memory,
        tool_manager=tool_manager,
        knowledge_base=knowledge_base,
        skill_manager=skill_manager,
        agent=agent,
        service=service,
        mcp_client=mcp_client,
        borrows_public_knowledge=public_knowledge is not None,
    )


async def start_product_runtime(config: RetailRuntimeConfig, resources) -> RetailRuntime:
    """装配产品会话。启动前检查公共资源，失败时回收本次独占客户端。"""
    from agents.runtime_profiles import ProfileError

    public = None
    if config.product_profile == "full":
        for path, label in ((config.seed_path, "种子"), (config.policy_path, "政策")):
            if not path.is_file():
                raise ProfileError(f"Full 缺少固定零售{label}。请运行文档中的资产准备步骤。")
        if not config.redis_url:
            raise ProfileError("Full 需要配置 REDIS_URL。")
        from redis.asyncio import from_url

        try:
            async with from_url(config.redis_url, socket_connect_timeout=3, socket_timeout=3) as redis:
                await redis.ping()
        except Exception as ex:
            raise ProfileError("Full 无法连接 Redis。请检查本地服务和 REDIS_URL。") from ex
        public = await resources.acquire(config)

    async with AsyncExitStack() as cleanup:
        runtime = build_retail_runtime(config, public_knowledge=public, startup_cleanup=cleanup)
        cleanup.pop_all()
    await runtime.start()
    return runtime
