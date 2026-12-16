"""零售沙箱的最小 SQLite 业务存储。

只保存公开种子中的用户、订单和商品，以及本项目的会话、待确认详情、
退货操作和事件。业务身份由服务器按会话绑定，模型传入的 user_id 不构成
订单授权。金额使用整数分计算，退货写入与确认消费在同一事务完成。
"""
from __future__ import annotations

from mcp_tools import retail_market as market
import copy
import hashlib
import json
import re
import sqlite3
import uuid
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from core.retail_web_attempt import Binding, current_attempt, current_dispatch, protected_operation
from mcp_tools.retail_confirmation_rules import (
    ConfirmationDecision,
    _NO_NEW_REQUEST,
    _clauses,
    _clean_clause,
    _displayed_amount_acceptance,
    _evaluate_confirmation_en,
    _handoff_summary_with_identity,
    _has_any,
    _normalize_text,
    _order_ids_in,
    _positive_in,
    closed_cancel_confirmation,
    evaluate_confirmation,
    withdrawal_targets,
)
from mcp_tools.retail_domain import WRITE_KINDS, DomainError, apply_write, canonical_args
from mcp_tools.retail_store_helpers import (
    RetailStoreError,
    SupportStateError,
    _LEGACY_PREVIEW_CURRENCY,
    _fmt_cents,
    _fmt_usd,
    _now,
    _options_text,
    _payment_label,
    _sha256_file,
    _to_cents,
    normalize_order_id,
    render_action_display,
    safe_calculate,
)
from mcp_tools.retail_store_schema import (
    EXPECTED_SEED_COUNTS,
    EXPECTED_SEED_SHA256,
    SCHEMA_VERSION,
    create_schema as _create_schema_tables,
    import_seed as _import_seed_data,
    verify_existing as _verify_existing_db,
    verify_records as _verify_imported_records,
)

AUTH_ACTOR_PREFIX = "account:"
SUPPORT_STATE_FORMAT_VERSION = 1
MAX_SUPPORT_STATE_BYTES = 256 * 1024


class RetailStore:
    """公开种子 + 会话状态的最小持久层。"""

    def __init__(
        self,
        db_path: str | Path,
        seed_path: str | Path,
        expected_seed_sha256: str = EXPECTED_SEED_SHA256,
        language: str = "zh",
        *,
        existing_database=None,
    ):
        if market.CN:
            raise ValueError("cn-v1 requires PostgreSQL")
        self._existing_database = existing_database
        self.db_path = existing_database.path if existing_database else Path(db_path).expanduser().resolve()
        self.seed_path = Path(seed_path).expanduser().resolve()
        self.expected_seed_sha256 = expected_seed_sha256
        self.language = str(language or "zh").lower()
        if self.language not in {"zh", "en"}:
            raise RetailStoreError(f"不支持的语言: {language}")
        if existing_database:
            if Path(db_path) != existing_database.path or existing_database.name != "retail.sqlite":
                raise RetailStoreError("Unexpected existing business database")
            seed_hash = _sha256_file(self.seed_path)
            if self.expected_seed_sha256 and seed_hash != self.expected_seed_sha256:
                raise RetailStoreError("Unverified business seed")
            with closing(self._connect()) as conn:
                self._verify_existing(conn, seed_hash)
                self._web_storage_id = existing_database.storage_id
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._initialize()

    def _verify_web_identity(self, conn: sqlite3.Connection) -> None:
        meta = dict(conn.execute("SELECT key, value FROM meta"))
        fields = {r["name"] for r in conn.execute("PRAGMA table_info(web_published_turns)")}
        if (meta.get("web_storage_id") != self._existing_database.storage_id
                or meta.get("web_recovery_version") != "1"
                or fields != {"actor", "session_id", "business_turn", "payload", "manifest"}):
            raise RetailStoreError("Web business identity or structure mismatch")

    def _t(self, zh: str, en: str) -> str:
        """按当前业务语言选择提示语；默认中文。"""
        return en if self.language == "en" else zh

    # ── 连接与初始化 ─────────────────────────────────────────────────────

    def _connect(self) -> sqlite3.Connection:
        if self._existing_database is not None:
            connection = self._existing_database.connect(writable=True, validate=self._verify_web_identity, timeout=30)
        else:
            connection = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
            connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        seed_hash = _sha256_file(self.seed_path)
        if self.expected_seed_sha256 and seed_hash != self.expected_seed_sha256:
            raise RetailStoreError(
                "公开种子哈希不一致，拒绝导入: "
                f"{seed_hash} != {self.expected_seed_sha256}"
            )

        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            self._create_schema(connection)
            has_meta = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
            ).fetchone()
            meta_rows = (
                connection.execute("SELECT COUNT(*) FROM meta").fetchone()[0]
                if has_meta
                else 0
            )
            table_counts = {
                name: connection.execute(
                    f"SELECT COUNT(*) FROM {name}"
                ).fetchone()[0]
                for name in ("users", "orders", "products")
            }
            if meta_rows == 0:
                if any(table_counts.values()):
                    raise RetailStoreError(
                        "数据库已有业务数据但缺少元数据，拒绝自动覆盖；"
                        f"请使用新库或显式指定其他路径: {self.db_path}"
                    )
                self._import_seed(connection, seed_hash)
                return
            self._verify_existing(connection, seed_hash)

    @staticmethod
    def _create_schema(connection: sqlite3.Connection) -> None:
        _create_schema_tables(connection)

    def _import_seed(
        self,
        connection: sqlite3.Connection,
        seed_hash: str,
        *, manage_transaction: bool = True,
    ) -> None:
        _import_seed_data(
            connection,
            self.seed_path,
            seed_hash,
            expected_counts=EXPECTED_SEED_COUNTS,
            manage_transaction=manage_transaction,
        )

    @staticmethod
    def _verify_records(
        connection: sqlite3.Connection,
        users: Dict[str, Any],
        orders: Dict[str, Any],
        products: Dict[str, Any],
    ) -> None:
        _verify_imported_records(connection, users, orders, products)

    def _verify_existing(
        self,
        connection: sqlite3.Connection,
        seed_hash: str,
    ) -> None:
        _verify_existing_db(connection, seed_hash)

    # ── 会话与身份 ───────────────────────────────────────────────────────

    def _ensure_session(
        self,
        connection: sqlite3.Connection,
        client_user_id: str,
        conv_id: str,
    ) -> sqlite3.Row:
        now = _now()
        connection.execute(
            "INSERT INTO sessions"
            "(client_user_id, conv_id, retail_user_id, turn_count, created_at, updated_at)"
            " VALUES (?, ?, NULL, 0, ?, ?) ON CONFLICT (client_user_id, conv_id) DO NOTHING",
            (client_user_id, conv_id, now, now),
        )
        row = connection.execute(
            "SELECT * FROM sessions WHERE client_user_id=? AND conv_id=?",
            (client_user_id, conv_id),
        ).fetchone()
        if row is None:
            raise RetailStoreError("无法建立会话")
        return row

    def begin_turn(self, client_user_id: str, conv_id: str) -> int:
        web = current_attempt.get()
        if web is not None and web.binding is not None:
            binding = web.binding
            if (binding.actor, binding.session_id) != (client_user_id, conv_id):
                raise RetailStoreError("Web attempt identity mismatch")
            return binding.business_turn
        expired = [p["op_id"] for p in self.active_pending(client_user_id, conv_id)
                   if _LEGACY_PREVIEW_CURRENCY.search(p["display_text"] or "")]
        if expired:
            if web is not None:
                raise RetailStoreError("Old-currency preview requires review")
            self.cancel_pending(client_user_id, conv_id, "legacy_currency_preview", op_ids=expired)
        if web is not None and ((client_user_id, conv_id) != (web.principal.business_actor, web.attempt.session_id)
                                or not getattr(self, "_web_storage_id", None)):
            raise RetailStoreError("Web attempt does not match the original business store")
        binding = None
        with self._tx() as connection:
            self._ensure_session(connection, client_user_id, conv_id)
            connection.execute(
                "UPDATE sessions SET turn_count=turn_count+1, updated_at=?"
                " WHERE client_user_id=? AND conv_id=?",
                (_now(), client_user_id, conv_id),
            )
            row = connection.execute(
                "SELECT turn_count FROM sessions"
                " WHERE client_user_id=? AND conv_id=?",
                (client_user_id, conv_id),
            ).fetchone()
            turn = int(row["turn_count"])
            if web is not None:
                binding = Binding(web.attempt.attempt_id, web.attempt.attempt_seq, client_user_id, conv_id,
                                  web.attempt.thread_id, web.request_id, turn)
                prior_event_id = connection.execute(
                    "SELECT coalesce(max(event_id),0) FROM retail_events WHERE client_user_id=? AND conv_id=?",
                    (client_user_id, conv_id),
                ).fetchone()[0]
                connection.execute("INSERT INTO web_business_turns VALUES (?,?,?,?,?,?,?,?)",
                                   (binding.actor, binding.session_id, binding.business_turn, binding.attempt_id,
                                    binding.attempt_seq, binding.thread_id, binding.request_id, prior_event_id))
        if binding is not None:
            web.binding = binding
        return turn

    def matches_web_binding(self, actor: str, session_id: str, turn: int, request_id: str,
                            attempt_id: str, attempt_seq: int) -> bool:
        with closing(self._connect()) as conn:
            return conn.execute(
                """SELECT 1 FROM web_business_turns WHERE actor=? AND session_id=? AND business_turn=?
                   AND request_id=? AND attempt_id=? AND attempt_seq=?""",
                (actor, session_id, turn, request_id, attempt_id, attempt_seq),
            ).fetchone() is not None

    def visible_history(self, client_user_id: str, conv_id: str, *, full_refund_reply: bool = True) -> List[Dict[str, str]]:
        """短对话独立于外部记忆，仅供消歧，不提供身份或交易授权。"""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT payload_json FROM retail_dialogue WHERE client_user_id=? AND conv_id=?",
                (client_user_id, conv_id)).fetchone()
        pairs = json.loads(row["payload_json"]) if row else []
        return [{"role": role, "content": pair[role] if role == "assistant" and full_refund_reply
                 and (pair.get("response_guard") or {}).get("refund_projection") else pair[role][:2000]}
                for pair in pairs[-2:]
                for role in ("user", "assistant") if isinstance(pair.get(role), str) and pair[role].strip()]

    def last_response_guard(self, client_user_id: str, conv_id: str) -> Dict[str, Any]:
        """只读服务端记录的上轮守卫信息；该元数据不进入模型历史或交易授权。"""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT payload_json FROM retail_dialogue WHERE client_user_id=? AND conv_id=?",
                (client_user_id, conv_id)).fetchone()
        pairs = json.loads(row["payload_json"]) if row else []
        return {**(pairs[-1].get("response_guard") or {}), "turn": pairs[-1].get("turn")} if pairs else {}

    def save_visible_turn(self, client_user_id: str, conv_id: str, turn: int, message: str, reply: str,
                          *, response_guard: Optional[Dict[str, Any]] = None) -> None:
        """每会话只保留两轮，同一轮重复收口不追加历史。"""
        with self._tx() as connection:
            self._save_visible_turn(connection, client_user_id, conv_id, turn, message, reply, response_guard)

    @staticmethod
    def _save_visible_turn(connection, client_user_id, conv_id, turn, message, reply, response_guard):
        row = connection.execute("SELECT payload_json FROM retail_dialogue WHERE client_user_id=? AND conv_id=?",
            (client_user_id, conv_id)).fetchone()
        pairs = json.loads(row["payload_json"]) if row else []
        pairs = [p for p in pairs if p.get("turn") != turn]
        guard = response_guard or {}
        keys = ("recovery_signature", "recovery_count", "refund_projection", "refund_focus",
                "refund_focus_owner", "refund_query_order", "refund_query_pending", "refund_requested_order")
        pairs.append({"turn": turn, "user": message[:2000],
                      "assistant": reply if guard.get("refund_projection") else reply[:2000],
                      "response_guard": {key: guard[key] for key in keys if key in guard}})
        connection.execute("INSERT INTO retail_dialogue VALUES (?,?,?) ON CONFLICT(client_user_id,conv_id) DO UPDATE SET payload_json=excluded.payload_json",
            (client_user_id, conv_id, json.dumps(pairs[-2:], ensure_ascii=False)))

    def save_turn_messages(self, client_user_id: str, conv_id: str, turn: int,
                           rows: List[Dict[str, Any]]) -> None:
        """整轮写入完整消息（含工具调用与结果）；同一轮重复收口时整体替换，日志只追加。"""
        with self._tx() as connection:
            self._save_turn_messages(connection, client_user_id, conv_id, turn, rows)

    @staticmethod
    def _save_turn_messages(connection, client_user_id, conv_id, turn, rows):
        connection.execute("DELETE FROM conversation_log WHERE client_user_id=? AND conv_id=? AND turn=?",
                           (client_user_id, conv_id, int(turn)))
        row = connection.execute("SELECT COALESCE(MAX(seq),0) FROM conversation_log"
                                 " WHERE client_user_id=? AND conv_id=?", (client_user_id, conv_id)).fetchone()
        seq = int(row[0])
        for item in rows:
            seq += 1
            connection.execute(
                "INSERT INTO conversation_log VALUES (?,?,?,?,?,?,?,?,?)",
                (client_user_id, conv_id, seq, int(turn), item["role"], item["kind"], item.get("agent"),
                 json.dumps(item["content"], ensure_ascii=False, default=str), _now()))

    def initialize_web_storage(self, storage_id: str) -> None:
        from mcp_tools.web_publication import initialize_publication

        with self._tx() as connection:
            initialize_publication(connection, storage_id)
        self._web_storage_id = storage_id

    def web_publication(self, client_user_id: str, conv_id: str, turn: int) -> dict | None:
        from mcp_tools.web_publication import read_publications

        if not getattr(self, "_web_storage_id", None):
            return None
        with closing(self._connect()) as connection:
            items = read_publications(connection, client_user_id, conv_id, after=turn - 1, limit=1)
        return items[0] if items and items[0]["business_turn"] == turn else None

    def publish_turn(self, client_user_id, conv_id, turn, message, reply, rows, response_guard, previews,
                     *, support_state=None):
        """Commit the reply, evidence, preview markers and optional support record together."""
        with self._tx() as connection:
            web_store = getattr(self, "_web_storage_id", None)
            if web_store:
                from mcp_tools.web_publication import record_publication

                existing = connection.execute(
                    "SELECT 1 FROM web_published_turns WHERE actor=? AND session_id=? AND business_turn=?",
                    (client_user_id, conv_id, turn),
                ).fetchone()
                if existing:
                    record_publication(connection, client_user_id, conv_id, turn, message=message, reply=reply,
                                       guard=response_guard or {}, previews=previews, failed=(), language=self.language)
                    return []
            if support_state is not None:
                self._save_support_state(connection, client_user_id, conv_id, support_state)
            self._save_visible_turn(connection, client_user_id, conv_id, turn, message, reply, response_guard)
            if rows is not None:
                self._save_turn_messages(connection, client_user_id, conv_id, turn, rows)
            failed = [op_id for op_id, appended in previews.items()
                      if not self._mark_pending_displayed(connection, client_user_id, conv_id, op_id, turn, appended)]
            if web_store:
                record_publication(connection, client_user_id, conv_id, turn, message=message, reply=reply,
                                   guard=response_guard or {}, previews=previews, failed=failed, language=self.language)
            return failed

    def save_interrupted_turn(self, client_user_id, conv_id, turn, message, rows, stop):
        """Record the user and tool evidence once without publishing an assistant reply."""
        from mcp_tools.retail_sql import event_json_text

        with self._tx() as connection:
            existing = connection.execute(
                "SELECT 1 FROM retail_events WHERE client_user_id=? AND conv_id=? AND event_type='turn_interrupted'"
                f" AND CAST({event_json_text(connection, 'turn')} AS INTEGER)=?",
                (client_user_id, conv_id, turn),
            ).fetchone()
            if existing:
                return
            self._save_visible_turn(connection, client_user_id, conv_id, turn, message, "", None)
            self._save_turn_messages(connection, client_user_id, conv_id, turn, rows)
            self._event(connection, client_user_id, conv_id, None, "turn_interrupted", {**stop, "turn": turn})


    def conversation_log(self, client_user_id: str, conv_id: str) -> List[Dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT seq, turn, role, kind, agent, content_json FROM conversation_log"
                " WHERE client_user_id=? AND conv_id=? ORDER BY seq", (client_user_id, conv_id)).fetchall()
        return [{"seq": r["seq"], "turn": r["turn"], "role": r["role"], "kind": r["kind"], "agent": r["agent"],
                 "content": json.loads(r["content_json"])} for r in rows]

    def task_facts(self, client_user_id: str, conv_id: str) -> Tuple[List[Dict[str, Any]], int]:
        """会话事实账本与已处理到的轮次；事实来自用户陈述，不提供授权。"""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT payload_json, processed_turn FROM task_facts"
                                     " WHERE client_user_id=? AND conv_id=?", (client_user_id, conv_id)).fetchone()
        return (json.loads(row["payload_json"]), int(row["processed_turn"])) if row else ([], 0)

    def save_task_facts(self, client_user_id: str, conv_id: str, facts: List[Dict[str, Any]], turn: int) -> None:
        with self._tx() as connection:
            connection.execute(
                "INSERT INTO task_facts VALUES (?,?,?,?,?) ON CONFLICT(client_user_id,conv_id) DO UPDATE SET"
                " payload_json=excluded.payload_json, processed_turn=excluded.processed_turn, updated_at=excluded.updated_at",
                (client_user_id, conv_id, json.dumps(facts, ensure_ascii=False), int(turn), _now()))

    def request_plan(self, client_user_id: str, conv_id: str) -> Tuple[Dict[str, Any], int]:
        """会话请求清单与已抽取到的轮次；进度由业务事件推出，清单不提供授权。"""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT payload_json, processed_turn FROM request_plan"
                                     " WHERE client_user_id=? AND conv_id=?", (client_user_id, conv_id)).fetchone()
        return (json.loads(row["payload_json"]), int(row["processed_turn"])) if row else ({"goals": [], "nudged": []}, 0)

    def save_request_plan(self, client_user_id: str, conv_id: str, plan: Dict[str, Any], turn: int) -> None:
        with self._tx() as connection:
            connection.execute(
                "INSERT INTO request_plan VALUES (?,?,?,?,?) ON CONFLICT(client_user_id,conv_id) DO UPDATE SET"
                " payload_json=excluded.payload_json, processed_turn=excluded.processed_turn, updated_at=excluded.updated_at",
                (client_user_id, conv_id, json.dumps(plan, ensure_ascii=False), int(turn), _now()))

    def context_state(self, client_user_id: str, conv_id: str) -> Dict[str, Any]:
        """上下文压缩锚点与 token 换算系数；只影响模型看到的历史，不影响业务授权。"""
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT payload_json FROM context_state WHERE client_user_id=? AND conv_id=?",
                                     (client_user_id, conv_id)).fetchone()
        return json.loads(row["payload_json"]) if row else {}

    def save_context_state(self, client_user_id: str, conv_id: str, payload: Dict[str, Any]) -> None:
        with self._tx() as connection:
            connection.execute(
                "INSERT INTO context_state VALUES (?,?,?,?) ON CONFLICT(client_user_id,conv_id)"
                " DO UPDATE SET payload_json=excluded.payload_json, updated_at=excluded.updated_at",
                (client_user_id, conv_id, json.dumps(payload, ensure_ascii=False), _now()))

    def current_turn(self, client_user_id: str, conv_id: str) -> int:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT turn_count FROM sessions"
                " WHERE client_user_id=? AND conv_id=?",
                (client_user_id, conv_id),
            ).fetchone()
            return int(row["turn_count"]) if row else 0

    def set_customer_scope(self, actor: str, conv_id: str, customers: frozenset[str]) -> None:
        """Project trusted HTTP grants into the business DB shared by the stdio tool process."""
        if not actor.startswith(AUTH_ACTOR_PREFIX):
            raise ValueError("Customer scope requires an authenticated actor")
        with self._tx() as connection:
            existing = {row[0] for row in connection.execute(
                "SELECT customer_id FROM session_customer_grants WHERE client_user_id=? AND conv_id=?",
                (actor, conv_id),
            )}
            if existing == customers:
                return
            connection.execute("DELETE FROM session_customer_grants WHERE client_user_id=? AND conv_id=?",
                               (actor, conv_id))
            connection.executemany("INSERT INTO session_customer_grants VALUES (?, ?, ?)",
                                   ((actor, conv_id, customer) for customer in customers))

    @staticmethod
    def _customer_allowed(connection, actor: str, conv_id: str, customer_id: str) -> bool:
        # The local CLI and offline harness use a separate, non-HTTP actor namespace.
        if not actor.startswith(AUTH_ACTOR_PREFIX):
            return True
        return connection.execute(
            "SELECT 1 FROM session_customer_grants WHERE client_user_id=? AND conv_id=? AND customer_id=?",
            (actor, conv_id, customer_id),
        ).fetchone() is not None

    def bound_user_id(self, client_user_id: str, conv_id: str) -> Optional[str]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT retail_user_id FROM sessions"
                " WHERE client_user_id=? AND conv_id=?",
                (client_user_id, conv_id),
            ).fetchone()
            customer = row["retail_user_id"] if row else None
            return str(customer) if customer and self._customer_allowed(
                connection, client_user_id, conv_id, customer
            ) else None

    def _require_binding(
        self,
        connection: sqlite3.Connection,
        client_user_id: str,
        conv_id: str,
    ) -> str:
        row = connection.execute(
            "SELECT retail_user_id FROM sessions"
            " WHERE client_user_id=? AND conv_id=?",
            (client_user_id, conv_id),
        ).fetchone()
        if row is None or not row["retail_user_id"]:
            raise RetailStoreError(
                self._t(
                    "尚未完成身份核对；请先按邮箱或姓名加邮编查找当前用户。",
                    "Identity has not been verified; look up the current user "
                    "by email or by full name and zip code first.",
                )
            )
        customer = str(row["retail_user_id"])
        if not self._customer_allowed(connection, client_user_id, conv_id, customer):
            raise RetailStoreError(self._t("该客户不在当前账号的授权范围内。", "Customer access denied."))
        return customer

    def _bind(
        self,
        client_user_id: str,
        conv_id: str,
        retail_user_id: str,
        method: str,
    ) -> Dict[str, Any]:
        with self._tx() as connection:
            if not self._customer_allowed(connection, client_user_id, conv_id, retail_user_id):
                return {"success": False, "error": self._t("未找到可绑定的客户。", "No matching customer.")}
            session = self._ensure_session(connection, client_user_id, conv_id)
            bound = session["retail_user_id"]
            if bound and bound != retail_user_id:
                return {
                    "success": False,
                    "error": self._t(
                        "本会话已绑定其他用户，不能切换；请新开会话。",
                        "This session is already bound to another user; "
                        "start a new session to switch users.",
                    ),
                }
            if not bound:
                connection.execute(
                    "UPDATE sessions SET retail_user_id=?, updated_at=?"
                    " WHERE client_user_id=? AND conv_id=?",
                    (retail_user_id, _now(), client_user_id, conv_id),
                )
                self._event(
                    connection,
                    client_user_id,
                    conv_id,
                    retail_user_id,
                    "identity_bound",
                    {"method": method},
                )
            user = connection.execute(
                "SELECT payload FROM users WHERE user_id=?",
                (retail_user_id,),
            ).fetchone()
            if user is None:
                raise RetailStoreError(
                    self._t("绑定的用户不存在", "The bound user does not exist")
                )
            record = json.loads(user["payload"])
            name = record.get("name") or {}
            return {
                "success": True,
                "user_id": retail_user_id,
                "name": f"{name.get('first_name', '')} {name.get('last_name', '')}".strip(),
                "method": method,
                "already_bound": bool(bound),
            }

    @protected_operation
    def find_user_by_email(
        self,
        client_user_id: str,
        conv_id: str,
        email: str,
    ) -> Dict[str, Any]:
        email_lower = str(email or "").strip().lower()
        if not email_lower:
            return {
                "success": False,
                "error": self._t("邮箱不能为空", "Email cannot be empty"),
            }
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT user_id FROM users WHERE email_lower=?",
                (email_lower,),
            ).fetchall()
            rows = [row for row in rows if self._customer_allowed(connection, client_user_id, conv_id, row[0])]
        if not rows:
            return {
                "success": False,
                "error": self._t(
                    "未找到与该邮箱匹配的沙箱用户；请核对后重试。",
                    "No sandbox user matches that email; check it and try again.",
                ),
            }
        if len(rows) > 1:
            return {
                "success": False,
                "error": self._t(
                    "该邮箱匹配到多个沙箱用户，无法安全绑定；请改用姓名和邮编。",
                    "That email matches multiple sandbox users; use the full "
                    "name and zip code instead.",
                ),
            }
        return self._bind(
            client_user_id, conv_id, str(rows[0]["user_id"]), "email"
        )

    @protected_operation
    def find_user_by_name_zip(
        self,
        client_user_id: str,
        conv_id: str,
        first_name: str,
        last_name: str,
        zip_code: str,
    ) -> Dict[str, Any]:
        first = str(first_name or "").strip().lower()
        last = str(last_name or "").strip().lower()
        zip_value = str(zip_code or "").strip()
        if not first or not last or not zip_value:
            return {
                "success": False,
                "error": self._t(
                    "姓名或邮编不完整；请提供名、姓和邮编。",
                    "The name or zip code is incomplete; provide the first "
                    "name, last name, and zip code.",
                ),
            }
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT user_id FROM users"
                " WHERE first_lower=? AND last_lower=? AND zip=?",
                (first, last, zip_value),
            ).fetchall()
            rows = [row for row in rows if self._customer_allowed(connection, client_user_id, conv_id, row[0])]
        if not rows:
            return {
                "success": False,
                "error": self._t(
                    "未找到匹配的沙箱用户；请核对姓名和邮编后重试。",
                    "No sandbox user matches that name and zip code; check "
                    "them and try again.",
                ),
            }
        if len(rows) > 1:
            return {
                "success": False,
                "error": self._t(
                    "该姓名和邮编匹配到多个用户，无法安全绑定；请改用邮箱。",
                    "That name and zip code match multiple users; use the "
                    "email instead.",
                ),
            }
        return self._bind(
            client_user_id, conv_id, str(rows[0]["user_id"]), "name_zip"
        )

    # ── 只读业务查询 ─────────────────────────────────────────────────────

    def _user_record(
        self,
        connection: sqlite3.Connection,
        user_id: str,
    ) -> Dict[str, Any]:
        row = connection.execute(
            "SELECT payload FROM users WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row is None:
            raise RetailStoreError(
                self._t("用户记录不存在", "The user record does not exist")
            )
        return json.loads(row["payload"])

    @protected_operation
    def get_user_details(
        self,
        client_user_id: str,
        conv_id: str,
    ) -> Dict[str, Any]:
        try:
            with closing(self._connect()) as connection:
                user_id = self._require_binding(connection, client_user_id, conv_id)
                record = self._user_record(connection, user_id)
        except RetailStoreError as ex:
            return {"success": False, "error": str(ex)}
        return {"success": True, "user": record}

    def _order_row(
        self,
        connection: sqlite3.Connection,
        order_id: str,
        user_id: str,
    ) -> Optional[sqlite3.Row]:
        return connection.execute(
            "SELECT * FROM orders WHERE order_id=? AND user_id=?",
            (order_id, user_id),
        ).fetchone()

    @protected_operation
    def get_order_details(
        self,
        client_user_id: str,
        conv_id: str,
        order_id: str,
        *,
        include_refund_methods: bool = False,
    ) -> Dict[str, Any]:
        normalized = normalize_order_id(order_id)
        try:
            with closing(self._connect()) as connection:
                user_id = self._require_binding(connection, client_user_id, conv_id)
                row = self._order_row(connection, normalized, user_id)
                if row is None:
                    return {
                        "success": False,
                        "error": self._t(
                            "未找到属于当前用户的该订单；请核对订单号。",
                            "No order with that number belongs to the current "
                            "user; check the order number.",
                        ),
                    }
                order = json.loads(row["payload"])
                user = self._user_record(connection, user_id)
        except RetailStoreError as ex:
            return {"success": False, "error": str(ex)}
        if not isinstance(order, dict):
            return {"success": False, "error": self._t("订单记录无法核实。", "The order record could not be verified.")}
        history = order.get("payment_history")
        entries = [entry for entry in history if isinstance(entry, dict)] if isinstance(history, list) else []
        original_id = next(
            (
                str(item.get("payment_method_id"))
                for item in entries
                if isinstance(item.get("payment_method_id"), str) and item["payment_method_id"]
            ),
            "",
        )
        methods = user.get("payment_methods") if isinstance(user, dict) else None
        methods = methods if isinstance(methods, dict) else {}
        original = methods.get(original_id)
        original = original if isinstance(original, dict) else {}
        refund_methods = {}
        if include_refund_methods:
            # The internal refund read only needs channel metadata, never balances.
            original = {key: original[key] for key in ("source", "brand", "last_four") if key in original}
            for entry in entries:
                method_id = entry.get("payment_method_id")
                method = methods.get(method_id) if isinstance(method_id, str) else None
                if entry.get("transaction_type") == "refund" and isinstance(method, dict):
                    refund_methods[method_id] = {
                        key: method[key] for key in ("source", "brand", "last_four") if key in method
                    }
        return {
            "success": True,
            "order": order,
            "order_version": int(row["version"]),
            "original_payment_method_id": original_id,
            "original_payment_description": _payment_label(
                original, original_id, self.language
            )
            if original_id
            else "",
            **({"refund_payment_methods": refund_methods} if include_refund_methods else {}),
        }

    def get_product_details(
        self,
        client_user_id: str,
        conv_id: str,
        product_id: str,
    ) -> Dict[str, Any]:
        """商品目录是公开资料；用户和订单仍按绑定身份限制。"""
        product_key = str(product_id or "").strip()
        if not product_key:
            return {
                "success": False,
                "error": self._t("product_id 不能为空", "product_id cannot be empty"),
            }
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT payload FROM products WHERE product_id=?",
                (product_key,),
            ).fetchone()
        if row is None:
            return {
                "success": False,
                "error": self._t("商品记录不存在", "The product record does not exist"),
            }
        return {"success": True, "product": json.loads(row["payload"])}

    # ── 退货准备与确认 ───────────────────────────────────────────────────

    def _event(
        self,
        connection: sqlite3.Connection,
        client_user_id: str,
        conv_id: str,
        retail_user_id: Optional[str],
        event_type: str,
        payload: Dict[str, Any],
        order_id: Optional[str] = None,
        op_id: Optional[str] = None,
    ) -> None:
        web = current_attempt.get()
        dispatch = current_dispatch.get()
        if web is not None and web.binding is not None:
            payload = {**payload, "web_attempt_id": web.binding.attempt_id}
        if dispatch is not None:
            payload = {**payload, "web_attempt_id": dispatch["attempt_id"], "web_dispatch_id": dispatch["dispatch_id"]}
        connection.execute(
            "INSERT INTO retail_events"
            "(client_user_id, conv_id, retail_user_id, event_type, order_id, op_id,"
            " payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                client_user_id,
                conv_id,
                retail_user_id,
                event_type,
                order_id,
                op_id,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                _now(),
            ),
        )

    def list_events(
        self,
        client_user_id: str,
        conv_id: str,
    ) -> List[Dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM retail_events"
                " WHERE client_user_id=? AND conv_id=? ORDER BY event_id",
                (client_user_id, conv_id),
            ).fetchall()
        return [
            {
                "event_id": int(row["event_id"]),
                "event_type": str(row["event_type"]),
                "order_id": row["order_id"],
                "op_id": row["op_id"],
                "payload": json.loads(row["payload_json"]),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]

    @staticmethod
    def _parse_items(value: str) -> Dict[str, Any]:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {"item_ids": [], "lines": []}
        return parsed if isinstance(parsed, dict) else {"item_ids": [], "lines": []}

    # ── 写操作：两阶段待确认动作 ─────────────────────────────────────────

    _EVENT_PREFIX = {"return": "return", "exchange": "exchange", "cancel": "cancel",
                     "modify_items": "modify_items", "modify_address": "modify_address",
                     "modify_payment": "modify_payment", "modify_user_address": "modify_user_address"}

    @classmethod
    def executed_event(cls, kind: str) -> str:
        # 退货沿用原事件名，便于既有恢复核对和评测统计。
        return "return_requested" if kind == "return" else f"{cls._EVENT_PREFIX[kind]}_executed"

    @staticmethod
    def _fingerprint(order: Optional[Dict[str, Any]], user: Dict[str, Any]) -> str:
        # 礼品卡余额不进入指纹：同批已确认的退款会改余额，余额是否足够由执行时的业务校验保证。
        user = dict(user or {})
        methods = user.get("payment_methods")
        if isinstance(methods, dict):
            user["payment_methods"] = {k: {f: v for f, v in m.items() if f != "balance"} if isinstance(m, dict) else m
                                       for k, m in methods.items()}
        parts = [market.RECIPE, order, user] if market.CN else [order, user]
        data = json.dumps(parts, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    def _rebase_displayed(self, connection: sqlite3.Connection, client_user_id: str, conv_id: str,
                          user_id: str, op_id: str, old_order: Optional[Dict[str, Any]],
                          old_user: Dict[str, Any], new_user: Dict[str, Any]) -> None:
        """刚执行的已确认写入只会让同会话其他待确认项的基准过期：
        仅当某项基准恰好等于本次写入前的状态时，才把基准前移到写入后状态；其他变化仍须重新展示。"""
        old_id = (old_order or {}).get("order_id")
        rows = connection.execute(
            "SELECT op_id, kind, args_json, base_fingerprint FROM pending_actions"
            " WHERE client_user_id=? AND conv_id=? AND retail_user_id=? AND status='displayed' AND op_id<>?",
            (client_user_id, conv_id, user_id, op_id)).fetchall()
        for row in rows:
            try:
                _, after_order, _ = self._action_target(connection, row["kind"], json.loads(row["args_json"]), user_id)
            except RetailStoreError:
                continue
            before_order = old_order if after_order and after_order.get("order_id") == old_id else after_order
            if row["base_fingerprint"] != self._fingerprint(before_order, old_user):
                continue
            connection.execute("UPDATE pending_actions SET base_fingerprint=?, updated_at=? WHERE op_id=?",
                               (self._fingerprint(after_order, new_user), _now(), row["op_id"]))

    def _action_target(self, connection: sqlite3.Connection, kind: str, args: Dict[str, Any],
                       user_id: str) -> Tuple[Optional[sqlite3.Row], Optional[Dict[str, Any]], Dict[str, Any]]:
        user = self._user_record(connection, user_id)
        if kind == "modify_user_address":
            return None, None, user
        row = self._order_row(connection, args["order_id"], user_id)
        if row is None:
            raise RetailStoreError(self._t(
                "未找到属于当前用户的该订单；请核对订单号。",
                "No order with that number belongs to the current user; check the order number."))
        return row, json.loads(row["payload"]), user

    def _require_pending_order_modification(self, kind: str, order: Optional[Dict[str, Any]]) -> None:
        if kind in {"modify_address", "modify_payment"} and (order or {}).get("status") != "pending":
            raise RetailStoreError(self._t(
                "仅状态为 pending 的订单可以修改。",
                "Order modifications require the order status to be pending.",
            ))

    def _require_distinct_exchange_items(self, kind: str, args: Dict[str, Any]) -> None:
        if kind == "exchange" and any(old_id == new_id for old_id, new_id in zip(args["item_ids"], args["new_item_ids"])):
            raise RetailStoreError(self._t(
                "换货的新商品规格必须与原规格不同。",
                "Each replacement variant must differ from the original variant.",
            ))

    def _products(self, connection: sqlite3.Connection) -> Dict[str, Any]:
        rows = connection.execute("SELECT product_id, payload FROM products").fetchall()
        return {str(r["product_id"]): json.loads(r["payload"]) for r in rows}

    def _action_display(self, kind: str, args: Dict[str, Any], order: Optional[Dict[str, Any]],
                        user: Dict[str, Any], preview: Dict[str, Any], op_id: str) -> str:
        """服务端生成的完整待确认详情；模型必须原样展示，用户据此确认。"""
        return render_action_display(self.language, kind, args, order, user, preview, op_id)

    def active_pending(self, client_user_id: str, conv_id: str) -> List[Dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM pending_actions WHERE client_user_id=? AND conv_id=?"
                " AND status IN ('prepared', 'displayed') ORDER BY created_at, op_id",
                (client_user_id, conv_id)).fetchall()
        result = []
        for row in rows:
            args = json.loads(row["args_json"])
            item = {key: row[key] for key in row.keys()}
            item.update(args=args, order_id=row["order_id"] or "",
                        payment_method_id=args.get("payment_method_id"),
                        items={"item_ids": args.get("item_ids", [])},
                        amount=_fmt_cents(int(row["amount_cents"])) if row["amount_cents"] is not None else None)
            result.append(item)
        return result

    @protected_operation
    def cancel_pending(self, client_user_id: str, conv_id: str, reason: str = "user_cancelled",
                       *, op_ids: Optional[Sequence[str]] = None) -> int:
        """取消本会话尚未执行的待确认动作；不修改订单或用户资料。"""
        if op_ids is not None and not op_ids:
            return 0
        scope = " WHERE client_user_id=? AND conv_id=? AND status IN ('prepared', 'displayed')"
        params = (client_user_id, conv_id)
        if op_ids is not None:
            scope += " AND op_id IN (" + ", ".join("?" for _ in op_ids) + ")"
            params += tuple(op_ids)
        now = _now()
        try:
            with self._tx() as connection:
                rows = connection.execute(
                    "SELECT op_id, retail_user_id, order_id, kind FROM pending_actions" + scope,
                    params).fetchall()
                if not rows:
                    return 0
                connection.execute(
                    "UPDATE pending_actions SET status='cancelled', updated_at=?, note=?"
                    + scope, (now, f"cancelled: {str(reason or 'user_cancelled')[:120]}", *params))
                for row in rows:
                    self._event(connection, client_user_id, conv_id, row["retail_user_id"],
                                f"{self._EVENT_PREFIX[row['kind']]}_cancelled",
                                {"reason": str(reason or "user_cancelled")[:120]},
                                order_id=row["order_id"], op_id=row["op_id"])
                return len(rows)
        except sqlite3.Error as ex:
            raise SupportStateError(f"取消待确认动作失败: {ex}") from ex

    def mark_pending_displayed(self, client_user_id: str, conv_id: str, op_id: str, turn: int,
                               appended: bool) -> bool:
        with self._tx() as connection:
            return self._mark_pending_displayed(connection, client_user_id, conv_id, op_id, turn, appended)

    def _mark_pending_displayed(self, connection, client_user_id, conv_id, op_id, turn, appended):
        row = connection.execute("SELECT * FROM pending_actions WHERE op_id=?", (op_id,)).fetchone()
        if (row is None or row["client_user_id"] != client_user_id or row["conv_id"] != conv_id
                or row["status"] != "prepared" or int(row["prepared_turn"]) != int(turn)
                or _LEGACY_PREVIEW_CURRENCY.search(row["display_text"] or "")):
            return False
        connection.execute(
            "UPDATE pending_actions SET status='displayed', displayed_turn=?, display_appended=?,"
            " updated_at=? WHERE op_id=? AND status='prepared'",
            (turn, 1 if appended else 0, _now(), op_id))
        self._event(connection, client_user_id, conv_id, str(row["retail_user_id"]),
                    f"{self._EVENT_PREFIX[row['kind']]}_displayed",
                    {"appended": bool(appended), "turn": int(turn)},
                    order_id=row["order_id"], op_id=op_id)
        return True

    @protected_operation
    def record_confirmation_decisions(self, client_user_id: str, conv_id: str, turn: int,
                                      decisions: List[Dict[str, Any]], source: str) -> None:
        """保存本轮由真实用户消息得出的确认判定；执行时只认同一轮的判定。"""
        with self._tx() as connection:
            for decision in decisions:
                connection.execute(
                    "INSERT INTO confirmation_decisions"
                    "(client_user_id, conv_id, turn, op_id, approved, source, reason, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (client_user_id, conv_id, turn, op_id)"
                    " DO UPDATE SET approved=excluded.approved, source=excluded.source,"
                    " reason=excluded.reason, created_at=excluded.created_at",
                    (client_user_id, conv_id, int(turn), str(decision["op_id"]),
                     1 if decision.get("approved") else 0, source, str(decision.get("reason") or "")[:300], _now()))

    def confirmation_decision(self, client_user_id: str, conv_id: str, turn: int,
                              op_id: str) -> Optional[Dict[str, Any]]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM confirmation_decisions WHERE client_user_id=? AND conv_id=? AND turn=? AND op_id=?",
                (client_user_id, conv_id, int(turn), op_id)).fetchone()
        return dict(row) if row else None

    @protected_operation
    def write_action(self, client_user_id: str, conv_id: str, tool_name: str, raw_args: Dict[str, Any],
                     user_message: str, *, allow_execute: bool = True) -> Dict[str, Any]:
        """写工具统一入口：首次调用生成待确认详情；展示后经本轮确认、参数一致的再次调用才执行。"""
        kind = WRITE_KINDS[tool_name]
        turn = self.current_turn(client_user_id, conv_id)
        try:
            args = canonical_args(kind, raw_args or {})
            with closing(self._connect()) as connection:
                user_id = self._require_binding(connection, client_user_id, conv_id)
                if kind == "modify_user_address" and str(raw_args.get("user_id") or user_id) != user_id:
                    raise RetailStoreError(self._t("只能修改当前已核实用户的地址。",
                                                   "Only the verified current user's address can be changed."))
                args_json = json.dumps(args, ensure_ascii=False, sort_keys=True)
                displayed = connection.execute(
                    "SELECT * FROM pending_actions WHERE client_user_id=? AND conv_id=? AND kind=?"
                    " AND args_json=? AND status='displayed' ORDER BY created_at DESC LIMIT 1",
                    (client_user_id, conv_id, kind, args_json)).fetchone()
                permit = current_dispatch.get()
                if permit is not None:
                    fixed_op_id = permit.get("op_id")
                    if fixed_op_id and (not allow_execute or displayed is None or displayed["op_id"] != fixed_op_id):
                        return {"success": False, "error_code": "original_confirmation_conflict",
                                "error": "The request does not match the permitted original preview."}
                    approved = connection.execute(
                        """SELECT p.op_id FROM confirmation_decisions d JOIN pending_actions p ON p.op_id=d.op_id
                           WHERE d.client_user_id=? AND d.conv_id=? AND d.turn=? AND d.approved=1
                           AND p.client_user_id=d.client_user_id AND p.conv_id=d.conv_id AND p.kind=?""",
                        (client_user_id, conv_id, turn, kind),
                    ).fetchall()
                    if approved and (not allow_execute or displayed is None
                                     or displayed["op_id"] not in {row[0] for row in approved}):
                        return {"success": False, "error_code": "original_confirmation_conflict",
                                "error": "The request does not match the confirmed original preview."}
                    if displayed is None:
                        prior = connection.execute(
                            """SELECT * FROM pending_actions WHERE client_user_id=? AND conv_id=? AND kind=?
                               AND args_json=? AND displayed_turn<? AND status IN ('consumed','cancelled')
                               ORDER BY created_at DESC LIMIT 1""",
                            (client_user_id, conv_id, kind, args_json, turn),
                        ).fetchone()
                        if prior is not None and evaluate_confirmation(
                            user_message, dict(prior), [dict(prior)], language=self.language,
                        ).approved:
                            return {"success": False, "error_code": "original_confirmation_closed",
                                    "error": "The original confirmation is no longer available."}
                if displayed is None:
                    withdrawn = connection.execute(
                        "SELECT * FROM pending_actions WHERE client_user_id=? AND conv_id=? AND kind=?"
                        " AND args_json=? AND status='cancelled' AND note='cancelled: user_withdrawal'"
                        " ORDER BY created_at DESC LIMIT 1",
                        (client_user_id, conv_id, kind, args_json)).fetchone()
                    if withdrawn is not None and evaluate_confirmation(
                        user_message, dict(withdrawn), [dict(withdrawn)], language=self.language,
                    ).approved:
                        return {
                            "success": False,
                            "error": self._t(
                                "该操作已撤回。若仍需办理，请重新提出具体请求。",
                                "That operation was withdrawn. Please state a new request if you still want it.",
                            ),
                        }
        except (RetailStoreError, DomainError) as ex:
            return {"success": False, "error": str(ex)}
        if displayed is not None and allow_execute and int(displayed["displayed_turn"] or turn) < turn:
            return self._execute_action(client_user_id, conv_id, kind, dict(displayed), user_message, turn)
        if kind == "cancel" and any(
            _NO_NEW_REQUEST.fullmatch(clause) for clause in re.split(r"[。.!！;；]", user_message)
        ):
            return {"success": False, "error_code": "new_request_declined",
                    "error": self._t("您已要求不新建申请，因此未生成新的取消预览。",
                                     "You asked to avoid a new request, so no new cancellation preview was created.")}
        return self._prepare_action(client_user_id, conv_id, kind, args, turn)

    def _prepare_action(self, client_user_id: str, conv_id: str, kind: str, args: Dict[str, Any],
                        turn: int) -> Dict[str, Any]:
        try:
            # Keep eligibility, the preview snapshot, and pending creation in one write transaction.
            with self._tx() as connection:
                user_id = self._require_binding(connection, client_user_id, conv_id)
                _, order, user = self._action_target(connection, kind, args, user_id)
                self._require_pending_order_modification(kind, order)
                self._require_distinct_exchange_items(kind, args)
                products = self._products(connection)
                _, _, preview = apply_write(kind, args, order, user, products)
                if kind in {"exchange", "modify_items"}:
                    preview["new_items"] = []
                    for old_id, new_id in zip(args["item_ids"], args["new_item_ids"]):
                        product_id = next(i["product_id"] for i in order["items"] if i["item_id"] == old_id)
                        variant = products[product_id]["variants"][new_id]
                        preview["new_items"].append({"name": products[product_id].get("name"), "item_id": new_id,
                                                     "options": variant.get("options"), "price": variant.get("price")})
                op_id = f"OP-{uuid.uuid4().hex[:12]}"
                display_text = self._action_display(kind, args, order, user, preview, op_id)
                amount = preview.get("refund_amount")
                amount_cents = _to_cents(amount) if amount is not None else None
                target_key = args.get("order_id") or f"user:{user_id}"
                now = _now()
                self._ensure_session(connection, client_user_id, conv_id)
                previous = connection.execute(
                    "SELECT op_id FROM pending_actions WHERE client_user_id=? AND conv_id=? AND target_key=?"
                    " AND status IN ('prepared', 'displayed')", (client_user_id, conv_id, target_key)).fetchall()
                # 同一订单／账户只保留最新详情，旧详情失效后不能再被确认。
                connection.execute(
                    "UPDATE pending_actions SET status='superseded', superseded_by=?, updated_at=?"
                    " WHERE client_user_id=? AND conv_id=? AND target_key=? AND status IN ('prepared', 'displayed')",
                    (op_id, now, client_user_id, conv_id, target_key))
                connection.execute(
                    "INSERT INTO pending_actions(op_id, client_user_id, conv_id, retail_user_id, kind, target_key,"
                    " order_id, args_json, preview_json, amount_cents, display_text, status, prepared_turn,"
                    " displayed_turn, display_appended, base_fingerprint, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'prepared', ?, NULL, 0, ?, ?, ?)",
                    (op_id, client_user_id, conv_id, user_id, kind, target_key, args.get("order_id"),
                     json.dumps(args, ensure_ascii=False, sort_keys=True), json.dumps(preview, ensure_ascii=False),
                     amount_cents, display_text, turn, self._fingerprint(order, user), now, now))
                self._event(connection, client_user_id, conv_id, user_id, f"{self._EVENT_PREFIX[kind]}_prepared",
                            {"args": args, "superseded": [str(r["op_id"]) for r in previous]},
                            order_id=args.get("order_id"), op_id=op_id)
        except (RetailStoreError, DomainError) as ex:
            return {"success": False, "error": str(ex)}
        return {"success": True, "action_status": "pending_confirmation", "status": "prepared", "op_id": op_id,
                "kind": kind, "order_id": args.get("order_id"), "display_text": display_text, "preview": preview,
                "note": self._t(
                    "尚未执行任何修改。必须把 display_text 原样展示给用户，等待用户在下一条消息明确确认后，"
                    "再用完全相同的参数调用本工具执行。",
                    "Nothing has been changed yet. Show display_text exactly to the user, wait for the user's "
                    "explicit confirmation in a later message, then call this tool again with identical "
                    "arguments to carry it out.")}

    def _check_commit_confirmation(self, connection, actor, session_id, turn, op_id, decision):
        # A durable decision, when present, must match the one evaluated for this turn.
        current = connection.execute(
            "SELECT * FROM confirmation_decisions WHERE client_user_id=? AND conv_id=? AND turn=? AND op_id=?",
            (actor, session_id, turn, op_id),
        ).fetchone()
        if (dict(current) if current is not None else None) != decision:
            raise RetailStoreError(self._t("确认记录已变化。", "The confirmation decision changed."))

    def _check_preview_order_version(self, pending, order_row):
        # SQLite's historical data stores the complete preview fingerprint.
        pass

    def _execute_action(self, client_user_id: str, conv_id: str, kind: str, pending: Dict[str, Any],
                        user_message: str, turn: int) -> Dict[str, Any]:
        op_id = str(pending["op_id"])
        if int(pending["prepared_turn"]) >= turn:
            return {"success": False, "error": self._t("准备详情的同一轮不能执行；请等待用户确认。",
                                                       "Details cannot be carried out in the turn they were prepared.")}
        decision = self.confirmation_decision(client_user_id, conv_id, turn, op_id)
        if decision is not None:
            approved, reason, scope = bool(decision["approved"]), str(decision["reason"]), str(decision["source"])
        else:
            displayed = [p for p in self.active_pending(client_user_id, conv_id) if p["status"] == "displayed"]
            current = next((p for p in displayed if p["op_id"] == op_id), {**pending, "order_id": pending["order_id"] or ""})
            rule = evaluate_confirmation(user_message, current, displayed, language=self.language)
            approved, reason, scope = rule.approved, rule.reason, rule.scope
        args = json.loads(pending["args_json"])
        if not approved:
            self._record_rejection(client_user_id, conv_id, str(pending["retail_user_id"]),
                                   pending["order_id"], op_id, reason, {"kind": kind, "args": args})
            target = f" {pending['order_id']}" if pending["order_id"] else ""
            return {"success": False, "error_code": "confirmation_required",
                    "error": self._t(f"未获得当前用户的明确确认：{reason}",
                                     f"The current user has not given explicit confirmation: {reason}"),
                    "confirmation_hint": self._t(
                        f"尚未执行。请先解决疑问或修改详情；如确认按已展示内容办理{target}，请在下一条消息明确回复“确认，按已展示详情办理”。",
                        f"Nothing was carried out. Resolve any questions or changes first. If you want the displayed "
                        f"details{target} carried out unchanged, reply in a new message: Yes, please proceed as listed.")}
        try:
            with self._tx() as connection:
                row = connection.execute("SELECT * FROM pending_actions WHERE op_id=?", (op_id,)).fetchone()
                if (row is None or row["status"] != "displayed" or row["displayed_turn"] is None
                        or row["displayed_turn"] >= turn or row["client_user_id"] != client_user_id
                        or row["conv_id"] != conv_id or row["kind"] != kind
                        or row["args_json"] != pending["args_json"]):
                    raise RetailStoreError(self._t("该确认已使用或待确认状态已变化",
                                                   "This confirmation was already used or its pending state changed"))
                self._check_commit_confirmation(connection, client_user_id, conv_id, turn, op_id, decision)
                if _LEGACY_PREVIEW_CURRENCY.search(row["display_text"] or ""):
                    raise RetailStoreError(self._t("旧预览金额单位有误，请重新展示详情并确认。",
                                                  "Review and confirm a fresh preview with the correct currency."))
                user_id = self._require_binding(connection, client_user_id, conv_id)
                if str(row["retail_user_id"]) != user_id:
                    raise RetailStoreError(self._t("会话绑定用户与待确认记录不一致",
                                                   "The session-bound user does not match the pending record"))
                order_row, order, user = self._action_target(connection, kind, args, user_id)
                self._check_preview_order_version(row, order_row)
                self._require_pending_order_modification(kind, order)
                self._require_distinct_exchange_items(kind, args)
                if self._fingerprint(order, user) != row["base_fingerprint"]:
                    raise RetailStoreError(self._t("订单或账户在展示后已变化；请重新查询、展示并确认。",
                                                   "The order or account changed after the details were shown; "
                                                   "look it up, show the details, and confirm again."))
                new_order, new_user, _ = apply_write(kind, args, order, user, self._products(connection))
                consumed = connection.execute(
                    "UPDATE pending_actions SET status='consumed', consumed_at=?, updated_at=?"
                    " WHERE op_id=? AND status='displayed'", (_now(), _now(), op_id))
                if consumed.rowcount != 1:
                    raise RetailStoreError("该确认已被使用，不能重复执行")
                if new_order is not None:
                    written = connection.execute(
                        "UPDATE orders SET status=?, version=version+1, payload=? WHERE order_id=? AND user_id=? AND version=?",
                        (new_order["status"], json.dumps(new_order, ensure_ascii=False, sort_keys=True),
                         new_order["order_id"], user_id, int(order_row["version"])))
                    if written.rowcount != 1:
                        raise RetailStoreError(self._t("订单状态已变化，写入未生效",
                                                       "The order changed; the write did not take effect"))
                if new_user != user:
                    connection.execute("UPDATE users SET zip=?, payload=? WHERE user_id=?",
                                       (str(new_user["address"]["zip"]),
                                        json.dumps(new_user, ensure_ascii=False, sort_keys=True), user_id))
                connection.execute(
                    "INSERT INTO action_operations(op_id, client_user_id, conv_id, retail_user_id, kind,"
                    " order_id, args_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (op_id, client_user_id, conv_id, user_id, kind, pending["order_id"],
                     pending["args_json"], _now()))
                payload = {"kind": kind, "args": args, "confirmation_scope": scope}
                if current_dispatch.get() is not None:
                    if new_order is not None:
                        payload["order_version"] = int(order_row["version"]) + 1
                    payload["target_fingerprint"] = self._fingerprint(new_order or order, new_user)
                if kind in {"cancel", "return"}:
                    methods = user.get("payment_methods") or {}
                    if kind == "cancel":
                        payload["refunds"] = [
                            {**entry, "payment_source": (methods.get(entry["payment_method_id"]) or {}).get("source")}
                            for entry in new_order["payment_history"][len(order["payment_history"]):]
                        ]
                    else:
                        destination = args["payment_method_id"]
                        original = next((entry["payment_method_id"] for entry in order["payment_history"]
                                         if entry.get("transaction_type") == "payment"), None)
                        payload.update(
                            item_ids=args["item_ids"], payment_method_id=destination,
                            amount_cents=pending["amount_cents"],
                            payment_source=(methods.get(destination) or {}).get("source"),
                            original_payment_method=destination == original,
                        )
                self._event(connection, client_user_id, conv_id, user_id, self.executed_event(kind), payload,
                            order_id=pending["order_id"], op_id=op_id)
                self._rebase_displayed(connection, client_user_id, conv_id, user_id, op_id,
                                       order, user, new_user)
        except (RetailStoreError, DomainError) as ex:
            self._record_rejection(client_user_id, conv_id, str(pending["retail_user_id"]),
                                   pending["order_id"], op_id, str(ex), {"kind": kind, "args": args})
            return {"success": False, "error": str(ex)}
        result: Dict[str, Any] = {"success": True, "action_status": "executed", "op_id": op_id, "kind": kind,
                                  "note": self._t("已按确认的详情执行。不代表退款已到账、邮件已发送或仓库已收货。",
                                                  "Carried out as confirmed. This does not mean a refund has arrived, "
                                                  "an email was sent, or the warehouse received anything.")}
        if new_order is not None:
            result.update(order_id=new_order["order_id"], status=new_order["status"], order=new_order)
            if kind == "return":
                result.update(return_items=new_order["return_items"],
                              return_payment_method_id=new_order["return_payment_method_id"])
        else:
            result.update(user_id=user_id, address=new_user["address"])
        return result

    def prepare_return(self, client_user_id: str, conv_id: str, order_id: str, item_ids: Any,
                       payment_method_id: Any) -> Dict[str, Any]:
        """兼容旧调用：只生成退货待确认详情。"""
        return self.write_action(client_user_id, conv_id, "return_delivered_order_items",
                                 {"order_id": order_id, "item_ids": item_ids, "payment_method_id": payment_method_id},
                                 "", allow_execute=False)

    def submit_return(self, client_user_id: str, conv_id: str, order_id: str, item_ids: Any,
                      payment_method_id: Any, user_message: str) -> Dict[str, Any]:
        """兼容旧调用：只在已展示的同参数详情上执行，不会新建详情。"""
        try:
            args = canonical_args("return", {"order_id": order_id, "item_ids": item_ids,
                                             "payment_method_id": payment_method_id})
        except DomainError as ex:
            return {"success": False, "error": str(ex)}
        with closing(self._connect()) as connection:
            exists = connection.execute(
                "SELECT 1 FROM pending_actions WHERE client_user_id=? AND conv_id=? AND kind='return'"
                " AND args_json=? AND status='displayed'",
                (client_user_id, conv_id, json.dumps(args, ensure_ascii=False, sort_keys=True))).fetchone()
        if exists is None:
            return {"success": False, "error": self._t(
                "提交参数与已展示的详情不一致或尚未展示；请重新准备、展示并确认。",
                "The submission does not match displayed details; prepare, show, and confirm them again.")}
        return self.write_action(client_user_id, conv_id, "return_delivered_order_items", args, user_message)

    @protected_operation
    def get_item_details(self, client_user_id: str, conv_id: str, item_id: str) -> Dict[str, Any]:
        """商品规格属于公开目录。"""
        key = str(item_id or "").strip()
        with closing(self._connect()) as connection:
            for product in self._products(connection).values():
                variant = (product.get("variants") or {}).get(key)
                if variant is not None:
                    return {"success": True, "item": variant, "product_id": product.get("product_id"),
                            "product_name": product.get("name")}
        return {"success": False, "error": self._t("商品规格不存在", "Item not found")}

    def list_all_product_types(self, client_user_id: str, conv_id: str) -> Dict[str, Any]:
        with closing(self._connect()) as connection:
            products = self._products(connection)
        return {"success": True, "product_types": {p.get("name"): pid for pid, p in sorted(
            products.items(), key=lambda kv: str(kv[1].get("name")))}}

    def _record_rejection(
        self,
        client_user_id: str,
        conv_id: str,
        retail_user_id: str,
        order_id: str,
        op_id: str,
        reason: str,
        payload: Dict[str, Any],
    ) -> None:
        with self._tx() as connection:
            self._event(
                connection,
                client_user_id,
                conv_id,
                retail_user_id,
                f"{self._EVENT_PREFIX.get(payload.get('kind', 'return'), 'return')}_rejected",
                {**payload, "reason": reason},
                order_id=order_id,
                op_id=op_id,
            )

    def record_handoff(
        self,
        client_user_id: str,
        conv_id: str,
        summary: str,
        reason: str,
    ) -> Dict[str, Any]:
        handoff_id = f"HO-{uuid.uuid4().hex[:12]}"
        with self._tx() as connection:
            session = self._ensure_session(connection, client_user_id, conv_id)
            retail_user_id = (
                str(session["retail_user_id"])
                if session["retail_user_id"]
                else None
            )
            corrected_summary = _handoff_summary_with_identity(
                summary, retail_user_id, self.language
            )
            self._event(
                connection,
                client_user_id,
                conv_id,
                retail_user_id,
                "handoff_requested",
                {
                    "summary": corrected_summary,
                    "reason": str(reason)[:300],
                    "identity": {
                        "source": "server_session",
                        "bound": bool(retail_user_id),
                        "user_id": retail_user_id,
                    },
                },
                op_id=handoff_id,
            )
        return {
            "success": True,
            "handoff_id": handoff_id,
            "status": "recorded_mock",
            "note": self._t(
                "已记录模拟交接事件；未连接真实坐席，也未创建真实工单。",
                "A simulated handoff event was recorded; no live agent was "
                "connected and no real support ticket was created.",
            ),
        }

    # ── 独立支持工作记录 ─────────────────────────────────────────────────

    def load_support_state(
        self,
        client_user_id: str,
        conv_id: str,
    ) -> Optional[Dict[str, Any]]:
        """读取同一会话的有限支持记录；不存在时返回 None。"""
        if not str(client_user_id or "").strip() or not str(conv_id or "").strip():
            raise SupportStateError("支持记录缺少会话隔离键")
        try:
            with closing(self._connect()) as connection:
                row = connection.execute(
                    "SELECT format_version, payload_json "
                    "FROM retail_support_state "
                    "WHERE client_user_id = ? AND conv_id = ?",
                    (str(client_user_id), str(conv_id)),
                ).fetchone()
        except sqlite3.Error as ex:
            raise SupportStateError(f"读取支持记录失败: {ex}") from ex
        if row is None:
            return None
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError, json.JSONDecodeError) as ex:
            raise SupportStateError(f"支持记录 JSON 损坏: {ex}") from ex
        if not isinstance(payload, dict):
            raise SupportStateError("支持记录顶层不是对象")
        if int(row["format_version"]) != SUPPORT_STATE_FORMAT_VERSION:
            raise SupportStateError(
                f"不支持的支持记录格式版本: {row['format_version']}"
            )
        return payload

    def save_support_state(
        self,
        client_user_id: str,
        conv_id: str,
        payload: Dict[str, Any],
    ) -> None:
        """同一事务内覆盖本会话支持记录；失败保留旧记录。"""
        try:
            with self._tx() as connection:
                self._save_support_state(connection, client_user_id, conv_id, payload)
        except sqlite3.Error as ex:
            raise SupportStateError(f"写入支持记录失败: {ex}") from ex

    def _save_support_state(self, connection, client_user_id, conv_id, payload):
        if not str(client_user_id or "").strip() or not str(conv_id or "").strip():
            raise SupportStateError("支持记录缺少会话隔离键")
        if not isinstance(payload, dict):
            raise SupportStateError("支持记录必须是对象")
        version = payload.get("format_version")
        if version != SUPPORT_STATE_FORMAT_VERSION:
            raise SupportStateError(f"不支持的支持记录格式版本: {version}")
        try:
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as ex:
            raise SupportStateError(f"支持记录无法序列化: {ex}") from ex
        if len(encoded.encode("utf-8")) > MAX_SUPPORT_STATE_BYTES:
            raise SupportStateError(
                f"支持记录超过 {MAX_SUPPORT_STATE_BYTES} 字节，拒绝静默截断"
            )
        try:
            connection.execute(
                """
                INSERT INTO retail_support_state (
                    client_user_id, conv_id, format_version,
                    payload_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(client_user_id, conv_id) DO UPDATE SET
                    format_version = excluded.format_version,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    str(client_user_id),
                    str(conv_id),
                    SUPPORT_STATE_FORMAT_VERSION,
                    encoded,
                    _now(),
                ),
            )
        except sqlite3.Error as ex:
            raise SupportStateError(f"写入支持记录失败: {ex}") from ex

    # ── 供验收使用的快照与统计 ───────────────────────────────────────────

    def business_snapshot(self) -> Dict[str, Any]:
        """返回完整业务表的逻辑数据，供测试和验收比较差异。"""
        with closing(self._connect()) as connection:
            result: Dict[str, Any] = {}
            for table, key in (
                ("users", "user_id"),
                ("orders", "order_id"),
                ("products", "product_id"),
            ):
                rows = connection.execute(f"SELECT payload FROM {table}").fetchall()
                result[table] = {
                    json.loads(row["payload"])[key]: json.loads(row["payload"])
                    for row in rows
                }
            return result

    def stats(self) -> Dict[str, Any]:
        with closing(self._connect()) as connection:
            counts = {
                table: connection.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ).fetchone()[0]
                for table in (
                    "users",
                    "orders",
                    "products",
                    "sessions",
                    "pending_actions",
                    "action_operations",
                    "retail_events",
                    "retail_support_state",
                )
            }
            meta = {
                row["key"]: row["value"]
                for row in connection.execute("SELECT key, value FROM meta").fetchall()
            }
        return {
            "db_path": str(self.db_path),
            "seed_sha256": meta.get("seed_sha256"),
            "schema_version": meta.get("schema_version"),
            "counts": counts,
        }
