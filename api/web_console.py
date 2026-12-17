"""OrderWeave Web 控制台后端：独立会话库、实时链路事件（SSE）与数据库快照差异。

每个 Web 会话复制一份 τ² retail 种子库并启动独立运行时（英文评测同款 profile，
不需要 Redis／Chroma）。一轮对话中的工作图节点、模型调用、工具调用、守卫等
事件经 monitor.live_events 实时推送；每次工具调用后对“相关实体”取快照并
给出字段级差异。所有事件同时写入会话目录下的 events.jsonl，可离线回放。

启动：uv run python -m api.web_console（默认 http://127.0.0.1:8010）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Literal, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from anyio import CancelScope  # noqa: E402
from fastapi import Request, APIRouter, Depends, FastAPI, HTTPException, Response  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field  # noqa: E402

from agents.runtime_profiles import ProfileError, resolve_product_profile
from agents.runtime_resources import PublicRetailResources
from api.auth import (
    Auth, AuthPrincipal, AuthService, OptionalPrincipal, Principal, build_auth_router, require_admin,
)
from api.web_delivery import AuthorizedResponse, DeferredRecordingResponse
from api.web_existing_sqlite import ExistingDatabase
from api.web_recordings import RecordingUnavailable, read_recording, recording_lock
from api.web_runtime_recovery import restore_config, safe_anchor
from api.web_session_registry import RecoveryRegistration, SessionAccess, WebSessionRegistry
from api.web_turn_evidence import EvidenceError, GraphEvidence, certify_writes, digest, read_graph
from api.web_session_storage import (
    initialize_checkpoint, initialize_ledger, open_business_readonly, read_formal_history, recipe_fingerprint,
)
from api.web_security import CUSTOMER_FIELDS, project_business, project_event, public_knowledge_catalog
from core.retail_web_attempt import WebAttempt, current_attempt
from monitor import live_events  # noqa: E402

logger = logging.getLogger(__name__)

SESSIONS_DIR = Path(os.getenv("ORDERWEAVE_WEB_SESSIONS", str(ROOT / "data" / "web-sessions"))).absolute()
BUILTIN_REPLAYS = ROOT / "web" / "replays"
WEB_DIST = ROOT / "web" / "dist"
MAX_SESSIONS = max(1, int(os.getenv("ORDERWEAVE_WEB_MAX_SESSIONS", "4")))
# 单会话账本上限只防失控；与评测单会话上限一致。
SESSION_BUDGET_CNY = float(os.getenv("ORDERWEAVE_WEB_SESSION_BUDGET_CNY", "0.5"))
GREETINGS = {"zh": "您好，请问有什么可以帮您？", "en": "Hi! How can I help you today?"}

SCENARIO_MESSAGES_ZH = {
    "cancel": ["您好，我叫 Ivan Santos，邮编是 75277。请取消订单 #W8770097，因为是我误下的。",
               "确认取消订单 #W8770097。", "请查询订单 #W8770097 的最终状态，退款已经到账了吗？"],
    "return": ["您好，我的邮箱是 sofia.li7352@example.com。我想退回订单 #W4689314 中的数码相机。",
               "请退回原信用卡。", "确认按已展示的详情提交退货。"],
    "exchange": ["您好，我叫 Yusuf Hernandez，邮编是 43175。订单 #W1633718 的咖啡机太小，能换成更大容量的吗？",
                 "有库存的大容量款即可，尽量保留其他配置，差价使用原支付方式。",
                 "确认按已展示的详情换货。"],
    "address": ["您好，我叫 Emma Smith，邮箱是 emma.smith3991@example.com。我搬家了，请把默认地址改为 "
                "120 Park Avenue, Apt 5B, New York, NY 10017, USA。",
                "确认按已展示的详情修改默认地址。"],
}

# 预置演示场景：身份与订单来自公开 τ² retail 沙箱数据。
SCENARIOS: List[Dict[str, Any]] = [
    {"id": "cancel", "kind": "cancel_pending_order",
     "title": {"en": "Cancel a pending order", "zh": "取消待发货订单"},
     "persona": {"name": "Ivan Santos", "zip": "75277", "email": "ivan.santos3158@example.com"},
     "focus": "#W8770097",
     "messages": ["Hi, I'm Ivan Santos, zip code 75277. I'd like to cancel my order #W8770097, "
                  "the red office chair. I ordered it by mistake.",
                  "Yes, please go ahead and cancel it."]},
    {"id": "return", "kind": "return_delivered_order",
     "title": {"en": "Return a delivered item", "zh": "退回已送达商品"},
     "persona": {"name": "Sofia Li", "zip": "78260", "email": "sofia.li7352@example.com"},
     "focus": "#W4689314",
     "messages": ["Hello, my email is sofia.li7352@example.com. I want to return the digital camera "
                  "from order #W4689314.",
                  "Please refund it to the original credit card.",
                  "Yes, please proceed with the return."]},
    {"id": "exchange", "kind": "exchange_delivered_order",
     "title": {"en": "Exchange for another variant", "zh": "换成其他款式"},
     "persona": {"name": "Yusuf Hernandez", "zip": "43175", "email": "yusuf.hernandez6086@example.com"},
     "focus": "#W1633718",
     "messages": ["Hi, this is Yusuf Hernandez, zip 43175. The coffee maker in order #W1633718 is too small; "
                  "can I exchange it for a version with a larger capacity?",
                  "Any available option with a larger capacity is fine; keep the other features the same if possible, "
                  "and use my original payment method for any price difference.",
                  "Yes, please proceed with the exchange."]},
    {"id": "address", "kind": "modify_user_address",
     "title": {"en": "Update the default address", "zh": "修改默认地址"},
     "persona": {"name": "Emma Smith", "zip": "10192", "email": "emma.smith3991@example.com"},
     "focus": "emma_smith_8564",
     "messages": ["Hi, I'm Emma Smith (emma.smith3991@example.com). I moved; please change my default address "
                  "to 120 Park Avenue, Apt 5B, New York, NY 10017, USA.",
                  "Yes, please proceed with the address update."]},
]

# 工作图骨架；节点名与 agents/retail_workflow.py 编译图一致（测试校验）。
_COMMON_EDGES = [
    ("__start__", "prepare_state", ""), ("__start__", "recover_result", "recovering"),
    ("prepare_state", "route_agent", ""), ("route_agent", "cancel_return", "cancel"),
    ("route_agent", "leave_return", "human"), ("cancel_return", "update_result", ""),
    ("run_agent", "update_result", ""), ("update_result", "wait_user", "awaiting confirmation"),
    ("update_result", "__end__", ""), ("wait_user", "resume_input", "user reply"),
    ("resume_input", "prepare_state", ""), ("recover_result", "__end__", ""),
]
_ROLES = ("general", "technical", "billing", "escalation")


def graph_spec(mode: str) -> Dict[str, Any]:
    edges = list(_COMMON_EDGES)
    if mode == "single":
        edges += [("route_agent", "run_agent", ""), ("leave_return", "run_agent", "")]
    else:
        edges += [("route_agent", "select_role", ""), ("route_agent", "run_agent", "support blocked"),
                  ("leave_return", "select_role", ""), ("select_role", "update_result", "clarify"),
                  ("handoff_role", "compose_roles", "queue done"), ("handoff_role", "update_result", "error"),
                  ("compose_roles", "update_result", "")]
        for role in _ROLES:
            edges += [("select_role", role, ""), (role, "handoff_role", ""), ("handoff_role", role, "next role")]
    nodes = sorted({n for edge in edges for n in edge[:2]})
    return {"mode": mode, "nodes": nodes,
            "edges": [{"source": s, "target": t, "label": label} for s, t, label in edges]}


# ---------------------------------------------------------------- 数据库快照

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


def asset_paths() -> tuple:
    """种子与政策：优先用 .env 的 RETAIL_SEED_PATH／RETAIL_POLICY_PATH（快速开始的准备目录），否则用评测数据目录。"""
    from evaluation.harness import config as cfg

    def pick(name: str, default: Path) -> Path:
        value = os.getenv(name, "").strip()
        if not value:
            return default
        path = Path(value).expanduser()
        return (path if path.is_absolute() else ROOT / path).resolve()

    seed, policy = pick("RETAIL_SEED_PATH", cfg.SEED_PATH), pick("RETAIL_POLICY_PATH", cfg.POLICY_PATH)
    for path in (seed, policy):
        if not path.is_file():
            raise ProfileError("缺少沙箱种子或政策。请运行 uv run python -m evaluation.prepare_assets --download。")
    return seed, policy


def redact_paths(text: str) -> str:
    """录制文件可能被公开分享：提示词里的本机项目路径替换为占位符。"""
    root = str(ROOT)
    for variant in (json.dumps(root)[1:-1], root, root.replace("\\", "/")):
        text = text.replace(variant, "<project>")
    return text


# ---------------------------------------------------------------- 会话

@dataclass
class WebSession:
    id: str
    mode: str
    language: str
    folder: Path
    runtime: Any
    client_id: str
    conv_id: str
    created: float = field(default_factory=time.time)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    turn: int = 0
    seq: int = 0
    authorized_customer_ids: Optional[frozenset[str]] = None
    snapshot: Dict[str, Any] = field(default_factory=dict)
    turn_snapshots: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    task: Optional[asyncio.Task] = None
    template: Optional[Path] = None
    owner: Optional[asyncio.Task] = None
    close_requested: asyncio.Event = field(default_factory=asyncio.Event)
    storage_id: str | None = None
    waiting_confirmation: bool = False

    @property
    def db_path(self) -> Path:
        return self.folder / "retail.sqlite"

    @property
    def log_path(self) -> Path:
        return self.folder / "customer-events.jsonl"

    @property
    def diagnostic_path(self) -> Path:
        return self.folder / "diagnostics.jsonl"

    def existing_business(self) -> ExistingDatabase | None:
        if self.storage_id is None:
            return None
        return ExistingDatabase(self.folder.parents[1], self.id, self.storage_id, "retail.sqlite")

    def authorized_customer(self) -> Optional[str]:
        customer = bound_user(self.db_path, self.client_id, self.conv_id, existing=self.existing_business())
        if self.authorized_customer_ids is not None and customer not in self.authorized_customer_ids:
            return None
        return customer

    def read_snapshot(self) -> Dict[str, Any]:
        customer = self.authorized_customer()
        existing = self.existing_business()
        return {
            "bound_user": customer, "business": read_business(self.db_path, customer, existing=existing),
            "state": {"pending_actions": read_customer_operations(self.db_path, self.client_id, self.conv_id,
                                                                  customer, existing=existing)},
        }

    def baseline(self, table: str, key: str) -> Optional[Dict[str, Any]]:
        if self.template is None or table not in CUSTOMER_FIELDS:
            return None
        customer = self.authorized_customer()
        return read_business(self.template, customer)[table].get(key)

    def log(self, event: Dict[str, Any], *, diagnostic=False) -> None:
        path = self.diagnostic_path if diagnostic else self.log_path
        with recording_lock(self.id), path.open("a", encoding="utf-8") as handle:
            handle.write(redact_paths(json.dumps(event, ensure_ascii=False, default=str)) + "\n")


def runtime_capabilities(runtime) -> dict:
    config = getattr(runtime, "config", None)
    if config is None:
        return {}
    return {
        "profile": config.product_profile,
        "agent_mode": config.agent_mode,
        "workflow": config.workflow_mode,
        "context": config.context_mode,
        "skills": config.skill_mode,
        "model": getattr(config, "model", None),
        "context_strategy": getattr(config, "context_strategy", None),
        "memory_recall": getattr(config, "memory_recall", None) if config.enable_memory else None,
        "budget_cny": getattr(config, "budget_cny", None),
        "pricing_policy": getattr(config, "ledger_settlement_policy", None),
        "configured": {
            "knowledge": config.enable_knowledge, "memory": config.enable_memory,
            "support": config.support_enabled, "profile": config.profile_enabled,
            "request_plan": getattr(config, "request_plan", False),
            "publish_revision": getattr(config, "publish_revision", False),
            "task_facts": config.task_facts, "semantic_routing": config.semantic_routing,
        },
        "initialized": {
            "knowledge": runtime.knowledge_base is not None, "memory": runtime.memory is not None,
            "support": config.support_enabled and runtime.knowledge_base is not None,
            "profile": config.profile_enabled and runtime.memory is not None,
            "task_facts": runtime.service.fact_client is not None,
            "semantic_routing": getattr(getattr(runtime.agent, "orchestrator", None),
                                        "_retail_semantic_router", None) is not None,
        },
        "retrieval": ({"embedding": config.embedding_model, "mode": config.retrieval_mode,
                       "strategy": getattr(config, "retrieval_strategy", None),
                       "reranker": config.reranker_model} if config.enable_knowledge else None),
    }


@dataclass
class OpeningSession:
    registration: RecoveryRegistration
    ready: asyncio.Future
    waiters: dict[object, AuthPrincipal] = field(default_factory=dict)
    owner: asyncio.Task | None = None


class SessionManager:
    def __init__(self, root: Path = SESSIONS_DIR, runtime_factory: Optional[Callable[..., Any]] = None):
        self.root = root
        self.sessions: Dict[str, WebSession] = {}
        self._factory = runtime_factory
        self.resources = PublicRetailResources()
        self._create_lock = asyncio.Lock()
        self._closing: Dict[str, asyncio.Task] = {}
        self._opening: dict[str, OpeningSession] = {}
        self._creating: set[str] = set()
        self._template_lock = asyncio.Lock()
        self.recovery_enabled = os.getenv("ORDERWEAVE_WEB_RECOVERY") == "1"
        self.recording_slots = asyncio.Semaphore(2)

    def template_for(self, language: str) -> Path:
        """首次使用时由种子导入一份模板库，之后每个会话直接复制文件。"""
        from evaluation.harness import config as cfg
        from mcp_tools.retail_store import RetailStore

        path = self.root / f"_template-{language}" / "retail.sqlite"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            RetailStore(path, asset_paths()[0], language=language)
        return path

    async def create(self, mode: str, language: str, *, profile=None, principal: Optional[AuthPrincipal] = None,
                     registry: WebSessionRegistry | None = None) -> WebSession:
        session_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex
        while True:
            async with self._create_lock:
                closing = [owner for owner in self._closing.values() if not owner.done()]
                active = len(self.sessions) + len(self._opening) + len(self._creating) + len(closing)
                if active < MAX_SESSIONS:
                    self._creating.add(session_id)
                    break
                if closing:
                    owner = closing[0]
                else:
                    actor = principal.business_actor if principal else None
                    owned_idle = [session for session in self.sessions.values()
                                  if session.client_id == actor and not session.lock.locked()]
                    if not owned_idle:
                        raise HTTPException(429, "Web session capacity reached")
                    owner = self._request_close(min(owned_idle, key=lambda session: session.created).id)
            await asyncio.shield(owner)
        try:
            storage_id = None
            thread_id = None
            folder = self.root / session_id
            if principal and registry:
                from agents.retail_workflow import retail_thread_id

                storage_id = uuid.uuid4()
                folder = self.root / "v1" / str(storage_id)
                config = web_runtime_config(folder, mode, language, profile=profile, session_id=session_id)
                fingerprint = await asyncio.to_thread(recipe_fingerprint, config)
                thread_id = retail_thread_id((folder / "retail.sqlite").resolve(), principal.business_actor, session_id)
                registry.register(principal, session_id, storage_id, profile=config.product_profile,
                                  mode=mode, language=language, fingerprint=fingerprint, thread_id=thread_id)
            folder.mkdir(parents=True, mode=0o700)
            ready = asyncio.get_running_loop().create_future()
            close_requested = asyncio.Event()
            owner = asyncio.create_task(
                self._own_session(session_id, folder, mode, language, ready, close_requested,
                                  profile, principal, registry, storage_id, thread_id),
                name=f"web-session:{session_id}",
            )
            try:
                return await asyncio.shield(ready)
            except asyncio.CancelledError:
                ready.cancel()
                close_requested.set()
                self.sessions.pop(session_id, None)
                self._track_close(session_id, owner)
                raise
            except Exception:
                await asyncio.shield(owner)
                raise
        finally:
            self._creating.discard(session_id)

    async def _own_session(self, session_id, folder, mode, language, ready, close_requested,
                           profile, principal, registry, storage_id, thread_id):
        # AnyIO requires the same task to enter and exit the MCP task groups.
        runtime = None
        session = None
        try:
            async with self._template_lock:
                template = await asyncio.to_thread(self.template_for, language)
            await asyncio.to_thread(shutil.copyfile, template, folder / "retail.sqlite")
            if ready.done():
                return
            if self._factory is None:
                runtime = await build_session_runtime(folder, mode, language, profile=profile,
                                                       resources=self.resources, session_id=session_id)
            else:
                runtime = await self._factory(folder, mode, language, session_id=session_id)
            session = WebSession(id=session_id, mode=mode, language=language, folder=folder, runtime=runtime,
                                 client_id=principal.business_actor if principal else f"web-{session_id}",
                                 conv_id=session_id, template=template, close_requested=close_requested,
                                 authorized_customer_ids=principal.authorized_customer_ids if principal else None,
                                 storage_id=str(storage_id) if storage_id else None)
            if principal is not None:
                await asyncio.to_thread(runtime.store.set_customer_scope, session.client_id, session.conv_id,
                                        principal.authorized_customer_ids)
            if storage_id:
                await asyncio.to_thread(runtime.store.initialize_web_storage, str(storage_id))
                await initialize_checkpoint(folder / "checkpoints.sqlite", str(storage_id), thread_id)
                await asyncio.to_thread(initialize_ledger, folder / "ledger.sqlite", f"web-{session_id}")
            session.snapshot = session.read_snapshot()
            session.turn_snapshots[0] = session.snapshot
            header = {"type": "session", "id": session_id, "mode": mode, "language": language,
                      "greeting": GREETINGS[language], "graph": graph_spec(mode), "ts": time.time(),
                      "snapshot": session.snapshot}
            if storage_id:
                header.update(storage_id=str(storage_id), recording_version=1)
            session.log(header)
            session.log({"type": "session", "capabilities": runtime_capabilities(runtime)}, diagnostic=True)
            if storage_id and not ready.done():
                registry.mark_ready(principal, session_id)
            if not ready.done():
                session.owner = asyncio.current_task()
                self._creating.discard(session_id)
                self.sessions[session_id] = session
                ready.set_result(session)
                await close_requested.wait()
        except asyncio.CancelledError:
            if not ready.done():
                ready.set_exception(RuntimeError("Web session startup was interrupted"))
        except Exception as ex:
            if not ready.done():
                ready.set_exception(ex)
            else:
                logger.exception("Web 会话 %s 运行时异常", session_id)
        finally:
            await self._stop_session(session_id, session, runtime)

    async def _stop_session(self, session_id, session, runtime) -> None:
        if session is not None and self.sessions.get(session_id) is session:
            self.sessions.pop(session_id)
            self._track_close(session_id, session.owner)
        try:
            if session is not None and session.task is not None:
                # The MCP task group may cancel its owner on a broken pipe.
                # Let the business turn finish before closing its checkpoint.
                with CancelScope(shield=True):
                    await asyncio.shield(session.task)
        except asyncio.CancelledError:
            if session.task is None or not session.task.cancelled():
                raise
        except Exception:
            logger.exception("会话 %s 关闭前本轮未正常结束", session_id)
        finally:
            if runtime is not None:
                try:
                    await runtime.close()
                except Exception:
                    logger.exception("关闭会话 %s 运行时失败", session_id)

    async def _verify_anchor(self, runtime, registration, actor, registry):
        return await safe_anchor(runtime, registration, actor, registry)

    async def open(self, principal: AuthPrincipal, session_id: str, registry: WebSessionRegistry) -> WebSession:
        waiter = object()
        async with self._create_lock:
            registration = registry.recovery_registration(principal, session_id)
            session = self.sessions.get(session_id)
            if session_id in self._closing or (session is not None and session.lock.locked()):
                raise HTTPException(409, "SESSION_BUSY")
            if registration.access.recovery_state != "clean":
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
            if session is not None:
                if session.close_requested.is_set() or session.owner.done() or session.owner.cancelling():
                    raise HTTPException(409, "SESSION_BUSY")
                if session.storage_id != registration.access.storage_id or session.client_id != principal.business_actor:
                    raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
                await session.lock.acquire()
            else:
                if not self.recovery_enabled:
                    raise HTTPException(409, "SESSION_RECOVERY_DISABLED")
                opening = self._opening.get(session_id)
                if opening is None:
                    if len(self.sessions) + len(self._opening) + len(self._creating) + len(self._closing) >= MAX_SESSIONS:
                        raise HTTPException(429, "Web session capacity reached")
                    opening = OpeningSession(registration, asyncio.get_running_loop().create_future())
                    self._opening[session_id] = opening
                    opening.owner = asyncio.create_task(self._own_recovery(registry, opening, principal),
                                                        name=f"web-recovery:{session_id}")
                if opening.registration != registration:
                    raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
                opening.waiters[waiter] = principal
        if session is not None:
            try:
                await self._verify_anchor(session.runtime, registration, session.client_id, registry)
                if registry.recovery_registration(principal, session_id) != registration:
                    raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
                if self.sessions.get(session_id) is not session or session.close_requested.is_set():
                    raise HTTPException(409, "SESSION_BUSY")
                return session
            except (EvidenceError, OSError, sqlite3.Error) as exc:
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED") from exc
            finally:
                session.lock.release()
        try:
            session = await asyncio.shield(opening.ready)
            if registry.recovery_registration(principal, session_id) != registration:
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
            return session
        finally:
            opening.waiters.pop(waiter, None)

    async def _own_recovery(self, registry, opening: OpeningSession, principal: AuthPrincipal) -> None:
        from agents.retail_runtime import start_product_runtime

        registration = opening.registration
        access = registration.access
        session_id = access.session_id
        runtime = None
        session = None
        try:
            folder = self.root / "v1" / access.storage_id
            config = web_runtime_config(folder, access.agent_mode, access.language,
                                        profile=access.runtime_profile, session_id=session_id)
            config = await asyncio.to_thread(restore_config, self.root, registration, config)
            runtime = await start_product_runtime(config, self.resources)
            graph = await safe_anchor(runtime, registration, principal.business_actor, registry)
            candidate = WebSession(
                id=session_id, mode=access.agent_mode, language=access.language, folder=folder,
                runtime=runtime, client_id=principal.business_actor, conv_id=session_id,
                authorized_customer_ids=principal.authorized_customer_ids, storage_id=access.storage_id,
                turn=registration.anchor.business_turn or 0, owner=asyncio.current_task(),
                waiting_confirmation=graph.snapshot.next == ("wait_user",),
            )
            candidate.snapshot = await asyncio.to_thread(candidate.read_snapshot)
            candidate.turn_snapshots[candidate.turn] = candidate.snapshot
            if opening.ready.done():
                return
            for waiter in opening.waiters.values():
                try:
                    if registry.recovery_registration(waiter, session_id) == registration:
                        break
                except HTTPException:
                    continue
            else:
                if opening.waiters:
                    opening.ready.set_exception(HTTPException(409, "SESSION_REVIEW_REQUIRED"))
                else:
                    opening.ready.cancel()
                return
            session = candidate
            self.sessions[session_id] = session
            self._opening.pop(session_id)
            opening.ready.set_result(session)
            await session.close_requested.wait()
        except asyncio.CancelledError:
            if not opening.ready.done():
                opening.ready.cancel()
            raise
        except Exception:
            logger.exception("Original Web session failed recovery: %s", session_id)
            if not opening.ready.done():
                if opening.waiters:
                    opening.ready.set_exception(HTTPException(409, "SESSION_REVIEW_REQUIRED"))
                else:
                    opening.ready.cancel()
        finally:
            if self._opening.get(session_id) is opening:
                self._opening.pop(session_id)
                self._track_close(session_id, asyncio.current_task())
            await self._stop_session(session_id, session, runtime)

    def _track_close(self, session_id: str, owner: asyncio.Task) -> None:
        self._closing[session_id] = owner

        def finished(task):
            if self._closing.get(session_id) is task:
                self._closing.pop(session_id)

        owner.add_done_callback(finished)

    def get(self, session_id: str) -> WebSession:
        session = self.sessions.get(session_id)
        if session is None:
            raise HTTPException(404, "session not found")
        return session

    def _request_close(self, session_id: str) -> asyncio.Task | None:
        opening = self._opening.pop(session_id, None)
        if opening is not None:
            self._track_close(session_id, opening.owner)
            if opening.waiters:
                opening.ready.set_exception(HTTPException(409, "SESSION_BUSY"))
            else:
                opening.ready.cancel()
        session = self.sessions.pop(session_id, None)
        if session is not None:
            self._track_close(session_id, session.owner)
            session.close_requested.set()
        return self._closing.get(session_id)

    async def close(self, session_id: str) -> None:
        owner = self._request_close(session_id)
        if owner is not None:
            await asyncio.shield(owner)

    async def close_all(self) -> None:
        async with self._create_lock:
            for session_id in [*self.sessions, *self._opening]:
                self._request_close(session_id)
            owners = tuple(self._closing.values())
        for owner in owners:
            await asyncio.shield(owner)
        await self.resources.close()


def web_runtime_config(folder: Path, mode: str, language: str, *, profile=None, session_id=None):
    """会话路径和费用由 Web 提供，能力走统一产品解析。"""
    from agents.retail_runtime import RetailRuntimeConfig
    from evaluation.harness import config as cfg

    seed_path, policy_path = asset_paths()
    model = os.getenv("LLM_MODEL", "").strip() or os.getenv("ANTHROPIC_MODEL", "").strip()
    settlement = "deepseek_flash_cache_20261024" if model == "deepseek-flash" else "legacy"
    session_id = session_id or folder.name
    entry = dict(
        db_path=folder / "retail.sqlite", seed_path=seed_path, policy_path=policy_path,
        ledger_path=folder / "ledger.sqlite", event_log_path=folder / "service-events.jsonl",
        budget_cny=SESSION_BUDGET_CNY, input_price_cny_per_mtok=cfg.INPUT_CNY_PER_MTOK,
        output_price_cny_per_mtok=cfg.OUTPUT_CNY_PER_MTOK,
        case_id=session_id, run_id=f"web-{session_id}",
        memory_key_prefix=f"web:{session_id}:", memory_collection_suffix="_web",
        max_message_chars=cfg.MAX_MESSAGE_CHARS, mcp_timeout_seconds=60.0,
        mcp_stderr_log=folder / "mcp.log", checkpoint_path=folder / "checkpoints.sqlite",
        ledger_settlement_policy=settlement, model_thinking="disabled",
    )
    return RetailRuntimeConfig.from_env(
        product=resolve_product_profile(name=profile, agent_mode=mode, language=language), entry=entry,
    )


async def build_session_runtime(folder: Path, mode: str, language: str, *, profile=None, resources=None,
                                session_id=None) -> Any:
    from agents.retail_runtime import start_product_runtime, validate_retail_mode

    validate_retail_mode()
    if not os.getenv("ANTHROPIC_API_KEY", "").strip() or not (
        os.getenv("LLM_MODEL", "").strip() or os.getenv("ANTHROPIC_MODEL", "").strip()
    ):
        raise ProfileError("Web runtime requires ANTHROPIC_API_KEY and LLM_MODEL")
    config = web_runtime_config(folder, mode, language, profile=profile, session_id=session_id)
    if resources is None and config.product_profile == "full":
        raise ProfileError("Full Web 会话需要应用级资源所有者。")
    return await start_product_runtime(config, resources)


async def admit_turn(session: WebSession, principal: AuthPrincipal, registry: WebSessionRegistry):
    registration = registry.recovery_registration(principal, session.id)
    if registration.access.storage_id != session.storage_id or session.client_id != principal.business_actor:
        raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
    try:
        before = await safe_anchor(session.runtime, registration, session.client_id, registry)
    except (EvidenceError, OSError, sqlite3.Error) as exc:
        raise HTTPException(409, "SESSION_REVIEW_REQUIRED") from exc
    if session.close_requested.is_set() or session.owner.done() or session.owner.cancelling():
        raise HTTPException(409, "SESSION_BUSY")
    originals = tuple(session.runtime.store.active_pending(session.client_id, session.id))
    admitted = registry.admit(principal, registration)
    return WebAttempt(registry, principal, admitted, session.runtime.mcp_client.generation,
                      original_ops=originals), before


async def run_turn(session: WebSession, message: str, web: WebAttempt | None = None,
                   before: GraphEvidence | None = None, *, finish_turn=None, run_id=None) -> asyncio.Queue:
    """启动一轮对话，返回事件队列；None 表示本轮事件结束。客户端断开不影响本轮执行。"""
    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    turn = session.turn + 1

    used: set[str] = set()
    degraded: set[str] = set()

    def push(event: Dict[str, Any]) -> None:
        session.seq += 1
        event = {**event, "seq": session.seq, "turn": turn}
        event.setdefault("ts", time.time())
        event = json.loads(redact_paths(json.dumps(event, ensure_ascii=False, default=str)))
        session.log(event, diagnostic=True)
        customer_event = project_event(event)
        if customer_event is not None:
            session.log(customer_event)
            queue.put_nowait(customer_event)

    def refresh(trigger: Dict[str, Any]) -> None:
        current = session.read_snapshot()
        changes = diff_snapshots(session.snapshot, current, session.baseline)
        entered = current["bound_user"] != session.snapshot.get("bound_user") or any(
            set((current["business"].get(t) or {})) != set((session.snapshot.get("business", {}).get(t) or {}))
            for t in ("users", "orders", "products"))
        session.snapshot = current
        if changes or entered:
            push({"type": "db", "trigger": trigger, "changes": changes, "snapshot": current})

    def sink(event: Dict[str, Any]) -> None:
        if threading.get_ident() != loop_thread:
            loop.call_soon_threadsafe(sink, event)
            return
        kind, name, phase = event.get("kind"), event.get("name"), event.get("type")
        if kind == "memory" and name in {"memory_read", "memory_write", "profile_read", "memory_unavailable"}:
            if name == "memory_unavailable":
                degraded.add("memory")
            else:
                used.add("profile" if name == "profile_read" else "memory")
        if name == "task_facts" and phase == "start":
            used.add("task_facts")
        push(event)

    async def work() -> None:
        nonlocal turn
        started = time.monotonic()
        token = current_attempt.set(web)
        anchored = False
        published_turn = None
        try:
            if web is not None:
                turn = session.runtime.store.begin_turn(session.client_id, session.conv_id)
            session.turn = turn
            spent_before = session.runtime.ledger.summary()["spent_cny"]
            from agents.public_pairing import delivery

            identity = {"session_id": session.id, "run_id": run_id} if run_id else {}
            push({"type": "turn_start", "message": message, **identity})

            def emit(text):
                # Only the bounded public renderer has this capability. Never log partials.
                session.seq += 1
                queue.put_nowait({"type": "text_delta", **identity, "turn": turn,
                                  "seq": session.seq, "text": text})

            channel = delivery.set(emit if run_id else None)
            try:
                with live_events.capture(sink):
                    result = await session.runtime.service.handle_turn(message, session.client_id, session.conv_id)
            finally:
                delivery.reset(channel)
            if session.storage_id:
                published_turn = session.runtime.store.web_publication(session.client_id, session.conv_id, result.turn)
                if published_turn is None:
                    raise RuntimeError("The customer turn has no committed publication")
            if web is not None:
                web.closed = True
                if finish_turn is not None:
                    snapshot = await finish_turn(session, web, before, message)
                else:
                    binding = web.binding
                    after = await read_graph(session.runtime, session.client_id, session.id, binding.thread_id)
                    saver = session.runtime.service.workflow._graph.checkpointer
                    certify_writes(web, before, after, message, saver.serde)
                    evidence = digest(session.runtime, after, binding.actor, binding.session_id,
                                      binding.attempt_id, binding.attempt_seq, binding.thread_id,
                                      binding.business_turn, before.root,
                                      web.registry.dispatch_evidence(session.id, binding.attempt_id))
                    if not web.registry.anchor(web.attempt, checkpoint_id=after.root,
                                               business_turn=binding.business_turn, digest=evidence):
                        raise EvidenceError("The admitted attempt could not advance the original anchor")
                    snapshot = after.snapshot
                anchored = True
                session.waiting_confirmation = snapshot.next == ("wait_user",)
            previous_operations = session.snapshot["state"].get("pending_actions", {})
            refresh({"turn_end": True})
            session.turn_snapshots[turn] = session.snapshot
            operations = session.snapshot["state"]["pending_actions"]
            outcomes = set()
            for key, op in operations.items():
                status = op["status"]
                if status == previous_operations.get(key, {}).get("status"):
                    continue
                outcome = {"displayed": "displayed", "consumed": "executed", "withdrawn": "withdrawn"}.get(status)
                if outcome:
                    outcomes.add(outcome)
            if "unknown_action_result" in (getattr(result, "response_guard", {}) or {}).get("findings", []):
                outcomes.add("unknown")
            customer_snapshot = {"bound_user": None, "business": {},
                                 "state": {"pending_actions": operations}}
            summary = session.runtime.ledger.summary()
            for trace in getattr(result, "tool_traces", ()):
                if (trace.get("tool_name") != "search_knowledge_base" or trace.get("blocked_by")
                        or trace.get("not_executed") or trace.get("skipped")):
                    continue
                if trace.get("result_success"):
                    used.add("knowledge")
                    retrieval = (trace.get("result") or {}).get("retrieval") or {}
                    if trace.get("reranked") or retrieval.get("rerank_status") == "applied":
                        used.add("reranker")
                    if trace.get("source") == "policy_evidence_gate":
                        used.add("policy_evidence_gate")
                if not trace.get("result_success") or (trace.get("result") or {}).get("degraded"):
                    degraded.add("knowledge")
            if getattr(result, "support_stage", ""):
                used.add("support")
            if getattr(result, "support_state_error", ""):
                degraded.add("support")
            routing = getattr(result, "semantic_routing", {}) or {}
            if routing.get("encoder_calls"):
                used.add("semantic_routing")
            push({"type": "turn_end", "response": published_turn["reply"] if published_turn else result.response,
                  "published_turn": published_turn, "success": result.success,
                  "operation_outcomes": sorted(outcomes), "customer_snapshot": customer_snapshot,
                  "capabilities_used": sorted(used), "capabilities_degraded": sorted(degraded),
                  "tools_used": list(result.tools_used or []), "escalated": bool(result.escalated),
                  "primary_agent": getattr(result, "primary_agent", None),
                  "cost_stop_reason": summary.get("cost_stop_reason"),
                  "reserved_cny": summary.get("reserved_cny"),
                  "workflow": live_events.clip(getattr(result, "workflow", {}) or {}),
                  "response_guard": live_events.clip(getattr(result, "response_guard", {}) or {}),
                  "latency_ms": round((time.monotonic() - started) * 1000, 1),
                  "cost_cny": round(summary["spent_cny"] - spent_before, 6),
                  "session_cost_cny": round(summary["spent_cny"], 6)})
        except Exception as ex:
            logger.exception("Web 会话本轮失败")
            session.turn_snapshots[turn] = session.snapshot
            if web is not None and not anchored and published_turn is not None:
                push({"type": "turn_end", "response": published_turn["reply"], "success": False,
                      "published_turn": published_turn, "operation_outcomes": published_turn["operation_states"],
                      "customer_snapshot": {"bound_user": None, "business": {}, "state": {}},
                      "review_required": True})
            else:
                push({"type": "turn_error", "error": type(ex).__name__,
                      "review_required": web is not None and not anchored})
        finally:
            if web is not None:
                web.closed = True
                if web.mcp_uncertain:
                    session.close_requested.set()
            current_attempt.reset(token)
            if session.lock.locked():
                session.lock.release()
            loop.call_soon(queue.put_nowait, None)

    session.task = asyncio.create_task(work())
    return queue


# ---------------------------------------------------------------- 接口

class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Optional[Literal["single", "multi"]] = None
    language: Optional[Literal["zh", "en"]] = None
    profile: Optional[Literal["lite", "full"]] = None


class TurnInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(..., min_length=1, max_length=4000)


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


class ReplayUsage(BaseModel):
    input_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ReplayMetadata(BaseModel):
    provider: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
    model: str = Field(min_length=1, max_length=128)
    recorded_at: AwareDatetime
    git_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    mode: Literal["single", "multi"]
    status: Literal["success", "failure"]
    model_calls: int = Field(gt=0)
    cost_cny: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    capture: Optional[Literal["evaluation_trace"]] = None
    scenario: Optional[Literal["S12", "H09", "R1", "K4"]] = None
    usage: Optional[ReplayUsage] = None
    evidence_index_sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def _replay_item(path: Path, source: str) -> Optional[Dict[str, Any]]:
    model_calls = set()
    provider_calls = set()
    response_models = set()
    requested_models = set()
    session = {}
    turns = set()
    outcomes = {}
    evaluated_turns = {}
    cost = None
    metadata = None
    manifest = path.with_suffix(".meta.json")
    if manifest.is_file():
        try:
            metadata = ReplayMetadata.model_validate_json(manifest.read_bytes())
        except (OSError, ValueError):
            pass

    digest = hashlib.sha256() if metadata else None
    try:
        with path.open("rb") as handle:
            for line in handle:
                if digest is not None:
                    digest.update(line)
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict):
                    return None
                event_type = event.get("type")
                if event_type == "session":
                    session = event
                elif event_type == "turn_start":
                    turns.add(event.get("turn"))
                elif event_type in {"turn_end", "turn_error"}:
                    outcomes[event.get("turn")] = event_type == "turn_end" and event.get("success") is True
                    if "session_cost_cny" in event:
                        cost = event["session_cost_cny"]
                    if event.get("evaluation") is not None:
                        evaluated_turns[event.get("turn")] = event["evaluation"]
                elif event.get("kind") == "model":
                    data = event.get("data") or {}
                    if event_type == "start":
                        model_calls.add(event["id"])
                        if data.get("model"):
                            requested_models.add(data["model"])
                    if event_type == "end" and event.get("status") == "ok" and data.get("response_model"):
                        provider_calls.add(event["id"])
                        response_models.add(data["response_model"])
        modified = path.stat().st_mtime
    except (OSError, ValueError, TypeError, KeyError):
        return None

    if not session or not turns:
        return None
    item = {
        "source": source, "name": path.stem if source == "builtin" else path.parent.name,
        "turns": len(turns), "modified": modified, "mode": session.get("mode"),
    }
    if metadata and metadata.capture == "evaluation_trace":
        if (source != "builtin" or digest.hexdigest() != metadata.sha256
                or session.get("capture") != metadata.capture
                or metadata.scenario is None or metadata.usage is None
                or metadata.evidence_index_sha256 is None or metadata.mode != item["mode"]
                or cost != metadata.cost_cny or turns != outcomes.keys()
                or turns != evaluated_turns.keys() or model_calls
                or (metadata.status == "success" and not all(outcomes.values()))):
            return None
        totals = {key: 0 for key in ReplayUsage.model_fields}
        requests = 0
        try:
            for recorded in evaluated_turns.values():
                count = recorded["model_requests"]
                if type(count) is not int or count < 0:
                    return None
                requests += count
                for key, number in ReplayUsage.model_validate(recorded["usage"], strict=True).model_dump().items():
                    totals[key] += number
        except (TypeError, KeyError, ValueError):
            return None
        if requests != metadata.model_calls or totals != metadata.usage.model_dump():
            return None
        item.update(origin="real", metadata=metadata.model_dump(mode="json", exclude_none=True))
    elif requested_models == {"scripted-zh-demo"}:
        item["origin"] = "scripted"
    elif (metadata and digest.hexdigest() == metadata.sha256
          and metadata.mode == item["mode"] and provider_calls and provider_calls <= model_calls
          and response_models == {metadata.model} and metadata.model_calls == len(model_calls)
          and metadata.cost_cny == cost and turns == outcomes.keys()
          and (metadata.status != "success" or all(outcomes.values()))):
        item.update(origin="real", metadata=metadata.model_dump(mode="json", exclude_none=True))
    return item


PUBLIC_REPLAYS = frozenset({
    "00-cancel-order-zh", "01-cancel-order", "02-return-item", "03-exchange-item",
    "04-update-address", "05-cancel-order-single-agent", "06-real-cancel-order-zh",
    "07-p5c-s12-multi", "08-p5c-h09-policy",
    "09-v120-r1-airpods-return", "10-v120-k4-hybrid-rag",
})


def _builtin_replay_path(name: str) -> Path:
    if name not in PUBLIC_REPLAYS:
        raise HTTPException(404, "replay not found")
    path = BUILTIN_REPLAYS / f"{name}.jsonl"
    if path.resolve().parent != BUILTIN_REPLAYS.resolve() or path.is_symlink() or not path.is_file():
        raise HTTPException(404, "replay not found")
    return path


def _builtin_replays() -> List[Dict[str, Any]]:
    items = []
    for name in sorted(PUBLIC_REPLAYS):
        try:
            path = _builtin_replay_path(name)
        except HTTPException:
            continue
        if item := _replay_item(path, "builtin"):
            items.append(item)
    return items


def build_router(manager: SessionManager, *, postgres=False, registry_factory=WebSessionRegistry) -> APIRouter:
    router = APIRouter(prefix="/api/web")

    async def authorize(session_id: str, principal: Principal, auth: Auth) -> WebSession:
        await asyncio.to_thread(registry_factory(auth).require, principal, session_id)
        return manager.get(session_id)

    @router.get("/health")
    async def health():
        return {"status": "ok"}

    @router.get("/scenarios")
    async def scenarios(language: Literal["en", "zh"] = "zh"):
        items = SCENARIOS if language == "en" else [
            {**scenario, "messages": SCENARIO_MESSAGES_ZH[scenario["id"]]} for scenario in SCENARIOS
        ]
        return {"greeting": GREETINGS[language], "items": items}

    @router.get("/graph")
    async def graph(mode: str = "multi"):
        if mode not in ("single", "multi"):
            raise HTTPException(400, "mode must be single or multi")
        return graph_spec(mode)

    @router.get("/profiles")
    async def profiles():
        try:
            profile = resolve_product_profile()
        except ProfileError as ex:
            raise HTTPException(503, str(ex)) from ex
        result = {"profile": profile.name, "mode": profile.agent_mode, "language": profile.language}
        if postgres:
            result["database"] = "postgresql"
        return result

    @router.get("/knowledge")
    async def knowledge(principal: Principal):
        _ = principal
        return JSONResponse(public_knowledge_catalog(), headers={"Cache-Control": "no-store"})

    @router.post("/sessions")
    async def create_session(body: SessionInput, principal: Principal, auth: Auth):
        from agents.retail_runtime import validate_retail_mode

        try:
            validate_retail_mode()
            profile = resolve_product_profile(name=body.profile, agent_mode=body.mode, language=body.language)
        except RuntimeError as ex:
            raise HTTPException(503, str(ex)) from ex
        registry = registry_factory(auth)
        try:
            session = await manager.create(profile.agent_mode, profile.language, profile=profile.name,
                                           principal=principal, registry=registry)
        except HTTPException:
            raise
        except ProfileError as ex:
            raise HTTPException(503, str(ex)) from ex
        except Exception:
            logger.exception("Web 会话初始化失败")
            raise HTTPException(503, "Web 会话初始化失败。请检查服务日志及本地配置。")
        access = await asyncio.to_thread(registry.require, principal, session.id)
        response = JSONResponse({"id": session.id, "mode": session.mode, "language": session.language,
                                 "greeting": GREETINGS[session.language], "graph": graph_spec(session.mode),
                                 "snapshot": session.snapshot}, headers={"Cache-Control": "no-store"})
        return session_response(response, registry, principal, access, archived=False)

    @router.get("/sessions")
    async def list_sessions(principal: Principal, auth: Auth, cursor: str = "",
                            include_archived: bool = False):
        before = None
        if cursor:
            stamp, separator, session_id = cursor.partition(":")
            if (not separator or not stamp.isascii() or not stamp.isdecimal()
                    or len(stamp) > 18 or not session_id.isascii() or len(session_id) > 80):
                raise HTTPException(400, "INVALID_SESSION_CURSOR")
            before = (int(stamp), session_id)
        registry = registry_factory(auth)
        rows = await asyncio.to_thread(registry.list, principal, include_archived=include_archived,
                                       before=before, limit=51)
        items = [{"id": row.session_id, "mode": row.agent_mode, "language": row.language,
                  "profile": row.runtime_profile, "created_at": row.created_at, "updated_at": row.updated_at,
                  "archived": row.archived,
                  "state": ("legacy_readonly" if row.storage_id is None else
                            "ready" if row.recovery_state == "clean" else "review_required")}
                 for row in rows[:50]]
        if postgres:
            await asyncio.to_thread(manager.summarize, principal, items)
        next_cursor = f"{rows[49].updated_at or 0}:{rows[49].session_id}" if len(rows) > 50 else None

        def verify():
            current = registry.list(principal, include_archived=include_archived, before=before, limit=51)
            if current != rows:
                raise HTTPException(404, "session not found")

        return AuthorizedResponse(JSONResponse({"items": items, "next_cursor": next_cursor},
                                               headers={"Cache-Control": "no-store"}), verify)

    @router.delete("/sessions/{session_id}")
    async def delete_session(session_id: str, principal: Principal):
        raise HTTPException(409, "SESSION_DELETE_RETIRED")

    @router.post("/sessions/{session_id}/archive")
    async def archive_session(session_id: str, principal: Principal, auth: Auth):
        async with manager._create_lock:
            session = manager.sessions.get(session_id)
            registry_factory(auth).archive(principal, session_id, busy=bool(session and session.lock.locked()))
            owner = manager._request_close(session_id)
        if owner is not None:
            await asyncio.shield(owner)
        return {"closed": session_id}

    @router.post("/sessions/{session_id}/release", status_code=204)
    async def release_session(session_id: str, principal: Principal, auth: Auth):
        async with manager._create_lock:
            await asyncio.to_thread(registry_factory(auth).require, principal, session_id, archived=True)
            session = manager.sessions.get(session_id)
            if session and session.lock.locked():
                raise HTTPException(409, "SESSION_BUSY")
            owner = manager._request_close(session_id)
        if owner is not None:
            await asyncio.shield(owner)
        return Response(status_code=204)

    @router.post("/sessions/{session_id}/open")
    async def open_session(session_id: str, principal: Principal, auth: Auth):
        registry = registry_factory(auth)
        session = await manager.open(principal, session_id, registry)
        access = registry.require(principal, session_id)
        response = JSONResponse({"id": session.id, "mode": session.mode, "language": session.language,
                                 "greeting": GREETINGS[session.language], "graph": graph_spec(session.mode),
                                 "snapshot": session.snapshot, "waiting_confirmation": session.waiting_confirmation},
                                headers={"Cache-Control": "no-store"})
        return session_response(response, registry, principal, access, archived=False)

    if postgres:
        def run_result(registry, principal, sid, rid):
            result = registry.result(principal, sid, rid)
            response = JSONResponse(result, headers={"Cache-Control": "no-store", "X-Run-Id": rid})
            return AuthorizedResponse(response, lambda: registry.require(principal, sid, archived=True))

        @router.get("/sessions/{session_id}/runs/{run_id}")
        async def get_run(session_id: str, run_id: str, principal: Principal, auth: Auth):
            return run_result(registry_factory(auth), principal, session_id, run_id)

    @router.post("/sessions/{session_id}/turns")
    async def post_turn(session_id: str, body: TurnInput, principal: Principal, auth: Auth, request: Request):
        registry = registry_factory(auth)
        registry.require(principal, session_id)
        if postgres:
            keys = request.headers.getlist("idempotency-key")
            rid, ready = manager.submit(principal, session_id, registry,
                                        keys[0] if len(keys) == 1 else None, body.message)
            if ready is None:
                return run_result(registry, principal, session_id, rid)
            queue = await asyncio.shield(ready)
            return turn_stream(queue, registry, principal, session_id, {"X-Run-Id": rid})
        session = manager.sessions.get(session_id)
        if session is None:
            if not manager.recovery_enabled:
                session = manager.get(session_id)
            else:
                session = await manager.open(principal, session_id, registry)
        async with manager._create_lock:
            if manager.get(session_id) is not session:
                raise HTTPException(409, "SESSION_BUSY")
            if session.lock.locked():
                raise HTTPException(409, "SESSION_BUSY")
            await session.lock.acquire()
        try:
            web, before = await admit_turn(session, principal, registry)
            queue = await run_turn(session, body.message, web, before)
        except BaseException:
            session.lock.release()
            raise

        return turn_stream(queue, registry, principal, session_id, {})

    def turn_stream(queue, registry, principal, session_id, headers):
        async def stream():
            while (event := await queue.get()) is not None:
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"

        response = StreamingResponse(stream(), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", **headers})
        return AuthorizedResponse(response, lambda: registry.require(principal, session_id))

    def session_response(response, registry, principal, expected: SessionAccess, *, archived: bool):
        def verify():
            current = registry.require(principal, expected.session_id, archived=archived)
            if (current.storage_id, current.grant_epoch) != (expected.storage_id, expected.grant_epoch):
                raise HTTPException(404, "session not found")
        return AuthorizedResponse(response, verify)

    @router.get("/sessions/{session_id}/db")
    async def database(session_id: str, principal: Principal, auth: Auth, q: str = ""):
        registry = registry_factory(auth)
        access = await asyncio.to_thread(registry.require, principal, session_id)
        if access.storage_id is None or access.init_state != "ready":
            raise HTTPException(409, "SESSION_RECOVERY_UNAVAILABLE")
        if postgres:
            content = await asyncio.to_thread(manager.database_snapshot, principal, access, q)
            return session_response(JSONResponse(content), registry, principal, access, archived=False)
        session = manager.sessions.get(session_id)
        cached = session.snapshot if session is not None else None
        if session is None:
            session = WebSession(session_id, access.agent_mode, access.language,
                                 manager.root / "v1" / access.storage_id, None, principal.business_actor, session_id,
                                 storage_id=access.storage_id, authorized_customer_ids=principal.authorized_customer_ids)
        try:
            if q.strip():
                customer = await asyncio.to_thread(session.authorized_customer)
                content = await asyncio.to_thread(_search_business, session.db_path, q.strip(), customer,
                                                  session.existing_business())
            else:
                content = cached if cached is not None else await asyncio.to_thread(session.read_snapshot)
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise HTTPException(409, "SESSION_REVIEW_REQUIRED") from exc
        return session_response(JSONResponse(content), registry, principal, access, archived=False)

    @router.get("/sessions/{session_id}/snapshots")
    async def snapshots(principal: Principal, auth: Auth, session: WebSession = Depends(authorize)):
        registry = registry_factory(auth)
        access = await asyncio.to_thread(registry.require, principal, session.id)
        return session_response(JSONResponse({"turns": sorted(session.turn_snapshots)}),
                                registry, principal, access, archived=False)

    @router.get("/sessions/{session_id}/snapshots/{turn}")
    async def snapshot(turn: int, principal: Principal, auth: Auth, session: WebSession = Depends(authorize)):
        registry = registry_factory(auth)
        access = await asyncio.to_thread(registry.require, principal, session.id)
        if turn not in session.turn_snapshots:
            raise HTTPException(404, "snapshot not found")
        return session_response(JSONResponse(session.turn_snapshots[turn]), registry, principal, access, archived=False)

    @router.get("/sessions/{session_id}/history")
    async def history(session_id: str, principal: Principal, auth: Auth, cursor: int = 0):
        registry = registry_factory(auth)
        access = await asyncio.to_thread(registry.require, principal, session_id, archived=True)
        if cursor < 0 or cursor >= 2**63 or (access.storage_id and access.init_state != "ready"):
            raise HTTPException(404, "SESSION_HISTORY_UNAVAILABLE")
        if postgres:
            items = await asyncio.to_thread(manager.history, principal, access, cursor)
            next_cursor = items[49]["business_turn"] if len(items) > 50 else None
            return session_response(JSONResponse({"items": items[:50], "next_cursor": next_cursor,
                                                 "state": "readonly"}, headers={"Cache-Control": "no-store"}),
                                    registry, principal, access, archived=True)
        if access.storage_id:
            try:
                items = await asyncio.to_thread(read_formal_history, manager.root, session_id, access.storage_id,
                                                principal.business_actor, after=cursor)
            except (RecordingUnavailable, OSError, sqlite3.Error, ValueError):
                pass
            else:
                next_cursor = items[49]["business_turn"] if len(items) > 50 else None
                return session_response(JSONResponse({"items": items[:50], "next_cursor": next_cursor,
                                                     "state": "readonly"}, headers={"Cache-Control": "no-store"}),
                                        registry, principal, access, archived=True)
        async def recorded_history():
            actual = await asyncio.to_thread(registry.require, principal, session_id, archived=True)
            if (actual.storage_id, actual.grant_epoch) != (access.storage_id, access.grant_epoch):
                raise HTTPException(404, "session not found")
            try:
                recording = await asyncio.to_thread(read_recording, manager.root, session_id, access.storage_id)
            except RecordingUnavailable:
                raise HTTPException(404, "SESSION_HISTORY_UNAVAILABLE") from None
            items = [item for line in recording.payload.splitlines()
                     if (item := json.loads(line))["type"] == "turn_end" and item["turn"] > cursor]
            return session_response(JSONResponse({"items": items[:50],
                                                 "next_cursor": items[49]["turn"] if len(items) > 50 else None,
                                                 "state": "readonly"}, headers={"Cache-Control": "no-store"}),
                                    registry, principal, access, archived=True)

        return DeferredRecordingResponse(manager.recording_slots, recorded_history)

    @router.get("/replays")
    async def replays(principal: OptionalPrincipal, auth: Auth):
        public = await asyncio.to_thread(_builtin_replays)
        if principal is None or postgres:
            return JSONResponse({"items": public}, headers={"Cache-Control": "no-store"})
        registry = registry_factory(auth)
        owned = await asyncio.to_thread(registry.list, principal, include_archived=True, limit=100)
        included = []
        for access in owned:
            try:
                async with manager.recording_slots:
                    recording = await asyncio.to_thread(read_recording, manager.root, access.session_id,
                                                        access.storage_id)
                    summary = recording.summary(access.session_id) if recording.turns else None
                    del recording
            except RecordingUnavailable:
                continue
            if summary:
                public.append(summary)
                included.append(access)

        def verify():
            current = registry.list(principal, include_archived=True, limit=100)
            if any(access not in current for access in included):
                raise HTTPException(404, "session not found")

        return AuthorizedResponse(JSONResponse({"items": public}, headers={"Cache-Control": "no-store"}), verify)

    @router.get("/replays/{source}/{name}")
    async def replay(source: str, name: str, principal: OptionalPrincipal, auth: Auth):
        if source == "recorded" and not postgres:
            if principal is None:
                raise HTTPException(401, "Authentication required")
            registry = registry_factory(auth)
            access = await asyncio.to_thread(registry.require, principal, name, archived=True)
            async def recorded_download():
                actual = await asyncio.to_thread(registry.require, principal, name, archived=True)
                if (actual.storage_id, actual.grant_epoch) != (access.storage_id, access.grant_epoch):
                    raise HTTPException(404, "session not found")
                try:
                    recording = await asyncio.to_thread(read_recording, manager.root, name, access.storage_id)
                except RecordingUnavailable:
                    raise HTTPException(404, "replay not found") from None
                return session_response(Response(recording.payload, media_type="application/x-ndjson",
                                                 headers={"Cache-Control": "no-store"}),
                                        registry, principal, access, archived=True)
            return DeferredRecordingResponse(manager.recording_slots, recorded_download)
        if source != "builtin":
            raise HTTPException(404, "replay not found")
        path = _builtin_replay_path(name)
        if _replay_item(path, "builtin") is None:
            raise HTTPException(404, "replay not found")
        return FileResponse(path, media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    if postgres:
        return router

    @router.get("/diagnostics/sessions/{session_id}", dependencies=[Depends(require_admin)])
    async def diagnostics(session_id: str):
        session = manager.get(session_id)
        return {
            "capabilities": runtime_capabilities(session.runtime),
            "snapshot": await asyncio.to_thread(read_state, session.db_path, session.client_id, session.conv_id,
                                                existing=session.existing_business()),
            "budget": session.runtime.ledger.summary(),
        }

    @router.get("/diagnostics/sessions/{session_id}/events", dependencies=[Depends(require_admin)])
    async def diagnostic_events(session_id: str):
        return FileResponse(manager.get(session_id).diagnostic_path, media_type="application/x-ndjson",
                            headers={"Cache-Control": "no-store"})

    return router


def create_app(manager: Optional[SessionManager] = None) -> FastAPI:
    manager = manager or SessionManager()

    @asynccontextmanager
    async def lifespan(_app):
        from agents.runtime_profiles import load_product_env

        load_product_env(ROOT / ".env")
        if os.getenv("RETAIL_POSTGRES_DSN"):
            raise RuntimeError("PostgreSQL product mode is served only by api.postgres_web:app")
        _app.state.auth = AuthService.from_env()
        await asyncio.to_thread(_app.state.auth.initialize)
        manager.resources = PublicRetailResources()
        manager.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        await asyncio.to_thread(WebSessionRegistry(_app.state.auth).migrate)
        try:
            yield
        finally:
            await manager.close_all()

    app = FastAPI(title="RetailResolve Web Console", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sessions = manager
    app.include_router(build_auth_router("/api/web/auth"))
    app.include_router(build_router(manager))
    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    uvicorn.run(app, host=os.getenv("ORDERWEAVE_WEB_HOST", "127.0.0.1"),
                port=int(os.getenv("ORDERWEAVE_WEB_PORT", "8010")))
