"""RetailService 的观测轨迹、JSONL 事件落盘与纯只读辅助投影。"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agents.retail_refund_facts import order_ids as refund_order_ids


def pending_brief(pending: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "op_id": item.get("op_id"),
            "kind": item.get("kind"),
            "order_id": item.get("order_id"),
            "args": item.get("args"),
            "item_ids": (item.get("items") or {}).get("item_ids", []),
            "payment_method_id": item.get("payment_method_id"),
            "amount": item.get("amount"),
            "status": item.get("status"),
            "prepared_turn": item.get("prepared_turn"),
            "displayed_turn": item.get("displayed_turn"),
        }
        for item in pending
    ]


def loaded_skills_from_log(log_rows: List[Dict[str, Any]]) -> List[str]:
    """本会话此前成功加载过的 Skill；只来自消息日志中的真实工具结果。"""
    names: List[str] = []
    for row in log_rows:
        if row["kind"] != "tool_result":
            continue
        for block in row["content"]:
            try:
                value = json.loads(block.get("content") or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict) and value.get("success") and value.get("skill") and "playbook" in value:
                if value["skill"] not in names:
                    names.append(value["skill"])
    return names


def mentioned_order_ids(text: str) -> set[str]:
    from agents.retail_response_guard import _ORDER_ID, _order_id

    return {_order_id(match.group()) for match in _ORDER_ID.finditer(text or "")}


def verified_order_focus(
    message: str,
    owner: Optional[str],
    traces: List[Dict[str, Any]],
    events: List[Dict[str, Any]],
) -> Optional[str]:
    mentioned = refund_order_ids(message)
    if not owner or len(mentioned) != 1:
        return None
    target = next(iter(mentioned))
    for trace in traces:
        if (
            trace.get("tool_name") != "get_order_details"
            or trace.get("result_success") is not True
            or trace.get("skipped")
            or trace.get("blocked_by_guard")
            or trace.get("success") is False
        ):
            continue
        result = trace.get("result") or {}
        order = result.get("order") or {}
        addressed = (trace.get("input") or {}).get("order_id")
        if (
            result.get("success") is True
            and (order.get("order_id"), order.get("user_id")) == (target, owner)
            and refund_order_ids(addressed or "") == {target}
        ):
            return target
    if any(
        event.get("order_id") == target
        and event.get("event_type") in (
            "cancel_executed",
            "return_requested",
            "exchange_executed",
            "modify_items_executed",
            "modify_address_executed",
            "modify_payment_executed",
        )
        for event in events
    ):
        return target
    return None


def build_trace_record(
    result: Any,
    client_user_id: str,
    conv_id: str,
) -> Dict[str, Any]:
    """构造进程内最近工具轨迹记录，供 /trace 端点核对。"""
    return {
        "request_id": result.request_id,
        "conv_id": conv_id,
        "client_user_id": client_user_id,
        "turn": result.turn,
        "agent_type": result.agent_type.value,
        "success": result.success,
        "tools_used": list(result.tools_used),
        "tool_traces": list(result.tool_traces),
        "knowledge_hits": result.knowledge_hits,
        "escalated": result.escalated,
        "latency_ms": result.latency_ms,
        "response_guard": result.response_guard,
        "workflow": result.workflow,
        "agent_types": list(result.agent_types),
        "primary_agent": result.primary_agent,
        "supporting_agents": list(result.supporting_agents),
        "routing_reason": result.routing_reason,
        "semantic_routing": dict(result.semantic_routing),
        "routing_confidence": result.routing_confidence,
        "composer_used": result.composer_used,
        "fallback_used": result.fallback_used,
        "role_traces": list(result.role_traces),
        "support": {
            "enabled": result.support_enabled,
            "scope": result.support_scope,
            "stage": result.support_stage,
            "error": result.support_state_error,
            "context_limit": result.support_context_limit,
        },
    }


def build_turn_event_row(
    *,
    run_id: str,
    case_id: str,
    result: Any,
    message: str,
    client_user_id: str,
    conv_id: str,
    bound_user_id: Optional[str],
    pending_before: List[Dict[str, Any]],
    pending_after: List[Dict[str, Any]],
    new_events: List[Dict[str, Any]],
    display_failed: List[str],
    ledger_summary: Optional[Callable[[], Dict[str, Any]]],
) -> Dict[str, Any]:
    return {
        "type": "turn",
        "run_id": run_id,
        "case_id": case_id,
        "conv_id": conv_id,
        "client_user_id": client_user_id,
        "retail_user_id": bound_user_id,
        "turn": result.turn,
        "request_id": result.request_id,
        "user_message": message,
        "assistant_message": result.response,
        "agent_success": result.success,
        "tools_used": result.tools_used,
        "tool_traces": result.tool_traces,
        "knowledge_hits": result.knowledge_hits,
        "escalated": result.escalated,
        "latency_ms": result.latency_ms,
        "response_guard": result.response_guard,
        "workflow": result.workflow,
        "agent_types": result.agent_types,
        "primary_agent": result.primary_agent,
        "supporting_agents": result.supporting_agents,
        "routing_reason": result.routing_reason,
        "semantic_routing": dict(result.semantic_routing),
        "routing_confidence": result.routing_confidence,
        "composer_used": result.composer_used,
        "fallback_used": result.fallback_used,
        "role_traces": result.role_traces,
        "support": {
            "enabled": result.support_enabled,
            "scope": result.support_scope,
            "stage": result.support_stage,
            "error": result.support_state_error,
            "context_limit": result.support_context_limit,
        },
        "prepared_op_ids": result.prepared_op_ids,
        "trace": result.spans,
        "context": result.context,
        "display_appended": result.display_appended,
        "display_failed": display_failed,
        "pending_before": pending_brief(pending_before),
        "pending_after": pending_brief(pending_after),
        "store_events": new_events,
        "memory_error": result.memory_error,
        "budget": ledger_summary() if ledger_summary else None,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def append_jsonl(path: Path, lock: Any, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, sort_keys=True)
    with lock:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def build_service_summary(
    *,
    agent: Any,
    store_stats: Dict[str, Any],
    case_id: str,
    run_id: str,
    event_log_path: Optional[Path],
    ledger_summary: Optional[Callable[[], Dict[str, Any]]],
    support_enabled: bool,
) -> Dict[str, Any]:
    return {
        "mode": "retail",
        "agent_mode": (
            "multi" if hasattr(agent, "orchestrator") else "single"
        ),
        "agent": {
            "type": agent.agent_type.value,
            "requests": agent.stats.total,
            "success": agent.stats.success,
            "avg_ms": round(agent.stats.avg_ms, 1),
            "tools": list(agent.get_tools()),
        },
        "store": store_stats,
        "case_id": case_id,
        "run_id": run_id,
        "event_log": str(event_log_path) if event_log_path else None,
        "budget": ledger_summary() if ledger_summary else None,
        "support_enabled": support_enabled,
    }
