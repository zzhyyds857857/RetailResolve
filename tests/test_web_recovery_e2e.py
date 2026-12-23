"""Exercise the original Lite Multi business turn across real Web process exits."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4
from types import SimpleNamespace

import httpx
import pytest

ORDER = "#W8770097"
FOLLOW_CANCEL = "我是 ivan.santos3158@example.com。下错单了，请取消订单 #W8770097，先给我看详情。"
FOLLOW_RETURN = "我是 yara.lee9368@example.com。订单 #W1341845 只退灯泡 6206533187，退到原卡，先看详情。"
if os.getenv("RETAIL_DATASET") == "cn-v1":
    FOLLOW_CANCEL = "你好。下错单了，请取消订单 #W8770097，先给我看详情。"
    FOLLOW_RETURN = "你好。订单 #W1341845 只退灯泡 6206533187，退到原卡，先看详情。"
PASSWORD = "offline-n04b-password"
FAULTS = ("before-action", "after-action", "missing-mcp-result", "model-timeout")


def serve(fd, root, phase):
    import dotenv
    import uvicorn
    from mcp.client import stdio

    dotenv.load_dotenv = lambda *args, **kwargs: False
    if phase == "legacy":
        return serve_legacy(fd, root)
    from agents import retail_runtime
    from api import web_console
    from evaluation.harness import config
    from evaluation.retail_ledger import BudgetedClient

    request, _, _ = web_console.SCENARIO_MESSAGES_ZH["cancel"]
    cancel = ("cancel_pending_order", {"order_id": ORDER, "reason": "ordered by mistake"})
    preview_tools = [
        ("find_user_id_by_name_zip", {"first_name": "Ivan", "last_name": "Santos", "zip_code": "75277"}),
        ("get_order_details", {"order_id": ORDER}), ("load_skill", {"name": cancel[0]}), cancel,
    ]
    cn = os.getenv("RETAIL_DATASET") == "cn-v1"
    if cn:
        preview_tools = preview_tools[1:]  # Already bound by the sole grant.
    if phase == "follow-cancel":
        request = FOLLOW_CANCEL
        preview_tools = preview_tools[-3:]
    if phase.startswith("return-") or phase in ("cn-demo", "follow-return"):
        order = json.loads(config.SEED_PATH.read_text())["orders"]["#W4689314"]
        request = "".join(web_console.SCENARIO_MESSAGES_ZH["return"][:2])
        if phase == "follow-return":
            order = json.loads(config.SEED_PATH.read_text())["orders"]["#W1341845"]
            request = FOLLOW_RETURN
        if phase == "cn-demo":
            order = json.loads(config.SEED_PATH.read_text())["orders"]["#W9800000"]
            request = "请退回订单 #W9800000 中的 AirPods 4，退回原信用卡。"
        cancel = ("return_delivered_order_items", {
            "order_id": order["order_id"], "item_ids": [order["items"][0]["item_id"]],
            "payment_method_id": order["payment_history"][0]["payment_method_id"],
        })
        preview_tools = [("get_order_details", {"order_id": order["order_id"]}),
                         ("load_skill", {"name": "return_delivered_order"}), cancel]
    if phase.startswith("exchange-"):
        index = int(phase[-1])
        oid = f"#W980000{index}"
        request = f"请给订单 {oid} 办理换货，换成模拟组合 " + ("A" if index == 1 else "B")
        cancel = ("exchange_delivered_order_items", {
            "order_id": oid, "item_ids": [str(9800000200 + index)],
            "new_item_ids": [str(9800000200 + index * 101)], "payment_method_id": "credit_card_8105988",
        })
        preview_tools = [("get_order_details", {"order_id": oid}),
                         ("load_skill", {"name": "exchange_delivered_order"}), cancel]
    confirm_tools = [cancel, None, cancel]
    if phase in ("cn-demo", "follow-cancel", "follow-return"):
        scripted_tools = preview_tools + [None, cancel, None]
    elif phase == "refund-followup":
        # One cancellation only. A refund inquiry has no second cancellation tool.
        scripted_tools = preview_tools + [None, cancel, None]
    elif phase == "hot-switch":
        scripted_tools = preview_tools + [None] + confirm_tools
    elif phase in {"preview", "return-preview"}:
        scripted_tools = preview_tools
    else:
        scripted_tools = confirm_tools if phase in {"confirm", "return-confirm"} or phase in FAULTS else []
    if phase.startswith("exchange-"):
        scripted_tools = preview_tools if "preview" in phase else confirm_tools
    start_stdio = stdio._create_platform_compatible_process

    async def track_stdio(*args, **kwargs):
        process = await start_stdio(*args, **kwargs)
        with (root / f"stdio-{os.getpid()}").open("a", encoding="utf-8") as stream:
            stream.write(f"{process.pid}\n")
        return process

    class Script:
        def __init__(self, stage, plan_tools):
            self.stage = stage
            self.plan_tools = plan_tools
            self.messages = self

        async def create(self, **kwargs):
            stage = self.stage
            if stage == "public_pairing":
                from test_public_stream import scripted_stream
                return await scripted_stream(kwargs, root, phase)
            if phase == "barrier":
                import asyncio
                from core.retail_web_attempt import current_attempt

                sid = current_attempt.get().attempt.session_id
                with (root / f"model-{sid}").open("a") as log:
                    log.write(f"{os.getpid()}\n")
                for _ in range(1200):
                    if (root / "resume").exists():
                        break
                    await asyncio.sleep(0.05)
                else:
                    raise TimeoutError("test barrier")
            if phase == "model-timeout" and stage == "roles":
                raise TimeoutError("Scripted downstream model timeout")
            block = None
            if stage == "plan":
                ops = {"add": [], "drop": [], "link": []}
                latest = json.loads(kwargs["messages"][-1]["content"])["latest_customer_message"]
                if phase == "preview" or (phase in {"hot-switch", "refund-followup", "follow-cancel"} and latest == request):
                    terms = request.split("\u3002")
                    ops["add"] = [{"kind": "cancel", "order_id": ORDER, "quote": terms[1] + "\u3002",
                                   "summary": f"Cancel {ORDER}"}]
                if phase.startswith("exchange-preview"):
                    ops["add"] = [{"kind": "exchange", "order_id": oid, "quote": request,
                                   "summary": "Exchange item"}]
                if phase == "return-preview" or (phase in ("cn-demo", "follow-return") and latest == request):
                    ops["add"] = [{"kind": "return", "order_id": order["order_id"], "quote": request,
                                   "summary": "Return ordered item"}]
                block = SimpleNamespace(type="text", text=json.dumps(ops, ensure_ascii=False))
            elif stage == "intent":
                block = SimpleNamespace(type="text", text='{"intent":"refund","confidence":1}')
            elif stage == "confirm":
                [item] = json.loads(kwargs["messages"][-1]["content"])["pending_actions"]
                block = SimpleNamespace(type="text", text=json.dumps({"decisions": [
                    {"op_id": item["op_id"], "approved": True, "reason": "Explicit confirmation"},
                ]}))
            elif stage in {"roles", "agent"} and self.plan_tools:
                if tool := self.plan_tools.popleft():
                    name, inputs = tool
                    assert name in {t["name"] for t in kwargs["tools"]}
                    block = SimpleNamespace(type="tool_use", name=name, input=inputs, id=f"n04b-{len(self.plan_tools)}")
            elif stage not in {"roles", "agent", "composer", "memory"}:
                raise AssertionError(f"Unexpected model stage: {stage}")
            if phase == "cn-demo" and stage == "roles" and "technical" in str(kwargs["messages"]):
                (root / "technical-context").touch()
            if block is None and phase == "follow-return":
                block = SimpleNamespace(type="text", text="请核对订单 #W1341845 的退货详情。")
            if block is None and phase == "cn-demo":
                block = SimpleNamespace(type="text", text="请核对订单 #W9800000 的退货详情。")
            if block is None:
                block = SimpleNamespace(type="text", text=f"\u8bf7\u67e5\u770b\u8ba2\u5355 {ORDER} \u7684\u5904\u7406\u7ed3\u679c\u3002")
            return SimpleNamespace(content=[block], stop_reason="tool_use" if block.type == "tool_use" else "end_turn",
                                   usage=SimpleNamespace(input_tokens=0, output_tokens=0))

    def build_client(**kwargs):
        plan_tools = deque(scripted_tools)

        def for_stage(stage, count_turn=False):
            return BudgetedClient(Script(stage, plan_tools), kwargs["ledger"], stage, count_turn)
        client = for_stage(kwargs["stage"])
        client.for_stage = for_stage
        return client

    if phase in {"support-public", "early", "partial", "missing"}:
        # Exercise the actual V2 publication path without starting a retrieval service.
        service = retail_runtime.RetailService

        def with_support(**kwargs):
            return service(**{**kwargs, "support_enabled": True, "support_v2": True})

        retail_runtime.RetailService = with_support
    retail_runtime.build_budgeted_client = build_client
    stdio._create_platform_compatible_process = track_stdio
    if phase in {"before-action", "after-action"}:
        from agents.retail_workflow import RetailWorkflow

        async def stop_at_graph_node(workflow, state):
            raise RuntimeError(f"Scripted stop: {phase}")

        if phase == "before-action":
            RetailWorkflow._select_role = stop_at_graph_node
        else:
            RetailWorkflow._update_result = stop_at_graph_node
    elif phase == "missing-mcp-result":
        from mcp_tools.retail_client import RetailMCPClient

        real_start = RetailMCPClient.start

        async def drop_one_result(client):
            await real_start(client)
            real_send = client._session.send_request

            async def send_request(request, *args, **kwargs):
                result = await real_send(request, *args, **kwargs)
                if getattr(request.root, "method", "") == "tools/call" and request.root.params.name == cancel[0]:
                    raise EOFError("Scripted loss of the original MCP response")
                return result

            client._session.send_request = send_request

        RetailMCPClient.start = drop_one_result

    from api import web_core
    web_core.asset_paths = lambda: (config.SEED_PATH, config.POLICY_PATH)
    if os.getenv("RETAIL_POSTGRES_DSN"):
        from api.postgres_web import PostgresSessionManager, create_app

        if phase == "crash":
            async def crash_after_admission(*args):
                os._exit(71)
            PostgresSessionManager.execute = crash_after_admission

        app = create_app()
    else:
        app = web_console.create_app(web_console.SessionManager(root / "sessions"))
    uvicorn.run(app, fd=fd, log_level="info")


def serve_legacy(fd, root):
    import uvicorn
    from starlette.responses import JSONResponse
    from api import web_console
    from api.auth import AuthService

    assert Path(web_console.__file__).is_relative_to(Path(os.environ["PYTHONPATH"]))
    initialize = AuthService.initialize
    connect = AuthService._connect

    class Observed(sqlite3.Connection):
        def executescript(self, sql, /):
            (root / "legacy-auth-startup.sql").write_text(sql, encoding="utf-8")
            return super().executescript(sql)

    def observed_initialize(auth):
        def traced():
            connection = sqlite3.connect(auth.path, timeout=5, factory=Observed)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            return connection

        auth._connect = traced
        try:
            return initialize(auth)
        finally:
            del auth._connect
            assert AuthService._connect is connect

    AuthService.initialize = observed_initialize
    app = web_console.create_app(web_console.SessionManager(root / "sessions"))
    allowed = {
        ("GET", "/api/web/health"), ("GET", "/api/web/auth/me"),
        ("POST", "/api/web/auth/login"), ("POST", "/api/web/auth/token"), ("POST", "/api/web/auth/logout"),
    }

    async def gateway(scope, receive, send):
        if scope["type"] == "http" and (scope["method"], scope["path"]) not in allowed:
            await JSONResponse({"detail": "ROLLBACK_ROUTE_CLOSED"}, status_code=404)(scope, receive, send)
            return
        await app(scope, receive, send)

    uvicorn.run(gateway, fd=fd, log_level="info")


@contextmanager
def web_process(tmp_path, phase, *, expected_children=1, profile="lite", mode="multi", previous=None,
                postgres_dsn=None, executor=True):
    from evaluation.harness import config

    repo = previous or Path(__file__).resolve().parents[1]
    env = {key: os.environ[key] for key in ("PATH", "LANG") if key in os.environ}
    env.update(
        PYTHONPATH=str(repo), PYTHONDONTWRITEBYTECODE="1", RETAIL_AUTH_DB=str(tmp_path / "auth.sqlite"),
        HARNESS_SEED_PATH=str(config.SEED_PATH), HARNESS_POLICY_PATH=str(config.POLICY_PATH),
        ANTHROPIC_API_KEY="offline-scripted-unused-key", LLM_MODEL="scripted-n04b",
        LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false", ORDERWEAVE_WEB_RECOVERY="1",
        RETAIL_SEMANTIC_ROUTING="false",
    )
    if postgres_dsn:
        env["RETAIL_DATASET"] = os.getenv("RETAIL_DATASET", "usd-v1")
        env["RETAIL_POSTGRES_DSN"] = postgres_dsn
        env["RETAIL_POSTGRES_EXECUTOR"] = "1" if executor else "0"
    if phase in {"config-rollback", "hot-switch"}:
        env["ORDERWEAVE_WEB_RECOVERY"] = "0"
    env["RETAIL_RUNTIME_PROFILE"] = profile
    env["RETAIL_AGENT_MODE"] = mode
    if profile == "full":
        for key in ("REDIS_URL", "CHROMA_HOST", "CHROMA_PORT", "RETAIL_QWEN_PYTHON", "RETAIL_QWEN_MODEL_DIR",
                    "CHROMA_EMBEDDING_CACHE"):
            env[key] = os.environ[key]
    with closing(socket.socket()) as port, (tmp_path / f"{phase}.log").open("wb") as log:
        port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port.bind(("127.0.0.1", 0))
        port.listen()
        proc = subprocess.Popen(
            [sys.executable, __file__, str(port.fileno()), str(tmp_path), phase], cwd=repo, env=env,
            pass_fds=(port.fileno(),), stdout=log, stderr=log,
        )
        try:
            base = f"http://127.0.0.1:{port.getsockname()[1]}/api/web"
            deadline = time.monotonic() + (240 if profile == "full" else 120)
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    if httpx.get(base + "/health", timeout=1, trust_env=False).status_code == 200:
                        break
                except httpx.TransportError:
                    time.sleep(0.2)
            else:
                pytest.fail(f"Web did not start (exit {proc.poll()}): {(tmp_path / f'{phase}.log').read_text()[-3000:]}")
            yield base, proc.pid
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=45)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
                raise
            assert proc.returncode in ({71} if phase == "crash" else {0, -signal.SIGTERM})
    child_path = tmp_path / f"stdio-{proc.pid}"
    children = child_path.read_text().splitlines() if child_path.exists() else []
    assert len(children) == expected_children
    assert all(not Path("/proc", child).exists() for child in children)


def login(base, user):
    client = httpx.Client(base_url=base, timeout=180, trust_env=False)
    response = client.post("/auth/token", json={"username": user, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    return client


def query(path, sql, args=()):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(sql, args).fetchall()


def turn(client, url, message, *, review=False):
    response = client.post(url + "/turns", json={"message": message}, headers={"Idempotency-Key": uuid4().hex})
    assert response.status_code == 200, response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert all(event["type"] != "text_delta" for event in events)
    end = events[-1]
    if review:
        assert end.get("review_required") or end.get("error") == "review_required", end
        return None
    assert end["type"] == "turn_end" and not end.get("review_required"), end
    return end["published_turn"]


@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux private volume and a real Web process")
def test_hot_session_switch_preserves_preview_with_cold_recovery_disabled(tmp_path):
    from api.auth import AuthService
    from api.web_console import SCENARIO_MESSAGES_ZH
    from evaluation.harness import config

    if not config.SEED_PATH.is_file() or not config.POLICY_PATH.is_file():
        pytest.skip("requires the locked local retail seed and policy")
    owner = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))["orders"][ORDER]["user_id"]
    auth = AuthService(tmp_path / "auth.sqlite")
    auth.initialize()
    auth.create_account("hot-owner", PASSWORD, "customer", [owner])
    auth.create_account("other-owner", PASSWORD, "customer", ["sofia_li_9219"])
    request, confirm, _ = SCENARIO_MESSAGES_ZH["cancel"]
    with web_process(tmp_path, "hot-switch", expected_children=2) as (base, _), closing(
        login(base, "hot-owner")
    ) as client, closing(login(base, "other-owner")) as other:
        def create_session():
            response = client.post("/sessions", json={"mode": "multi", "language": "zh"})
            assert response.status_code == 200, response.text
            return response.json()["id"]

        session_id = create_session()
        url = f"/sessions/{session_id}"
        original = turn(client, url, request)
        preview, = original["previews"]
        op_id = preview["op_id"]
        storage, thread, checkpoint = query(
            tmp_path / "auth.sqlite",
            "SELECT storage_id,thread_id,safe_checkpoint_id FROM web_session_recovery WHERE session_id=?",
            (session_id,),
        )[0]
        folder = tmp_path / "sessions" / "v1" / storage
        second = f"/sessions/{create_session()}"
        assert client.post(second + "/open").status_code == 200
        assert client.get(second + "/history").json()["items"] == []
        assert other.post(url + "/open").status_code == 404
        opened = client.post(url + "/open")
        assert opened.status_code == 200, opened.text
        assert opened.json()["snapshot"]["state"]["pending_actions"][op_id]["status"] == "displayed"
        assert opened.json()["waiting_confirmation"]
        assert client.get(url + "/history").json()["items"] == [original]
        graph = folder / "checkpoints.sqlite"
        assert query(graph, "SELECT DISTINCT thread_id FROM checkpoints") == [(thread,)]
        assert query(graph, "SELECT max(checkpoint_id) FROM checkpoints") == [(checkpoint,)]
        turn(client, url, confirm)
        store = folder / "retail.sqlite"
        assert query(store, "SELECT op_id FROM action_operations") == [(op_id,)]
        assert client.post(url + "/release").status_code == 204
        assert client.post(url + "/open").json()["detail"] == "SESSION_RECOVERY_DISABLED"
        assert client.post(second + "/archive").status_code == 200
        assert client.post(second + "/open").status_code == 404


@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux private volume and real process exit evidence")
@pytest.mark.parametrize("action", ("confirm", "withdraw", *FAULTS))
def test_n04b_web_restarts_original_session(tmp_path, action):
    verify_restart(tmp_path, action, profile="lite", mode="multi", verify_fault_windows=True)


@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux private volume and real process exit evidence")
@pytest.mark.parametrize("profile,mode", [("lite", "single"), ("full", "multi"), ("full", "single")])
@pytest.mark.parametrize("action", ["confirm", "withdraw"])
def test_n12_web_restarts_original_session(tmp_path, profile, mode, action):
    if profile == "full" and os.getenv("RR_N12_FULL") != "1":
        pytest.skip("requires explicitly prepared isolated Redis, HTTP Chroma and locked local Qwen")
    verify_restart(tmp_path, action, profile=profile, mode=mode, verify_fault_windows=False)


def verify_restart(tmp_path, action, *, profile, mode, verify_fault_windows):
    from api.auth import AuthService
    from api.web_console import SCENARIO_MESSAGES_ZH
    from evaluation.harness import config

    if not config.SEED_PATH.is_file() or not config.POLICY_PATH.is_file():
        pytest.skip("requires the locked local retail seed and policy")
    request, confirm, _ = SCENARIO_MESSAGES_ZH["cancel"]
    withdraw = f"\u8bf7\u64a4\u56de\u521a\u624d\u7684\u7533\u8bf7\uff0c\u4e0d\u8981\u53d6\u6d88\u8ba2\u5355 {ORDER}\u3002"
    owner = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))["orders"][ORDER]["user_id"]
    auth = AuthService(tmp_path / "auth.sqlite")
    auth.initialize()
    auth.create_account("n04b-a", PASSWORD, "customer", [owner])
    auth.create_account("n04b-b", PASSWORD, "customer", ["sofia_li_9219"])

    with web_process(tmp_path, "preview", profile=profile, mode=mode) as (base, old_pid), closing(login(base, "n04b-a")) as client:
        created = client.post("/sessions", json={"mode": mode, "language": "zh", "profile": profile})
        assert created.status_code == 200, created.text
        session_id = created.json()["id"]
        url = f"/sessions/{session_id}"
        original = turn(client, url, request)
        original_preview, = original["previews"]
        op_id = original_preview["op_id"]
        storage, thread, checkpoint, state = query(
            tmp_path / "auth.sqlite",
            "SELECT storage_id,thread_id,safe_checkpoint_id,recovery_state FROM web_session_recovery",
        )[0]
        assert state == "clean" and checkpoint
        folder = tmp_path / "sessions" / "v1" / storage
        store, ledger, graph = (folder / name for name in ("retail.sqlite", "ledger.sqlite", "checkpoints.sqlite"))
        ids = [(path.stat().st_dev, path.stat().st_ino) for path in (store, ledger, graph)]
        order_before, = query(store, "SELECT version,status FROM orders WHERE order_id=?", (ORDER,))
        assert query(store, "SELECT op_id,displayed_turn,status FROM pending_actions") == [
            (op_id, original["business_turn"], "displayed"),
        ]

    with web_process(tmp_path, action, profile=profile, mode=mode) as (base, new_pid), closing(login(base, "n04b-a")) as client, \
            closing(login(base, "n04b-b")) as other:
        assert new_pid != old_pid and not Path("/proc", str(old_pid)).exists()
        assert other.get(url + "/history").status_code == 404
        assert other.post(url + "/open").status_code == 404
        assert other.post(url + "/turns", json={"message": confirm}).status_code == 404
        ledger_count = query(ledger, "SELECT count(*) FROM entries")
        with ThreadPoolExecutor(max_workers=2) as pool:
            opens = [pool.submit(client.post, url + "/open") for _ in range(2)]
            opened, second = [pending.result() for pending in opens]
        assert opened.status_code == second.status_code == 200, (opened.text, second.text)
        assert opened.json() == second.json()
        assert opened.json()["waiting_confirmation"]
        assert opened.json()["mode"] == mode
        assert query(ledger, "SELECT count(*) FROM entries") == ledger_count
        assert opened.json()["snapshot"]["state"]["pending_actions"][op_id]["status"] == "displayed"
        assert client.get(url + "/history").json()["items"] == [original]
        assert query(graph, "SELECT DISTINCT thread_id FROM checkpoints") == [(thread,)]
        assert query(graph, "SELECT checkpoint_id FROM checkpoints ORDER BY checkpoint_id DESC LIMIT 1") == [(checkpoint,)]
        assert ids == [(path.stat().st_dev, path.stat().st_ino) for path in (store, ledger, graph)]
        turn(client, url, withdraw if action == "withdraw" else confirm, review=action in FAULTS)
        if action == "confirm":
            turn(client, url, confirm)

    if action in FAULTS:
        assert query(tmp_path / "auth.sqlite", "SELECT recovery_state,safe_checkpoint_id FROM web_session_recovery") == [
            ("dirty", checkpoint),
        ]
        decisions = query(store, "SELECT op_id FROM confirmation_decisions WHERE approved=1")
        assert decisions == [(op_id,)]
        expected_ops = [(op_id,)] if action in {"after-action", "missing-mcp-result"} else []
        assert query(store, "SELECT op_id FROM action_operations") == expected_ops
        assert query(store, "SELECT op_id FROM retail_events WHERE event_type='cancel_executed'") == expected_ops
        if action == "model-timeout":
            assert query(ledger, "SELECT count(*) FROM entries WHERE status='reserved'") == [(1,)]
        elif action == "missing-mcp-result":
            assert query(tmp_path / "auth.sqlite",
                         "SELECT op_id FROM web_dispatches WHERE action='cancel_pending_order' AND status='pending'") == [
                (op_id,),
            ]
        counts = query(ledger, "SELECT count(*) FROM entries")
        with web_process(tmp_path, "dirty", expected_children=0) as (base, _), closing(login(base, "n04b-a")) as client:
            assert client.post(url + "/open").status_code == 409
            assert client.post(url + "/turns", json={"message": confirm}).status_code == 409
            assert client.get(url + "/history").json()["items"][0] == original
        assert query(ledger, "SELECT count(*) FROM entries") == counts
        assert query(store, "SELECT op_id FROM action_operations") == expected_ops
        return

    committed = action == "confirm"
    assert query(store, "SELECT op_id FROM action_operations") == ([(op_id,)] if committed else [])
    expected_event = "cancel_executed" if committed else "cancel_cancelled"
    assert query(store, "SELECT op_id FROM retail_events WHERE event_type=?", (expected_event,)) == [(op_id,)]
    assert query(store, "SELECT op_id,status FROM pending_actions") == [(op_id, "consumed" if committed else "cancelled")]
    order_after, = query(store, "SELECT version,status FROM orders WHERE order_id=?", (ORDER,))
    assert order_after == ((order_before[0] + 1, "cancelled") if committed else order_before)
    attempts = {row[0] for row in query(store, "SELECT attempt_id FROM web_business_turns")}
    assert len(attempts) == (3 if committed else 2)
    assert {row[0] for row in query(ledger, "SELECT DISTINCT attempt_id FROM web_model_reservations")} <= attempts
    assert query(ledger, "SELECT count(*) FROM entries WHERE status='reserved'") == [(0,)]
    assert query(tmp_path / "auth.sqlite", "SELECT recovery_state FROM web_session_recovery") == [("clean",)]

    if committed and verify_fault_windows:
        from api.web_session_registry import WebSessionRegistry

        auth_path = tmp_path / "auth.sqlite"
        anchor, previous = query(auth_path, "SELECT safe_checkpoint_id,safe_previous_checkpoint_id "
                                            "FROM web_session_recovery")[0]
        fields = "thread_id,checkpoint_ns,checkpoint_id,task_id,idx,task_path,channel,type,value"
        row, = query(graph, f"SELECT {fields} FROM writes WHERE checkpoint_id BETWEEN ? AND ? LIMIT 1",
                     (previous, anchor))
        with closing(sqlite3.connect(graph)) as conn, conn:
            conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? "
                         "AND task_id=? AND idx=?", row[:5])
        try:
            with web_process(tmp_path, "missing-write") as (base, _), closing(login(base, "n04b-a")) as client:
                blocked = client.post(url + "/open")
                assert blocked.status_code == 409 and blocked.json()["detail"] == "SESSION_REVIEW_REQUIRED"
                assert client.get(url + "/history").json()["items"][0] == original
            assert query(auth_path, "SELECT safe_checkpoint_id FROM web_session_recovery") == [(anchor,)]
            assert query(store, "SELECT op_id FROM action_operations") == [(op_id,)]
        finally:
            with closing(sqlite3.connect(graph)) as conn, conn:
                conn.execute(f"INSERT INTO writes({fields}) VALUES (?,?,?,?,?,?,?,?,?)", row)
        principal = auth.authenticate(auth.login("n04b-a", PASSWORD, "regression", "bearer"), "bearer")
        registry = WebSessionRegistry(auth)
        registry.admit(principal, registry.recovery_registration(principal, session_id))
        ledger_count = query(ledger, "SELECT count(*) FROM entries")
        with web_process(tmp_path, "dirty", expected_children=0) as (base, _), closing(login(base, "n04b-a")) as client:
            assert client.post(url + "/open").json()["detail"] == "SESSION_REVIEW_REQUIRED"
            assert client.post(url + "/turns", json={"message": confirm}).json()["detail"] == "SESSION_REVIEW_REQUIRED"
            assert client.get(url + "/history").json()["items"][0] == original
            assert client.get(url + "/db", params={"q": ORDER[1:]}).status_code == 200
        assert query(ledger, "SELECT count(*) FROM entries") == ledger_count
        assert query(store, "SELECT op_id FROM action_operations") == [(op_id,)]
        assert query(tmp_path / "auth.sqlite", "SELECT recovery_state FROM web_session_recovery") == [("dirty",)]




@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux private volume and real process exit evidence")
def test_n13_web_rollback_and_backup(tmp_path):
    from api.web_console import SCENARIO_MESSAGES_ZH
    from evaluation.harness import config

    previous = os.getenv("RR_N13_PREVIOUS_ROOT")
    if not previous or not config.SEED_PATH.is_file() or not config.POLICY_PATH.is_file():
        pytest.skip("requires the exact previous release checkout and locked local fixtures")
    previous = Path(previous)
    assert subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=previous).decode().splitlines() == [
        "2f1e60abba01468edf76a3ce11868d80bd8892a6", "a09ccbdcbebd1e2a0d015f9d728f7980648573f2",
    ]
    owner = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))["orders"][ORDER]["user_id"]
    auth_path = tmp_path / "auth.sqlite"
    old_env = dict(os.environ, PYTHONPATH=str(previous))
    template = """from pathlib import Path
from api.auth import AuthService
import sys
auth = AuthService(Path(sys.argv[1]))
a = "n13-a"
b = "n13-b"
secret = sys.argv[2]
def login(name):
    return auth.authenticate(auth.login(name, secret, "n13-fixture", "bearer"), "bearer")
"""
    seed_old = template + """
auth.initialize()
auth.create_account(a, secret, "customer", [sys.argv[3]])
auth.create_account(b, secret, "customer", ["sofia_li_9219"])
principal = login(a)
auth.register_session(principal, "old-active", "web")
auth.register_session(principal, "old-archived", "web")
auth.close_session(principal, "old-archived", "web")
"""
    subprocess.run([sys.executable, "-c", seed_old, str(auth_path), PASSWORD, owner],
                   cwd=previous, env=old_env, check=True)
    assert query(auth_path, "PRAGMA user_version") == [(0,)]
    with web_process(tmp_path, "preview") as (base, _), closing(login(base, "n13-a")) as client:
        created = client.post("/sessions", json={"mode": "multi", "language": "zh", "profile": "lite"})
        assert created.status_code == 200, created.text
        session_id = created.json()["id"]
        url = f"/sessions/{session_id}"
        saved = turn(client, url, SCENARIO_MESSAGES_ZH["cancel"][0])
        op_id = saved["previews"][0]["op_id"]
    assert query(auth_path, "PRAGMA user_version") == [(1,)]
    assert query(auth_path, "SELECT count(*) FROM web_dispatches")[0][0] > 0

    def sqlite_snapshot(path, tables=()):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            result = [conn.execute("PRAGMA " + name).fetchone() for name in
                      ("application_id", "user_version", "schema_version")]
            result.append(conn.execute("SELECT * FROM sqlite_schema ORDER BY name").fetchall())
            if tables:
                result.extend(conn.execute("SELECT * FROM " + name + " ORDER BY 1").fetchall() for name in tables)
            else:
                result.append(list(conn.iterdump()))
            return result

    protected = ("auth_accounts", "auth_customer_grants", "product_sessions", "web_grant_epochs",
                 "web_session_recovery", "web_dispatches")
    store_root = tmp_path / "sessions"
    sqlite_paths = sorted(store_root.glob("v1/*/*.sqlite"))
    original_auth = sqlite_snapshot(auth_path, protected)
    original_stores = [sqlite_snapshot(path) for path in sqlite_paths]
    assert len(sqlite_paths) == 3
    backup = tmp_path / "backup"
    backup.mkdir(mode=0o700)
    shutil.copytree(store_root, backup / "sessions")
    assert not any(Path(str(auth_path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))
    shutil.copy2(auth_path, backup / "auth.sqlite")

    with web_process(tmp_path, "legacy", expected_children=0, previous=previous) as (base, _), \
            closing(login(base, "n13-a")) as client:
        assert client.get("/auth/me").status_code == 200
        invalid = client.post("/auth/token", json={"username": "n13-a", "password": "wrong-password"})
        assert invalid.status_code == 401
        for verb, suffix in [
            ("POST", "/sessions"), ("GET", "/sessions"), ("DELETE", url), ("POST", url + "/archive"),
            ("POST", url + "/open"), ("POST", url + "/release"), ("POST", url + "/turns"),
            ("GET", url + "/history"), ("GET", url + "/db"), ("GET", url + "/snapshots"),
            ("GET", f"/diagnostics/sessions/{session_id}"), ("GET", "/replays"),
            ("GET", f"/replays/recorded/{session_id}"),
        ]:
            response = client.request(verb, suffix)
            assert response.status_code == 404 and response.json()["detail"] == "ROLLBACK_ROUTE_CLOSED"
        assert client.post("/auth/logout").status_code in {200, 204}
        assert client.get("/auth/me").status_code == 401

    script = (tmp_path / "legacy-auth-startup.sql").read_text(encoding="utf-8")
    import re
    statements = [value.strip() for value in script.split(";") if value.strip()]
    assert statements[0] == "PRAGMA application_id=1381122376"
    assert {re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", item)[1] for item in statements[1:]} == {
        "auth_accounts", "auth_customer_grants", "auth_sessions", "auth_attempts", "product_sessions",
    }
    old_ownership = template + """
from dataclasses import replace
from fastapi import HTTPException
principal = login(a)
session_id = sys.argv[3]
assert set(auth.recorded_sessions(principal)) == {"old-active", "old-archived", session_id}
auth.require_owner(principal, "old-archived", "web", archived=True)
auth.require_owner(principal, session_id, "web")
for denied in (login(b), replace(principal, authorized_customer_ids=frozenset())):
    try:
        auth.require_owner(denied, session_id, "web")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("Old ownership lookup allowed an unauthorized account")
"""
    subprocess.run([sys.executable, "-c", old_ownership, str(auth_path), PASSWORD, session_id],
                   cwd=previous, env=old_env, check=True)
    assert sqlite_snapshot(auth_path, protected) == original_auth
    assert [sqlite_snapshot(path) for path in sqlite_paths] == original_stores

    with web_process(tmp_path, "config-rollback", expected_children=0) as (base, _), closing(login(base, "n13-a")) as client:
        assert client.post(url + "/open").json()["detail"] == "SESSION_RECOVERY_DISABLED"
        assert client.get(url + "/history").json()["items"] == [saved]
        assert client.post(url + "/turns", json={"message": "confirmation"}).status_code == 404

    # The isolated backup is restored at the original absolute private-volume path.
    store_root.rename(tmp_path / "preserved-original-sessions")
    auth_path.rename(tmp_path / "preserved-original-auth.sqlite")
    shutil.copytree(backup / "sessions", store_root)
    shutil.copy2(backup / "auth.sqlite", auth_path)
    assert sqlite_snapshot(auth_path, protected) == original_auth
    assert [sqlite_snapshot(path) for path in sqlite_paths] == original_stores
    with web_process(tmp_path, "re-upgrade") as (base, _), closing(login(base, "n13-a")) as client:
        assert client.get(url + "/history").json()["items"] == [saved]
        opened = client.post(url + "/open")
        assert opened.status_code == 200, opened.text
        assert opened.json()["snapshot"]["state"]["pending_actions"][op_id]["status"] == "displayed"
        assert opened.json()["waiting_confirmation"]

if __name__ == "__main__":
    serve(int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
