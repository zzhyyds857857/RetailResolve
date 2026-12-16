"""零售业务 SQLite Schema 初始化、公开种子导入与完整性校验。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict

from mcp_tools import retail_market as market
from mcp_tools.retail_store_helpers import RetailStoreError, _now

SCHEMA_VERSION = "1"
EXPECTED_SEED_SHA256 = "413a65160adbdb5fde0ffc0015c49b6d70250b10c18128de169b597af7766765"
EXPECTED_SEED_COUNTS = {"users": 500, "orders": 1000, "products": 50}


def create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            email_lower TEXT NOT NULL,
            first_lower TEXT NOT NULL,
            last_lower TEXT NOT NULL,
            zip TEXT NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_users_email ON users(email_lower);
        CREATE INDEX IF NOT EXISTS idx_users_name_zip
            ON users(first_lower, last_lower, zip);
        CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            status TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
        CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
        CREATE TABLE IF NOT EXISTS products (
            product_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            retail_user_id TEXT,
            turn_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id)
        );
        CREATE TABLE IF NOT EXISTS session_customer_grants (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id, customer_id)
        );
        CREATE TABLE IF NOT EXISTS pending_returns (
            op_id TEXT PRIMARY KEY,
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            retail_user_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            items_json TEXT NOT NULL,
            payment_method_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            display_text TEXT NOT NULL,
            status TEXT NOT NULL,
            prepared_turn INTEGER NOT NULL,
            displayed_turn INTEGER,
            display_appended INTEGER NOT NULL DEFAULT 0,
            order_version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            consumed_at TEXT,
            superseded_by TEXT,
            note TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_pending_session
            ON pending_returns(client_user_id, conv_id, status);
        CREATE TABLE IF NOT EXISTS return_operations (
            op_id TEXT PRIMARY KEY,
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            retail_user_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            items_json TEXT NOT NULL,
            payment_method_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS retail_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            retail_user_id TEXT,
            event_type TEXT NOT NULL,
            order_id TEXT,
            op_id TEXT,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_session
            ON retail_events(client_user_id, conv_id, event_id);
        CREATE TABLE IF NOT EXISTS retail_support_state (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            format_version INTEGER NOT NULL,
            payload_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id)
        );
        CREATE TABLE IF NOT EXISTS retail_dialogue (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id)
        );
        CREATE TABLE IF NOT EXISTS pending_actions (
            op_id TEXT PRIMARY KEY,
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            retail_user_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            target_key TEXT NOT NULL,
            order_id TEXT,
            args_json TEXT NOT NULL,
            preview_json TEXT NOT NULL,
            amount_cents INTEGER,
            display_text TEXT NOT NULL,
            status TEXT NOT NULL,
            prepared_turn INTEGER NOT NULL,
            displayed_turn INTEGER,
            display_appended INTEGER NOT NULL DEFAULT 0,
            base_fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            consumed_at TEXT,
            superseded_by TEXT,
            note TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_pending_actions_session
            ON pending_actions(client_user_id, conv_id, status);
        CREATE TABLE IF NOT EXISTS action_operations (
            op_id TEXT PRIMARY KEY,
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            retail_user_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            order_id TEXT,
            args_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS confirmation_decisions (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            turn INTEGER NOT NULL,
            op_id TEXT NOT NULL,
            approved INTEGER NOT NULL,
            source TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id, turn, op_id)
        );
        CREATE TABLE IF NOT EXISTS conversation_log (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            turn INTEGER NOT NULL,
            role TEXT NOT NULL,
            kind TEXT NOT NULL,
            agent TEXT,
            content_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id, seq)
        );
        CREATE TABLE IF NOT EXISTS task_facts (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            processed_turn INTEGER NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id)
        );
        CREATE TABLE IF NOT EXISTS context_state (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id)
        );
        CREATE TABLE IF NOT EXISTS request_plan (
            client_user_id TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            processed_turn INTEGER NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (client_user_id, conv_id)
        );
        """
    )


def verify_records(
    connection: sqlite3.Connection,
    users: Dict[str, Any],
    orders: Dict[str, Any],
    products: Dict[str, Any],
) -> None:
    for table, source, key in (
        ("users", users, "user_id"),
        ("orders", orders, "order_id"),
        ("products", products, "product_id"),
    ):
        rows = connection.execute(f"SELECT payload FROM {table}").fetchall()
        if len(rows) != len(source):
            raise RetailStoreError(f"{table} 导入后数量不一致")
        stored = {
            json.loads(row[0]).get(key): json.loads(row[0]) for row in rows
        }
        for record_id, record in source.items():
            if stored.get(record_id) != record:
                raise RetailStoreError(
                    f"{table} 导入后记录不完整: {record_id}"
                )


def import_seed(
    connection: sqlite3.Connection,
    seed_path: Path,
    seed_hash: str,
    *,
    expected_counts: Dict[str, int],
    manage_transaction: bool = True,
) -> None:
    try:
        data = json.loads(seed_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as ex:
        raise RetailStoreError(f"无法读取公开种子: {ex}") from ex

    if not isinstance(data, dict):
        raise RetailStoreError("公开种子顶层必须是对象")
    counts = {"users": 500, "orders": 1006, "products": 56} if market.CN else expected_counts
    for key, expected in counts.items():
        value = data.get(key)
        if not isinstance(value, dict) or len(value) != expected:
            raise RetailStoreError(
                f"公开种子 {key} 数量不符: "
                f"{len(value) if isinstance(value, dict) else 'invalid'} != {expected}"
            )

    users = data["users"]
    orders = data["orders"]
    products = data["products"]
    try:
        if manage_transaction:
            connection.execute("BEGIN IMMEDIATE")
        connection.executemany(
            "INSERT INTO users(user_id, email_lower, first_lower, last_lower, zip, payload)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    str(user_id),
                    str(record.get("email", "")).strip().lower(),
                    str((record.get("name") or {}).get("first_name", "")).strip().lower(),
                    str((record.get("name") or {}).get("last_name", "")).strip().lower(),
                    str((record.get("address") or {}).get("zip", "")).strip(),
                    json.dumps(record, ensure_ascii=False, sort_keys=True),
                )
                for user_id, record in users.items()
            ],
        )
        connection.executemany(
            "INSERT INTO orders(order_id, user_id, status, version, payload)"
            " VALUES (?, ?, ?, 1, ?)",
            [
                (
                    str(record.get("order_id") or order_id),
                    str(record.get("user_id", "")),
                    str(record.get("status", "")),
                    json.dumps(record, ensure_ascii=False, sort_keys=True),
                )
                for order_id, record in orders.items()
            ],
        )
        connection.executemany(
            "INSERT INTO products(product_id, payload) VALUES (?, ?)",
            [
                (
                    str(record.get("product_id") or product_id),
                    json.dumps(record, ensure_ascii=False, sort_keys=True),
                )
                for product_id, record in products.items()
            ],
        )
        meta = {
            "schema_version": SCHEMA_VERSION,
            "seed_sha256": seed_hash,
            **market.META,
            "seed_source": str(seed_path),
            "users_count": str(len(users)),
            "orders_count": str(len(orders)),
            "products_count": str(len(products)),
            "imported_at": _now(),
        }
        connection.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            list(meta.items()),
        )
        verify_records(connection, users, orders, products)
        if manage_transaction:
            connection.execute("COMMIT")
    except RetailStoreError:
        if manage_transaction:
            connection.execute("ROLLBACK")
        raise
    except Exception as ex:
        if manage_transaction:
            connection.execute("ROLLBACK")
        raise RetailStoreError(f"导入公开种子失败: {ex}") from ex


def verify_existing(
    connection: sqlite3.Connection,
    seed_hash: str,
) -> None:
    meta = {
        row["key"]: row["value"]
        for row in connection.execute("SELECT key, value FROM meta").fetchall()
    }
    if meta.get("schema_version") != SCHEMA_VERSION:
        raise RetailStoreError(
            "数据库结构版本不一致，拒绝自动重置: "
            f"{meta.get('schema_version')} != {SCHEMA_VERSION}"
        )
    if meta.get("seed_sha256") != seed_hash:
        raise RetailStoreError(
            "数据库已用其他种子初始化，拒绝自动重置: "
            f"{meta.get('seed_sha256')} != {seed_hash}"
        )
    for table, expected in (
        ("users", 500),
        ("orders", 1000),
        ("products", 50),
    ):
        actual = connection.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]
        if actual != expected:
            raise RetailStoreError(
                f"数据库 {table} 数量与固定种子不一致: {actual} != {expected}"
            )
