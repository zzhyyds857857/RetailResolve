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
    from api import web_core
    monkeypatch.setattr(web_core, "asset_paths", lambda: (seed, policy))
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

    from api import web_core
    monkeypatch.setattr(web_core, "admit_turn", admit_offline_turn)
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
        from api import web_core
        monkeypatch.setattr(web_core, "run_turn", blocked_run)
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
    from api import web_core
    monkeypatch.setattr(web_core, "BUILTIN_REPLAYS", builtins)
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


def test_project_customer_order_whitelist_and_payment_masking():
    from api.web_security import project_customer_order

    user_payments = {
        "credit_card_3951670": {"source": "credit_card", "brand": "visa", "last_four": "6791"},
        "paypal_8194385": {"source": "paypal"},
        "gift_card_6486968": {"source": "gift_card", "balance": 490.0},
    }
    payload = {
        "order_id": "#W8855135",
        "user_id": "xue_li_9219",
        "status": "cancelled",
        "secret_debug": "internal-only",
        "fulfillments": [{"tracking_id": ["TRK-PRIVATE"]}],
        "address": {
            "country": "中国",
            "state": "上海市",
            "city": "上海市",
            "address1": "世纪大道100号",
            "address2": "801室",
            "zip": "200120",
            "internal_note": "do-not-expose",
        },
        "items": [
            {"name": "空气净化器", "price": 3529.33, "item_id": "4035304400",
             "options": {"color": "白色", "internal_sku": "SKU-999"}},
            {"name": "瑜伽垫", "price": 660.66, "item_id": "2733768059",
             "options": {"material": "TPE"}},
        ],
        "payment_history": [
            {"transaction_type": "payment", "amount": 4189.99, "currency": "CNY",
             "payment_method_id": "credit_card_3951670"},
            {"transaction_type": "refund", "amount": 4189.99, "currency": "CNY",
             "payment_method_id": "gift_card_6486968"},
            {"transaction_type": "payment", "amount": 100.0, "currency": "CNY",
             "payment_method_id": "paypal_8194385"},
        ],
    }
    projected = project_customer_order({"order_id": "#W8855135", "status": "cancelled"}, payload, user_payments, "CNY")
    assert projected["order_id"] == "#W8855135"
    assert projected["status"] == "cancelled"
    assert projected["currency"] == "CNY"
    assert projected["total"] == 4189.99
    assert [set(item) for item in projected["items"]] == [{"name", "price", "options"}] * 2
    assert projected["items"][0]["options"] == {"color": "白色"}
    assert projected["address"] == {
        "country": "中国", "state": "上海市", "city": "上海市",
        "address1": "世纪大道100号", "address2": "801室", "zip": "200120",
    }
    assert projected["payments"] == [
        {"transaction_type": "payment", "amount": 4189.99, "currency": "CNY", "method_label": "Visa · 尾号 6791"},
        {"transaction_type": "refund", "amount": 4189.99, "currency": "CNY", "method_label": "礼品卡"},
        {"transaction_type": "payment", "amount": 100.0, "currency": "CNY", "method_label": "PayPal"},
    ]
    serialized = json.dumps(projected, ensure_ascii=False)
    for forbidden in ("credit_card_3951670", "gift_card_6486968", "paypal_8194385",
                      "490", "xue_li_9219", "internal-only", "TRK-PRIVATE", "do-not-expose", "SKU-999"):
        assert forbidden not in serialized

    returned = project_customer_order(
        {"order_id": "#W9800000", "status": "return requested"},
        {"status": "return requested", "items": [{"name": "无线耳机", "price": 899, "options": {}}],
         "return_items": ["9800000200"], "return_payment_method_id": "credit_card_3951670"},
        user_payments, "CNY",
    )
    assert returned["return_summary"] == {"item_count": 1, "method_label": "Visa · 尾号 6791"}


def test_project_event_maps_stages_without_leaking_diagnostics_or_drafts():
    from api.web_security import project_event

    stage = project_event({
        "type": "point", "seq": 5, "turn": 1, "ts": 100.0,
        "kind": "stage", "name": "searching_knowledge", "data": {"secret": DRAFT},
    })
    assert stage == {"type": "stage", "seq": 5, "turn": 1, "ts": 100.0, "stage": "searching_knowledge"}
    assert project_event({
        "type": "point", "seq": 6, "turn": 1, "ts": 101.0,
        "kind": "stage", "name": "unknown_stage",
    }) is None
    guard = project_event({
        "type": "point", "seq": 7, "turn": 1, "ts": 102.0,
        "kind": "guard", "name": "response_guard", "data": {"draft": DRAFT, "record": {"secret": PRIVATE_B}},
    })
    assert guard == {"type": "stage", "seq": 7, "turn": 1, "ts": 102.0, "stage": "verifying_reply"}
    revision = project_event({
        "type": "point", "seq": 8, "turn": 1, "ts": 103.0,
        "kind": "revision", "name": "billing", "data": {"draft": DRAFT, "feedback": PRIVATE_B},
    })
    assert revision == {"type": "stage", "seq": 8, "turn": 1, "ts": 103.0, "stage": "verifying_reply"}
    assert project_event({
        "type": "point", "seq": 9, "turn": 1, "ts": 104.0,
        "kind": "tool", "name": "get_order_details", "data": {"order_id": ORDER_B},
    }) is None


def test_knowledge_endpoint_requires_auth_and_returns_readonly_rr_cn_k2(web_app):
    app, _ = web_app
    with TestClient(app) as client, closing(TestClient(app)) as anonymous:
        _provision(app.state.auth)
        assert anonymous.get("/api/web/knowledge").status_code == 401
        _login(client, "/api/web/auth", "alpha", browser=True)
        res = client.get("/api/web/knowledge")
        assert res.status_code == 200
        assert res.headers.get("cache-control") == "no-store"
        body = res.json()
        assert body["corpus_id"] == "RR-CN-K2"
        assert body["total"] == 192 and len(body["items"]) == 192
        assert len(body["models"]) == 6
        assert sum(item["evidence_id"].startswith("RRCN.K1.") for item in body["items"]) == 66
        assert sum(item["evidence_id"].startswith("RRCN.K2.") for item in body["items"]) == 126
        assert client.post("/api/web/knowledge", json={}).status_code == 405
