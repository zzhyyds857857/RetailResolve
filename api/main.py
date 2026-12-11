"""RetailResolve 客服系统的 FastAPI 入口。

核心组件在 lifespan 处理器中创建。导入本模块不会连接 Redis、
ChromaDB 或付费模型端点。
"""
import asyncio
import logging
import os
import pathlib
import sys
import uuid
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

_ROOT = str(pathlib.Path(__file__).parent.parent.resolve())
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from api.auth import Auth, AuthService, Principal, build_auth_router, require_admin

from agents.runtime_profiles import load_product_env

load_product_env(pathlib.Path(_ROOT) / ".env")

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

BANNER = r"""
  ==========================================
   RetailResolve Customer Service Agent
  ==========================================
"""

_retail_runtime: Any = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from agents.retail_runtime import RetailRuntimeConfig, start_product_runtime
    from agents.runtime_resources import PublicRetailResources

    global _retail_runtime
    if os.getenv("RETAIL_POSTGRES_DSN"):
        raise RuntimeError("PostgreSQL product mode is served only by api.postgres_web:app")
    print(BANNER, flush=True)
    resources = PublicRetailResources()
    runtime = None
    _app.state.auth = AuthService.from_env()
    await run_in_threadpool(_app.state.auth.initialize)
    try:
        runtime = await start_product_runtime(RetailRuntimeConfig.from_product_env(), resources)
        _retail_runtime = runtime
        logger.info(
            "零售运行时已就绪: model=%s db=%s collection=%s budget=%.2f CNY",
            runtime.config.model,
            runtime.config.db_path,
            runtime.knowledge_base.collection_name if runtime.knowledge_base is not None else "disabled",
            runtime.config.budget_cny,
        )
        yield
    finally:
        _retail_runtime = None
        try:
            if runtime is not None:
                await runtime.close()
        finally:
            await resources.close()
        logger.info("RetailResolve 零售运行时已关闭")


app = FastAPI(
    title="RetailResolve 智能客服",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.include_router(build_auth_router("/auth"))


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    conv_id: Optional[str] = Field(default=None, min_length=1, max_length=128)


class ChatResponse(BaseModel):
    conv_id: str
    request_id: str = ""
    response: str
    intent: str
    intent_group: str = "other"
    agent_type: str
    agent_types: List[str] = Field(default_factory=list)
    primary_agent: str = ""
    supporting_agents: List[str] = Field(default_factory=list)
    tools_used: List[str] = Field(default_factory=list)
    routing_reason: str = ""
    routing_confidence: float = 0.0
    escalated: bool
    latency_ms: float
    knowledge_used: bool = False
    entities: Dict[str, List[str]] = Field(default_factory=dict)
    intent_confidence: float = 0.0
    intent_source_scores: Dict[str, float] = Field(default_factory=dict)
    support_enabled: bool = False
    support_scope: str = ""
    support_stage: str = ""
    support_state_error: str = ""
    support_context_limit: bool = False


class ToolTraceResponse(BaseModel):
    request_id: str
    found: bool
    trace: Dict[str, Any] = Field(default_factory=dict)


class RecentToolTracesResponse(BaseModel):
    items: List[Dict[str, Any]] = Field(default_factory=list)


def _require_runtime():
    if _retail_runtime is None:
        raise HTTPException(503, "零售运行时尚未启动")
    return _retail_runtime


@app.get("/health")
async def health():
    _require_runtime()
    return {"status": "ok"}


@app.get("/skills", dependencies=[Depends(require_admin)], tags=["Skills"])
async def skills_summary():
    runtime = _require_runtime()
    library = runtime.service.skill_library
    if library is not None:
        return library.summary()
    if runtime.skill_manager is None:
        return {"mode": "inline", "count": 0, "skills": [], "errors": []}
    summary = runtime.skill_manager.summary()
    skills = [
        skill for skill in summary["skills"]
        if skill["enabled"] and (not skill["agents"] or "retail" in skill["agents"])
    ]
    return {**summary, "mode": "inline", "count": len(skills), "skills": skills}


@app.post("/skills/reload", dependencies=[Depends(require_admin)], tags=["Skills"])
async def reload_skills():
    manager = _require_runtime().skill_manager
    if manager is None:
        raise HTTPException(503, "Skills 未初始化")
    manager.reload()
    return await skills_summary()


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, principal: Principal, auth: Auth):
    if not req.message.strip():
        raise HTTPException(422, "A message is required")
    if req.conv_id is not None:
        await run_in_threadpool(auth.require_owner, principal, req.conv_id, "api")
    runtime = _require_runtime()
    conv_id = req.conv_id or uuid.uuid4().hex
    if req.conv_id is None:
        await run_in_threadpool(auth.register_session, principal, conv_id, "api")
    await run_in_threadpool(runtime.store.set_customer_scope, principal.business_actor, conv_id,
                            principal.authorized_customer_ids)
    try:
        result = await runtime.service.handle_turn(
            req.message, principal.business_actor, conv_id
        )
    except ValueError as ex:
        raise HTTPException(400, "The turn could not be accepted") from ex
    return ChatResponse(
        conv_id=conv_id,
        request_id=result.request_id,
        response=result.response,
        intent="retail_support",
        intent_group="retail",
        agent_type=result.agent_type.value,
        agent_types=result.agent_types or [result.agent_type.value],
        primary_agent=result.primary_agent or result.agent_type.value,
        supporting_agents=result.supporting_agents,
        tools_used=result.tools_used,
        escalated=result.escalated,
        latency_ms=result.latency_ms,
        knowledge_used=result.knowledge_hits > 0,
        entities={},
        intent_confidence=1.0,
        intent_source_scores={},
        support_enabled=result.support_enabled,
        support_scope=result.support_scope,
        support_stage=result.support_stage,
        support_state_error="support_state_unavailable" if result.support_state_error else "",
        support_context_limit=result.support_context_limit,
    )


@app.get("/monitor", dependencies=[Depends(require_admin)])
async def monitor_summary():
    service = _require_runtime().service
    summary = service.summary()
    summary["recent_traces"] = service.get_recent_tool_traces(limit=20)
    return summary


@app.get("/trace/tool/{request_id}", dependencies=[Depends(require_admin)], response_model=ToolTraceResponse)
async def get_tool_trace(request_id: str):
    trace = _require_runtime().service.get_tool_trace(request_id)
    return ToolTraceResponse(
        request_id=request_id,
        found=trace is not None,
        trace=trace or {},
    )


@app.get("/trace/tools", dependencies=[Depends(require_admin)], response_model=RecentToolTracesResponse)
async def list_recent_tool_traces(limit: int = 20):
    return RecentToolTracesResponse(
        items=_require_runtime().service.get_recent_tool_traces(limit=limit)
    )


@app.get("/metrics", dependencies=[Depends(require_admin)])
async def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST, headers={"Cache-Control": "no-store"})


@app.post("/search", dependencies=[Depends(require_admin)])
async def search(query: str, top_k: int = 5):
    from agents.retail_support import analyze_message, build_support_packet
    from agents.retail_tools import retail_evidence_applicable

    runtime = _require_runtime()
    manager = runtime.tool_manager
    if manager is None:
        raise HTTPException(503, "零售知识查询未启用")
    top_k = max(1, min(int(top_k), 10))
    packet = None
    if runtime.config.support_enabled:
        analysis = analyze_message(query, None, None, False)
        packet = build_support_packet(None, analysis, query, 0, None, [])
    extra = {
        "item_filter": lambda item: retail_evidence_applicable(item, packet, query),
        # 与会话检索保持相同的候选限制。
        "expand_filtered_recall": False,
    }
    if getattr(manager, "retrieval_strategy", "relevance") != "relevance":
        extra.update(original_query=query, coverage_context=packet)
    result = await manager.search_with_rewrite("knowledge_search", query, top_k=top_k, **extra)
    return {"query": query, "results": result.data, "reranked": result.reranked}


@app.get("/knowledge/stats", dependencies=[Depends(require_admin)], tags=["知识库"])
async def knowledge_stats():
    runtime = _require_runtime()
    knowledge = runtime.knowledge_base
    if knowledge is None:
        raise HTTPException(503, "知识库未初始化")
    config = runtime.config
    result = {
        "total_chunks": await knowledge.doc_count_async(),
        "collection": knowledge.collection_name,
        "embedding_model": config.embedding_model,
        "retrieval_mode": config.retrieval_mode,
        "reranker_model": config.reranker_model,
        "frozen": True,
        "mode": "retail",
    }
    if config.support_enabled:
        result.update(support_enabled=True, support_material="project_authored_sandbox")
    return result


async def _cli() -> None:
    """零售模式 CLI；与 API 共用 RetailService 和同一账本。"""
    from agents.retail_runtime import RetailRuntimeConfig, start_product_runtime
    from agents.runtime_resources import PublicRetailResources

    print(BANNER)
    print("RetailResolve CLI · 输入 quit 退出\n")
    resources = PublicRetailResources()
    runtime = None
    user_id = os.getenv("RETAIL_CLIENT_USER", "").strip() or "cli_user"
    conv_id = os.getenv("RETAIL_CONV_ID", "").strip() or str(uuid.uuid4())
    try:
        runtime = await start_product_runtime(RetailRuntimeConfig.from_product_env(), resources)
        print(
            f"零售模式：会话 {conv_id}，客户端用户 {user_id}；"
            f"Agent 模式 {runtime.config.agent_mode}；数据库 {runtime.config.db_path}；"
            f"有限支持 {'开启' if runtime.config.support_enabled else '关闭'}"
        )
        while True:
            try:
                message = input("你: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n再见")
                break
            if not message or message.lower() in ("quit", "exit", "退出"):
                print("再见")
                break
            try:
                result = await runtime.service.handle_turn(
                    message, user_id, conv_id
                )
            except ValueError as ex:
                print(f"\n系统: {ex}\n")
                continue
            roles = ",".join(result.agent_types) or "retail"
            print(f"\nRetailResolve [retail:{roles}]: {result.response}\n")
    finally:
        try:
            if runtime is not None:
                await runtime.close()
        finally:
            await resources.close()


if __name__ == "__main__":
    if "--cli" in sys.argv:
        asyncio.run(_cli())
    else:
        uvicorn.run(
            "api.main:app",
            host=os.getenv("API_HOST", "127.0.0.1"),
            port=int(os.getenv("API_PORT", "8000")),
            reload=os.getenv("APP_ENV") == "development",
        )
