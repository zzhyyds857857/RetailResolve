"""零售单 Agent 与 API/CLI 共用的会话服务。

一个零售 Agent 直接使用 BaseAgent 的工具循环；服务层负责轮次、身份状态、
程序展示待确认详情、事件记录和记忆写入。旧客服模式不经过本模块。
"""
from __future__ import annotations

from mcp_tools import retail_market as market
import asyncio
import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agents.agent_orchestrator import (
    AgentProfile,
    AgentResponse,
    AgentType,
    BaseAgent,
    Request,
)
from agents.retail_support import (
    MAX_HANDOFF_CHARS,
    SUPPORT_CONTEXT_LIMIT,
    SUPPORT_STATE_ERROR,
    SupportAnalysis,
    analyze_message,
    analyze_v2_support_turn,
    build_support_packet,
    looks_dependent_continuation,
    update_support_record,
)
from agents.retail_tools import RETAIL_READ_ONLY_TOOLS, retail_tool_scope, retail_tools
from agents.retail_hooks import single_agent_hooks
from agents.retail_refund_facts import order_ids as refund_order_ids, refund_query, render_refund
from agents.retail_response_guard import constrain_response
from evaluation.retail_budget import BudgetExceeded, TurnRequestLimitExceeded
from mcp_tools.retail_store import RetailStore, RetailStoreError, SupportStateError, closed_cancel_confirmation, withdrawal_targets
from monitor import live_events
from monitor.retail_metrics import observe_request

logger = logging.getLogger(__name__)

from agents.retail_prompts import (
    _CN_SINGLE_SUPPORT_PROMPT_ZH,
    _RETAIL_SYSTEM_PROMPT,
    _RETAIL_SYSTEM_PROMPT_EN,
    _SINGLE_SUPPORT_PROMPT_EN,
    _SINGLE_SUPPORT_PROMPT_ZH,
)


class RetailAgent(BaseAgent):
    """唯一决定业务动作的零售 Agent。"""

    agent_type = AgentType.RETAIL
    max_tool_rounds = 10
    max_tool_uses_per_response = 1
    serial_read_tools = RETAIL_READ_ONLY_TOOLS
    capture_tool_results = True
    profile = AgentProfile(
        role="零售订单与退货服务",
        mission="在固定政策与当前用户授权范围内完成订单查询、退货申请和知识咨询。",
        workflow=(
            "核对身份",
            "查询业务事实",
            "准备并展示完整详情",
            "等待明确确认",
            "事务提交并如实回复",
        ),
        input_contract=("用户消息", "会话轮次", "绑定身份", "待确认详情", "知识证据"),
        output_contract=("事实来自工具", "展示完整详情", "不越权写入", "不承诺未发生结果"),
        handoff_conditions=("用户明确要求人工", "超出零售售后范围"),
        tool_scope=retail_tool_scope(),
        temperature=0.1,
        max_tokens=2048,
    )
    system_prompt = _RETAIL_SYSTEM_PROMPT

    def __init__(
        self,
        client: Any,
        model: str,
        store: RetailStore,
        tool_manager: Any = None,
        skill_manager: Any = None,
        policy_text: str = "",
        policy_source: str = "",
        max_tokens: int = 2048,
        language: Optional[str] = None,
        profile: Optional[AgentProfile] = None,
        support_enabled: bool = False,
    ):
        lang = str(language or getattr(store, "language", "zh")).lower()
        if profile is not None:
            base_profile = profile
        elif lang == "en":
            base_profile = replace(
                self.profile,
                role="Retail order and returns service",
                mission=(
                    "Complete order lookup, return requests, and policy "
                    "consultations within the fixed policy and the current "
                    "user's authorization."
                ),
                workflow=(
                    "Verify identity",
                    "Read business facts",
                    "Prepare and show complete details",
                    "Wait for explicit confirmation",
                    "Commit transactionally and reply truthfully",
                ),
                input_contract=(
                    "User message",
                    "Session turn",
                    "Bound identity",
                    "Pending confirmation",
                ),
                output_contract=(
                    "Facts come from tools",
                    "Show complete details",
                    "No unauthorized writes",
                    "No promises about unperformed actions",
                ),
                handoff_conditions=(
                    "The user explicitly asks for a human",
                    "The issue is outside retail after-sales service",
                ),
                tool_scope=retail_tool_scope(has_knowledge=False),
            )
        else:
            base_profile = self.profile
        profile = replace(base_profile, max_tokens=int(max_tokens))
        super().__init__(
            client,
            model,
            skill_manager,
            profile=profile,
            language=lang,
        )
        self.max_tool_rounds = max(1, int(getattr(self, "max_tool_rounds", 10) or 10))
        self.support_enabled = bool(support_enabled)
        self.set_shared_tools(
            retail_tools(
                store,
                tool_manager,
                language=lang,
                support_enabled=self.support_enabled,
            )
        )
        base_prompt = _RETAIL_SYSTEM_PROMPT_EN if lang == "en" else _RETAIL_SYSTEM_PROMPT
        if market.CN:
            base_prompt = base_prompt.replace("100.00 美元", "100.00 元")
        self.system_prompt = base_prompt
        if policy_text.strip():
            if lang == "en":
                source = policy_source.strip() or "fixed policy text"
                self.system_prompt = (
                    f"{base_prompt}\n\n[Fixed transaction policy]\n"
                    f"Source: {source}\n\n{policy_text.strip()}"
                )
            else:
                source = policy_source.strip() or "固定政策原文"
                self.system_prompt = (
                    f"{base_prompt}\n\n[固定交易政策]\n来源：{source}\n\n"
                    f"{policy_text.strip()}"
                )

    def set_shared_tools(self, tools):
        super().set_shared_tools(tools)
        scope = tuple(name for name in self.profile.tool_scope if name != "search_knowledge_base")
        if "search_knowledge_base" in self.get_tools():
            scope += ("search_knowledge_base",)
        self.profile = replace(self.profile, tool_scope=scope)

    def _tools_for_request(self, req: Request):
        tools = super()._tools_for_request(req)
        if req.retail_policy_topic:
            return {name: tool for name, tool in tools.items() if name == "search_knowledge_base"}
        return tools

    def _build_system_prompt(self, req: Request) -> str:
        prompt = super()._build_system_prompt(req)
        has_knowledge = "search_knowledge_base" in self._tools_for_request(req)
        if self.language == "en":
            guidance = (
                "For policy or preparation questions, use search_knowledge_base and cite its evidence_id and source."
                if has_knowledge else
                "For consultation questions, use the fixed policy and verified business evidence only."
            )
            support = _SINGLE_SUPPORT_PROMPT_EN
        else:
            guidance = (
                "政策或准备咨询使用 search_knowledge_base，并依据返回的 evidence_id 和来源回答。"
                if has_knowledge else
                "咨询只依据固定政策和已核实的业务证据回答。"
            )
            support = _CN_SINGLE_SUPPORT_PROMPT_ZH if market.CN else _SINGLE_SUPPORT_PROMPT_ZH
        if has_knowledge and self.support_enabled:
            guidance += "\n" + support
        return f"{prompt}\n\n{guidance}"

    def _loop_hooks(self, req: Request):
        return single_agent_hooks()

    def _build_role_packet(self, req: Request) -> str:
        packet = json.loads(super()._build_role_packet(req))
        if self.language == "en":
            rules = (
                "The user must provide an email or full name plus zip code; "
                "pending details can only be confirmed per displayed order; "
                "success does not mean a refund was issued."
            )
        else:
            rules = (
                "身份必须由用户提供邮箱或姓名加邮编；"
                "待确认详情只能按展示内容逐单确认；"
                "成功不等于退款到账。"
            )
        packet["retail"] = {
            "turn": req.turn,
            "bound_user_id": req.retail_user_id,
            "pending_confirmation": req.retail_pending,
            "support_enabled": bool(getattr(self, "support_enabled", False)),
            "rules": rules,
        }
        if getattr(req, "retail_support", None) is not None:
            packet["support"] = req.retail_support
        return json.dumps(packet, ensure_ascii=False)


@dataclass
class RetailTurnResult:
    response: str
    success: bool
    agent_type: AgentType
    turn: int
    latency_ms: float
    tools_used: List[str] = field(default_factory=list)
    tool_traces: List[Dict[str, Any]] = field(default_factory=list)
    knowledge_hits: int = 0
    escalated: bool = False
    request_id: str = ""
    prepared_op_ids: List[str] = field(default_factory=list)
    display_appended: List[str] = field(default_factory=list)
    memory_error: str = ""
    response_guard: Dict[str, Any] = field(default_factory=dict)
    workflow: Dict[str, Any] = field(default_factory=dict)
    # 多 Agent 模式下保留实际参与角色、路由与 Composer 事实；
    # 单 Agent 模式保持空值。
    agent_types: List[str] = field(default_factory=list)
    primary_agent: str = ""
    supporting_agents: List[str] = field(default_factory=list)
    routing_reason: str = ""
    routing_confidence: float = 0.0
    composer_used: bool = False
    fallback_used: bool = False
    role_traces: List[Dict[str, Any]] = field(default_factory=list)
    semantic_routing: Dict[str, Any] = field(default_factory=dict)
    # 有限支持模式的可观察状态；关闭时保持空值和原语义。
    support_enabled: bool = False
    support_scope: str = ""
    support_stage: str = ""
    support_state_error: str = ""
    support_context_limit: bool = False
    # 统一循环记录的模型／工具追踪片段与本轮上下文压缩记录。
    spans: List[Dict[str, Any]] = field(default_factory=list)
    context: Dict[str, Any] = field(default_factory=dict)


class RetailService:
    """零售模式的唯一会话入口；API 与 CLI 共用。"""

    def __init__(
        self,
        store: RetailStore,
        agent: RetailAgent,
        memory: Any = None,
        event_log_path: Optional[str] = None,
        case_id: str = "",
        run_id: str = "",
        ledger_summary: Optional[Callable[[], Dict[str, Any]]] = None,
        profile_enabled: bool = False,
        product_runtime: bool = False,
        max_message_chars: int = 4000,
        max_context_chars: int = 12000,
        language: Optional[str] = None,
        support_enabled: bool = False,
        support_max_chars: int = MAX_HANDOFF_CHARS,
        support_v2: bool = False,
        workflow_mode: str = "legacy",
        checkpoint_path: Optional[str | Path] = None,
        existing_checkpoint=None,
        existing_thread_id=None,
        checkpointer=None,
        confirmation_client: Any = None,
        confirmation_model: str = "",
        context_engine: Any = None,
        skill_library: Any = None,
        fact_client: Any = None,
        publish_revision: bool = False,
        plan_client: Any = None,
        adaptive_rag: bool = False,
        task_facts_mode: str = "per_turn",
        memory_recall: str = "legacy",
        public_client: Any = None,
    ):
        self.store = store
        # 为空时不维护请求清单（消融对照）。
        self.plan_client = plan_client
        # 发布前校验并让模型修订一次；关闭时只由发布守卫替换（对照）。
        self.publish_revision = bool(publish_revision)
        self.adaptive_rag = adaptive_rag
        # 为空时不维护事实账本（消融对照）。
        self.fact_client = fact_client
        self.task_facts_mode = task_facts_mode
        self.memory_recall = memory_recall
        self.skill_library = skill_library
        # 为空时沿用两轮可见窗口（消融对照）；否则由完整消息日志编排上下文。
        self.context_engine = context_engine
        self.agent = agent
        # 为空时不调用分类器，执行时由业务库按规则判断确认。
        self.confirmation_client = confirmation_client
        self.public_client = public_client
        self.confirmation_model = confirmation_model
        self.language = str(
            language or getattr(store, "language", "zh")
        ).lower()
        self.memory = memory
        self.event_log_path = (
            Path(event_log_path).expanduser().resolve()
            if event_log_path
            else None
        )
        self.case_id = case_id
        self.run_id = run_id
        self.ledger_summary = ledger_summary
        self.profile_enabled = bool(profile_enabled)
        self.product_runtime = product_runtime
        self.max_message_chars = max(1, int(max_message_chars))
        self.max_context_chars = max(1, int(max_context_chars))
        self.support_enabled = bool(support_enabled)
        self.support_max_chars = max(1000, int(support_max_chars))
        self.support_v2 = support_v2
        self._turn_locks: Dict[tuple[str, str], asyncio.Lock] = {}
        self._traces: Dict[str, Dict[str, Any]] = {}
        self._trace_order: List[str] = []
        self._log_lock = threading.Lock()
        if workflow_mode not in {"legacy", "langgraph"}:
            raise ValueError("workflow_mode 只能是 legacy 或 langgraph")
        self.workflow = None
        if workflow_mode == "langgraph":
            from agents.retail_workflow import RetailWorkflow
            self.workflow = RetailWorkflow(self, checkpoint_path, existing_database=existing_checkpoint,
                                           existing_thread_id=existing_thread_id, checkpointer=checkpointer)

    def _lock_for(self, client_user_id: str, conv_id: str) -> asyncio.Lock:
        key = (client_user_id, conv_id)
        lock = self._turn_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._turn_locks[key] = lock
        return lock

    @staticmethod
    def _pending_brief(pending: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        from agents.retail_agent_observability import pending_brief

        return pending_brief(pending)

    # 每一轮对话的入口
    async def handle_turn(
        self,
        message: str,
        client_user_id: str,
        conv_id: str,
    ) -> RetailTurnResult:
        mode = "multi" if hasattr(self.agent, "orchestrator") else "single"
        with observe_request(mode) as finish:
            text = str(message or "").strip()
            if not text:
                raise ValueError("message 不能为空")
            if len(text) > self.max_message_chars:
                raise ValueError(
                    f"message 超过 {self.max_message_chars} 字符上限；"
                    "请缩短输入后重试。"
                )
            # 获取会话锁
            # 同一个用户的同一个会话，在当前进程内一次只处理一个请求。
            async with self._lock_for(client_user_id, conv_id):
                if self.workflow is not None:
                    result = await self.workflow.handle_turn(text, client_user_id, conv_id)
                else:
                    result = await self._handle_turn_locked(text, client_user_id, conv_id)
            finish(result.success)
            return result

    async def _handle_turn_locked(
        self,
        message: str,
        client_user_id: str,
        conv_id: str,
    ) -> RetailTurnResult:
        context = await self._prepare_turn(message, client_user_id, conv_id)
        response = await self._execute_turn(context)
        return await self._finish_turn(context, response)

    async def _judge_confirmations(self, message, client_user_id, conv_id, turn, pending):
        """在 Agent 运行前由真实用户消息得出确认判定并持久化。"""
        displayed = [p for p in pending if p.get("status") == "displayed"]
        if not displayed or self.confirmation_client is None:
            return
        from agents.retail_confirmation import classify_confirmations

        history = self.store.visible_history(client_user_id, conv_id, full_refund_reply=False)
        previous = next((h["content"] for h in reversed(history) if h.get("role") == "assistant"), "")
        with live_events.span("step", "confirmation_judge", pending=[p.get("op_id") for p in displayed]) as live:
            decisions = await classify_confirmations(self.confirmation_client, self.confirmation_model,
                                                     message, previous, displayed)
            live.set(decisions=decisions)
        if decisions is not None:
            self.store.record_confirmation_decisions(client_user_id, conv_id, turn, decisions, "classifier")

    async def _update_facts(self, message, client_user_id, conv_id, turn) -> Dict[str, Any]:
        """抽取本轮用户陈述的事实增量并校验引用后记账；同一轮只处理一次。"""
        if self.fact_client is None:
            return {}
        from memory.task_facts import apply_ops, extract, is_social_turn

        facts, processed = self.store.task_facts(client_user_id, conv_id)
        if processed >= turn:
            return {"skipped": "already_processed"}
        trigger = "per_turn"
        if self.task_facts_mode == "event_driven":
            if is_social_turn(message):
                self.store.save_task_facts(client_user_id, conv_id, facts, turn)
                live_events.emit("check", "task_facts_trigger", decision="safe_skip")
                return {"skipped": "no_fact_change", "trigger": "standalone_social"}
            trigger = "conservative_fallback"
        history = self.store.visible_history(client_user_id, conv_id, full_refund_reply=False)
        previous = next((h["content"] for h in reversed(history) if h.get("role") == "assistant"), "")
        with live_events.span("step", "task_facts") as live:
            ops = await extract(self.fact_client, self.confirmation_model, facts, previous, message)
            live.set(ops=ops, trigger=trigger)
        if ops is None:
            return {"error": "extraction_failed", "trigger": trigger}
        out = apply_ops(facts, ops, message, turn)
        live_events.emit("check", "task_facts_validate", accepted=out["accepted"], rejected=out["rejected"])
        self.store.save_task_facts(client_user_id, conv_id, out["facts"], turn)
        return {"status": "extracted", "trigger": trigger,
                "accepted": [a["action"] for a in out["accepted"]],
                "rejected": [r["reason"] for r in out["rejected"]]}

    async def _update_plan(
        self,
        message,
        client_user_id,
        conv_id,
        turn,
        after_event_id,
        pending_before=(),
    ) -> Dict[str, Any]:
        """抽取本轮用户提出或放弃的请求并校验引用后更新清单；同一轮只处理一次。"""
        if self.plan_client is None:
            return {}
        from agents.retail_plan import apply_ops, can_skip_extraction, extract

        plan, processed = self.store.request_plan(client_user_id, conv_id)
        if processed >= turn:
            return {"error": "plan_turn_invalid"}
        skip_reason = can_skip_extraction(
            plan,
            pending_before,
            message,
            language=self.language,
            allow_pure_confirmation=(self.language == "zh" and self.confirmation_client is not None),
        )
        if skip_reason is not None:
            self.store.save_request_plan(client_user_id, conv_id, plan, turn)
            live_events.emit("check", "request_plan_skipped", turn=turn, reason=skip_reason)
            return {
                "processed_turn": turn,
                "accepted": [],
                "rejected": [],
                "clarification": None,
                "write_unresolved": False,
                "rejected_links": [],
                "only_rejected_links": False,
                "skipped": skip_reason,
            }
        history = self.store.visible_history(client_user_id, conv_id, full_refund_reply=False)
        previous = next((h["content"] for h in reversed(history) if h.get("role") == "assistant"), "")
        with live_events.span("step", "request_plan") as live:
            ops = await extract(self.plan_client, self.confirmation_model, plan, previous, message)
            live.set(ops=ops)
        if ops is None:
            return {"error": "extraction_failed"}
        out = apply_ops(plan, ops, message, previous, turn, after_event_id)
        live_events.emit("check", "request_plan_validate", accepted=out["accepted"], rejected=out["rejected"])
        self.store.save_request_plan(client_user_id, conv_id, out["plan"], turn)
        rejected_links = [{key: row.get(key) for key in ("goal_id", "kind", "order_id", "reason")}
                          for row in out["rejected"] if row["action"] == "link"]
        return {"processed_turn": turn, "accepted": [a["action"] for a in out["accepted"]],
                "rejected": [r["reason"] for r in out["rejected"]],
                "clarification": out["clarification"],
                "write_unresolved": bool(ops.get("clarify") or out["rejected"]),
                "rejected_links": rejected_links,
                "only_rejected_links": bool(rejected_links) and not (ops.get("clarify") or out["accepted"])
                and len(rejected_links) == len(out["rejected"])}

    def _refresh_plan(self, client_user_id, conv_id, pending, nudged=(), *, events=None) -> Dict[str, Any]:
        """按业务记录刷新清单进度并持久化；不改变已抽取到的轮次。"""
        from agents.retail_plan import refresh

        plan, processed = self.store.request_plan(client_user_id, conv_id)
        if events is None:
            events = self.store.list_events(client_user_id, conv_id)
        plan = refresh(plan, events, pending)
        if nudged:
            plan["nudged"] = sorted(set(plan.get("nudged") or []) | set(nudged))
        self.store.save_request_plan(client_user_id, conv_id, plan, processed)
        return plan

    def _has_v2_policy_corpus(self) -> bool:
        """Only USD Knowledge V2 includes RRV2.POL/FAQ segments; Lite and cn-v1 use fixed policy prompts."""
        from mcp_tools import retail_market
        from agents.retail_tools import RetailV2KnowledgeTool

        if retail_market.CN or self.agent is None:
            return False
        orchestrator = getattr(self.agent, "orchestrator", None)
        if orchestrator is not None:
            pool = getattr(orchestrator, "_pool", {}) or {}
            for ag in pool.values():
                getter = getattr(ag, "get_tools", None)
                if callable(getter) and isinstance((getter() or {}).get("search_knowledge_base"), RetailV2KnowledgeTool):
                    return True
            return False
        getter = getattr(self.agent, "get_tools", None)
        if callable(getter):
            return isinstance((getter() or {}).get("search_knowledge_base"), RetailV2KnowledgeTool)
        return False

    async def _prepare_turn(self, message, client_user_id, conv_id):
        t0 = time.monotonic()
        # 进程重启后仍从真实会话事件末尾开始，不能重用历史成功。
        facts_started = time.perf_counter()
        events_before = self.store.list_events(client_user_id, conv_id)
        first_event_id = int(events_before[-1]["event_id"]) if events_before else 0
        facts_read_ms = (time.perf_counter() - facts_started) * 1000
        turn = self.store.begin_turn(client_user_id, conv_id)
        memory_error = ""
        pending_before = self.store.active_pending(client_user_id, conv_id)
        previous_refund, query = self._refund_context(message, client_user_id, conv_id, turn, pending_before)
        target_ids = withdrawal_targets(message, pending_before)
        withdrawal = None
        if target_ids is not None:
            withdrawal = self._withdraw_pending(client_user_id, conv_id, target_ids, pending_before)
            if self.plan_client is not None and target_ids:
                from agents.retail_plan import reconcile_withdrawals

                prior_plan, processed = self.store.request_plan(client_user_id, conv_id)
                events = [event for event in self.store.list_events(client_user_id, conv_id)
                          if event["event_id"] > first_event_id]
                updated = reconcile_withdrawals(prior_plan, pending_before, events, turn)
                if updated != prior_plan:
                    self.store.save_request_plan(client_user_id, conv_id, updated, processed)
            pending_before = self.store.active_pending(client_user_id, conv_id)
        bound_user_id = self.store.bound_user_id(client_user_id, conv_id)
        closed_confirmation = (
            closed_cancel_confirmation(message, events_before)
            if bound_user_id and not pending_before and withdrawal is None else None
        )
        pending_brief = self._pending_brief(pending_before)
        # 确认判定、事实抽取与请求清单互不依赖，并行执行以免增加轮延迟。
        _, facts_update, plan_update = await asyncio.gather(
            self._judge_confirmations(message, client_user_id, conv_id, turn,
                                      [] if withdrawal is not None else pending_before),
            self._update_facts(message, client_user_id, conv_id, turn),
            self._update_plan(
                message, client_user_id, conv_id, turn, first_event_id,
                pending_before=[] if withdrawal is not None else pending_before,
            )
            if closed_confirmation is None else asyncio.sleep(0, result={}))
        # 根据已有业务事件和待确认记录刷新请求清单
        plan = self._refresh_plan(client_user_id, conv_id, pending_before) if self.plan_client is not None else None

        support_record: Optional[Dict[str, Any]] = None
        support_state_error = ""
        support_blocked = False
        if self.support_enabled:
            try:
                support_record = self.store.load_support_state(
                    client_user_id, conv_id
                )
            except SupportStateError as ex:
                support_state_error = str(ex)
                logger.warning("支持记录读取失败: %s", ex)
                if not pending_before:
                    support_blocked = True

        if self.support_v2 and support_record and "v2_pairing_active" not in support_record:
            # An existing legacy conversation may still have a return task, but its
            # historical retrievals do not establish V2 pairing eligibility.
            support_record = {**support_record, "v2_pairing_active": False,
                              "suggestions": [], "retrieved_evidence": [], "taken_steps": []}
        support_analyzer = analyze_v2_support_turn if self.support_v2 else analyze_message
        analyzer_options = {}
        from mcp_tools.retail_evidence import public_policy_topic

        public_policy = (public_policy_topic(message) if self.language != "en"
                         and query is None and withdrawal is None
                         and self._has_v2_policy_corpus() else "")
        if self.support_v2:
            analyzer_options["policy_only"] = bool(public_policy)
        analysis = (
            support_analyzer(
                message,
                support_record,
                bound_user_id,
                has_pending=bool(pending_before),
                **analyzer_options,
            )
            if self.support_enabled
            else SupportAnalysis()
        )
        if support_blocked:
            analysis = SupportAnalysis(scope_state="inactive")
        # 取消、转排查或转人工时，先使未提交的待确认详情失效，避免旧详情
        # 在流程退出后仍被下一轮确认提交。失败沿用显式支持状态错误。
        if (
            self.support_enabled
            and not support_blocked
            and withdrawal is None
            and analysis.return_flow_action
            in ("switch_to_troubleshooting", "human")
            and pending_before
        ):
            try:
                self.store.cancel_pending(
                    client_user_id,
                    conv_id,
                    f"return_flow_{analysis.return_flow_action}",
                )
                pending_before = self.store.active_pending(
                    client_user_id, conv_id
                )
                pending_brief = self._pending_brief(pending_before)
            except SupportStateError as ex:
                support_state_error = str(ex)
                support_blocked = True
                analysis = SupportAnalysis(scope_state="inactive")
                logger.warning("取消待确认退货失败: %s", ex)
        support_packet = None
        if self.support_enabled and analysis.relevant and not support_blocked:
            support_packet = build_support_packet(
                support_record,
                analysis,
                message,
                turn,
                bound_user_id,
                pending_brief,
                max_chars=self.support_max_chars,
            )

        from core.retail_semantic_router import task_view, visible_history

        context_text = ""
        memory_on_demand = self.memory_recall == "on_demand"
        history = self.store.visible_history(client_user_id, conv_id, full_refund_reply=False) or visible_history(support_record)
        if self.memory is not None:
            try:
                profile_access = (
                    {"include_profile": bool(bound_user_id) and self.profile_enabled,
                     "profile_user_id": bound_user_id}
                    if self.product_runtime else {}
                )
                if memory_on_demand:
                    from agents.retail_plan import open_goals
                    from memory.task_facts import is_social_turn

                    standalone_faq = message.strip().rstrip("?？") in {
                        "你们支持哪些支付方式", "商店支持哪些支付方式",
                        "What payment methods do you accept", "What payment methods does the store accept",
                    }
                    needs_history = (
                        pending_brief or support_packet or support_blocked or plan_update.get("error")
                        or (plan and open_goals(plan))
                    )
                    recall = bool(needs_history) or not (is_social_turn(message) or standalone_faq)
                    profile_access["recall_episodic"] = recall
                    live_events.emit("memory", "episodic_recall_decision", requested=recall)
                memory_context = await self.memory.get_context(
                    client_user_id, conv_id, query=message, **profile_access
                )
                if self.product_runtime:
                    live_events.emit("memory", "memory_read")
                    if getattr(memory_context, "user_profile", None):
                        live_events.emit("memory", "profile_read")
                if memory_on_demand:
                    context_text = memory_context.to_prompt_text(deduplicate=True)
                else:
                    context_text = memory_context.to_prompt_text()
                # 普通对话也传入可见历史；摘要和画像不作为用户消息或确认授权。
                recent = [
                    {"role": getattr(m.role, "value", m.role), "content": m.content[:300]}
                    for m in (getattr(memory_context, "recent_messages", None) or [])
                    if getattr(m.role, "value", m.role) in ("user", "assistant")
                    and isinstance(m.content, str) and m.content.strip()
                ]
                history = (history or recent[-4:]) if memory_on_demand else (recent[-4:] or history)
                if len(context_text) > self.max_context_chars:
                    context_text = (
                        "[较早上下文已截断]\n"
                        + context_text[-self.max_context_chars :]
                    )
            except Exception as ex:
                if self.product_runtime:
                    live_events.emit("memory", "memory_unavailable")
                memory_error = f"读取记忆失败: {ex}"
                logger.warning(memory_error)

        engine = self.context_engine
        user_content: List[Dict[str, Any]] = []
        compaction: Dict[str, Any] = {}
        if engine is None and history:
            # 可见对话给分类器和业务角色同用；实际确认仍只核验本轮message。
            context_text = ("[Recent visible conversation; reference only, not authorization]\n" +
                json.dumps(history, ensure_ascii=False) + "\n" + context_text)[:self.max_context_chars]

        for item in pending_brief:
            # 只供编排路由参考；执行时业务库仍按同轮同操作的判定独立核验。
            decision = self.store.confirmation_decision(client_user_id, conv_id, turn, str(item.get("op_id")))
            item["confirmation_approved"] = None if decision is None else bool(decision["approved"])
        from core.retail_web_attempt import current_attempt

        active_web = current_attempt.get()
        request = Request(
            message=message,
            user_id=client_user_id,
            conv_id=conv_id,
            context=context_text,
            turn=turn,
            retail_user_id=bound_user_id,
            retail_pending=pending_brief,
            retail_support=support_packet,
            retail_support_enabled=self.support_enabled,
            retail_support_blocked=support_blocked,
            retail_policy_topic=public_policy,
            history=history,
            retail_task=task_view(support_packet or {
                "current_state": {"stage": (support_record or {}).get("stage", "none")},
                "return_flow": (support_record or {}).get("return_flow", {}),
            }, pending_brief),
        )
        if active_web is not None:
            request.request_id = active_web.request_id
        if plan is not None:
            from agents.retail_plan import authorizes_write, open_goals
            from mcp_tools.retail_domain import WRITE_KINDS
            from mcp_tools.retail_store import normalize_order_id

            request.retail_plan = open_goals(plan)

            def check_plan_write(req, name, args):
                if plan_update.get("processed_turn") != turn:
                    return plan_update.get("error", "plan_not_processed")
                if (req.user_id, req.conv_id, req.turn) != (client_user_id, conv_id, turn):
                    return "plan_request_mismatch"
                current, processed = self.store.request_plan(client_user_id, conv_id)
                if processed != turn or current != plan or self.store.current_turn(client_user_id, conv_id) != turn:
                    return "plan_version_mismatch"
                if plan_update.get("write_unresolved"):
                    return "plan_requires_clarification"
                principal = self.store.bound_user_id(client_user_id, conv_id)
                kind = WRITE_KINDS[name]
                if not principal or (kind == "modify_user_address" and args.get("user_id") not in (None, principal)):
                    return "plan_principal_unverified"
                if not authorizes_write(current, kind, normalize_order_id(args.get("order_id"))):
                    return "plan_target_unverified"
                return None

            request.retail_plan_check = check_plan_write
            if plan_update.get("error"):
                live_events.emit("check", "request_plan_unavailable", turn=turn, reason=plan_update["error"])
        if self.adaptive_rag:
            from agents.retail_citations import protect_citations
            request.retail_citation_guard = protect_citations
        if self.publish_revision and query is None:
            def publish_check(text, traces):
                # Keep the existing revision trigger set. New checks run on the final reply only.
                pending_now = self.store.active_pending(client_user_id, conv_id)
                session = self.store.list_events(client_user_id, conv_id)
                bound_now = self.store.bound_user_id(client_user_id, conv_id)
                checked = constrain_response(
                    text, traces=list(traces) + self._order_evidence(
                        client_user_id, conv_id, text, bound_now, pending_now, traces),
                    events=[e for e in session if int(e["event_id"]) > first_event_id],
                    pending_before=pending_before, pending_after=pending_now, turn=turn, bound_user_id=bound_now,
                    language=self.language, session_events=session,
                    user_order_ids=self._user_order_ids(client_user_id, conv_id, message),
                    claim_order_ids=self._mentioned_order_ids(message),
                    check_business_claims=False)
                return list(checked.record.get("findings") or [])

            request.publish_check = publish_check
        if self.skill_library is not None:
            request.retail_skills = self.skill_library
            request.loaded_skills = self._loaded_skills(client_user_id, conv_id)
        if engine is not None:
            compaction = await engine.prepare(client_user_id, conv_id, turn)
            state: Dict[str, Any] = {"turn": turn, "bound_user_id": bound_user_id,
                                     "pending_confirmation": pending_brief, "task": request.retail_task,
                                     "recent_events": [{"kind": e["event_type"], "order_id": e.get("order_id"),
                                                        "op_id": e.get("op_id")} for e in events_before[-6:]]}
            if self.fact_client is not None:
                from memory.task_facts import state_view

                state["user_facts"] = state_view(self.store.task_facts(client_user_id, conv_id)[0])
            if plan is not None:
                from agents.retail_plan import plan_view

                state["requests"] = plan_view(plan)
            if support_packet is not None:
                state["support"] = support_packet
            if context_text:
                state["memory"] = context_text
            user_content = engine.user_blocks(turn, state, message)
            live_events.emit("context", "compile", compaction=compaction, state=state, user_blocks=user_content)
            # 完整历史已在消息中，不再注入背景消息对；各角色按自身工具集渲染同一份日志。
            request.context = ""
            request.transcript = []
            request.spans = []
            turn_extra: List[Dict[str, Any]] = []

            def view(agent, tools):
                extra = agent._transient_blocks(request)
                is_primary = getattr(agent, "_is_primary", None)
                if extra and (is_primary is None or is_primary(request)):
                    # 主执行角色看到的附加块随本轮用户消息写入日志，使其下一轮前缀与本轮一致。
                    turn_extra[:] = extra
                historical_states = []
                public_candidates = {} if engine.adaptive else None
                messages = engine.view(client_user_id, conv_id, user_content, tools.keys(), extra=extra,
                                       historical_states=historical_states, public_candidates=public_candidates,
                                       before_turn=turn - engine.keep_recent_turns,
                                       memory_state=state if memory_on_demand and context_text else None)
                if engine.adaptive or engine.soft_estimator is not None:
                    from core.context_selection import select_request, selected_product

                    product = selected_product(message, state, agent.agent_type.value) if engine.adaptive else None
                    request.select_context = lambda payload: select_request(
                        engine, payload, state, historical_states, public_candidates, product, engine.soft_estimator,
                    )
                request.compact_context = lambda payload, project, ceiling: engine.compact_request(
                    payload, state, historical_states, project, ceiling)
                return messages

            request.context_view = view

        return {
            "t0": t0,
            "first_event_id": first_event_id,
            "facts_read_ms": facts_read_ms,
            "turn": turn,
            "memory_error": memory_error,
            "pending_before": pending_before,
            "refund_context": (previous_refund, query),
            "withdrawal": withdrawal,
            "closed_confirmation": closed_confirmation,
            "support_record": support_record,
            "model_support": self.support_v2 and self.support_enabled,
            "support_state_error": support_state_error,
            "support_blocked": support_blocked,
            "analysis": analysis,
            "request": request,
            "user_content": user_content,
            "turn_extra": turn_extra if engine is not None else [],
            "compaction": {**compaction, **({"facts_update": facts_update} if facts_update else {}),
                           **({"plan_update": plan_update} if plan_update else {})},
        }

    def _withdraw_pending(self, client_user_id, conv_id, op_ids, pending_before=()):
        english = self.language == "en"
        withdrawn = self.store.cancel_pending(client_user_id, conv_id, "user_withdrawal", op_ids=op_ids)
        complete = bool(op_ids) and withdrawn == len(op_ids)
        if complete:
            order_ids = ", ".join(dict.fromkeys(
                row["order_id"] for row in pending_before if row["op_id"] in op_ids and row.get("order_id")
            ))
            text = "The pending request was withdrawn." if english else "已撤回待确认操作。"
            if order_ids:
                text += f" Affected order(s): {order_ids}." if english else f"涉及订单 {order_ids}。"
        elif not op_ids:
            text = ("Please specify which pending request to withdraw."
                    if english else "请指明要撤回的待确认操作。")
        else:
            events = self.store.list_events(client_user_id, conv_id)
            executed = any(event["op_id"] in op_ids and
                           (event["event_type"].endswith("_executed") or event["event_type"] == "return_requested")
                           for event in events)
            text = ("The requested withdrawal could not be completed because an operation was already executed."
                    if english else "部分或全部操作已执行，无法完成全部撤回。") if executed else (
                    "The requested withdrawal could not be completed because the pending state changed."
                    if english else "待确认状态已变化，无法完成全部撤回。")
            if withdrawn:
                text += (f" Pending requests withdrawn: {withdrawn}." if english
                         else f"已撤回 {withdrawn} 项待确认操作。")
        return AgentResponse(agent_type=AgentType.RETAIL, content=text,
                             success=complete, latency_ms=0.0)

    async def _execute_turn(self, context):
        if context["withdrawal"] is not None:
            return context["withdrawal"]
        if event := context.get("closed_confirmation"):
            english = self.language == "en"
            order = event["order_id"]
            if event["event_type"] == "cancel_cancelled":
                text = (f"The preview for order {order} was withdrawn and cannot be confirmed." if english else
                        f"订单 {order} 的预览已撤回，无法按原预览确认。")
            else:
                text = (f"The cancellation for order {order} was already processed." if english else
                        f"订单 {order} 的取消操作已处理，无需再次确认。")
            return AgentResponse(agent_type=AgentType.RETAIL, content=text, success=True, latency_ms=0.0)
        request = context["request"]
        support_blocked = context["support_blocked"]
        if support_blocked:
            response = AgentResponse(
                agent_type=AgentType.RETAIL,
                content=(
                    "The support work record could not be read "
                    "(SUPPORT_STATE_ERROR). To avoid acting on inconsistent "
                    "state, I did not start a new support or return operation. "
                    "Existing business records were not replayed. Please try "
                    "again later."
                    if self.language == "en"
                    else "支持工作记录读取失败（SUPPORT_STATE_ERROR）。"
                    "为避免在不一致状态下继续，我没有执行新的支持或退货操作，"
                    "已有业务记录也不会被自动重放。请稍后重试。"
                ),
                success=False,
                latency_ms=0.0,
            )
        else:
            from agents import public_pairing
            if public_pairing.eligible(context, self.language):
                if selection := public_pairing.model_request(context):
                    from agents.retail_multi_agent import RetailTechnicalAgent
                    return await RetailTechnicalAgent.public_support(
                        self.public_client, self.confirmation_model, context, selection)
                text = await public_pairing.answer(self.public_client, self.confirmation_model, request.message)
                context["public_pairing_answer"] = text
                return AgentResponse(agent_type=AgentType.RETAIL, content=text, success=True, latency_ms=0.0)
            response = await self.agent.handle(request)
        return response

    # 读取本轮业务事件。使用 Response Guard 校验回复。确保待确认详情完整展示。更新 pending_actions 展示状态。保存可见对话记录。
    async def _finish_turn(self, context, response):
        t0 = context["t0"]
        first_event_id = context["first_event_id"]
        facts_read_ms = context["facts_read_ms"]
        turn = context["turn"]
        memory_error = context["memory_error"]
        pending_before = context["pending_before"]
        support_record = context["support_record"]
        support_state_error = context["support_state_error"]
        support_blocked = context["support_blocked"]
        analysis = context["analysis"]
        request = context["request"]
        message = request.message
        client_user_id, conv_id = request.user_id, request.conv_id
        text = str(response.content or "").strip()
        draft = text
        if any(trace.get("blocked_by") == "request_plan" for trace in response.tool_traces or ()):
            text = ("I could not verify the requested operation against the current request plan."
                    if self.language == "en" else "本轮无法核实操作与请求清单的一致性。")
        meta = dict(response.meta or {})
        facts_started = time.perf_counter()
        pending_after = self.store.active_pending(client_user_id, conv_id)
        session_events = self.store.list_events(client_user_id, conv_id)
        new_events = [item for item in session_events if int(item["event_id"]) > first_event_id]
        current_bound_user = self.store.bound_user_id(client_user_id, conv_id)
        facts_read_ms += (time.perf_counter() - facts_started) * 1000
        plan = None
        if self.plan_client is not None:
            nudged = getattr(request, "plan_handoff_nudged", None) or ()
            plan = self._refresh_plan(client_user_id, conv_id, pending_after, nudged, events=session_events)
        prepared = [
            item
            for item in pending_after
            if item.get("status") == "prepared"
            and int(item.get("prepared_turn") or 0) == turn
        ]

        appended = [str(item["op_id"]) for item in prepared
                    if str(item.get("display_text") or "").strip() not in text]
        plan_update = context["compaction"].get("plan_update")
        withdrawal = context["withdrawal"]
        if withdrawal is not None and withdrawal.success and plan_update and plan_update.get("clarification"):
            # This turn handled a verified withdrawal instead of dispatching another action.
            plan_update = {**plan_update, "clarification": None}
        closed_confirmation = context.get("closed_confirmation")
        guard_events = ([closed_confirmation] if closed_confirmation and
                        closed_confirmation["event_type"] == "cancel_executed" else new_events)
        prior_refund, query = context["refund_context"] if "refund_context" in context else self._refund_context(
            message, client_user_id, conv_id, turn, pending_before)
        refund_reply = None
        traces = list(response.tool_traces or [])
        if query is not None:
            target = self._refund_target(query, prior_refund, current_bound_user, pending_after, plan)
            result = None
            if target and current_bound_user:
                try:
                    read = self.store.get_order_details(client_user_id, conv_id, target, include_refund_methods=True)
                    order = read.get("order") or {}
                    if read.get("success") and (order.get("order_id"), order.get("user_id")) == (
                        target, current_bound_user
                    ):
                        result = read
                except (sqlite3.Error, RetailStoreError, json.JSONDecodeError):
                    logger.warning("Unable to read the scoped refund order", exc_info=True)
            refund_reply = render_refund(bound=bool(current_bound_user), target=target,
                                         result=result, english=self.language == "en",
                                         include_order_status=query.include_order_status,
                                         status_only=query.status_only,
                                         repeat_cancel=query.repeat_cancel and not pending_after and not any(
                                             g.get("status") in ("open", "awaiting_confirmation")
                                             for g in (plan or {}).get("goals", [])),
                                         claimed_cents=query.claimed_cents)
        citation_reason = ""
        if request.retail_citation_guard is not None and refund_reply is None:
            text, citation_reason = request.retail_citation_guard(text, request, traces, language=self.language)
        guarded = constrain_response(
            text, traces=traces if refund_reply is not None else traces + self._order_evidence(
                client_user_id, conv_id, text, current_bound_user, pending_after, traces),
            events=guard_events,
            pending_before=pending_before, pending_after=pending_after, turn=turn,
            bound_user_id=current_bound_user,
            session_events=session_events,
            user_order_ids=self._user_order_ids(client_user_id, conv_id, message),
            claim_order_ids=self._mentioned_order_ids(message),
            language=self.language,
            request_plan=plan,
            plan_update=plan_update,
            refund_reply=refund_reply,
        )
        focus = refund_reply.order_id if refund_reply is not None else self._verified_order_focus(
            message, current_bound_user, traces, guard_events)
        if focus:
            guarded.record.update(refund_focus=focus, refund_focus_owner=current_bound_user)
        if refund_reply is not None:
            if focus:
                guarded.record["refund_query_order"] = focus
            if refund_reply.needs_details:
                guarded.record["refund_query_pending"] = True
                if not current_bound_user and target:
                    guarded.record["refund_requested_order"] = target
        if "unknown_action_result" in guarded.record["findings"]:
            response.success = False
        if citation_reason:
            guarded.record["citation_guard"] = citation_reason
        guarded.record["facts_read_ms"] = round(facts_read_ms, 3)
        text = guarded.text
        if guarded.record.get("recovery_signature"):
            previous = self.store.last_response_guard(client_user_id, conv_id)
            same = (previous.get("turn") in (turn - 1, turn)
                    and previous.get("recovery_signature") == guarded.record["recovery_signature"])
            count = int(previous.get("recovery_count") or 0) if same else 0
            count = count if same and previous.get("turn") == turn else min(2, count + 1)
            guarded.record["recovery_count"] = count
            if count >= 2:
                # 相同事实下再次被拦截是处理失败，不能持续向用户假装正在核实。
                response.success = False
                guarded.record["terminal"] = True
                text += ("\nThis attempt has stopped because I still cannot verify the details. "
                         "You can provide the requested information or ask for a human."
                         if self.language == "en" else
                         "\n相同问题仍无法核实，本次处理已停止。您可补充上述信息，或明确要求人工协助。")
        previews = {}
        display_failed: List[str] = []
        for item in prepared:
            display_text = str(item.get("display_text") or "").strip()
            if not display_text:
                continue
            op_id = str(item["op_id"])
            if display_text in text:
                previews[op_id] = op_id in appended
            else:
                display_failed.append(op_id)

        if not text:
            text = (
                "Sorry, I cannot complete this request right now. Please try "
                "again shortly."
                if self.language == "en"
                else "抱歉，我暂时无法完成这次处理，请稍后重试。"
            )

        support_stage = ""
        support_limit = False
        support_to_publish = None
        if (
            self.support_enabled
            and not support_blocked
            and (analysis.scope_state == "active"
                 or self.support_v2 and support_record is not None
                 and support_record.get("v2_pairing_active") is True
                 and analysis.pairing_scope_active is False)
        ):
            try:
                pending_after = self.store.active_pending(
                    client_user_id, conv_id
                )
                if self.support_v2:
                    pending_after = [
                        {**item, "status": "displayed"} if str(item.get("op_id")) in previews else item
                        for item in pending_after
                    ]
                updated = update_support_record(
                    support_record,
                    analysis,
                    message,
                    turn,
                    text,
                    list(response.tool_traces or []),
                    pending_after=pending_after,
                    public_pairing=self.support_v2 and context.get("public_pairing_answer") == text,
                )
                if self.support_v2:
                    support_to_publish = updated
                else:
                    self.store.save_support_state(client_user_id, conv_id, updated)
                support_stage = str(updated.get("stage") or "")
                support_limit = SUPPORT_CONTEXT_LIMIT in (
                    updated.get("limit_flags") or []
                )
                support_record = updated
            except SupportStateError as ex:
                # 业务写入已完成时只报告支持记录失败，不回放任何业务动作。
                support_state_error = str(ex)
                logger.warning("支持记录保存失败: %s", ex)
        if support_state_error and not support_blocked:
            detail = ("" if refund_reply is not None else
                      f": {support_state_error}" if self.language == "en" else f"：{support_state_error}")
            note = (
                f"\n\n[SUPPORT_STATE_ERROR] Support work record error{detail}. Existing business results were not "
                "replayed."
                if self.language == "en"
                else f"\n\n[SUPPORT_STATE_ERROR] 支持工作记录出错{detail}。已有业务结果不会被自动重放。"
            )
            text = f"{text}{note}"

        if self.memory is not None:
            from memory.conversation_memory import MsgRole

            stage = "memory"
            try:
                await self.memory.add_message(client_user_id, conv_id, MsgRole.USER, message)
                if self.profile_enabled:
                    profile_user = self.store.bound_user_id(client_user_id, conv_id) if self.product_runtime else None
                    if profile_user is not None or not self.product_runtime:
                        stage = "profile"
                        options = {"profile_user_id": profile_user} if self.product_runtime else {}
                        await self.memory.update_profile(client_user_id, conv_id, **options)
            except (BudgetExceeded, TurnRequestLimitExceeded) as ex:
                from core.context_engine import ContextEngine

                transcript = [
                    {**exchange, "assistant": [block for block in exchange["assistant"] if block.get("type") == "tool_use"]}
                    for exchange in request.transcript or []
                ]
                rows = ContextEngine.log_rows([{"type": "text", "text": message}], transcript, None)
                self.store.save_interrupted_turn(client_user_id, conv_id, turn, message, rows, {
                    "stage": stage, "error_type": type(ex).__name__, "reason": str(ex),
                    "first_event_id": first_event_id, "request_id": request.request_id,
                })
                raise
            except Exception as ex:
                memory_error = f"写入记忆失败: {ex}"
                logger.warning(memory_error)

        rows = None
        if self.context_engine is not None and context.get("user_content"):
            self.context_engine.calibrate(client_user_id, conv_id, request.spans or [])
            rows = self.context_engine.log_rows(
                context["user_content"] + list(context.get("turn_extra") or []), request.transcript or [], text)
        if context.get("model_advice") and not support_state_error:
            from agents.public_pairing import published_case
            from agents.retail_support import new_support_record
            if case := published_case(context, text):
                support_to_publish = dict(support_record or new_support_record(turn), model_case=case,
                                          v2_pairing_active=False, last_turn=turn)
        if support_to_publish is not None:
            try:
                display_failed.extend(self.store.publish_turn(
                    client_user_id, conv_id, turn, message, text, rows, guarded.record, previews,
                    support_state=support_to_publish,
                ))
            except SupportStateError as ex:
                # The publish transaction rolled back. Retain the original business
                # result and publish the visible error without replaying any action.
                support_state_error = str(ex)
                support_stage, support_limit = "", False
                detail = "" if refund_reply is not None else f"：{ex}"
                text += f"\n\n[SUPPORT_STATE_ERROR] 支持工作记录出错{detail}。已有业务结果不会被自动重放。"
                if rows is not None:
                    rows = self.context_engine.log_rows(
                        context["user_content"] + list(context.get("turn_extra") or []), request.transcript or [], text)
                display_failed.extend(self.store.publish_turn(
                    client_user_id, conv_id, turn, message, text, rows, guarded.record, previews,
                ))
        else:
            display_failed.extend(self.store.publish_turn(
                client_user_id, conv_id, turn, message, text, rows, guarded.record, previews,
            ))
        live_events.emit("guard", "response_guard", draft=draft, final=text, record=guarded.record)
        if self.memory is not None:
            try:
                # Publication must never start a model request that can stop the turn.
                await self.memory.add_message(client_user_id, conv_id, MsgRole.ASSISTANT, text, compact=False)
                if self.product_runtime:
                    live_events.emit("memory", "memory_write")
            except Exception as ex:
                if self.product_runtime:
                    live_events.emit("memory", "memory_unavailable")
                memory_error = f"写入已发布回复失败: {ex}"
                logger.warning(memory_error)

        latency_ms = (time.monotonic() - t0) * 1000
        new_events = [
            item for item in self.store.list_events(client_user_id, conv_id)
            if int(item["event_id"]) > first_event_id
        ]
        escalated = any(item["event_type"] == "handoff_requested" for item in new_events)
        result = RetailTurnResult(
            response=text,
            success=bool(response.success),
            agent_type=AgentType.RETAIL,
            turn=turn,
            latency_ms=round(latency_ms, 1),
            tools_used=list(response.tools_used),
            tool_traces=list(response.tool_traces),
            knowledge_hits=int(response.knowledge_hits),
            escalated=escalated,
            request_id=request.request_id,
            prepared_op_ids=[str(item["op_id"]) for item in prepared],
            display_appended=appended,
            memory_error=memory_error,
            response_guard=guarded.record,
            agent_types=list(meta.get("agent_types") or []),
            primary_agent=str(meta.get("primary_agent") or ""),
            supporting_agents=list(meta.get("supporting_agents") or []),
            routing_reason=str(meta.get("routing_reason") or ""),
            routing_confidence=float(meta.get("routing_confidence") or 0.0),
            composer_used=bool(meta.get("composer_used")),
            fallback_used=bool(meta.get("fallback_used")),
            role_traces=list(meta.get("role_traces") or []),
            semantic_routing=dict(request.retail_routing),
            support_enabled=self.support_enabled,
            support_scope=(
                analysis.scope_state if self.support_enabled else ""
            ),
            support_stage=support_stage,
            support_state_error=support_state_error,
            support_context_limit=support_limit,
            spans=list(request.spans or []),
            context=dict(context.get("compaction") or {}),
        )
        event = dict(
            result=result,
            message=message,
            client_user_id=client_user_id,
            conv_id=conv_id,
            bound_user_id=request.retail_user_id,
            pending_before=pending_before,
            new_events=new_events,
            display_failed=display_failed,
        )
        if self.workflow is None:
            self._record_turn_event(**event)
            self._record_trace(result, client_user_id, conv_id)
        else:
            context["event"] = event
        return result

    def _loaded_skills(self, client_user_id, conv_id) -> List[str]:
        """本会话此前成功加载过的 Skill；只来自消息日志中的真实工具结果。"""
        from agents.retail_agent_observability import loaded_skills_from_log

        return loaded_skills_from_log(self.store.conversation_log(client_user_id, conv_id))

    @staticmethod
    def _mentioned_order_ids(text):
        from agents.retail_agent_observability import mentioned_order_ids

        return mentioned_order_ids(text)

    def _user_order_ids(self, client_user_id, conv_id, message) -> set:
        """本会话用户消息中出现过的订单号（含本轮），只用于允许复述，不作为订单事实证据。"""
        texts = [message] + [h["content"] for h in self.store.visible_history(client_user_id, conv_id)
                             if h.get("role") == "user"]
        for row in self.store.conversation_log(client_user_id, conv_id):
            if row["kind"] == "user":
                texts += [b.get("text", "") for b in row["content"] if b.get("type") == "text"]
        return self._mentioned_order_ids("\n".join(text for text in texts if text))

    def _refund_context(self, message, client_user_id, conv_id, turn, pending):
        previous = self.store.last_response_guard(client_user_id, conv_id)
        if previous.get("turn") != turn - 1:
            previous = {}
        mentioned = refund_order_ids(message)
        pending_targets = {item.get("order_id") for item in pending}
        has_pending = bool(pending and (not mentioned or mentioned & pending_targets))
        return previous, refund_query(message, previous=previous, has_pending=has_pending)

    @staticmethod
    def _refund_target(query, previous, owner, pending, plan):
        if query.targets:
            return next(iter(query.targets)) if len(query.targets) == 1 else None
        if not query.follow_up:
            return None
        # A user-supplied order is only a target. The scoped read still verifies ownership.
        focus = previous.get("refund_requested_order")
        if owner and previous.get("refund_focus_owner") == owner:
            focus = previous.get("refund_focus")
        competing = {item.get("order_id") for item in pending}
        competing |= {goal.get("order_id") for goal in (plan or {}).get("goals", [])
                      if goal.get("status") in ("open", "awaiting_confirmation")}
        # The write-oriented plan can signal a conflict but cannot authorize a lookup.
        return focus if focus and not (competing - {focus, None, ""}) else None

    @staticmethod
    def _verified_order_focus(message, owner, traces, events):
        from agents.retail_agent_observability import verified_order_focus

        return verified_order_focus(message, owner, traces, events)

    def _order_evidence(self, client_user_id, conv_id, text, bound_user_id, pending, tool_traces=()):
        """回复中提到的本人订单以业务库当前记录作为核对证据。

        完整历史下模型会引用前几轮已读取的订单而不再重复查询；守卫若只认本轮工具结果，
        会把真实事实判为无法核实。这里只补订单读取事实，写操作仍只认本轮工具结果与事件。
        """
        if not bound_user_id:
            return []
        ids = self._mentioned_order_ids(text)
        ids |= {str(p.get("order_id")) for p in pending or [] if p.get("order_id")}
        ids |= {str(trace["input"]["order_id"]) for trace in tool_traces or ()
                if trace.get("tool_name") == "get_order_details" and trace.get("result_success") is True
                and (trace.get("input") or {}).get("order_id")}
        evidence = []
        for order_id in sorted(i for i in ids if i):
            result = self.store.get_order_details(client_user_id, conv_id, order_id)
            if result.get("success"):
                evidence.append({"tool_name": "get_order_details", "input": {"order_id": order_id},
                                 "success": True, "result_success": True, "result": result,
                                 "source": "business_record"})
        return evidence

    def _record_trace(
        self,
        result: RetailTurnResult,
        client_user_id: str,
        conv_id: str,
    ) -> None:
        """保留本次进程内最近工具轨迹，供 /trace 端点核对。"""
        from agents.retail_agent_observability import build_trace_record

        trace = build_trace_record(result, client_user_id, conv_id)
        with self._log_lock:
            if result.request_id in self._traces:
                self._traces[result.request_id] = trace
                return
            self._traces[result.request_id] = trace
            self._trace_order.append(result.request_id)
            while len(self._trace_order) > 500:
                oldest = self._trace_order.pop(0)
                self._traces.pop(oldest, None)

    def get_tool_trace(self, request_id: str) -> Optional[Dict[str, Any]]:
        return self._traces.get(str(request_id))

    def get_recent_tool_traces(self, limit: int = 20) -> List[Dict[str, Any]]:
        count = max(1, min(int(limit), 200))
        with self._log_lock:
            request_ids = self._trace_order[-count:]
            return [
                dict(self._traces[request_id])
                for request_id in reversed(request_ids)
                if request_id in self._traces
            ]

    def _record_turn_event(
        self,
        result: RetailTurnResult,
        message: str,
        client_user_id: str,
        conv_id: str,
        bound_user_id: Optional[str],
        pending_before: List[Dict[str, Any]],
        new_events: List[Dict[str, Any]],
        display_failed: List[str],
    ) -> None:
        if self.event_log_path is None:
            return
        from agents.retail_agent_observability import build_turn_event_row

        row = build_turn_event_row(
            run_id=self.run_id,
            case_id=self.case_id,
            result=result,
            message=message,
            client_user_id=client_user_id,
            conv_id=conv_id,
            bound_user_id=bound_user_id,
            pending_before=pending_before,
            pending_after=self.store.active_pending(client_user_id, conv_id),
            new_events=new_events,
            display_failed=display_failed,
            ledger_summary=self.ledger_summary,
        )
        self._write_jsonl(row)

    def _write_jsonl(self, row: Dict[str, Any]) -> None:
        assert self.event_log_path is not None
        from agents.retail_agent_observability import append_jsonl

        append_jsonl(self.event_log_path, self._log_lock, row)

    def summary(self) -> Dict[str, Any]:
        from agents.retail_agent_observability import build_service_summary

        return build_service_summary(
            agent=self.agent,
            store_stats=self.store.stats(),
            case_id=self.case_id,
            run_id=self.run_id,
            event_log_path=self.event_log_path,
            ledger_summary=self.ledger_summary,
            support_enabled=self.support_enabled,
        )
