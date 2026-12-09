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
import secrets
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
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import FileResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field  # noqa: E402

from agents.runtime_profiles import ProfileError, resolve_product_profile
from agents.runtime_resources import PublicRetailResources
from monitor import live_events  # noqa: E402

logger = logging.getLogger(__name__)

SESSIONS_DIR = Path(os.getenv("ORDERWEAVE_WEB_SESSIONS", str(ROOT / "data" / "web-sessions"))).resolve()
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


def _connect_ro(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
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


def read_business(path: Path, user_id: Optional[str], order_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """当前会话相关的业务实体：绑定用户、其订单、被查询过的订单及订单内商品。"""
    result: Dict[str, Dict[str, Any]] = {"users": {}, "orders": {}, "products": {}}
    with closing(_connect_ro(path)) as connection:
        if user_id:
            for user in _payloads(connection, "SELECT payload FROM users WHERE user_id=?", [user_id]):
                result["users"][user["user_id"]] = user
            for order in _payloads(connection, "SELECT payload FROM orders WHERE user_id=?", [user_id]):
                result["orders"][order["order_id"]] = order
        extra = [o for o in order_ids if o not in result["orders"]]
        if extra:
            marks = ",".join("?" * len(extra))
            for order in _payloads(connection, f"SELECT payload FROM orders WHERE order_id IN ({marks})", extra):
                result["orders"][order["order_id"]] = order
        product_ids = sorted({str(item.get("product_id")) for order in result["orders"].values()
                              for item in order.get("items") or [] if item.get("product_id")})
        if product_ids:
            marks = ",".join("?" * len(product_ids))
            for product in _payloads(connection, f"SELECT payload FROM products WHERE product_id IN ({marks})",
                                     product_ids):
                result["products"][product["product_id"]] = product
    return result


def read_state(path: Path, client_id: str, conv_id: str) -> Dict[str, Dict[str, Any]]:
    """本会话的内部状态表（待确认动作、确认判定、请求清单、事实、上下文、业务事件）。"""
    result: Dict[str, Dict[str, Any]] = {}
    with closing(_connect_ro(path)) as connection:
        for table, key_of in _STATE_KEYS.items():
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE client_user_id=? AND conv_id=?", (client_id, conv_id)).fetchall()
            result[table] = {key_of(row): _decode_row(row) for row in rows}
    return result


def bound_user(path: Path, client_id: str, conv_id: str) -> Optional[str]:
    with closing(_connect_ro(path)) as connection:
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
    touched_orders: set = field(default_factory=set)
    snapshot: Dict[str, Any] = field(default_factory=dict)
    turn_snapshots: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    task: Optional[asyncio.Task] = None
    template: Optional[Path] = None
    owner: Optional[asyncio.Task] = None
    close_requested: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def db_path(self) -> Path:
        return self.folder / "retail.sqlite"

    @property
    def log_path(self) -> Path:
        return self.folder / "events.jsonl"

    def read_snapshot(self) -> Dict[str, Any]:
        user = bound_user(self.db_path, self.client_id, self.conv_id)
        return {"bound_user": user,
                "business": read_business(self.db_path, user, sorted(self.touched_orders)),
                "state": read_state(self.db_path, self.client_id, self.conv_id)}

    def baseline(self, table: str, key: str) -> Optional[Dict[str, Any]]:
        if self.template is None:
            return None
        key_column = {"users": "user_id", "orders": "order_id", "products": "product_id"}[table]
        with closing(_connect_ro(self.template)) as connection:
            row = connection.execute(f"SELECT payload FROM {table} WHERE {key_column}=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def log(self, event: Dict[str, Any]) -> None:
        with self.log_path.open("a", encoding="utf-8") as handle:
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


class SessionManager:
    def __init__(self, root: Path = SESSIONS_DIR, runtime_factory: Optional[Callable[..., Any]] = None):
        self.root = root
        self.sessions: Dict[str, WebSession] = {}
        self._factory = runtime_factory
        self.resources = PublicRetailResources()
        self._create_lock = asyncio.Lock()
        self._closing: Dict[str, asyncio.Task] = {}

    def template_for(self, language: str) -> Path:
        """首次使用时由种子导入一份模板库，之后每个会话直接复制文件。"""
        from evaluation.harness import config as cfg
        from mcp_tools.retail_store import RetailStore

        path = self.root / f"_template-{language}" / "retail.sqlite"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            RetailStore(path, asset_paths()[0], language=language)
        return path

    async def create(self, mode: str, language: str, *, profile=None, browser_owner=None) -> WebSession:
        async with self._create_lock:
            while True:
                closing = [owner for owner in self._closing.values() if not owner.done()]
                if len(self.sessions) + len(closing) < MAX_SESSIONS:
                    break
                if closing:
                    await asyncio.shield(closing[0])
                else:
                    oldest = min(self.sessions.values(), key=lambda s: s.created)
                    await self.close(oldest.id)
            session_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex
            folder = self.root / session_id
            folder.mkdir(parents=True)
            if browser_owner is not None:
                (folder / "_owner").write_text(owner_hash(browser_owner), encoding="ascii")
            template = await asyncio.to_thread(self.template_for, language)
            shutil.copyfile(template, folder / "retail.sqlite")
            ready = asyncio.get_running_loop().create_future()
            close_requested = asyncio.Event()
            owner = asyncio.create_task(
                self._own_session(session_id, folder, template, mode, language, ready, close_requested, profile),
                name=f"web-session:{session_id}",
            )
            try:
                session = await asyncio.shield(ready)
            except asyncio.CancelledError:
                ready.cancel()
                close_requested.set()
                self.sessions.pop(session_id, None)
                self._track_close(session_id, owner)
                raise
            except Exception:
                await asyncio.shield(owner)
                raise
            return session

    async def _own_session(self, session_id, folder, template, mode, language, ready, close_requested, profile):
        # AnyIO requires the same task to enter and exit the MCP task groups.
        runtime = None
        session = None
        try:
            if self._factory is None:
                runtime = await build_session_runtime(folder, mode, language,
                                                      profile=profile, resources=self.resources)
            else:
                runtime = await self._factory(folder, mode, language)
            session = WebSession(id=session_id, mode=mode, language=language, folder=folder, runtime=runtime,
                                 client_id=f"web-{session_id}", conv_id=f"conv-{session_id}", template=template,
                                 close_requested=close_requested)
            session.snapshot = session.read_snapshot()
            session.turn_snapshots[0] = session.snapshot
            session.log({"type": "session", "id": session_id, "mode": mode, "language": language,
                         "greeting": GREETINGS[language], "graph": graph_spec(mode), "ts": time.time(),
                         "snapshot": session.snapshot, "capabilities": runtime_capabilities(runtime)})
            if not ready.done():
                session.owner = asyncio.current_task()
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
            if self.sessions.pop(session_id, None) is not None:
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

    def _track_close(self, session_id: str, owner: asyncio.Task) -> None:
        self._closing[session_id] = owner
        owner.add_done_callback(lambda _: self._closing.pop(session_id, None))

    def get(self, session_id: str) -> WebSession:
        session = self.sessions.get(session_id)
        if session is None:
            raise HTTPException(404, "session not found")
        return session

    async def close(self, session_id: str) -> None:
        session = self.sessions.pop(session_id, None)
        if session is not None:
            self._track_close(session_id, session.owner)
            session.close_requested.set()
        owner = self._closing.get(session_id)
        if owner is not None:
            await asyncio.shield(owner)

    async def close_all(self) -> None:
        async with self._create_lock:
            for session_id in list(self.sessions):
                await self.close(session_id)
            for owner in list(self._closing.values()):
                await asyncio.shield(owner)
            await self.resources.close()


async def build_session_runtime(folder: Path, mode: str, language: str, *, profile=None, resources=None) -> Any:
    """会话路径和费用由 Web 提供，能力走统一产品解析。"""
    from agents.retail_runtime import RetailRuntimeConfig, start_product_runtime
    from evaluation.harness import config as cfg

    seed_path, policy_path = asset_paths()
    model = os.getenv("LLM_MODEL", "").strip() or os.getenv("ANTHROPIC_MODEL", "").strip()
    settlement = "deepseek_flash_cache_20261024" if model == "deepseek-flash" else "legacy"
    entry = dict(
        db_path=folder / "retail.sqlite", seed_path=seed_path, policy_path=policy_path,
        ledger_path=folder / "ledger.sqlite", event_log_path=folder / "service-events.jsonl",
        budget_cny=SESSION_BUDGET_CNY, input_price_cny_per_mtok=cfg.INPUT_CNY_PER_MTOK,
        output_price_cny_per_mtok=cfg.OUTPUT_CNY_PER_MTOK,
        case_id=folder.name, run_id=f"web-{folder.name}",
        memory_key_prefix=f"web:{folder.name}:", memory_collection_suffix="_web",
        max_message_chars=cfg.MAX_MESSAGE_CHARS, mcp_timeout_seconds=60.0,
        mcp_stderr_log=folder / "mcp.log", checkpoint_path=folder / "checkpoints.sqlite",
        ledger_settlement_policy=settlement, model_thinking="disabled",
    )
    config = RetailRuntimeConfig.from_product_env(name=profile, agent_mode=mode, language=language, entry=entry)
    if resources is None and config.product_profile == "full":
        raise ProfileError("Full Web 会话需要应用级资源所有者。")
    return await start_product_runtime(config, resources)


def _order_ids_in(value: Any) -> List[str]:
    text = json.dumps(value, ensure_ascii=False, default=str)
    import re

    return sorted(set(re.findall(r"#W\d{7}", text)))


async def run_turn(session: WebSession, message: str) -> asyncio.Queue:
    """启动一轮对话，返回事件队列；None 表示本轮事件结束。客户端断开不影响本轮执行。"""
    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    session.turn += 1
    turn = session.turn

    used: set[str] = set()
    degraded: set[str] = set()

    def push(event: Dict[str, Any]) -> None:
        session.seq += 1
        event = {**event, "seq": session.seq, "turn": turn}
        event.setdefault("ts", time.time())
        event = json.loads(redact_paths(json.dumps(event, ensure_ascii=False, default=str)))
        session.log(event)
        if threading.get_ident() == loop_thread:
            queue.put_nowait(event)
        else:
            loop.call_soon_threadsafe(queue.put_nowait, event)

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
        kind, name, phase = event.get("kind"), event.get("name"), event.get("type")
        if kind == "memory" and name in {"memory_read", "memory_write", "profile_read", "memory_unavailable"}:
            if name == "memory_unavailable":
                degraded.add("memory")
            else:
                used.add("profile" if name == "profile_read" else "memory")
        if name == "task_facts" and phase == "start":
            used.add("task_facts")
        if kind == "model":
            allowed = {"model", "response_model", "stop_reason", "messages_total", "tool_count",
                       "max_tokens", "usage", "cost_cny", "request_id", "stage", "token_estimate"}
            event = {**event, "data": {key: value for key, value in (event.get("data") or {}).items()
                                       if key in allowed}}
        if kind == "context" and name == "compile":
            event = {**event, "data": {"compaction": (event.get("data") or {}).get("compaction", {})}}
        push(event)
        if phase == "point" and kind == "tool":
            data = event.get("data") or {}
            session.touched_orders.update(_order_ids_in(data.get("input")))
            refresh({"tool": event.get("name"), "event": event.get("id")})

    async def work() -> None:
        started = time.monotonic()
        try:
            spent_before = session.runtime.ledger.summary()["spent_cny"]
            push({"type": "turn_start", "message": message})
            with live_events.capture(sink):
                result = await session.runtime.service.handle_turn(message, session.client_id, session.conv_id)
            refresh({"turn_end": True})
            session.turn_snapshots[turn] = session.snapshot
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
            push({"type": "turn_end", "response": result.response, "success": result.success,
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
            push({"type": "turn_error", "error": type(ex).__name__})
        finally:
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
    message: str = Field(..., min_length=1, max_length=4000)


def _search_business(path: Path, query: str, user_id: Optional[str], limit: int = 30) -> Dict[str, Any]:
    pattern = f"%{query.lower()}%"
    with closing(_connect_ro(path)) as connection:
        users = _payloads(connection, "SELECT payload FROM users WHERE user_id = ? AND "
                          "(lower(user_id) LIKE ? OR email_lower LIKE ? OR first_lower || ' ' || last_lower LIKE ?)",
                          [user_id, pattern, pattern, pattern])
        orders = _payloads(connection, "SELECT payload FROM orders WHERE user_id = ? AND "
                           "(lower(order_id) LIKE ? OR lower(user_id) LIKE ?) LIMIT ?",
                           [user_id, pattern, pattern, limit])
        products = _payloads(connection, "SELECT payload FROM products WHERE lower(payload) LIKE ? LIMIT ?",
                             [pattern, limit])
        counts = {
            "users": connection.execute("SELECT COUNT(*) FROM users WHERE user_id = ?", [user_id]).fetchone()[0],
            "orders": connection.execute("SELECT COUNT(*) FROM orders WHERE user_id = ?", [user_id]).fetchone()[0],
            "products": connection.execute("SELECT COUNT(*) FROM products").fetchone()[0],
        }
    return {"counts": counts, "users": users, "orders": orders,
            "products": [{"product_id": p["product_id"], "name": p.get("name"),
                          "variants": len(p.get("variants") or {})} for p in products]}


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
    scenario: Optional[Literal["S12", "H09"]] = None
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


OWNER_COOKIE = "retailresolve_owner"


def owner_hash(owner: str) -> str:
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()


def allows_recording(folder: Path, owner: Optional[str]) -> bool:
    marker = folder / "_owner"
    try:
        expected = marker.read_text(encoding="ascii")
    except FileNotFoundError:
        return True  # Existing replay format has no ownership marker.
    except (OSError, UnicodeError):
        return False
    return owner is not None and secrets.compare_digest(expected, owner_hash(owner))


def _replay_files(sessions_root: Path, owner=None) -> List[Dict[str, Any]]:
    items = []
    for source, folder, pattern in (("builtin", BUILTIN_REPLAYS, "*.jsonl"),
                                    ("recorded", sessions_root, "*/events.jsonl")):
        for path in folder.glob(pattern):
            if source == "recorded" and not allows_recording(path.parent, owner):
                continue
            if not path.parent.name.startswith("_") and (item := _replay_item(path, source)):
                items.append(item)
    return sorted(items, key=lambda item: (item["source"] != "builtin",
                                           item["name"] if item["source"] == "builtin" else -item["modified"]))


def _replay_path(sessions_root: Path, source: str, name: str) -> Path:
    if not name.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(400, "invalid replay name")
    path = BUILTIN_REPLAYS / f"{name}.jsonl" if source == "builtin" else sessions_root / name / "events.jsonl"
    if source not in ("builtin", "recorded") or not path.is_file():
        raise HTTPException(404, "replay not found")
    return path


def build_router(manager: SessionManager) -> APIRouter:
    router = APIRouter(prefix="/api/web")

    def authorize(request: Request, session_id: str) -> WebSession:
        session = manager.get(session_id)
        if not allows_recording(session.folder, request.cookies.get(OWNER_COOKIE)):
            raise HTTPException(404, "session not found")
        return session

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
        return {"profile": profile.name, "mode": profile.agent_mode, "language": profile.language}

    @router.post("/sessions")
    async def create_session(body: SessionInput, request: Request, response: Response):
        from agents.retail_runtime import validate_retail_mode

        try:
            validate_retail_mode()
            profile = resolve_product_profile(name=body.profile, agent_mode=body.mode, language=body.language)
        except RuntimeError as ex:
            raise HTTPException(503, str(ex)) from ex
        browser_owner = request.cookies.get(OWNER_COOKIE) or secrets.token_urlsafe(32)
        try:
            session = await manager.create(profile.agent_mode, profile.language, profile=profile.name,
                                           browser_owner=browser_owner)
        except ProfileError as ex:
            raise HTTPException(503, str(ex)) from ex
        except Exception:
            logger.exception("Web 会话初始化失败")
            raise HTTPException(503, "Web 会话初始化失败。请检查服务日志及本地配置。")
        response.set_cookie(OWNER_COOKIE, browser_owner, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path="/api/web")
        return {"id": session.id, "mode": session.mode, "language": session.language,
                "greeting": GREETINGS[session.language], "graph": graph_spec(session.mode),
                "snapshot": session.snapshot, "capabilities": runtime_capabilities(session.runtime)}

    @router.delete("/sessions/{session_id}")
    async def delete_session(request: Request, session_id: str):
        if session_id in manager.sessions:
            authorize(request, session_id)
        await manager.close(session_id)
        return {"closed": session_id}

    @router.post("/sessions/{session_id}/turns")
    async def post_turn(request: Request, session_id: str, body: TurnInput):
        session = authorize(request, session_id)
        if session.lock.locked():
            detail = "当前回合仍在处理，请稍后再试。" if session.language == "zh" else "a turn is already running"
            raise HTTPException(409, detail)
        await session.lock.acquire()
        try:
            queue = await run_turn(session, body.message.strip())
        except Exception:
            session.lock.release()
            raise

        async def stream():
            # 锁由本轮任务结束时释放；客户端中途断开不中断执行。
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield "data: " + json.dumps(event, ensure_ascii=False, default=str) + "\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @router.get("/sessions/{session_id}/db")
    async def database(request: Request, session_id: str, q: str = ""):
        session = authorize(request, session_id)
        if q.strip():
            return await asyncio.to_thread(_search_business, session.db_path, q.strip(),
                                           session.snapshot.get("bound_user"))
        return session.snapshot

    @router.get("/sessions/{session_id}/snapshots")
    async def snapshots(request: Request, session_id: str):
        return {"turns": sorted(authorize(request, session_id).turn_snapshots)}

    @router.get("/sessions/{session_id}/snapshots/{turn}")
    async def snapshot(request: Request, session_id: str, turn: int):
        session = authorize(request, session_id)
        if turn not in session.turn_snapshots:
            raise HTTPException(404, "snapshot not found")
        return session.turn_snapshots[turn]

    @router.get("/replays")
    async def replays(request: Request):
        return {"items": await asyncio.to_thread(_replay_files, manager.root, request.cookies.get(OWNER_COOKIE))}

    @router.get("/replays/{source}/{name}")
    async def replay(request: Request, source: str, name: str):
        path = _replay_path(manager.root, source, name)
        if source == "recorded" and not allows_recording(path.parent, request.cookies.get(OWNER_COOKIE)):
            raise HTTPException(404, "replay not found")
        return FileResponse(path, media_type="application/x-ndjson")

    return router


def create_app(manager: Optional[SessionManager] = None) -> FastAPI:
    manager = manager or SessionManager()

    @asynccontextmanager
    async def lifespan(_app):
        from agents.runtime_profiles import load_product_env

        load_product_env(ROOT / ".env")
        manager.resources = PublicRetailResources()
        manager.root.mkdir(parents=True, exist_ok=True)
        try:
            yield
        finally:
            await manager.close_all()

    app = FastAPI(title="RetailResolve Web Console", lifespan=lifespan, docs_url="/api/docs")
    app.state.sessions = manager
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
