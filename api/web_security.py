"""Customer projections for live Web events and sandbox records."""
from __future__ import annotations

from typing import Any


LIVE_NODES = frozenset({
    "prepare_state", "route_agent", "select_role", "handoff_role", "compose_roles",
    "general", "technical", "billing", "escalation", "run_agent", "leave_return",
    "cancel_return", "update_result", "wait_user", "resume_input", "recover_result",
})
LIVE_ROLES = frozenset({
    "retail", "general", "general_support", "technical", "technical_support",
    "billing", "billing_support", "escalation",
})

CUSTOMER_FIELDS = {
    "users": ("user_id",),
    "orders": ("order_id", "status"),
    "products": ("product_id", "name"),
}


def project_business(table: str, row: dict[str, Any]) -> dict[str, Any]:
    return {name: row[name] for name in CUSTOMER_FIELDS[table] if name in row}


def project_event(event: dict[str, Any]) -> dict[str, Any] | None:
    """Build a new public payload. Diagnostic fields never pass through."""
    event_type = event["type"]
    base = {key: event[key] for key in ("type", "seq", "turn", "ts")}
    if event_type == "turn_start":
        if event.get("run_id"):
            base.update(run_id=event["run_id"], session_id=event["session_id"])
        return base
    if event_type == "turn_error":
        return {**base, "error": "review_required" if event.get("review_required") else "turn_failed"}
    if event_type == "turn_end":
        safe = {
            **base, "response": event["response"], "success": bool(event["success"]),
            "operation_outcomes": event["operation_outcomes"],
            "snapshot": event["customer_snapshot"],
        }
        if event.get("published_turn") is not None:
            safe["published_turn"] = event["published_turn"]
        if event.get("review_required"):
            safe["review_required"] = True
        role = event.get("primary_agent")
        if role in LIVE_ROLES:
            safe["primary_agent"] = role
        return safe
    if event_type in {"start", "end"} and event.get("kind") == "node" and event.get("name") in LIVE_NODES:
        safe = {**base, "kind": "node", "name": event["name"], "id": event["id"]}
        if event_type == "end":
            status = event.get("status")
            safe["status"] = status if status in {"ok", "waiting", "error"} else "ok"
        return safe
    return None
