"""Web 控制台只读业务/状态快照读取、搜索过滤与字段级差异计算。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from api.web_existing_sqlite import ExistingDatabase
from api.web_security import project_business
from api.web_session_storage import open_business_readonly

_STATE_KEYS: Dict[str, Callable[[Dict[str, Any]], str]] = {
    "sessions": lambda r: "session",
    "pending_actions": lambda r: str(r["op_id"]),
    "confirmation_decisions": lambda r: f"turn {r['turn']} · {r['op_id']}",
    "request_plan": lambda r: "plan",
    "task_facts": lambda r: "facts",
    "context_state": lambda r: "context",
    "retail_events": lambda r: str(r["event_id"]),
}
# 每轮必变、对理解无帮助的字段不进入差异。
_DIFF_IGNORE = {"updated_at"}


def _connect_ro(path: Path, existing: ExistingDatabase | None = None) -> sqlite3.Connection:
    if existing is not None:
        return open_business_readonly(existing)
    connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def _decode_row(row: sqlite3.Row) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in row.keys():
        if key in ("client_user_id", "conv_id"):
            continue
        value = row[key]
        if isinstance(value, str) and (key.endswith("_json") or key == "payload"):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                pass
            key = key[:-5] if key.endswith("_json") else key
        out[key] = value
    return out


def _payloads(connection: sqlite3.Connection, sql: str, args: Iterable[Any]) -> List[Dict[str, Any]]:
    return [json.loads(row[0]) for row in connection.execute(sql, tuple(args)).fetchall()]


def read_business(path: Path, customer_id: Optional[str], *, existing: ExistingDatabase | None = None) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {"users": {}, "orders": {}, "products": {}}
    if not customer_id:
        return result
    with closing(_connect_ro(path, existing)) as connection:
        for user in _payloads(connection, "SELECT payload FROM users WHERE user_id=?", [customer_id]):
            result["users"][user["user_id"]] = project_business("users", user)
        orders = _payloads(connection, "SELECT payload FROM orders WHERE user_id=?", [customer_id])
        for order in orders:
            result["orders"][order["order_id"]] = project_business("orders", order)
        product_ids = sorted({str(item["product_id"]) for order in orders for item in order.get("items", ())})
        if product_ids:
            marks = ",".join("?" for _ in product_ids)
            products = _payloads(connection, f"SELECT payload FROM products WHERE product_id IN ({marks})", product_ids)
            for product in products:
                result["products"][product["product_id"]] = project_business("products", product)
    return result


def read_customer_operations(path: Path, actor: str, conv_id: str, customer_id: Optional[str], *, existing: ExistingDatabase | None = None) -> dict:
    if not customer_id:
        return {}
    with closing(_connect_ro(path, existing)) as connection:
        rows = connection.execute(
            "SELECT p.op_id, p.kind, p.order_id, p.status, p.amount_cents, p.note"
            " FROM pending_actions p WHERE p.client_user_id=? AND p.conv_id=? AND p.retail_user_id=?"
            " AND p.displayed_turn IS NOT NULL AND (p.order_id IS NULL OR EXISTS ("
            " SELECT 1 FROM orders o WHERE o.order_id=p.order_id AND o.user_id=p.retail_user_id))",
            (actor, conv_id, customer_id),
        ).fetchall()
    return {row["op_id"]: {
        "op_id": row["op_id"], "kind": row["kind"], "order_id": row["order_id"],
        "target_key": row["order_id"] or "account_address",
        "status": "withdrawn" if row["note"] == "cancelled: user_withdrawal" else row["status"],
        "amount": None if row["amount_cents"] is None else row["amount_cents"] / 100,
    } for row in rows}


def read_state(path: Path, client_id: str, conv_id: str, *, existing: ExistingDatabase | None = None) -> Dict[str, Dict[str, Any]]:
    """本会话的内部状态表（待确认动作、确认判定、请求清单、事实、上下文、业务事件）。"""
    result: Dict[str, Dict[str, Any]] = {}
    with closing(_connect_ro(path, existing)) as connection:
        for table, key_of in _STATE_KEYS.items():
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE client_user_id=? AND conv_id=?", (client_id, conv_id)).fetchall()
            result[table] = {key_of(row): _decode_row(row) for row in rows}
    return result


def bound_user(path: Path, client_id: str, conv_id: str, *, existing: ExistingDatabase | None = None) -> Optional[str]:
    with closing(_connect_ro(path, existing)) as connection:
        row = connection.execute("SELECT retail_user_id FROM sessions WHERE client_user_id=? AND conv_id=?",
                                 (client_id, conv_id)).fetchone()
    return row[0] if row and row[0] else None


def _flatten(value: Any, prefix: str = "") -> Dict[str, Any]:
    if isinstance(value, dict) and value:
        out: Dict[str, Any] = {}
        for key, item in value.items():
            if key in _DIFF_IGNORE:
                continue
            out.update(_flatten(item, f"{prefix}.{key}" if prefix else str(key)))
        return out
    if isinstance(value, list) and value:
        out = {}
        for index, item in enumerate(value):
            out.update(_flatten(item, f"{prefix}[{index}]"))
        return out
    return {prefix: value}


def field_diff(before: Any, after: Any) -> List[Dict[str, Any]]:
    old, new = _flatten(before), _flatten(after)
    return [{"path": path, "before": old.get(path), "after": new.get(path)}
            for path in sorted(set(old) | set(new)) if old.get(path) != new.get(path)]


def diff_snapshots(previous: Dict[str, Any], current: Dict[str, Any],
                   baseline: Callable[[str, str], Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """业务实体新进入视图时与种子库比较（τ 工具不新建业务行），状态表按增删改比较。"""
    changes: List[Dict[str, Any]] = []
    for group in ("business", "state"):
        old_group, new_group = previous.get(group) or {}, current.get(group) or {}
        for table in sorted(set(old_group) | set(new_group)):
            old_rows, new_rows = old_group.get(table) or {}, new_group.get(table) or {}
            for key in sorted(set(old_rows) | set(new_rows), key=str):
                before, after = old_rows.get(key), new_rows.get(key)
                if group == "business":
                    if after is None:
                        continue  # 离开视图不是数据变化
                    if before is None:
                        before = baseline(table, key)
                        if before is None:
                            continue
                elif before is None or after is None:
                    changes.append({"group": group, "table": table, "key": key,
                                    "op": "added" if before is None else "removed"})
                    continue
                fields = field_diff(before, after)
                if fields:
                    changes.append({"group": group, "table": table, "key": key, "op": "changed",
                                    "fields": fields})
    return changes


def _search_business(path: Path, query: str, customer_id: Optional[str],
                     existing: ExistingDatabase | None = None) -> Dict[str, Any]:
    return filter_business(read_business(path, customer_id, existing=existing), query)


def filter_business(snapshot, query):
    term = query.casefold()
    return {
        "counts": {table: len(rows) for table, rows in snapshot.items()},
        **{table: [row for key, row in rows.items()
                   if term in key.casefold() or any(term in str(value).casefold() for value in row.values())][:30]
           for table, rows in snapshot.items()},
    }
