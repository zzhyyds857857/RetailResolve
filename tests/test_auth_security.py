"""Offline authentication and authorization regressions, using a two-customer store."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from agents.agent_orchestrator import AgentType
from agents.retail_agent import RetailTurnResult
from api import main as plain_api
from api import web_console
from api.auth import AuthService, COOKIE
from mcp_tools import retail_store
from monitor import live_events

PASSWORD = "offline-fixture-password"
ORDER_A = "#W1000001"
ORDER_B = "#W1000002"
PRIVATE_B = "internal-customer-B-address"
DRAFT = "unverified-draft-test-marker"


@pytest.fixture
def small_store(tmp_path, monkeypatch):
    users = {}
    orders = {}
    for customer, order_id in (("a", ORDER_A), ("b", ORDER_B)):
        users[customer] = {
            "user_id": customer, "email": f"{customer}@example.invalid",
            "name": {"first_name": customer, "last_name": "Fixture"},
            "address": {"zip": "12345"},
        }
        orders[order_id] = {
            "order_id": order_id, "user_id": customer, "status": "pending",
            "address": PRIVATE_B if customer == "b" else "private-A",
            "items": [],
        }
    seed = tmp_path / "fixture.json"
    seed.write_text(json.dumps({"users": users, "orders": orders, "products": {}}))
    policy = tmp_path / "policy.md"
    policy.write_text("Offline authorization fixture.", encoding="utf-8")
    monkeypatch.setattr(web_console, "asset_paths", lambda: (seed, policy))
    monkeypatch.setattr(retail_store, "EXPECTED_SEED_COUNTS", {"users": 2, "orders": 2, "products": 0})

    class FixtureStore(retail_store.RetailStore):
        def _verify_existing(self, connection, seed_hash):
            recorded = connection.execute("SELECT value FROM meta WHERE key='seed_sha256'").fetchone()
            assert recorded[0] == seed_hash

    def make(path):
        return FixtureStore(path, seed, expected_seed_sha256="", language="en")

    return make


class OfflineService:
    def __init__(self, store):
        self.store = store
        self.calls = 0
        self.tool_calls = 0
        self.reservations = 0
        self.traces = {}

    async def handle_turn(self, message, actor, conv_id):
        self.calls += 1
        self.reservations += 1
        turn = self.store.begin_turn(actor, conv_id)
        if message in {"owner-a", "owner-b"}:
            self.tool_calls += 1
            assert self.store.find_user_by_email(actor, conv_id, f"{message[-1]}@example.invalid")["success"]
        with live_events.span("node", "run_agent", system=DRAFT):
            live_events.emit("revision", "billing", draft=DRAFT, feedback="diagnostic")
            live_events.emit("guard", "response_guard", draft=DRAFT, final="Published response.", record={"secret": DRAFT})
            for order_id, outcome in ((ORDER_A, "success"), (ORDER_B, "success"),
                                      (ORDER_B, "denied"), (ORDER_B, "skipped")):
                live_events.emit("tool", "get_order_details", input={"order_id": order_id},
                                 result={"secret": PRIVATE_B}, success=outcome == "success",
                                 skipped=outcome == "skipped", blocked_by=outcome)
        self.store.publish_turn(actor, conv_id, turn, message, "Published response.", [], {}, {})
        result = RetailTurnResult("Published response.", True, AgentType.RETAIL, turn, 0,
                                  request_id=f"{conv_id}-{turn}", support_state_error=DRAFT)
        self.traces[result.request_id] = {"client_user_id": actor, "private": DRAFT}
        return result

    def get_tool_trace(self, request_id):
        return self.traces.get(request_id)

    def get_recent_tool_traces(self, limit=20):
        return list(self.traces.values())[:limit]

    def summary(self):
        return {"budget": "diagnostic-budget"}

    def snapshot(self):
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            database = tuple(conn.iterdump())
        return (self.calls, self.tool_calls, self.reservations, database, len(self.traces))


def _provision(auth):
    for username, role, customers in (("alpha", "customer", ["a"]), ("bravo", "customer", ["b"]),
                                      ("ops", "admin", [])):
        auth.create_account(username, PASSWORD, role, customers)


def _login(client, prefix, username, *, browser=False):
    response = client.post(f"{prefix}/{'login' if browser else 'token'}",
                           json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    if browser:
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    else:
        client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
    return response


def _events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.fixture
def web_app(tmp_path, small_store, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-test-key")
    monkeypatch.setenv("LLM_MODEL", "scripted")

    def template(_language):
        path = tmp_path / "template.sqlite"
        small_store(path)
        return path

    async def factory(folder, _mode, _language, *, session_id):
        from evaluation.retail_ledger import RetailLedger
        store = small_store(folder / "retail.sqlite")

        async def close():
            pass

        return SimpleNamespace(store=store, service=OfflineService(store), close=close,
                               ledger=RetailLedger(path=folder / "ledger.sqlite", budget_cny=1, input_price_cny_per_mtok=2,
                                                   output_price_cny_per_mtok=8, run_id=f"web-{session_id}", model="fake"))

    manager = web_console.SessionManager(tmp_path / "recordings", runtime_factory=factory)
    monkeypatch.setattr(manager, "template_for", template)

    async def admit_offline_turn(session, principal, registry):
        registry.require(principal, session.id)
        return None, None

    monkeypatch.setattr(web_console, "admit_turn", admit_offline_turn)
    return web_console.create_app(manager), manager


def test_web_a_b_ownership_rejects_before_any_agent_execution(web_app, monkeypatch):
    app, manager = web_app
    base = "/api/web"
    with TestClient(app) as owner, closing(TestClient(app)) as other, closing(TestClient(app)) as anonymous:
        _provision(app.state.auth)
        _login(owner, base + "/auth", "bravo", browser=True)
        _login(other, base + "/auth", "alpha")
        created = owner.post(base + "/sessions", json={})
        assert created.status_code == 200, created.text
        session_id = created.json()["id"]
        url = f"{base}/sessions/{session_id}"
        session = manager.get(session_id)
        assert _events(owner.post(url + "/turns", json={"message": "owner-b"}))[-1]["success"]
        before = session.runtime.service.snapshot()
        log = session.log_path.read_bytes()
        diagnostics = session.diagnostic_path.read_bytes()
        blocked_run = AsyncMock(side_effect=AssertionError("Unauthorized subscription reached run_turn"))
        monkeypatch.setattr(web_console, "run_turn", blocked_run)
        for method, path, kwargs in (
            ("GET", url + "/db", {}),
            ("GET", url + "/db", {"params": {"q": ORDER_B}}),
            ("GET", url + "/snapshots", {}),
            ("GET", url + "/snapshots/1", {}),
            ("POST", url + "/turns", {"json": {"message": "confirm"}}),
            ("POST", url + "/archive", {}),
            ("GET", url + "/history", {}),
            ("GET", f"{base}/replays/recorded/{session_id}", {}),
        ):
            assert other.request(method, path, **kwargs).status_code == 404
        retired = other.delete(url)
        assert (retired.status_code, retired.json()["detail"]) == (409, "SESSION_DELETE_RETIRED")
        assert other.get(f"{base}/diagnostics/sessions/{session_id}").status_code == 403
        assert anonymous.get(f"{base}/diagnostics/sessions/{session_id}/events").status_code == 401
        assert anonymous.post(base + "/sessions", json={}).status_code == 401
        assert anonymous.post(url + "/turns", json={"message": "confirm"}).status_code == 401
        assert anonymous.get(f"{base}/replays/recorded/{session_id}").status_code == 401
        assert all(item["name"] != session_id for item in other.get(base + "/replays").json()["items"])
        assert session.runtime.service.snapshot() == before
        assert session.log_path.read_bytes() == log
        assert session.diagnostic_path.read_bytes() == diagnostics
        blocked_run.assert_not_awaited()


def test_customer_projection_rejects_foreign_orders_and_diagnostic_fields(web_app):
    app, manager = web_app
    base = "/api/web"
    with TestClient(app) as client, closing(TestClient(app)) as admin:
        _provision(app.state.auth)
        _login(client, base + "/auth", "alpha", browser=True)
        _login(admin, base + "/auth", "ops")
        session_id = client.post(base + "/sessions", json={}).json()["id"]
        url = f"{base}/sessions/{session_id}"
        session = manager.get(session_id)
        assert session.baseline("orders", ORDER_A) is None
        events = _events(client.post(url + "/turns", json={"message": "unbound"}))
        assert client.get(url + "/db").json()["business"]["orders"] == {}
        events += _events(client.post(url + "/turns", json={"message": "owner-a"}))
        snapshot = client.get(url + "/db").json()
        assert snapshot["business"]["orders"] == {ORDER_A: {"order_id": ORDER_A, "status": "pending"}}
        assert session.baseline("orders", ORDER_B) is None
        assert session.baseline("orders", ORDER_A) == snapshot["business"]["orders"][ORDER_A]
        search = client.get(url + "/db", params={"q": ORDER_B}).json()
        assert search["orders"] == []
        recording = client.get(f"{base}/replays/recorded/{session_id}")
        assert recording.status_code == 200
        raw = admin.get(f"{base}/diagnostics/sessions/{session_id}/events")
        assert raw.status_code == 200 and DRAFT in raw.text and PRIVATE_B in raw.text
        for output in (json.dumps(events), json.dumps(snapshot), recording.text):
            assert all(marker not in output for marker in
                       (ORDER_B, PRIVATE_B, DRAFT, "response_guard", "system", "blocked_by", "get_order_details"))
        assert all("message" not in event for event in events if event["type"] == "turn_start")
        assert [event["response"] for event in events if event["type"] == "turn_end"] == ["Published response."] * 2
        assert client.get(f"{base}/diagnostics/sessions/{session_id}/events").status_code == 403


def test_stale_recordings_and_unlisted_builtins_stay_private(web_app, tmp_path, monkeypatch):
    app, manager = web_app
    old = manager.root / "old"
    old.mkdir(parents=True)
    (old / "events.jsonl").write_text(DRAFT)
    builtins = tmp_path / "builtins"
    builtins.mkdir()
    (builtins / "unlisted.jsonl").write_text(DRAFT)
    monkeypatch.setattr(web_console, "BUILTIN_REPLAYS", builtins)
    with TestClient(app) as client:
        assert client.get("/api/web/replays/builtin/unlisted").status_code == 404
        _provision(app.state.auth)
        _login(client, "/api/web/auth", "alpha")
        assert client.get("/api/web/replays/recorded/old").status_code == 404
        assert client.get("/api/web/replays").json() == {"items": []}
    assert (old / "events.jsonl").read_text() == DRAFT


def test_cookie_csrf_transport_expiry_logout_and_rate_limit(web_app, monkeypatch):
    app, manager = web_app
    prefix = "/api/web/auth"
    with TestClient(app) as client:
        _provision(app.state.auth)
        creds = {"username": "alpha", "password": PASSWORD}
        assert client.post(prefix + "/login", json=creds, headers={"Origin": "https://different.invalid"}).status_code == 403
        response = _login(client, prefix, "alpha", browser=True)
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie
        token = client.cookies[COOKIE]
        assert client.get(prefix + "/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
        assert client.post("/api/web/sessions", json={}, headers={"X-CSRF-Token": "bad"}).status_code == 403
        assert not manager.sessions
        assert client.post(prefix + "/logout").status_code == 204
        client.cookies.set(COOKIE, token)
        assert client.get(prefix + "/me").status_code == 401
        _login(client, prefix, "bravo")
        with closing(app.state.auth._connect()) as conn, conn:
            conn.execute("UPDATE auth_sessions SET expires_at=0")
        assert client.get(prefix + "/me").status_code == 401
        for _ in range(8):
            assert client.post(prefix + "/token", json={"username": "unknown", "password": PASSWORD}).status_code == 401
        assert client.post(prefix + "/token", json={"username": "unknown", "password": PASSWORD}).status_code == 429
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="HTTPS"):
        AuthService.from_env()


def test_credential_revocation_stops_next_stream_event(web_app, monkeypatch):
    app, manager = web_app
    base = "/api/web"
    with TestClient(app) as client:
        _provision(app.state.auth)
        _login(client, base + "/auth", "alpha")
        session = client.post(f"{base}/sessions", json={}).json()["id"]
        url = f"{base}/sessions/{session}/turns"
        runtime = manager.get(session).runtime
        handle_turn = runtime.service.handle_turn

        async def revoke_then_handle(*args):
            assert app.state.auth.revoke_account_sessions("alpha") == 1
            return await handle_turn(*args)

        monkeypatch.setattr(runtime.service, "handle_turn", revoke_then_handle)
        response = client.post(url, json={"message": "owner-a"})
        assert response.status_code in (200, 401) and "Published response." not in response.text
        assert client.get(base + "/auth/me").status_code == 401
        assert runtime.service.calls == 1


def test_independent_api_rejects_impersonation_and_protects_administration(tmp_path, small_store, monkeypatch):
    store = small_store(tmp_path / "api.sqlite")
    service = OfflineService(store)
    reloads = []
    runtime = SimpleNamespace(store=store, service=service,
                              skill_manager=SimpleNamespace(reload=lambda: reloads.append(True)),
                              tool_manager=None)
    service.skill_library = SimpleNamespace(summary=lambda: {"skills": []})
    auth = AuthService.from_env()
    auth.initialize()
    _provision(auth)
    monkeypatch.setattr(plain_api.app.state, "auth", auth, raising=False)
    monkeypatch.setattr(plain_api, "_retail_runtime", runtime)
    with closing(TestClient(plain_api.app)) as a, closing(TestClient(plain_api.app)) as b, \
            closing(TestClient(plain_api.app)) as admin, closing(TestClient(plain_api.app)) as anonymous:
        _login(a, "/auth", "alpha")
        _login(b, "/auth", "bravo")
        _login(admin, "/auth", "ops")
        result = b.post("/chat", json={"message": "owner-b"})
        assert result.status_code == 200, result.text
        assert DRAFT not in result.text
        assert result.json()["support_state_error"] == "support_state_unavailable"
        conv_id = result.json()["conv_id"]
        request_id = result.json()["request_id"]
        actor_b = auth.authenticate(b.headers["Authorization"].split()[-1], "bearer").business_actor
        assert store.bound_user_id(actor_b, conv_id) == "b"
        before = service.snapshot()
        assert a.post("/chat", json={"message": "read", "conv_id": conv_id}).status_code == 404
        for field in ("user_id", "client_user_id", "sandbox_customer_id"):
            response = a.post("/chat", json={"message": "read", field: actor_b})
            assert response.status_code == 422
        assert anonymous.post("/chat", json={"message": "read", "conv_id": conv_id},
                              headers={"X-User-ID": actor_b}).status_code == 401
        assert anonymous.get("/health").json() == {"status": "ok"}
        for path in ("/trace/tools", f"/trace/tool/{request_id}", "/monitor", "/metrics", "/skills", "/knowledge/stats"):
            assert anonymous.get(path).status_code == 401
            assert a.get(path).status_code == 403
        for path in ("/skills/reload", "/search?query=refund"):
            assert anonymous.post(path).status_code == 401
            assert a.post(path).status_code == 403
        assert not reloads and service.snapshot() == before
        trace = admin.get(f"/trace/tool/{request_id}").json()["trace"]
        assert trace == service.traces[request_id]
        assert admin.get("/monitor").json()["budget"] == "diagnostic-budget"
        assert admin.post("/skills/reload").status_code == 200
        assert reloads == [True]
        own = a.post("/chat", json={"message": "owner-a"}, headers={"X-User-ID": actor_b}).json()
        actor_a = auth.authenticate(a.headers["Authorization"].split()[-1], "bearer").business_actor
        assert store.bound_user_id(actor_a, own["conv_id"]) == "a"
        assert a.post("/chat", json={"message": "read", "conv_id": own["conv_id"]}).status_code == 200


def test_customer_grants_prevent_lookup_and_foreign_order_side_effects(tmp_path, small_store):
    store = small_store(tmp_path / "scope.sqlite")
    service = OfflineService(store)
    actor = "account:alpha"
    conv = "server-session"
    store.set_customer_scope(actor, conv, frozenset({"a"}))
    before = service.snapshot()
    assert not store.find_user_by_email(actor, conv, "b@example.invalid")["success"]
    assert not store.find_user_by_name_zip(actor, conv, "b", "Fixture", "12345")["success"]
    assert not store.find_user_by_email("account:missing", conv, "a@example.invalid")["success"]
    assert not store.get_order_details(actor, conv, ORDER_B)["success"]
    assert service.snapshot() == before
    assert store.find_user_by_email(actor, conv, "a@example.invalid")["success"]
    assert store.get_order_details(actor, conv, ORDER_A)["success"]
    before = service.snapshot()
    assert not store.get_order_details(actor, conv, ORDER_B)["success"]
    assert not store.write_action(actor, conv, "cancel_pending_order",
                                  {"order_id": ORDER_B, "reason": "ordered by mistake"}, "")["success"]
    assert service.snapshot() == before



def test_web_new_layout_formally_publishes_safe_failure_without_replaying_it(web_app, monkeypatch):
    app, manager = web_app
    base = "/api/web"
    with TestClient(app) as client:
        _provision(app.state.auth)
        _login(client, base + "/auth", "alpha")
        created = client.post(base + "/sessions", json={})
        assert created.status_code == 200, created.text
        session_id = created.json()["id"]
        url = f"{base}/sessions/{session_id}"
        session = manager.get(session_id)
        assert session.folder == manager.root / "v1" / session.storage_id
        assert session.folder.is_dir() and not (manager.root / session_id).exists()
        original = session.runtime.service.handle_turn

        async def publish_safe_failure(*args):
            result = await original(*args)
            result.success = False
            return result

        monkeypatch.setattr(session.runtime.service, "handle_turn", publish_safe_failure)
        events = _events(client.post(url + "/turns", json={"message": "authorized history"}))
        event = events[-1]
        assert event["type"] == "turn_end" and event["success"] is False
        assert event["published_turn"]["reply"] == "Published response."
        released = client.post(url + "/release")
        assert released.status_code == 204
        assert session_id not in manager.sessions
        items = client.get(url + "/history").json()["items"]
        assert items == [event["published_turn"]]
        assert session.runtime.service.calls == 1
        assert client.post(url + "/archive").json() == {"closed": session_id}
        assert client.get(url + "/history").json()["items"] == items


def test_web_publication_same_key_conflict_keeps_original_customer_view(tmp_path, small_store):
    store = small_store(tmp_path / "publication.sqlite")
    store.initialize_web_storage("identity")
    turn = store.begin_turn("actor", "session")
    store.publish_turn("actor", "session", turn, "message", "first", [], {}, {})
    first = store.web_publication("actor", "session", turn)
    store.publish_turn("actor", "session", turn, "message", "first", [], {}, {})
    assert store.web_publication("actor", "session", turn) == first
    with pytest.raises(ValueError, match="Conflicting formal publication"):
        store.publish_turn("actor", "session", turn, "message", "replacement", [], {}, {})
    assert store.web_publication("actor", "session", turn) == first
