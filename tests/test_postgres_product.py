"""Exercise the PostgreSQL product with real Web processes and MCP stdio."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import sys
from uuid import uuid4

import pytest

from test_web_recovery_e2e import ORDER, PASSWORD, login, turn, web_process
from mcp_tools.retail_market import CN


pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not os.getenv("RETAIL_POSTGRES_TEST_ADMIN_DSN"),
    reason="requires a disposable PostgreSQL server and Linux Web subprocesses",
)


@pytest.fixture
def postgres():
    from psycopg import connect, sql
    from psycopg.conninfo import make_conninfo

    from api.postgres_init import initialize
    from api.postgres_storage import PostgresAuth
    from evaluation.harness.config import POLICY_PATH, SEED_PATH
    from mcp_tools.postgres_connection import pool_for

    if not SEED_PATH.is_file() or not POLICY_PATH.is_file():
        pytest.fail("PostgreSQL product acceptance requires the pinned seed and policy assets")
    name = "retail_task1_test_" + uuid4().hex
    admin = os.environ["RETAIL_POSTGRES_TEST_ADMIN_DSN"]
    dsn = make_conninfo(admin, dbname=name)
    with connect(admin, autocommit=True) as control:
        control.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            asyncio.run(initialize(dsn, SEED_PATH))
            asyncio.run(initialize(dsn, SEED_PATH))
            owner = json.loads(SEED_PATH.read_text(encoding="utf-8"))["orders"][ORDER]["user_id"]
            with pool_for(dsn) as pool:
                auth = PostgresAuth(pool)
                auth.create_account("postgres-a", PASSWORD, "customer", [owner])
                return_owner = json.loads(SEED_PATH.read_text(encoding="utf-8"))["orders"]["#W1341845"]["user_id"]
                auth.create_account("postgres-return", PASSWORD, "customer", [return_owner])
                auth.create_account("postgres-b", PASSWORD, "customer", ["xue_li_9219" if CN else "sofia_li_9219"])
            with connect(dsn, autocommit=True) as connection:
                connection.execute("SET search_path TO retail,public")
                yield dsn, connection
        finally:
            control.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def create_session(client):
    response = client.post("/sessions", json={"mode": "multi", "language": "zh", "profile": "lite"})
    assert response.status_code == 200, response.text
    return "/sessions/" + response.json()["id"]


def order_state(client, url):
    response = client.get(url + "/db")
    assert response.status_code == 200, response.text
    return response.json()["business"]["orders"].get(ORDER)


def test_postgres_product_shared_orders_and_restart(tmp_path, postgres):
    from api.web_console import SCENARIO_MESSAGES_ZH

    dsn, connection = postgres
    request, confirm, _ = SCENARIO_MESSAGES_ZH["cancel"]
    with web_process(tmp_path, "reader", postgres_dsn=dsn, executor=False, expected_children=0) as (reader, reader_pid):
        with closing(login(reader, "postgres-a")) as read_a, closing(login(reader, "postgres-b")) as read_b:
            a, b = create_session(read_a), create_session(read_a)
            foreign = create_session(read_b)
            assert a != b
            assert order_state(read_a, a) == order_state(read_a, b)
            item, = order_state(read_a, a)["items"]
            assert (item["name"], item["price"]) == (("办公椅", 3810.03) if CN else ("Office Chair", 544.29))
            assert item["options"]["color"] == ("红色" if CN else "red") and set(item) == {"name", "options", "price"}
            assert order_state(read_b, foreign) is None
            assert read_b.get(a + "/db").status_code == 404
            assert read_b.post(a + "/turns", json={"message": request}).status_code == 404
            assert send(read_a, a, "read-only", request).status_code == 503

            with web_process(tmp_path, "preview", postgres_dsn=dsn, expected_children=2) as (executor, first_pid):
                assert first_pid != reader_pid
                with closing(login(executor, "postgres-b")) as other:
                    assert turn(other, foreign, request)["previews"] == []
                    assert order_state(other, foreign) is None
                with closing(login(executor, "postgres-a")) as client:
                    original = turn(client, a, request)
                    [preview] = original["previews"]
                    assert preview["currency"] == ("CNY" if CN else "USD")
                    assert preview["amount_cents"] == (381003 if CN else 54429)
                    op_id = preview["op_id"]
                    inbox = {item["id"]: item for item in read_a.get("/sessions").json()["items"]}
                    summary = inbox[a.split("/")[-1]]
                    assert summary["title"] == "取消订单 " + ORDER and summary["waiting_confirmation"]
                    assert ORDER not in read_b.get("/sessions").text
                    assert read_a.get(a + "/history").json()["items"] == [original]
                    assert read_a.get(b + "/history").json()["items"] == []
                    assert read_b.get(a + "/history").status_code == 404
                    row = connection.execute(
                        "SELECT thread_id,safe_checkpoint_id FROM web_session_recovery WHERE session_id=%s",
                        (a.rsplit("/", 1)[1],),
                    ).fetchone()
                    assert row[0] and row[1]
                    assert connection.execute("SELECT pg_try_advisory_xact_lock(183320710,4)").fetchone() == (True,)

            before = connection.execute("SELECT version FROM orders WHERE order_id=%s", (ORDER,)).fetchone()[0]
            with web_process(tmp_path, "confirm", postgres_dsn=dsn) as (executor, second_pid):
                assert first_pid != second_pid != reader_pid
                with closing(login(executor, "postgres-a")) as client:
                    opened = client.post(a + "/open")
                    assert opened.status_code == 200, opened.text
                    assert opened.json()["waiting_confirmation"]
                    assert opened.json()["snapshot"]["state"]["pending_actions"][op_id]["status"] == "displayed"
                    assert client.get(a + "/history").json()["items"] == [original]
                    assert connection.execute(
                        "SELECT thread_id,safe_checkpoint_id FROM web_session_recovery WHERE session_id=%s",
                        (a.rsplit("/", 1)[1],),
                    ).fetchone() == row
                    turn(client, a, confirm)
                    turn(client, a, confirm)
            assert not any(item.get("waiting_confirmation") for item in read_a.get("/sessions").json()["items"])
            assert order_state(read_a, b)["status"] == "cancelled"
            assert order_state(read_b, foreign) is None
            assert connection.execute("SELECT op_id FROM action_operations").fetchall() == [(op_id,)]
            assert connection.execute("SELECT version FROM orders WHERE order_id=%s", (ORDER,)).fetchone() == (before + 1,)


def test_postgres_write_rollback_unknown_and_stale_preview(tmp_path, postgres):
    from api.web_console import SCENARIO_MESSAGES_ZH

    dsn, connection = postgres
    request, confirm, _ = SCENARIO_MESSAGES_ZH["cancel"]
    withdraw = f"\u8bf7\u64a4\u56de\u521a\u624d\u7684\u7533\u8bf7\uff0c\u4e0d\u8981\u53d6\u6d88\u8ba2\u5355 {ORDER}\u3002"
    previews = []
    for _ in range(4):
        with web_process(tmp_path, "preview", postgres_dsn=dsn) as (base, _pid), closing(login(base, "postgres-a")) as client:
            url = create_session(client)
            original = turn(client, url, request)
            [preview] = original["previews"]
            previews.append((url, preview["op_id"]))
    (withdrawn, withdrawn_op), (interrupted, interrupted_op), (valid, valid_op), (stale, stale_op) = previews
    assert len({op for _, op in previews}) == 4
    before = connection.execute("SELECT version,status FROM orders WHERE order_id=%s", (ORDER,)).fetchone()
    with web_process(tmp_path, "withdraw", postgres_dsn=dsn) as (base, _pid), closing(login(base, "postgres-a")) as client:
        turn(client, withdrawn, withdraw)
    assert connection.execute("SELECT status FROM pending_actions WHERE op_id=%s", (withdrawn_op,)).fetchone() == ("cancelled",)
    assert connection.execute("SELECT count(*) FROM action_operations").fetchone() == (0,)

    connection.execute("""
        CREATE FUNCTION reject_cancel_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.event_type='cancel_executed' THEN RAISE EXCEPTION 'injected rollback'; END IF;
            RETURN NEW;
        END
        $$;
        CREATE TRIGGER cancel_fault BEFORE INSERT ON retail_events
            FOR EACH ROW EXECUTE FUNCTION reject_cancel_event();
    """)
    with web_process(tmp_path, "confirm", postgres_dsn=dsn) as (base, _pid), closing(login(base, "postgres-a")) as client:
        turn(client, interrupted, confirm, review=True)
    assert connection.execute("SELECT version,status FROM orders WHERE order_id=%s", (ORDER,)).fetchone() == before
    assert connection.execute("SELECT status FROM pending_actions WHERE op_id=%s", (interrupted_op,)).fetchone() == ("displayed",)
    assert connection.execute("SELECT count(*) FROM action_operations").fetchone() == (0,)
    assert connection.execute("SELECT count(*) FROM retail_events WHERE event_type='cancel_executed'").fetchone() == (0,)
    connection.execute("DROP TRIGGER cancel_fault ON retail_events")

    with web_process(tmp_path, "confirm", postgres_dsn=dsn) as (base, pid), \
            web_process(tmp_path, "confirm", postgres_dsn=dsn) as (other, pid2), \
            closing(login(base, "postgres-a")) as client, closing(login(other, "postgres-a")) as peer:
        assert pid != pid2
        blocked = client.post(interrupted + "/turns", headers={"Idempotency-Key": uuid4().hex}, json={"message": confirm})
        assert (blocked.status_code, blocked.json()["detail"]) == (409, "SESSION_REVIEW_REQUIRED")
        rooms = {"/sessions/" + item["id"]: item for item in client.get("/sessions").json()["items"]}
        assert not rooms[interrupted]["waiting_confirmation"] and not rooms[withdrawn]["waiting_confirmation"]
        assert rooms[valid]["waiting_confirmation"] and rooms[stale]["waiting_confirmation"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            confirmations = [workers.submit(turn, client, valid, confirm), workers.submit(turn, peer, stale, confirm)]
            for confirmation in confirmations:
                confirmation.result()
        assert not any(room["waiting_confirmation"] for room in client.get("/sessions").json()["items"])
    [(winner,)] = connection.execute("SELECT op_id FROM action_operations").fetchall()
    assert winner in {valid_op, stale_op}
    assert connection.execute("SELECT op_id FROM retail_events WHERE event_type='cancel_executed'").fetchall() == [(winner,)]
    loser = stale_op if winner == valid_op else valid_op
    assert connection.execute("SELECT status FROM pending_actions WHERE op_id=%s", (loser,)).fetchone() != ("consumed",)
    assert connection.execute("SELECT version,status FROM orders WHERE order_id=%s", (ORDER,)).fetchone() == (before[0] + 1, "cancelled")


def test_postgres_recovery_rejects_mismatched_durable_evidence(tmp_path, postgres):
    from api.web_console import SCENARIO_MESSAGES_ZH

    dsn, connection = postgres
    request, confirm, _ = SCENARIO_MESSAGES_ZH["cancel"]
    with web_process(tmp_path, "hot-switch", postgres_dsn=dsn) as (base, _), closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        session_id = url.rsplit("/", 1)[1]
        publication = turn(client, url, request)
        [preview] = publication["previews"]
        op_id = preview["op_id"]
        assert client.post(url + "/open").status_code == 200

        def reject_while_changed(table, column, value, session_column="session_id", key=session_id):
            # Table and column names below are fixed test cases. Change one durable
            # field at a time and leave the session eligible for the next check.
            from psycopg import sql

            predicate = sql.SQL(" WHERE {}=%s").format(sql.Identifier(session_column))
            select = sql.SQL("SELECT {} FROM {}").format(sql.Identifier(column), sql.Identifier(table))
            update = sql.SQL("UPDATE {} SET {}=%s").format(sql.Identifier(table), sql.Identifier(column))
            previous = connection.execute(select + predicate, (key,)).fetchone()[0]
            try:
                assert connection.execute(update + predicate, (value, key)).rowcount == 1
                for path, body in (("/open", None), ("/turns", {"message": confirm})):
                    response = client.post(url + path, json=body, headers={"Idempotency-Key": uuid4().hex})
                    assert (response.status_code, response.json()["detail"]) == (409, "SESSION_REVIEW_REQUIRED")
            finally:
                connection.execute(update + predicate, (previous, key))
            assert connection.execute("SELECT count(*) FROM action_operations").fetchone() == (0,)
            assert connection.execute("SELECT attempt_seq FROM web_session_recovery WHERE session_id=%s",
                                      (session_id,)).fetchone() == (1,)

        changed_reply = dict(publication, reply=publication["reply"] + " [mismatched]")
        reject_while_changed("web_published_turns", "payload", json.dumps(changed_reply))
        reject_while_changed("web_published_turns", "manifest", "{}")
        reject_while_changed("web_published_turns", "payload",
                             json.dumps(dict(publication, operation_states=["unknown"])))
        reject_while_changed("web_business_turns", "request_id", "another-request")
        reject_while_changed("pending_actions", "args_json", "{}", "op_id", op_id)
        reject_while_changed("web_session_recovery", "safe_evidence_digest", "0" * 64)
        [dispatch] = connection.execute(
            "SELECT dispatch_id FROM web_dispatches WHERE session_id=%s ORDER BY dispatch_seq LIMIT 1",
            (session_id,),
        ).fetchone()
        reject_while_changed("web_dispatches", "status", "unknown", "dispatch_id", dispatch)
        assert client.post(url + "/open").status_code == 200
        turn(client, url, confirm)
        assert connection.execute("SELECT op_id FROM action_operations").fetchall() == [(op_id,)]


def send(client, url, key, message="hello"):
    return client.post(url + "/turns", json={"message": message}, headers={"Idempotency-Key": key})


def test_two_executors(tmp_path, postgres):
    import time
    from api.postgres_storage import PostgresAuth
    from mcp_tools.postgres_connection import pool_for

    dsn, db = postgres
    with web_process(tmp_path, "barrier", postgres_dsn=dsn, expected_children=2) as (one, pid1), \
            web_process(tmp_path, "barrier", postgres_dsn=dsn, expected_children=2) as (two, pid2):
        assert pid1 != pid2
        names = ["postgres-a", "postgres-b"]
        with pool_for(dsn) as pool:
            auth = PostgresAuth(pool)
            for i, (customer,) in enumerate(db.execute(
                    "SELECT user_id FROM users EXCEPT SELECT customer_id FROM auth_customer_grants LIMIT 18")):
                names.append(f"user-{i}")
                auth.create_account(names[-1], PASSWORD, "customer", [customer])
        sessions = []
        for name in names:
            with closing(login(one, name)) as client:
                pair = [create_session(client), create_session(client)]
                assert {"/sessions/" + row["id"] for row in client.get("/sessions").json()["items"]} == set(pair)
                if sessions:
                    assert client.get(sessions[-1] + "/history").status_code == 404
                sessions.extend(pair)
        assert len(set(sessions)) == 40
        assert db.execute("SELECT count(DISTINCT thread_id) FROM web_session_recovery").fetchone() == (40,)
        assert db.execute("SELECT count(DISTINCT retail_user_id) FROM sessions").fetchone() == (20,)
        a, b, c, d, e = sessions[:5]
        with closing(login(one, names[0])) as x, closing(login(two, names[0])) as y, \
                closing(login(one, names[1])) as z, closing(login(two, names[1])) as w, \
                closing(login(two, names[2])) as other, ThreadPoolExecutor(24) as pool:
            assert x.post(a + "/turns", json={"message":"hello"}).status_code == 400
            futures = [pool.submit(send, x, a, "same")]
            try:
                for _ in range(300):
                    if db.execute("SELECT count(*) FROM web_runs").fetchone()[0]:
                        break
                    time.sleep(.05)
                futures.extend(pool.submit(send, y if i % 2 else x, a, "same") for i in range(19))
                futures.append(pool.submit(send, y, b, "parallel"))
                for _ in range(300):
                    if db.execute("SELECT count(*) FROM web_runs").fetchone()[0] == 2:
                        break
                    time.sleep(.05)
                extra = create_session(x)
                assert send(y, extra, "account-limit").status_code == 429
                futures.extend(pool.submit(send, client, url, "parallel") for client, url in [(z, c), (w, d)])
                for _ in range(1000):
                    if len(list(tmp_path.glob("model-*"))) == 4:
                        break
                    time.sleep(.05)
                assert {int(f.read_text()) for f in tmp_path.glob("model-*")} == {pid1, pid2}
                assert db.execute("SELECT count(*) FROM web_runs WHERE status='running'").fetchone() == (4,)
                assert send(y, a, "different").status_code == 409
                assert send(x, a, "same", "different").json()["detail"] == "IDEMPOTENCY_CONFLICT"
                assert send(other, e, "retry").status_code == 429
                assert db.execute("SELECT count(*) FROM retail_budget.reservations").fetchone() == (4,)
                assert send(z, a, "same").status_code == 404
            finally:
                (tmp_path / "resume").touch()
            responses = [f.result() for f in futures]
            assert all(r.status_code == 200 for r in responses)
            ids = {r.headers["X-Run-Id"] for r in responses[:20]}
            assert len(ids) == 1
            assert len([r for r in responses[:20] if "text/event-stream" in r.headers["content-type"]]) == 1
            assert db.execute("""SELECT count(*) FROM retail_budget.reservations b
                JOIN web_runs r USING(attempt_id) WHERE b.session_id<>r.session_id""").fetchone() == (0,)
            path = a + "/runs/" + ids.pop()
            assert z.get(path).status_code == 404
            result = y.get(path).json()
            assert result["status"] == "completed"
            assert result["published_turn"] == x.get(a + "/history").json()["items"][0]
            assert send(y, a, "same").json() == result
            calls = sum(len(f.read_text().splitlines()) for f in tmp_path.glob("model-*"))
            assert db.execute("SELECT count(*) FROM retail_budget.reservations").fetchone() == (calls,)
            assert db.execute("SELECT count(*) FROM web_business_turns").fetchone() == (4,)
            print("barrier", pid1, pid2, "calls", calls)
    with web_process(tmp_path, "restart", postgres_dsn=dsn) as (base, _), \
            closing(login(base, names[0])) as client, closing(login(base, names[2])) as other:
        assert client.get(path).json() == result
        assert send(other, e, "retry").status_code == 200
        assert db.execute("SELECT count(*) FROM web_runs").fetchone() == (5,)


def test_postgres_return(tmp_path, postgres):
    from api.web_console import SCENARIO_MESSAGES_ZH

    dsn, db = postgres
    first, payment, confirm = SCENARIO_MESSAGES_ZH["return"]
    with web_process(tmp_path, "return-preview", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-b")) as client:
        url = create_session(client)
        [preview] = turn(client, url, first + payment)["previews"]
    with web_process(tmp_path, "return-confirm", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-b")) as client:
        turn(client, url, confirm)
        assert db.execute("SELECT op_id FROM retail_events WHERE event_type='return_requested'").fetchall() == [
            (preview["op_id"],)]
        assert db.execute("SELECT status FROM orders WHERE order_id='#W4689314'").fetchone() == ("return requested",)


@pytest.mark.parametrize("phase", ["model-timeout", "missing-mcp-result"])
def test_uncertain_run(tmp_path, postgres, phase):
    from api.web_console import SCENARIO_MESSAGES_ZH

    dsn, db = postgres
    request, confirm, _ = SCENARIO_MESSAGES_ZH["cancel"]
    with web_process(tmp_path, "preview", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        [preview] = turn(client, url, request)["previews"]
    with web_process(tmp_path, phase, postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        response = send(client, url, "fault", confirm)
        rid = response.headers["X-Run-Id"]
    count = db.execute("SELECT count(*) FROM retail_budget.requests").fetchone()
    with web_process(tmp_path, "restart", postgres_dsn=dsn, expected_children=0) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        original = send(client, url, "fault", confirm).json()
        assert original["run_id"] == rid and original["status"] == "review_required"
        assert send(client, url, "new", confirm).status_code == 409
        assert db.execute("SELECT count(*) FROM retail_budget.requests").fetchone() == count
        ops = db.execute("SELECT op_id FROM action_operations").fetchall()
        if phase == "model-timeout":
            assert not ops
            assert db.execute("SELECT count(*) FROM retail_budget.requests WHERE status='reserved'").fetchone() == (1,)
        else:
            assert ops == [(preview["op_id"],)]


def test_crash_before_start(tmp_path, postgres):
    import httpx

    dsn, db = postgres
    with web_process(tmp_path, "crash", postgres_dsn=dsn, expected_children=0) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        with pytest.raises(httpx.TransportError):
            send(client, url, "crash")
    [(rid,)] = db.execute("SELECT run_id FROM web_runs").fetchall()
    with web_process(tmp_path, "restart", postgres_dsn=dsn, expected_children=0) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        assert send(client, url, "crash").json() == {"run_id": rid, "status": "review_required"}
        assert send(client, url, "different").json()["detail"] == "SESSION_REVIEW_REQUIRED"
        assert db.execute("SELECT recovery_state FROM web_session_recovery").fetchone() == ("dirty",)
        assert db.execute("SELECT count(*) FROM retail_budget.requests").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM web_runs WHERE status='running'").fetchone() == (0,)


def test_disconnect_during_run(tmp_path, postgres):
    import time

    dsn, db = postgres
    with web_process(tmp_path, "barrier", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        with client.stream("POST", url + "/turns", headers={"Idempotency-Key": "disconnect"},
                           json={"message": "hello"}) as response:
            path = url + "/runs/" + response.headers["X-Run-Id"]
        assert client.get(path).json()["status"] == "running"
        (tmp_path / "resume").touch()
        for _ in range(300):
            result = client.get(path).json()
            if result["status"] != "running":
                break
            time.sleep(.1)
        assert result["status"] == "completed"
        assert send(client, url, "disconnect").json() == result
        assert db.execute("SELECT count(*) FROM web_business_turns").fetchone() == (1,)
        db.execute("UPDATE auth_sessions SET revoked=1")
        assert client.get(path).status_code == 401
        assert send(client, url, "disconnect").status_code == 401


def test_refund_followup_after_cancel(tmp_path, postgres):
    from api.web_console import SCENARIO_MESSAGES_ZH

    dsn, db = postgres
    ask, confirm, followup = SCENARIO_MESSAGES_ZH["cancel"]
    with web_process(tmp_path, "refund-followup", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        [preview] = turn(client, url, ask)["previews"]
        turn(client, url, confirm)
        reply = turn(client, url, f"{ORDER} 退款呢？" if CN else followup)
        if CN:
            assert "3810.03 CNY" in reply["reply"] and "PayPal" in reply["reply"]
        assert reply["business_turn"] == 3 and not reply["previews"]
        assert client.get(url + "/history").json()["items"][-1] == reply
        assert db.execute("SELECT op_id FROM action_operations").fetchall() == [(preview["op_id"],)]
        assert db.execute("SELECT count(*) FROM web_runs WHERE status='completed'").fetchone() == (3,)


def test_stream_two_instances(tmp_path, postgres):
    import time
    from agents.public_pairing import TIPS

    dsn, db = postgres
    question = "Wireless Earbuds 蓝牙连接失败怎么办？"

    def consume(client, url):
        start = time.monotonic()
        with client.stream("POST", url + "/turns", json={"message": question},
                           headers={"Idempotency-Key": "stream"}) as response:
            rid = response.headers["X-Run-Id"]
            parts = []
            for line in response.iter_lines():
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    if event["type"] == "text_delta":
                        assert event["run_id"] == rid and url.endswith(event["session_id"])
                        assert event["turn"] == 1
                        if not parts:
                            first = time.monotonic() - start
                        parts.append(event)
            assert event["type"] == "turn_end", event
            assert "".join(p["text"] for p in parts) == "\n".join(TIPS) == event["published_turn"]["reply"]
            assert [e["seq"] for e in parts] == sorted({e["seq"] for e in parts})
            print("stream seconds", first, time.monotonic() - start)
            return rid, event["published_turn"]

    with web_process(tmp_path, "stream", postgres_dsn=dsn) as (one, _), \
            web_process(tmp_path, "stream", postgres_dsn=dsn) as (two, _), \
            closing(login(one, "postgres-a")) as x, closing(login(two, "postgres-a")) as y, \
            closing(login(two, "postgres-b")) as other, ThreadPoolExecutor(2) as pool:
        a, b = create_session(x), create_session(y)
        futures = [pool.submit(consume, x, a), pool.submit(consume, y, b)]
        try:
            for _ in range(200):
                if len(list(tmp_path.glob("stream-*"))) == 2:
                    break
                time.sleep(.05)
            assert len(list(tmp_path.glob("stream-*"))) == 2
            assert db.execute("SELECT count(*) FROM web_runs WHERE status='running'").fetchone() == (2,)
        finally:
            (tmp_path / "resume").touch()
        (rid, publication), _ = [f.result() for f in futures]
        assert other.get(a + "/runs/" + rid).status_code == 404
        assert send(y, a, "stream", question).headers["X-Run-Id"] == rid
        assert y.get(a + "/history").json()["items"] == [publication]
        assert db.execute("SELECT count(*) FROM retail_budget.requests WHERE stage='public_pairing' "
                          "AND output_tokens=42").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM retail_budget.reservations JOIN retail_budget.requests "
                          "USING(request_id) WHERE stage='public_pairing'").fetchone() == (2,)
        assert sum(len(f.read_text().splitlines()) for f in tmp_path.glob("stream-*")) == 2


@pytest.mark.parametrize("phase", ["early", "partial", "missing"])
def test_stream_unknown(tmp_path, postgres, phase):
    dsn, db = postgres
    question = "Wireless Earbuds 如何重新配对？"
    with web_process(tmp_path, phase, postgres_dsn=dsn) as (base, _), closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        response = send(client, url, "unknown", question)
        assert "turn_error" in response.text
        assert ("text_delta" in response.text) == (phase != "early")
        assert send(client, url, "unknown", question).json() == {
            "run_id": response.headers["X-Run-Id"], "status": "review_required"}
        assert db.execute("SELECT count(*) FROM retail_budget.requests JOIN retail_budget.reservations "
                          "USING(request_id) WHERE stage='public_pairing' AND status='reserved'").fetchone() == (1,)
        assert next(tmp_path.glob("stream-*")).read_text().splitlines() == ["sent"]
        assert db.execute("SELECT count(*) FROM web_business_turns").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM web_published_turns").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM retail_support_state").fetchone() == (0,)


def test_stream_disconnect(tmp_path, postgres):
    import time
    dsn, db = postgres
    question = "Wireless Earbuds 如何重新配对？"
    with web_process(tmp_path, "stream", postgres_dsn=dsn) as (base, _), closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        with client.stream("POST", url + "/turns", headers={"Idempotency-Key": "drop"},
                           json={"message": question}) as response:
            path = url + "/runs/" + response.headers["X-Run-Id"]
            assert any("text_delta" in line for line in response.iter_lines())
        assert client.get(path).json()["status"] == "running"
        (tmp_path / "resume").touch()
        for _ in range(150):
            result = client.get(path).json()
            if result["status"] != "running":
                break
            time.sleep(.1)
        assert result["status"] == "completed"
        assert send(client, url, "drop", question).json() == result
        assert next(tmp_path.glob("stream-*")).read_text().splitlines() == ["sent"]
        assert client.get(url + "/history").json()["items"] == [result["published_turn"]]


def test_public_support_restart(tmp_path, postgres):
    from agents.public_pairing import TIPS

    dsn, db = postgres

    def record():
        row = db.execute("SELECT payload_json FROM retail_support_state WHERE conv_id=%s",
                         (url.split("/")[-1],)).fetchone()
        return json.loads(row[0])

    with web_process(tmp_path, "support-public", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        url = create_session(client)
        result = send(client, url, "pair", "Wireless Earbuds 蓝牙连接失败怎么办？")
        assert "text_delta" in result.text
        history = client.get(url + "/history").json()["items"]
        assert history[0]["reply"] == "\n".join(TIPS)
        saved = record()
        assert len(saved["suggestions"]) == 3 and not saved["taken_steps"]
        assert not saved["retrieved_evidence"]
    with web_process(tmp_path, "support-public", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-a")) as client:
        assert client.post(url + "/open").status_code == 200
        assert record() == saved
        turn(client, url, "都试过了，还是连不上。")
        after = record()
        assert after["feedback"][-1]["kind"] == "unresolved"
        assert {step["step_id"] for step in after["taken_steps"]} == {"PAIR-01", "PAIR-02", "PAIR-03"}


@pytest.mark.skipif(not CN, reason="requires independent cn-v1 synthetic seed")
@pytest.mark.parametrize("index", [1, 2])
def test_cn_exchange(tmp_path, postgres, index):
    dsn, db = postgres
    oid = f"#W980000{index}"
    request = f"请给订单 {oid} 办理换货，换成模拟组合 " + ("A" if index == 1 else "B")
    with web_process(tmp_path, f"exchange-preview{index}", postgres_dsn=dsn) as (base, _):
        with closing(login(base, "postgres-b")) as client:
            url = create_session(client)
            preview, = turn(client, url, request)["previews"]
            assert preview["currency"] == "CNY" and "美元" not in preview["display_text"]
    with web_process(tmp_path, f"exchange-confirm{index}", postgres_dsn=dsn) as (base, _):
        with closing(login(base, "postgres-b")) as client:
            turn(client, url, "确认按上述详情换货。")
            order = json.loads(db.execute("SELECT payload FROM orders WHERE order_id=%s", (oid,)).fetchone()[0])
            assert order["exchange_price_difference"] == (30 if index == 1 else -20)


@pytest.mark.skipif(not CN or not os.getenv("RETAIL_CN_FULL_TEST"), reason="requires cn-v1 Full resources")
def test_cn_full_case(tmp_path, postgres):
    dsn, db = postgres
    with web_process(tmp_path, "cn-demo", profile="full", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-b")) as client:
        session = client.post("/sessions", json={"mode": "multi", "language": "zh", "profile": "full"})
        assert session.status_code == 200, session.text
        url = "/sessions/" + session.json()["id"]

        def case():
            row = db.execute("SELECT payload_json FROM retail_support_state WHERE conv_id=%s",
                             (url.split("/")[-1],)).fetchone()
            return json.loads(row[0])["model_case"]

        stream = send(client, url, "pair", "请问我的 AirPods 4 蓝牙连不上怎么办？")
        assert "text_delta" in stream.text, stream.text[-500:]
        assert len(case()["suggested"]) == 2 and not case()["taken"]
        turn(client, url, "都试过了，还是连不上。")
        assert len(case()["taken"]) == 2 and len(case()["suggested"]) == 3
        assert case()["feedback"] == "unresolved"
        preview, = turn(client, url, "请退回订单 #W9800000 中的 AirPods 4，退回原信用卡。")["previews"]
        assert preview["currency"] == "CNY" and preview["amount_cents"] == 89900
        assert (tmp_path / "technical-context").exists()
        turn(client, url, "确认按已展示的详情提交退货。")
        assert db.execute("SELECT status FROM orders WHERE order_id='#W9800000'").fetchone()[0] == "return requested"
        saved = case()
    with web_process(tmp_path, "cn-demo", profile="full", postgres_dsn=dsn) as (base, _), \
            closing(login(base, "postgres-b")) as client:
        assert client.post(url + "/open").status_code == 200
        assert case() == saved and len(client.get(url + "/history").json()["items"]) == 4


@pytest.mark.parametrize("cancel", [True, False])
@pytest.mark.parametrize("variant", [False, True])
def test_business_followup_postgres(tmp_path, postgres, cancel, variant):
    from test_web_recovery_e2e import FOLLOW_CANCEL, FOLLOW_RETURN

    dsn, db = postgres
    account = "postgres-a" if cancel else "postgres-return"
    phase = "follow-cancel" if cancel else "follow-return"
    oid = ORDER if cancel else "#W1341845"
    confirm = "确认取消订单 #W8770097。" if cancel else "确认提交订单 #W1341845 的灯泡退货申请，退回原卡。"
    message = "刚才的取消还要再执行一次吗？请查最终状态和退款情况。" if cancel else "请查申请状态，钱到账了吗？"
    if variant:
        message = "刚才取消成功了吗？退款到账了吗？" if cancel else "退货申请状态如何？钱到账了吗？"
    with web_process(tmp_path, phase, postgres_dsn=dsn) as (base, _), closing(login(base, account)) as client:
        url = create_session(client)
        first = turn(client, url, FOLLOW_CANCEL if cancel else FOLLOW_RETURN)
        assert len(first["previews"]) == 1, first["reply"]
        turn(client, url, confirm)
        result = turn(client, url, message)
        reply = result["reply"]
        assert not result["previews"] and oid in reply, reply
        assert "无法确认退款是否已实际入账" in reply
        status, = db.execute("SELECT status FROM orders WHERE order_id=%s", (oid,)).fetchone()
        if cancel:
            assert status == "cancelled" and "已取消" in reply
            assert ("无需再次" in reply) == (not variant)
            assert ("3810.03 CNY" if CN else "544.29 USD") in reply and "PayPal" in reply
            amount = "30元" if CN else "30美元"
            correction = turn(client, url, f"{oid} 退款金额是{amount}，请查退款记录。")
            assert "并非 30.00" in correction["reply"], correction
            for question in ("退款呢？", "钱退回来了吗？", "刚才那笔退款怎么样了？", "退款退到哪里了？",
                             "#W8770097 退款呢？"):
                assert oid in turn(client, url, question)["reply"]
            assert oid not in turn(client, url, "#W1341845 和 #W8770097 的退款状态？")["reply"]
            assert "PayPal" not in turn(client, url, "#W1341845 退款呢？")["reply"]
        else:
            assert status == "return requested" and "已申请退货" in reply and "未查到" in reply
        assert db.execute("SELECT count(*) FROM action_operations").fetchone() == (1,)
