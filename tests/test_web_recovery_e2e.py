"""Exercise the original Lite Multi business turn across real Web process exits."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

import httpx
import pytest

ORDER = "#W8770097"
PASSWORD = "offline-n04b-password"
FAULTS = ("before-action", "after-action", "missing-mcp-result", "model-timeout")


def serve(fd, root, phase):
    import dotenv
    import uvicorn
    from mcp.client import stdio

    dotenv.load_dotenv = lambda *args, **kwargs: False
    from agents import retail_runtime
    from api import web_console
    from evaluation.harness import config
    from evaluation.retail_ledger import BudgetedClient

    request, _, _ = web_console.SCENARIO_MESSAGES_ZH["cancel"]
    cancel = ("cancel_pending_order", {"order_id": ORDER, "reason": "ordered by mistake"})
    plan_tools = deque([
        ("find_user_id_by_name_zip", {"first_name": "Ivan", "last_name": "Santos", "zip_code": "75277"}),
        ("get_order_details", {"order_id": ORDER}), ("load_skill", {"name": cancel[0]}), cancel,
    ] if phase == "preview" else [cancel, None, cancel] if phase == "confirm" or phase in FAULTS else [])
    start_stdio = stdio._create_platform_compatible_process

    async def track_stdio(*args, **kwargs):
        process = await start_stdio(*args, **kwargs)
        with (root / f"stdio-{os.getpid()}").open("a", encoding="utf-8") as stream:
            stream.write(f"{process.pid}\n")
        return process

    class Script:
        def __init__(self, stage):
            self.stage = stage
            self.messages = self

        async def create(self, **kwargs):
            stage = self.stage
            if phase == "model-timeout" and stage == "roles":
                raise TimeoutError("Scripted downstream model timeout")
            block = None
            if stage == "plan":
                ops = {"add": [], "drop": [], "link": []}
                if phase == "preview":
                    terms = request.split("\u3002")
                    ops["add"] = [{"kind": "cancel", "order_id": ORDER, "quote": terms[1] + "\u3002",
                                   "summary": f"Cancel {ORDER}"}]
                block = SimpleNamespace(type="text", text=json.dumps(ops, ensure_ascii=False))
            elif stage == "intent":
                block = SimpleNamespace(type="text", text='{"intent":"refund","confidence":1}')
            elif stage == "confirm":
                [item] = json.loads(kwargs["messages"][-1]["content"])["pending_actions"]
                block = SimpleNamespace(type="text", text=json.dumps({"decisions": [
                    {"op_id": item["op_id"], "approved": True, "reason": "Explicit confirmation"},
                ]}))
            elif stage == "roles" and plan_tools:
                if tool := plan_tools.popleft():
                    name, inputs = tool
                    assert name in {t["name"] for t in kwargs["tools"]}
                    block = SimpleNamespace(type="tool_use", name=name, input=inputs, id=f"n04b-{len(plan_tools)}")
            elif stage not in {"roles", "composer"}:
                raise AssertionError(f"Unexpected model stage: {stage}")
            if block is None:
                block = SimpleNamespace(type="text", text=f"\u8bf7\u67e5\u770b\u8ba2\u5355 {ORDER} \u7684\u5904\u7406\u7ed3\u679c\u3002")
            return SimpleNamespace(content=[block], stop_reason="tool_use" if block.type == "tool_use" else "end_turn",
                                   usage=SimpleNamespace(input_tokens=0, output_tokens=0))

    def build_client(**kwargs):
        def for_stage(stage, count_turn=False):
            return BudgetedClient(Script(stage), kwargs["ledger"], stage, count_turn)
        client = for_stage(kwargs["stage"])
        client.for_stage = for_stage
        return client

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

    web_console.asset_paths = lambda: (config.SEED_PATH, config.POLICY_PATH)
    manager = web_console.SessionManager(root / "sessions")
    uvicorn.run(web_console.create_app(manager), fd=fd, log_level="info")


@contextmanager
def web_process(tmp_path, phase, *, expected_children=1):
    from evaluation.harness import config

    repo = Path(__file__).resolve().parents[1]
    env = {key: os.environ[key] for key in ("PATH", "LANG") if key in os.environ}
    env.update(
        PYTHONPATH=str(repo), PYTHONDONTWRITEBYTECODE="1", RETAIL_AUTH_DB=str(tmp_path / "auth.sqlite"),
        HARNESS_SEED_PATH=str(config.SEED_PATH), HARNESS_POLICY_PATH=str(config.POLICY_PATH),
        ANTHROPIC_API_KEY="offline-scripted-unused-key", LLM_MODEL="scripted-n04b",
        LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false", ORDERWEAVE_WEB_RECOVERY="1",
        RETAIL_SEMANTIC_ROUTING="false",
    )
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
            deadline = time.monotonic() + 120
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
            assert proc.returncode in {0, -signal.SIGTERM}
    child_path = tmp_path / f"stdio-{proc.pid}"
    children = child_path.read_text().splitlines() if child_path.exists() else []
    assert len(children) == expected_children
    assert all(not Path("/proc", child).exists() for child in children)


def login(base, user):
    client = httpx.Client(base_url=base, timeout=90, trust_env=False)
    response = client.post("/auth/token", json={"username": user, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    return client


def query(path, sql, args=()):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(sql, args).fetchall()


def turn(client, url, message, *, review=False):
    response = client.post(url + "/turns", json={"message": message})
    assert response.status_code == 200, response.text
    end = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")][-1]
    if review:
        assert end.get("review_required") or end.get("error") == "review_required", end
        return None
    assert end["type"] == "turn_end" and not end.get("review_required"), end
    return end["published_turn"]


@pytest.mark.skipif(sys.platform != "linux", reason="uses a Linux private volume and real process exit evidence")
@pytest.mark.parametrize("action", ("confirm", "withdraw", *FAULTS))
def test_n04b_web_restarts_original_session(tmp_path, action):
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

    with web_process(tmp_path, "preview") as (base, old_pid), closing(login(base, "n04b-a")) as client:
        created = client.post("/sessions", json={"mode": "multi", "language": "zh", "profile": "lite"})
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

    with web_process(tmp_path, action) as (base, new_pid), closing(login(base, "n04b-a")) as client, \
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

    if committed:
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



if __name__ == "__main__":
    serve(int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
