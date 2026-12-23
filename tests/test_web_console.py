"""Web 控制台机制检查：事件父子关系、快照差异与一轮 SSE 主路径；模型为脚本 Fake。"""
import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from agents.agent_loop import run_tool_loop
from agents.agent_orchestrator import AgentResponse, AgentType
from agents.retail_agent import RetailService
from agents.tools import AgentToolSpec
from api import web_console
from evaluation.retail_ledger import BudgetedClient, RetailLedger
from mcp_tools.retail_store import RetailStore
from monitor import live_events

EMAIL = "sofia.li7352@example.com"


def test_spans_nest_and_parallel_children_share_parent():
    events = []

    async def child(name):
        with live_events.span("step", name):
            await asyncio.sleep(0)
            live_events.emit("tool", name + "-tool")

    async def scenario():
        with live_events.capture(events.append):
            with live_events.span("node", "root"):
                await asyncio.gather(child("a"), child("b"))

    asyncio.run(scenario())
    root = events[0]["id"]
    starts = {e["name"]: e for e in events if e["type"] == "start"}
    assert starts["a"]["parent"] == root and starts["b"]["parent"] == root
    tools = {e["name"]: e["parent"] for e in events if e["type"] == "point"}
    assert tools == {"a-tool": starts["a"]["id"], "b-tool": starts["b"]["id"]}
    assert events[-1]["type"] == "end" and events[-1]["id"] == root


def test_no_sink_is_noop_and_sink_errors_never_propagate():
    with live_events.span("node", "x") as handle:
        assert handle.id is None

    def broken(_event):
        raise RuntimeError("boom")

    with live_events.capture(broken):
        live_events.emit("tool", "t")
        with live_events.span("node", "y"):
            pass


def test_diff_compares_new_business_rows_with_seed_and_tracks_state_rows():
    seed = {"orders": {"#W1": {"order_id": "#W1", "status": "pending", "items": [{"price": 1}]}}}
    previous = {"business": {"orders": {}}, "state": {"pending_actions": {}}}
    current = {"business": {"orders": {"#W1": {"order_id": "#W1", "status": "cancelled", "items": [{"price": 1}]}}},
               "state": {"pending_actions": {"op1": {"status": "displayed", "updated_at": "t1"}}}}
    changes = web_console.diff_snapshots(previous, current, lambda t, k: seed.get(t, {}).get(k))
    order = next(c for c in changes if c["table"] == "orders")
    assert order["fields"] == [{"path": "status", "before": "pending", "after": "cancelled"}]
    assert {"group": "state", "table": "pending_actions", "key": "op1", "op": "added"} in changes
    later = {**current, "state": {"pending_actions": {"op1": {"status": "consumed", "updated_at": "t2"}}}}
    fields = web_console.diff_snapshots(current, later, lambda t, k: None)[0]["fields"]
    assert fields == [{"path": "status", "before": "displayed", "after": "consumed"}]


def test_graph_spec_matches_compiled_workflow_nodes(tmp_path):
    from agents.retail_workflow import RetailWorkflow

    store = RetailStore(tmp_path / "db.sqlite", _seed())
    workflow = RetailWorkflow(SimpleNamespace(store=store, agent=SimpleNamespace()), tmp_path / "cp.sqlite")

    async def compiled_nodes():
        await workflow.start()
        try:
            return set(workflow._graph.get_graph().nodes)
        finally:
            await workflow.close()

    nodes = asyncio.run(compiled_nodes())
    for mode in ("single", "multi"):
        assert set(web_console.graph_spec(mode)["nodes"]) <= nodes


def _seed():
    from evaluation.harness import config as cfg

    return cfg.SEED_PATH


class _Inner:
    """脚本模型：先调用查找用户工具，再给出文本回复。"""

    def __init__(self):
        self.calls = 0
        self.messages = self

    async def create(self, **_kwargs):
        self.calls += 1
        usage = SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        if self.calls == 1:
            content = [SimpleNamespace(type="tool_use", id="tu1", name="find_user_id_by_email",
                                       input={"email": EMAIL})]
            return SimpleNamespace(content=content, usage=usage, stop_reason="tool_use")
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="Found your account.")],
                               usage=usage, stop_reason="end_turn")


class _Agent:
    agent_type = AgentType.RETAIL
    language = "en"
    max_tool_rounds = 3
    _model = "fake"
    profile = SimpleNamespace(max_tokens=256, temperature=0)

    def __init__(self, store, client):
        self.store, self._client = store, client

    @staticmethod
    def _knowledge_hit_count(_name, _value):
        return 0

    async def handle(self, req):
        tool = AgentToolSpec("find_user_id_by_email", "find user", {
            "type": "object", "properties": {"email": {"type": "string"}}, "required": ["email"]},
            lambda r, a: self.store.find_user_by_email(r.user_id, r.conv_id, a["email"]))
        out = await run_tool_loop(self, req, [{"role": "user", "content": req.message}],
                                  {tool.name: tool}, [], system="policy", stop_check=lambda r, e: False)
        return AgentResponse(agent_type=AgentType.RETAIL, content=out.content, success=True, latency_ms=0,
                             tools_used=out.tools_used, tool_traces=out.tool_traces)


def test_turn_streams_nodes_model_tool_and_db_change(tmp_path, authorize_http, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-test-key")
    monkeypatch.setenv("LLM_MODEL", "scripted")

    async def factory(folder, mode, language, *, session_id):
        ledger = RetailLedger(path=folder / "ledger.sqlite", budget_cny=1.0, input_price_cny_per_mtok=2.0,
                              output_price_cny_per_mtok=8.0, run_id=f"web-{session_id}", model="fake")
        store = RetailStore(folder / "retail.sqlite", _seed(), language=language)
        agent = _Agent(store, BudgetedClient(_Inner(), ledger, "agent"))
        service = RetailService(store, agent, workflow_mode="langgraph", language=language,
                                checkpoint_path=folder / "checkpoints.sqlite")

        async def close():
            await service.workflow.close()

        await service.workflow.start()
        return SimpleNamespace(store=store, service=service, ledger=ledger, close=close,
                               mcp_client=SimpleNamespace(generation="offline-local-test"))

    manager = web_console.SessionManager(tmp_path / "sessions", runtime_factory=factory)
    app = web_console.create_app(manager)
    with TestClient(app) as client:
        authorize_http(client, app, "sofia_li_9219")
        created = client.post("/api/web/sessions", json={"mode": "single", "language": "en"}).json()
        assert created["snapshot"]["bound_user"] is None
        with client.stream("POST", f"/api/web/sessions/{created['id']}/turns",
                           json={"message": f"My email is {EMAIL}"}) as response:
            events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
        kinds = [(e["type"], e.get("kind"), e.get("name")) for e in events]
        assert kinds[0][0] == "turn_start" and kinds[-1][0] == "turn_end"
        assert ("start", "node", "prepare_state") in kinds and ("end", "node", "update_result") in kinds
        raw = [json.loads(line) for line in client.get(
            f"/api/web/diagnostics/sessions/{created['id']}/events").text.splitlines()]
        internal_kinds = [(e["type"], e.get("kind"), e.get("name")) for e in raw]
        assert ("start", "model", "agent") in internal_kinds
        assert ("point", "tool", "find_user_id_by_email") in internal_kinds
        assert not any(e.get("kind") in {"tool", "model"} for e in events)
        seqs = [e["seq"] for e in events]
        assert seqs == sorted(seqs)
        db = next(e for e in raw if e["type"] == "db")
        assert db["trigger"]["turn_end"]
        assert db["snapshot"]["bound_user"] == "sofia_li_9219"
        assert "#W4689314" in db["snapshot"]["business"]["orders"]
        assert events[-1]["response"] == "Found your account."
        assert raw[-1]["cost_cny"] > 0
        assert "cost_cny" not in events[-1]
        # 回放文件与实时事件一致，可离线重放。
        replay = client.get(f"/api/web/replays/recorded/{created['id']}").text.splitlines()
        assert json.loads(replay[0])["type"] == "session" and len(replay) == len(events) + 1
        assert client.get(f"/api/web/sessions/{created['id']}/snapshots").json()["turns"] == [0, 1]


@pytest.fixture
def web_mcp_runtime(tmp_path, monkeypatch):
    from agents import retail_runtime
    from evaluation.harness import config as cfg
    from mcp.client import stdio

    if not cfg.SEED_PATH.is_file() or not cfg.POLICY_PATH.is_file():
        pytest.skip("requires the local public retail seed and policy")

    processes = []
    runtimes = []
    open_process = stdio._create_platform_compatible_process

    async def track_process(*args, **kwargs):
        process = await open_process(*args, **kwargs)
        processes.append(process)
        return process

    class ScriptedClient(_Inner):
        def __init__(self):
            super().__init__()
            self.closed = False

        async def close(self):
            self.closed = True

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", track_process)
    from api import web_core
    monkeypatch.setattr(web_core, "asset_paths", lambda: (cfg.SEED_PATH, cfg.POLICY_PATH))
    monkeypatch.setenv("LLM_MODEL", "scripted")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-test-key")

    def fake_client(**kwargs):
        return BudgetedClient(ScriptedClient(), kwargs["ledger"], kwargs["stage"])

    monkeypatch.setattr(retail_runtime, "build_budgeted_client", fake_client)

    async def factory(folder, mode, language, *, session_id):
        runtime = await web_console.build_session_runtime(folder, mode, language, session_id=session_id)
        runtimes.append(runtime)
        # The isolated scenario uses identity lookup only.
        runtime.service.plan_client = None
        return runtime

    return web_console.SessionManager(tmp_path / "sessions", runtime_factory=factory), runtimes, processes


def test_web_defaults_to_retail_multi_with_fixed_options(web_mcp_runtime, monkeypatch, authorize_http):
    manager, runtimes, _ = web_mcp_runtime
    monkeypatch.delenv("RETAIL_MODE", raising=False)
    monkeypatch.delenv("RETAIL_AGENT_MODE", raising=False)
    app = web_console.create_app(manager)
    with TestClient(app) as client:
        authorize_http(client, app, "sofia_li_9219")
        response = client.post("/api/web/sessions", json={})
        assert response.status_code == 200
        assert response.json()["mode"] == "multi"
        config = runtimes[0].config
        assert (config.agent_mode, config.workflow_mode) == ("multi", "langgraph")
        assert (config.context_mode, config.skill_mode) == ("compiled", "on_demand")
        assert config.request_plan and config.publish_revision
        assert not config.support_enabled and not config.enable_knowledge
        diagnostics = client.get(f"/api/web/diagnostics/sessions/{response.json()['id']}")
        assert diagnostics.json()["capabilities"]["profile"] == "lite"


def test_web_mcp_resources_close_across_http_requests(web_mcp_runtime, caplog, authorize_http):
    manager, runtimes, processes = web_mcp_runtime
    app = web_console.create_app(manager)
    with TestClient(app) as client:
        authorize_http(client, app, "sofia_li_9219")
        for _ in range(5):
            created = client.post("/api/web/sessions", json={"mode": "single", "language": "en"})
            assert created.status_code == 200
            session_id = created.json()["id"]
            url = f"/api/web/sessions/{session_id}"
            response = client.post(url + "/turns", json={"message": f"My email is {EMAIL}"})
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            assert events[-1]["type"] == "turn_end" and events[-1]["success"]
            assert runtimes[-1].mcp_client.call_count == 1
            assert client.get(url + "/db").json()["bound_user"] == "sofia_li_9219"
            assert client.get(url + "/snapshots").json()["turns"] == [0, 1]
            retired = client.delete(url)
            assert (retired.status_code, retired.json()["detail"]) == (409, "SESSION_DELETE_RETIRED")
            assert client.post(url + "/archive").json() == {"closed": session_id}
            assert client.post(url + "/archive").json() == {"closed": session_id}
            assert client.post(url + "/turns", json={"message": "Any updates?"}).status_code == 404
            assert client.get(f"/api/web/replays/recorded/{session_id}").status_code == 200
            assert runtimes[-1].service.workflow._connection is None
            assert runtimes[-1].client._inner.closed
        assert not manager.sessions
        assert len(processes) == 5 and all(p.returncode is not None for p in processes)
        assert "different task than it was entered in" not in caplog.text
        assert "MCP 客户端关闭出现问题" not in caplog.text


@pytest.mark.parametrize("fault", ["normal", "process-exit", "broken-pipe"])
def test_web_shutdown_joins_active_sse_and_releases_resources(web_mcp_runtime, monkeypatch, caplog, fault, authorize_http):
    manager, runtimes, processes = web_mcp_runtime
    app = web_console.create_app(manager)

    async def scenario():
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            authorize_http(client, app, "sofia_li_9219")
            created = await client.post("/api/web/sessions", json={"mode": "single", "language": "en"})
            assert created.status_code == 200
            session_id = created.json()["id"]
            url = f"/api/web/sessions/{session_id}"
            session = manager.get(session_id)
            runtime, process = runtimes[0], processes[0]
            started = asyncio.Event()
            resume = asyncio.Event()
            handle_turn = runtime.service.handle_turn

            async def pause_turn(*args):
                started.set()
                await resume.wait()
                return await handle_turn(*args)

            monkeypatch.setattr(runtime.service, "handle_turn", pause_turn)
            runtime.mcp_client.call_timeout = 2
            if fault == "broken-pipe":
                send = process.stdin.send

                async def exit_during_send(payload):
                    process.kill()
                    await process.wait()
                    await send(payload)

                monkeypatch.setattr(process.stdin, "send", exit_during_send)
            turn = asyncio.create_task(client.post(url + "/turns", json={"message": f"My email is {EMAIL}"}))
            delete = duplicate = None
            try:
                await asyncio.wait_for(started.wait(), 5)
                assert (await client.post(url + "/archive")).status_code == 409
                assert (await client.post(url + "/release")).status_code == 409
                assert (await client.delete(url)).status_code == 409
                delete = asyncio.create_task(manager.close(session_id))
                await asyncio.wait_for(session.close_requested.wait(), 5)
                assert not delete.done()
                assert (await client.post(url + "/turns", json={"message": "another turn"})).status_code == 404
                duplicate = asyncio.create_task(manager.close(session_id))
                await asyncio.sleep(0)
                assert not duplicate.done()
                assert runtime.service.workflow._connection is not None
                if fault == "process-exit":
                    process.kill()
                    assert await asyncio.wait_for(process.wait(), 5) != 0
                else:
                    assert process.returncode is None
                    delete.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await delete
                    assert not session.owner.done()
            finally:
                resume.set()
            response = await asyncio.wait_for(turn, 20)
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            assert response.status_code == 200 and events[-1]["type"] == "turn_end"
            assert runtime.mcp_client.call_count == 1
            assert session.snapshot["bound_user"] == ("sofia_li_9219" if fault == "normal" else None)
            if fault != "normal":
                assert "find_user_id_by_email" in caplog.text and "执行失败" in caplog.text
            if fault == "process-exit":
                await asyncio.wait_for(delete, 20)
            await asyncio.wait_for(duplicate, 20)
            assert (await client.post(url + "/archive")).json() == {"closed": session_id}
            if fault == "broken-pipe":
                assert "MCP 客户端关闭出现问题" in caplog.text
            assert session.task.done() and session.owner.done()
            assert process.returncode is not None
            assert runtime.service.workflow._connection is None and runtime.client._inner.closed
            assert runtime.mcp_client._session_cm is None and runtime.mcp_client._stdio_cm is None
            assert runtime.mcp_client._stderr_handle is None
            assert not manager.sessions and not manager._closing
            assert "different task than it was entered in" not in caplog.text

    asyncio.run(scenario())



def test_web_closing_runtime_keeps_capacity_until_exit(web_mcp_runtime, monkeypatch, caplog, authorize_http):
    manager, runtimes, processes = web_mcp_runtime
    app = web_console.create_app(manager)
    from api import web_core
    monkeypatch.setattr(web_core, "MAX_SESSIONS", 1)
    settings = {"mode": "single", "language": "en"}
    path = "/api/web/sessions"

    async def scenario():
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            authorize_http(client, app, "sofia_li_9219")
            first = await client.post(path, json=settings)
            assert first.status_code == 200
            session_id = first.json()["id"]
            first_session = manager.get(session_id)
            first_runtime, first_process = runtimes[0], processes[0]
            closing = asyncio.Event()
            resume = asyncio.Event()
            close_runtime = first_runtime.close

            async def pause_close():
                closing.set()
                await resume.wait()
                await close_runtime()

            monkeypatch.setattr(first_runtime, "close", pause_close)
            delete = asyncio.create_task(client.post(f"{path}/{session_id}/archive"))
            try:
                await asyncio.wait_for(closing.wait(), 5)
                assert first_process.returncode is None
                entries = set(manager.root.iterdir())
                create = asyncio.create_task(client.post(path, json=settings))
                await asyncio.sleep(0)
                assert not create.done()
                assert set(manager.root.iterdir()) == entries
            finally:
                resume.set()
            assert (await asyncio.wait_for(delete, 20)).json() == {"closed": session_id}
            second = await asyncio.wait_for(create, 60)
            assert second.status_code == 200
            assert first_session.owner.done() and first_process.returncode == 0
            second_session = manager.get(second.json()["id"])
            assert processes[1].returncode is None

        assert second_session.owner.done()
        assert len(processes) == 2 and all(process.returncode == 0 for process in processes)
        assert all(runtime.service.workflow._connection is None and runtime.client._inner.closed for runtime in runtimes)
        assert not manager.sessions and not manager._closing
        assert "different task than it was entered in" not in caplog.text

    asyncio.run(scenario())


def test_replay_index_uses_verified_model_metadata_and_keeps_jsonl(tmp_path, monkeypatch, authorize_http):
    builtins = tmp_path / "builtin"
    builtins.mkdir()
    from api import web_core
    monkeypatch.setattr(web_core, "BUILTIN_REPLAYS", builtins)
    monkeypatch.setattr(web_core, "PUBLIC_REPLAYS", {"sample"})
    events = [
        {"type": "session", "mode": "multi"},
        {"type": "turn_start", "turn": 1},
        {"type": "start", "kind": "model", "id": "m1", "data": {"model": "model-alias"}},
        {"type": "end", "kind": "model", "id": "m1", "status": "ok", "data": {"response_model": "model-id"}},
        {"type": "turn_end", "turn": 1, "success": True, "session_cost_cny": 0.012001},
    ]
    recording = builtins / "sample.jsonl"
    payload = "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events).encode()
    recording.write_bytes(payload)
    metadata = {
        "provider": "Example", "model": "model-id", "recorded_at": "2026-11-18T10:00:00+08:00",
        "git_sha": "a" * 40, "mode": "multi", "status": "success", "model_calls": 1,
        "cost_cny": 0.012001, "sha256": hashlib.sha256(payload).hexdigest(),
        "internal": "never return extra manifest fields",
    }
    manifest = recording.with_suffix(".meta.json")
    monkeypatch.setenv("RETAIL_MODE", "false")
    app = web_console.create_app(web_console.SessionManager(tmp_path / "sessions"))
    with TestClient(app) as client:
        authorize_http(client, app, "sofia_li_9219")
        live = client.post("/api/web/sessions", json={})
        assert live.status_code == 503 and "RETAIL_AGENT_MODE=single" in live.json()["detail"]
        assert "origin" not in client.get("/api/web/replays").json()["items"][0]
        manifest.write_text(json.dumps(metadata), encoding="utf-8")
        [item] = client.get("/api/web/replays").json()["items"]
        assert item["origin"] == "real" and item["mode"] == "multi" and item["turns"] == 1
        assert item["metadata"]["model"] == "model-id" and "internal" not in item["metadata"]
        assert client.get("/api/web/replays/builtin/sample").content == payload

        manifest.write_text(json.dumps({**metadata, "model_calls": 2}), encoding="utf-8")
        assert "origin" not in client.get("/api/web/replays").json()["items"][0]
        manifest.write_text(json.dumps(metadata), encoding="utf-8")
        recording.write_bytes(payload + b"\n")
        assert "origin" not in client.get("/api/web/replays").json()["items"][0]
        events[2]["data"]["model"] = "scripted-zh-demo"
        recording.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        assert client.get("/api/web/replays").json()["items"][0]["origin"] == "scripted"


def test_evaluation_trace_replays_are_verified_and_read_only(tmp_path, monkeypatch):
    """The public projection loads by GET and does not construct a retail runtime."""
    import hashlib
    import re

    manager = web_console.SessionManager(tmp_path / "sessions")
    async def no_runtime(*args, **kwargs):
        pytest.fail("Reading a replay must not start a model or create a session")
    monkeypatch.setattr(manager, "create", no_runtime)
    with TestClient(web_console.create_app(manager)) as client:
        items = {r["name"]: r for r in client.get("/api/web/replays").json()["items"]}
        assert items["06-real-cancel-order-zh"]["metadata"]["git_sha"] == "3ab1dab85a80453ef293c95d802c76e451f2cb3b"
        for name, count, requests in (
            ("07-p5c-s12-multi", 8, 33),
            ("08-p5c-h09-policy", 2, 7),
            ("09-v120-r1-airpods-return", 4, 17),
            ("10-v120-k4-hybrid-rag", 1, 5),
            ("11-v180-c16-homepod-return", 4, 23),
            ("12-v180-c18-ax55-hybrid-rag", 1, 5),
        ):
            item = items[name]
            meta = item["metadata"]
            assert item["origin"] == "real" and item["turns"] == count
            assert meta["capture"] == "evaluation_trace" and meta["model_calls"] == requests
            replay = client.get(f"/api/web/replays/builtin/{name}")
            assert replay.status_code == 200 and hashlib.sha256(replay.content).hexdigest() == meta["sha256"]
            assert not re.search(r"response_id|system_prompt|/root/|/mnt/|xue_li_9219|credit_card_\d+|[A-Za-z0-9._+-]+@example\.com", replay.text)
            data = [json.loads(line) for line in replay.text.splitlines()]
            assert data[0]["capabilities"]["profile"] == "full"
            end = [e for e in data if e["type"] == "turn_end"]
            assert sum(e["evaluation"]["model_requests"] for e in end) == requests
            if meta["scenario"] == "S12":
                if not re.search(r"物流单号\s+\[已脱敏\]", end[5]["response"]):
                    pytest.fail("S12 turn 6 must mask its tracking identifier", pytrace=False)
                assert end[6]["operation_outcomes"] == ["displayed"]
                assert end[7]["operation_outcomes"] == ["executed"]
                assert "226.49" in end[6]["response"] and "226.49" in end[7]["response"]
                before = end[6]["evaluation"]["snapshot"]
                after = end[7]["evaluation"]["snapshot"]
                assert before["business"]["orders"]["#W7728728"]["status"] == "delivered"
                assert after["business"]["orders"]["#W7728728"]["status"] == "return requested"
                op_id, = before["state"]["pending_actions"]
                assert after["state"]["confirmation_decisions"][op_id]["turn"] == 8
            elif meta["scenario"] == "H09":
                observation, = end[1]["evaluation"]["tools"]
                retrieval = observation["retrieval"]
                assert retrieval["strategy"] == "bounded_policy_evidence"
                assert len(retrieval["covered_groups"]) == 4 and retrieval["rerank_calls"] == 0
                assert end[1]["evaluation"]["private_reads"] == end[1]["evaluation"]["transactions"] == 0
            elif meta["scenario"] == "R1":
                assert meta["git_sha"] == "e6c09138c8191c5b17aab61691ac45a55ec882a2"
                assert end[2]["operation_outcomes"] == ["displayed"]
                assert end[3]["operation_outcomes"] == ["executed"]
                assert "899.00" in end[2]["response"] and "899.00" in end[3]["response"]
                before = end[2]["evaluation"]["snapshot"]
                after = end[3]["evaluation"]["snapshot"]
                assert before["business"]["orders"]["#W9800000"]["status"] == "delivered"
                assert after["business"]["orders"]["#W9800000"]["status"] == "return requested"
                assert after["state"]["confirmation_decisions"]["OP-2b55b4ea5fc6"]["turn"] == 4
            elif meta["scenario"] == "K4":
                assert meta["git_sha"] == "e6c09138c8191c5b17aab61691ac45a55ec882a2"
                retrieval = end[0]["evaluation"]["tools"][0]["retrieval"]
                assert retrieval["strategy"] == "relevance"
                assert retrieval["recall_calls"] == 4 and retrieval["rerank_calls"] == 1
                assert retrieval["final_ids"] == ["RRCN.K1.M4F0S0", "RRCN.K1.M4F0S1", "RRCN.K1.M4F0S2"]
                assert end[0]["evaluation"]["private_reads"] == end[0]["evaluation"]["transactions"] == 0
            elif meta["scenario"] == "C16":
                assert meta["git_sha"] == "7a60fc32da2c6f29b65ceaff4b49fc0daf73b20a"
                assert end[2]["operation_outcomes"] == ["displayed"]
                assert end[3]["operation_outcomes"] == ["executed"]
                assert "1099.00" in end[2]["response"] and "1099.00" in end[3]["response"]
                assert "无法确认退款是否已实际入账" in end[2]["response"]
                before = end[2]["evaluation"]["snapshot"]
                after = end[3]["evaluation"]["snapshot"]
                assert before["business"]["orders"]["#W9800002"]["status"] == "delivered"
                assert after["business"]["orders"]["#W9800002"]["status"] == "return requested"
                assert after["state"]["confirmation_decisions"]["OP-707e06c50ca3"]["turn"] == 4
            elif meta["scenario"] == "C18":
                assert meta["git_sha"] == "7a60fc32da2c6f29b65ceaff4b49fc0daf73b20a"
                retrieval = end[0]["evaluation"]["tools"][0]["retrieval"]
                assert retrieval["strategy"] == "relevance"
                assert retrieval["recall_calls"] == 4 and retrieval["rerank_calls"] == 1
                assert {"RRCN.K1.M4F2S0", "RRCN.K1.M4F2S1", "RRCN.K1.M4F2S2"} <= set(retrieval["final_ids"])
                assert end[0]["evaluation"]["private_reads"] == end[0]["evaluation"]["transactions"] == 0
        assert not list(manager.root.iterdir())



def test_n04a_reuses_the_original_databases_on_real_runtime_start(web_mcp_runtime, authorize_http, monkeypatch,
                                                                 tmp_path):
    import sqlite3
    import uuid
    from mcp.client import stdio
    from contextlib import closing
    from dataclasses import replace

    from agents.retail_runtime import start_product_runtime
    from api.web_existing_sqlite import ExistingWebBundle
    from api.web_session_storage import read_formal_history
    from mcp_tools.retail_client import RetailMCPClient, RetailMCPError

    manager, runtimes, processes = web_mcp_runtime
    app = web_console.create_app(manager)
    sql = []
    authorizer_actions = []
    child_log = tmp_path / "mcp-sql.jsonl"
    child_source = tmp_path / "sitecustomize.py"
    child_source.write_text(
        r"""import json, os, sqlite3
original = sqlite3.connect
def log(event, statement):
    with open(os.environ["RR_TEST_MCP_SQL"], "a", encoding="utf-8") as output:
        output.write(json.dumps([event, statement]) + "\n")
class Observed(sqlite3.Connection):
    def execute(self, statement, parameters=(), /):
        log("attempt", statement)
        return super().execute(statement, parameters)
    def executemany(self, statement, parameters, /):
        log("attempt", statement)
        return super().executemany(statement, parameters)
    def executescript(self, statement, /):
        log("attempt", statement)
        return super().executescript(statement)
def connect(*args, **kwargs):
    connection = original(*args, **kwargs, factory=Observed)
    connection.set_trace_callback(lambda statement: log("trace", statement))
    def authorize(action, first, second, database, source):
        log("authorizer", action)
        return sqlite3.SQLITE_OK
    connection.set_authorizer(authorize)
    return connection
sqlite3.connect = connect
""", encoding="utf-8",
    )
    open_child = stdio._create_platform_compatible_process
    old_connect = sqlite3.connect

    class ObservedConnection(sqlite3.Connection):
        def execute(self, statement, parameters=(), /):
            sql.append(statement)
            return super().execute(statement, parameters)

        def executescript(self, statement, /):
            sql.append(statement)
            return super().executescript(statement)

        def executemany(self, statement, parameters, /):
            sql.append(statement)
            return super().executemany(statement, parameters)

    def authorize(action, first, second, database, source):
        authorizer_actions.append(action)
        return sqlite3.SQLITE_OK

    def observe(*args, **kwargs):
        kwargs.setdefault("factory", ObservedConnection)
        conn = old_connect(*args, **kwargs)
        conn.set_trace_callback(sql.append)
        conn.set_authorizer(authorize)
        return conn

    def snapshot(paths):
        result = {}
        for path in paths:
            with closing(old_connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
                result[path.name] = (
                    tuple(conn.execute(pragma).fetchone()[0]
                          for pragma in ("PRAGMA schema_version", "PRAGMA user_version")),
                    list(conn.iterdump()),
                )
        return result

    async def scenario():
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            authorize_http(client, app, "sofia_li_9219")
            answer = await client.post("/api/web/sessions", json={"mode": "single", "language": "en"})
            assert answer.status_code == 200, answer.text
            session_id = answer.json()["id"]
            live = manager.get(session_id)
            thread_id = runtimes[0].service.workflow.config(live.client_id, session_id)["configurable"]["thread_id"]
            bundle = ExistingWebBundle(manager.root, session_id, live.storage_id, thread_id)
            assert (await client.post(f"/api/web/sessions/{session_id}/release")).status_code == 204
            files = (bundle.store.path, bundle.ledger.path, bundle.checkpoint.path)
            before = snapshot(files)
            sidecars = {main.name + suffix for main in files for suffix in ("-wal", "-shm", "-journal")}
            before_names = {file.name for file in live.folder.iterdir()}
            file_ids = {file: (file.stat().st_dev, file.stat().st_ino) for file in files}
            cfg = web_console.web_runtime_config(live.folder, "single", "en", profile="lite", session_id=session_id)
            async def observed_child(**kwargs):
                assert kwargs["env"].get("RETAIL_EXISTING_WEB_ROOT") == str(manager.root)
                kwargs["env"].update(PYTHONPATH=str(tmp_path), RR_TEST_MCP_SQL=str(child_log))
                return await open_child(**kwargs)

            monkeypatch.setattr(stdio, "_create_platform_compatible_process", observed_child)
            monkeypatch.setattr(sqlite3, "connect", observe)
            runtime = await start_product_runtime(replace(cfg, existing_web_bundle=bundle), manager.resources)
            try:
                assert runtime.store.db_path == bundle.store.path
                assert runtime.ledger.path == bundle.ledger.path
                assert runtime.ledger.summary()["requests"] == 0
                assert runtime.mcp_client.call_count == 0
                graph = runtime.service.workflow
                config = graph.config(live.client_id, session_id)
                assert config["configurable"]["thread_id"] == thread_id
                assert (await graph._graph.aget_state(config)).next == ()
                assert await asyncio.to_thread(read_formal_history, manager.root, session_id, live.storage_id,
                                               live.client_id) == []
                independently_read = await asyncio.to_thread(
                    web_console._search_business, bundle.store.path, "sofia", "sofia_li_9219", bundle.store,
                )
                assert independently_read["counts"]["users"] == 1
            finally:
                await runtime.close()
            assert len(processes) == 2 and all(p.returncode == 0 for p in processes)
            assert file_ids == {file: (file.stat().st_dev, file.stat().st_ino) for file in files}
            assert snapshot(files) == before
            assert (before_names ^ {file.name for file in live.folder.iterdir()}) <= sidecars
            # Repeat cold assembly using every missing main file and a malformed
            # checkpoint. The renamed originals are restored only in this test copy.
            for path in files:
                held = path.with_suffix(".saved")
                path.rename(held)
                try:
                    with pytest.raises((OSError, ValueError)):
                        await start_product_runtime(replace(cfg, existing_web_bundle=bundle), manager.resources)
                    assert not path.exists()
                finally:
                    held.rename(path)
            checkpoint = bundle.checkpoint.path
            held = checkpoint.with_suffix(".saved")
            checkpoint.rename(held)
            corrupt = b"not a SQLite database"
            checkpoint.write_bytes(corrupt)
            try:
                with pytest.raises((OSError, ValueError, sqlite3.DatabaseError)):
                    await start_product_runtime(replace(cfg, existing_web_bundle=bundle), manager.resources)
                assert checkpoint.read_bytes() == corrupt
            finally:
                checkpoint.unlink()
                held.rename(checkpoint)
            assert snapshot(files) == before
            assert file_ids == {file: (file.stat().st_dev, file.stat().st_ino) for file in files}
            assert all(p.returncode is not None for p in processes)
            closed_before_child_fault = len(processes)
            child_records = [json.loads(line) for line in child_log.read_text(encoding="utf-8").splitlines()]
            assert {kind for kind, _ in child_records} == {"attempt", "trace", "authorizer"}
            sql.extend(value for kind, value in child_records if kind in ("attempt", "trace"))
            authorizer_actions.extend(value for kind, value in child_records if kind == "authorizer")
            forbidden = {sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_ALTER_TABLE,
                         sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}
            assert not forbidden & set(authorizer_actions)
            observed = [statement.strip().split(None, 1)[0].upper() for statement in sql if statement.strip()]
            assert observed.count("SELECT")
            assert not {"CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "REPLACE"} & set(observed)

            # Child-only fault: start the actual stdio server with an absent
            # original file, without the Web/parent Store opening it first.
            missing = ExistingWebBundle(manager.root, session_id, str(uuid.uuid4()), thread_id)
            missing.store.path.parent.mkdir(mode=0o700)
            child = RetailMCPClient(db_path=missing.store.path, seed_path=cfg.seed_path, language="en",
                                   expected_specs=runtime.mcp_client.expected_specs,
                                   project_root=web_console.ROOT, existing_database=missing.store)
            with pytest.raises(RetailMCPError):
                await child.start()
            await child.close()
            assert not missing.store.path.exists()
            assert len(processes) == closed_before_child_fault + 1
            assert all(p.returncode is not None for p in processes)

            # The successful write check runs only on this test's isolated
            # database, away from the observed recovery assembly window.
            monkeypatch.setattr(sqlite3, "connect", old_connect)
            assert runtime.store.begin_turn(live.client_id, session_id) == 1
            assert runtime.store.current_turn(live.client_id, session_id) == 1

    asyncio.run(scenario())



def test_hot_open_rejects_busy_and_dirty_sessions(web_mcp_runtime, authorize_http, monkeypatch):
    monkeypatch.delenv("ORDERWEAVE_WEB_RECOVERY", raising=False)
    manager, _, processes = web_mcp_runtime
    app = web_console.create_app(manager)

    async def scenario():
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            authorize_http(client, app, "sofia_li_9219")
            created = await client.post("/api/web/sessions", json={"mode": "single", "language": "en"})
            assert created.status_code == 200, created.text
            session_id = created.json()["id"]
            url = f"/api/web/sessions/{session_id}/open"
            opened = await client.post(url)
            assert opened.status_code == 200, opened.text
            assert not manager.recovery_enabled

            auth = app.state.auth
            token = client.headers["Authorization"].removeprefix("Bearer ")
            principal = auth.authenticate(token, "bearer")
            registry = web_console.WebSessionRegistry(auth)
            async with manager.get(session_id).lock:
                registry.admit(principal, registry.recovery_registration(principal, session_id))
                busy = await client.post(url)
                assert (busy.status_code, busy.json()["detail"]) == (409, "SESSION_BUSY")
            dirty = await client.post(url)
            assert (dirty.status_code, dirty.json()["detail"]) == (409, "SESSION_REVIEW_REQUIRED")
            assert len(processes) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("fail", [False, True], ids=["cancel-waiter", "failed-start"])
def test_n04b_cold_open_waiters_and_cleanup(web_mcp_runtime, authorize_http, monkeypatch, fail):
    from agents import retail_runtime
    from mcp_tools.retail_client import RetailMCPClient

    manager, _, processes = web_mcp_runtime
    manager.recovery_enabled = True
    app = web_console.create_app(manager)
    original_start = retail_runtime.start_product_runtime
    original_mcp_start = RetailMCPClient.start

    async def scenario():
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            authorize_http(client, app, "sofia_li_9219")
            created = await client.post("/api/web/sessions", json={"mode": "single", "language": "en"})
            assert created.status_code == 200, created.text
            session_id = created.json()["id"]
            url = f"/api/web/sessions/{session_id}"
            assert (await client.post(url + "/release")).status_code == 204
            assert len(processes) == 1 and processes[0].returncode == 0
            began, proceed = asyncio.Event(), asyncio.Event()

            async def pause_start(config, resources):
                assert config.existing_web_bundle is not None
                began.set()
                await proceed.wait()
                return await original_start(config, resources)

            async def fail_spawned_mcp(mcp):
                await original_mcp_start(mcp)
                if mcp._existing_database is not None:
                    raise RuntimeError("scripted startup failure after the original MCP process started")

            monkeypatch.setattr(retail_runtime, "start_product_runtime", pause_start)
            if fail:
                monkeypatch.setattr(RetailMCPClient, "start", fail_spawned_mcp)
            first = asyncio.create_task(client.post(url + "/open"))
            await asyncio.wait_for(began.wait(), 5)
            second = asyncio.create_task(client.post(url + "/open"))
            try:
                async with asyncio.timeout(5):
                    while len(manager._opening[session_id].waiters) != 2:
                        await asyncio.sleep(0)
                owner = manager._opening[session_id].owner
                if not fail:
                    first.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await first
                    assert not owner.done()
                proceed.set()
                later = await asyncio.wait_for(second, 45)
                if fail:
                    earlier = await asyncio.wait_for(first, 45)
                    assert earlier.status_code == later.status_code == 409
                    await asyncio.wait_for(asyncio.shield(owner), 20)
                    assert not manager.sessions and not manager._opening and not manager._closing
                    assert len(processes) == 2 and processes[-1].returncode is not None
                    monkeypatch.setattr(RetailMCPClient, "start", original_mcp_start)
                    retried = await client.post(url + "/open")
                    assert retried.status_code == 200, retried.text
                else:
                    assert later.status_code == 200, later.text
                    assert manager.get(session_id).owner is owner
                assert len(processes) == (3 if fail else 2)
            finally:
                proceed.set()
                await asyncio.gather(first, second, return_exceptions=True)
        assert all(process.returncode is not None for process in processes)

    asyncio.run(scenario())
