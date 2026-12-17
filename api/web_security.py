"""Customer projections for live Web events and sandbox records."""
from __future__ import annotations

from decimal import Decimal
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
LIVE_STAGES = frozenset({
    "preparing", "routing", "searching_knowledge", "checking_order",
    "preparing_preview", "processing_action", "withdrawing", "handoff",
    "verifying_reply",
})

CUSTOMER_FIELDS = {
    "users": ("user_id",),
    "orders": ("order_id", "status"),
    "products": ("product_id", "name"),
}
CUSTOMER_ITEM_OPTIONS = frozenset({
    "color", "size", "material", "storage", "resolution",
    "zoom", "capacity", "connectivity", "model", "screen size",
    "battery life", "type", "RAM", "ram", "brand", "bundle",
})
CUSTOMER_ADDRESS_FIELDS = ("country", "state", "city", "address1", "address2", "zip")

_CARD_BRANDS = {
    "visa": "Visa",
    "mastercard": "Mastercard",
    "amex": "Amex",
    "american_express": "Amex",
    "discover": "Discover",
    "unionpay": "银联",
}


def project_business(table: str, row: dict[str, Any]) -> dict[str, Any]:
    return {name: row[name] for name in CUSTOMER_FIELDS[table] if name in row}


def mask_payment_method(payment_method_id: Any, user_payments: dict[str, Any] | None = None) -> str:
    """Return a customer-safe payment channel label without exposing internal IDs or balances."""
    pid = str(payment_method_id or "").strip()
    method = (user_payments or {}).get(pid) if pid else None
    if isinstance(method, dict):
        source = str(method.get("source") or "").strip().lower()
        if source == "credit_card":
            raw_brand = str(method.get("brand") or "").strip()
            brand = _CARD_BRANDS.get(raw_brand.lower(), raw_brand.title() if raw_brand else "信用卡")
            last_four = str(method.get("last_four") or "").strip()
            return f"{brand} · 尾号 {last_four}" if last_four else brand
        if source == "paypal":
            return "PayPal"
        if source == "gift_card":
            return "礼品卡"
    lowered = pid.lower()
    if lowered.startswith("credit_card_"):
        return "信用卡"
    if lowered.startswith("paypal_"):
        return "PayPal"
    if lowered.startswith("gift_card_"):
        return "礼品卡"
    return "原支付方式"


def project_customer_order(
    row: dict[str, Any],
    payload: dict[str, Any],
    user_payments: dict[str, Any] | None,
    currency: str,
) -> dict[str, Any]:
    """Build a strictly whitelisted customer order projection for an authorized owner."""
    order = project_business("orders", row)
    order["currency"] = currency
    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items = []
    total_fen = 0
    for line in raw_items:
        if not isinstance(line, dict):
            continue
        price = line.get("price")
        if isinstance(price, (int, float)) and not isinstance(price, bool):
            total_fen += int((Decimal(str(price)) * 100).to_integral_value())
        options = {
            key: value
            for key, value in (line.get("options") or {}).items()
            if key in CUSTOMER_ITEM_OPTIONS and isinstance(value, str)
        }
        items.append({"name": line.get("name", ""), "price": price, "options": options})
    order["items"] = items
    order["total"] = float(Decimal(total_fen) / 100)

    raw_address = payload.get("address")
    if isinstance(raw_address, dict):
        address = {
            field: raw_address[field].strip()
            for field in CUSTOMER_ADDRESS_FIELDS
            if isinstance(raw_address.get(field), str) and raw_address[field].strip()
        }
        if address:
            order["address"] = address

    raw_history = payload.get("payment_history")
    payments = []
    if isinstance(raw_history, list):
        for entry in raw_history:
            if not isinstance(entry, dict):
                continue
            tx_type = entry.get("transaction_type")
            amount = entry.get("amount")
            if tx_type not in {"payment", "refund"} or not isinstance(amount, (int, float)) or isinstance(amount, bool):
                continue
            entry_currency = entry.get("currency")
            payments.append({
                "transaction_type": tx_type,
                "amount": round(float(amount), 2),
                "currency": entry_currency if isinstance(entry_currency, str) and entry_currency else currency,
                "method_label": mask_payment_method(entry.get("payment_method_id"), user_payments),
            })
    if payments:
        order["payments"] = payments

    if payload.get("status") == "return requested":
        return_items = payload.get("return_items") if isinstance(payload.get("return_items"), list) else []
        order["return_summary"] = {
            "item_count": len(return_items),
            "method_label": mask_payment_method(payload.get("return_payment_method_id"), user_payments),
        }
    elif payload.get("status") == "exchange requested" and isinstance(payload.get("exchange_price_difference"), (int, float)):
        order["exchange_summary"] = {
            "price_difference": round(float(payload["exchange_price_difference"]), 2),
            "method_label": mask_payment_method(payload.get("exchange_payment_method_id"), user_payments),
        }
    return order


def public_knowledge_catalog() -> dict[str, Any]:
    """Return a read-only projection of the public RR-CN-K2 troubleshooting corpus."""
    from mcp_tools.model_knowledge import CORPUS_ID, MODELS, ROWS

    items = []
    for row in ROWS:
        refs = [
            {
                "source_id": str(ref.get("source_id") or ""),
                "path": str(ref.get("path") or ""),
                "locator": str(ref.get("locator") or ""),
                "accessed": str(ref.get("accessed") or ""),
            }
            for ref in (row.get("source_refs") or ())
            if isinstance(ref, dict)
        ]
        items.append({
            "evidence_id": str(row["evidence_id"]),
            "category": str(row["category"]),
            "brand": str(row["brand"]),
            "model": str(row["model"]),
            "issue": str(row["issue"]),
            "title": str(row["title"]),
            "content": str(row["content"]),
            "policy_release": str(row["policy_release"]),
            "source_refs": refs,
        })
    return {
        "corpus_id": CORPUS_ID,
        "total": len(items),
        "models": list(MODELS),
        "items": items,
    }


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
    if event_type == "point":
        kind = event.get("kind")
        if kind == "stage" and event.get("name") in LIVE_STAGES:
            return {**base, "type": "stage", "stage": event["name"]}
        if kind in {"revision", "guard"}:
            return {**base, "type": "stage", "stage": "verifying_reply"}
        return None
    if event_type in {"start", "end"} and event.get("kind") == "node" and event.get("name") in LIVE_NODES:
        safe = {**base, "kind": "node", "name": event["name"], "id": event["id"]}
        if event_type == "end":
            status = event.get("status")
            safe["status"] = status if status in {"ok", "waiting", "error"} else "ok"
        return safe
    return None
