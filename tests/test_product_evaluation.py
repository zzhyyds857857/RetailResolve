import asyncio
import multiprocessing as mp
import os
import httpx
from evaluation.harness import product_eval as runner, product_retest as rt
from evaluation.harness.product_budget import LIMITS, RETEST
from evaluation.harness.product_fixture import Frames
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys

import pytest

from evaluation.harness.product_budget import Batch, INPUT_CAP, MODEL, Stop, client
from evaluation.harness.product_fixture import Fixture
from evaluation.retail_ledger import RetailLedger


def request(batch, root, wire, sid="one", stream=False, output=None, extra=None):
    ledger = RetailLedger(root / (sid+".sqlite"), 2.5, 2, 8, model=MODEL,
                          settlement_policy="deepseek_flash_cache_20261024")

    async def run():
        sdk = client(batch, ledger, sid, wire)
        kwargs = dict(model=MODEL, max_tokens=128, messages=[dict(role="user", content="AirPods 4 配对")])
        if extra:
            kwargs["extra_body"] = extra
        try:
            if stream:
                return await sdk.for_stage("public_pairing").messages.stream_text(output.append, **kwargs)
            return await sdk.for_stage("intent").messages.create(**kwargs)
        finally:
            await sdk.aclose()

    return asyncio.run(run())


def test_shared_sessions_and_cache(tmp_path):
    b = Batch.start(tmp_path/"journal", "offline", requests=2)
    wire, output = Fixture(), []
    request(b, tmp_path, wire)
    request(Batch(b.path), tmp_path, wire, "two", True, output)
    assert len(output) == 2
    with b.locked() as (_, _, events):
        assert [r["stage"] for r in events[::2]] == ["intent", "public_pairing"]
        assert [r["paid"] for r in events[1::2]] == [32*200+12*4+4*800]*2
        assert all(r["local"] in (r["paid"], r["paid"]//2) for r in events[1::2])
    with pytest.raises(Stop):
        request(b, tmp_path, wire, "three")
    assert len(wire.calls) == 2


@pytest.mark.parametrize("cap", ["batch", "session"])
def test_refused_before_transport(tmp_path, cap):
    b = Batch.start(tmp_path/"journal", "offline", **{cap: 100})
    wire = Fixture()
    with pytest.raises(Stop):
        request(b, tmp_path, wire)
    assert not wire.calls


@pytest.mark.parametrize("fault,stream", [
    ("early", True), ("early", False), ("partial", True), ("drop", True),
    ("missing", False), ("cache", False), ("over", False),
])
def test_unknown_never_replays(tmp_path, fault, stream):
    b = Batch.start(tmp_path/"journal", "offline")
    wire, output = Fixture(fault), []
    with pytest.raises(Stop):
        request(b, tmp_path, wire, stream=stream, output=output)
    assert len(wire.calls) == 1
    if fault == "partial":
        assert len(output) == 1
    subprocess.run([sys.executable, "-B", "-c", """
import sys
from evaluation.harness.product_budget import Batch, Stop
try:
    Batch(sys.argv[1]).check()
except Stop:
    sys.exit(0)
sys.exit(1)
""", str(b.path)], check=True)
    with pytest.raises(Stop):
        request(Batch(b.path), tmp_path, wire, "two")
    assert len(wire.calls) == 1
    assert '"settled"' not in b.path.read_text()
    assert wire.calls[0] in b.path.read_text()


def test_concurrent_admission(tmp_path):
    b = Batch.start(tmp_path/"journal", "offline")
    wire = Fixture()

    from threading import Event
    entered, release = Event(), Event()

    async def blocked(ticket, req):
        entered.set()
        assert release.wait(15)
        return await wire(ticket, req)

    def compete(sid):
        try:
            request(Batch(b.path), tmp_path, blocked, sid)
        except Stop:
            pass

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(compete, "a")
        assert entered.wait(15)
        try:
            pool.submit(compete, "b").result(timeout=10)
        finally:
            release.set()
        first.result()
    assert len(wire.calls) == 1
    with pytest.raises(Stop):
        b.check()


def test_no_live_config(tmp_path):
    with pytest.raises(Stop):
        client(Batch(tmp_path/"absent"), None, "one", None)
    b = Batch.start(tmp_path/"journal", "offline")
    with pytest.raises(FileExistsError):
        Batch.start(b.path, "reset")



def test_frozen_schedule():
    from evaluation.harness.product_matrix import CASES, DEV, REPEATS, SCHEDULE, identity

    assert len(CASES) == len({c.code for c in CASES}) == 16
    assert len(DEV) == 8 and len(SCHEDULE) == 20
    assert tuple(c.code for c in SCHEDULE[-4:]) == REPEATS
    hashes = identity()
    assert hashes["dev"] == "7563f9ad13300dabd09f7893b0319e7cff7a325236e43ac1e97f7b8ec4ee3a97"
    assert hashes["holdout"] == "7f75f94eca0b1cb969c999973d4abf6a4fc11137dda37319c60f1208355c3d38"
    assert hashes["schedule"] == "53ba7380a00ae434d8a26311c335705acfc504c9bd4381aefb3b517f2a8fc816"


def test_blocked_live_and_unknown_bound(tmp_path):
    from evaluation.harness.product_eval import approved_provider
    from evaluation.harness.product_budget import Provider

    with pytest.raises(Stop):
        approved_provider()
    with pytest.raises(Stop):
        Batch.start(tmp_path/"unused", "test", provider=Provider("", "", None))
    with pytest.raises(Stop):
        Batch.start(tmp_path/"unused", "test", provider=Provider("unused", "test", "unknown"))


def test_restart_with_reserved_request(tmp_path):
    from evaluation.retail_ledger import RetailReservation

    b = Batch.start(tmp_path/"journal", "test")
    b.reserve("one", "intent", dict(model=MODEL, max_tokens=1),
              lambda: RetailReservation("original", "intent", MODEL, INPUT_CAP, 1, 2.09716))
    wire = Fixture()
    with pytest.raises(Stop):
        request(Batch(b.path), tmp_path, wire, "two")
    assert wire.calls == [] and "original" in b.path.read_text()


def test_budget_counts_settlements(tmp_path):
    b = Batch.start(tmp_path/"journal", "test", batch=INPUT_CAP*200+128*800+1)
    wire = Fixture()
    request(b, tmp_path, wire)
    with pytest.raises(Stop):
        request(Batch(b.path), tmp_path, wire, "two")
    assert len(wire.calls) == 1


@pytest.mark.parametrize("extra", [
    {"thinking": {"type": "enabled"}}, {"thinking": None}, {"max_tokens": 999},
    {"model": "deepseek-v4-pro"}, {"stream": True}, {"output_config": {}},
    {"tools": [{"type": "web_search_20250305", "name": "web_search"}]},
    {"tools": [{"type": "custom", "name": "probe", "input_schema": {"type": "object"}}]},
    {"messages": [{"role": "user", "content": [{"type": "image"}]}]},
])
def test_serialized_override_never_dispatched(tmp_path, extra):
    b = Batch.start(tmp_path/"journal", "test")
    wire = Fixture()
    with pytest.raises(Stop):
        request(b, tmp_path, wire, extra=extra)
    assert not wire.calls
    with pytest.raises(Stop):
        Batch(b.path).check()


def test_peak_reservation_and_release(tmp_path):
    wire = Fixture()
    with pytest.raises(Stop):
        request(Batch.start(tmp_path/"old", "test", session=25_000_000), tmp_path, wire)
    assert not wire.calls
    b = Batch.start(tmp_path/"journal", "test")
    request(b, tmp_path, wire)
    request(Batch(b.path), tmp_path, wire)
    with b.locked() as (_, _, rows):
        assert len(rows) == 4
        for row in rows[::2]:
            assert row["input_cap"] == row["ledger"]["input_tokens_upper"] == 1048576
            assert row["upper"] == 209817600
            assert round(row["ledger"]["reserved_cny"] * 1e8) == row["upper"]
        assert sum(row["paid"] for row in rows[1::2]) == 2 * 9648


def test_smoke_is_terminal_and_reconciled_once(tmp_path, monkeypatch):
    from evaluation.harness import product_eval as runner

    monkeypatch.setattr(runner, "execute", lambda *a: pytest.fail("unexpected business call"))
    b = Batch.start(tmp_path/"journal", "test")
    runner.run(b, tmp_path, "smoke")
    rows = [json.loads(line) for line in b.path.read_text().splitlines()][1:]
    assert [row["stage"] for row in rows[::2]] == ["smoke", "stream-smoke"]
    assert rows[-1]["provider"]["final"] and rows[-1]["provider"]["message_id"]
    assert json.loads((tmp_path/"smoke-accounting.json").read_text())["outstanding"] == []
    assert all(r["status"] == "NOT_RUN" for r in json.loads((tmp_path/"smoke-scores.json").read_text()))
    with pytest.raises(Stop):
        runner.continue_batch(tmp_path, "wrong", None)
    resumed = runner.continue_batch(tmp_path, "test", None)
    with pytest.raises(FileExistsError):
        runner.continue_batch(tmp_path, "test", None)
    request(resumed, tmp_path, Fixture())
    assert len(b.path.read_text().splitlines()) == 7


def test_no_authority_for_either_phase(tmp_path):
    from evaluation.harness.product_eval import approved_provider

    for phase in ("smoke", "business"):
        with pytest.raises(Stop):
            approved_provider(tmp_path, phase, tmp_path/"missing", {})


def test_unsigned_proposal_and_scope(tmp_path, monkeypatch):
    from evaluation.harness import product_eval as runner

    monkeypatch.setattr(runner.subprocess, "check_output", lambda cmd, **kw: "" if "status" in cmd else cmd[-1])
    spec = runner.proposal(tmp_path, "smoke", {"schedule": "test"})
    assert spec["authorized"] is False and spec["scope"] == ["probe", "stream"]
    assert spec["binding"]["terms"]["limits"]["session"] == 250_000_000
    path = tmp_path/"unsigned"
    path.write_text(json.dumps(spec))
    path.chmod(0o600)
    monkeypatch.delenv("RR_APPROVED_SHA256", raising=False)
    with pytest.raises(Stop):
        runner.approved_provider(tmp_path, "smoke", path, {"schedule": "test"})
    with pytest.raises(FileNotFoundError):
        runner.proposal(tmp_path, "business", {"schedule": "test"})


@pytest.mark.parametrize("change", [{"cache_creation_input_tokens": 1}, {"server_tool_use": {"web_search_requests": 1}},
                                    {"input_tokens": 200}, {"cache_read_input_tokens": None}])
def test_unknown_stream_charges_are_not_settled(tmp_path, change):
    from evaluation.harness.product_fixture import Frames, USAGE
    import httpx

    class Changed(Frames):
        async def __aiter__(self):
            async for chunk in super().__aiter__():
                if chunk.startswith(b"event: message_delta"):
                    chunk = chunk.replace(json.dumps(USAGE).encode(), json.dumps(USAGE | change).encode())
                yield chunk

    async def changed(ticket, req):
        return httpx.Response(200, stream=Changed(["test"]))

    batch = Batch.start(tmp_path/"journal", "test")
    with pytest.raises(Stop):
        request(batch, tmp_path, changed, stream=True, output=[])
    assert '"settled"' not in batch.path.read_text()
    with pytest.raises(Stop):
        Batch(batch.path).check()


@pytest.fixture
def parent(tmp_path, monkeypatch):
    root = tmp_path/"live-final"
    root.mkdir()
    binding = dict(directory=str(root), batch_id=root.name, commit=rt.COMMIT, tree=rt.TREE,
                   assets={}, terms={})
    approval = dict(binding=binding)
    rt.persist(tmp_path, "approval-smoke.json", approval)
    rt.persist(tmp_path, "wire-smoke.jsonl", {})
    rt.persist(root, "smoke.sqlite", {})
    rt.persist(root, "smoke-scores.json", [])
    rt.persist(root, "smoke-accounting.json", dict(peak=287400, outstanding=[], requests=2))
    events = [dict(grant=rt.digest(binding), caps=LIMITS), dict(request="a"),
              dict(settled="a", sid="smoke", paid=79600, local=39800), dict(request="b"),
              dict(settled="b", sid="smoke", paid=207800, local=103900), dict(stop="Stop")]
    (root/"journal").write_text("".join(json.dumps(e)+"\n" for e in events))
    monkeypatch.setattr(rt, "ORIGINAL", {k: rt.sha(root/k) for k in rt.ORIGINAL})
    spec = dict(binding=binding, scope=[RETEST], phase=RETEST, authorized=False,
                reconciled=rt.parent(root, binding))
    return root, spec


def attempt(parent, fault="", caps=None, crash=None):
    root, spec = parent

    class Response(Frames):
        async def __aiter__(self):
            async for chunk in super().__aiter__():
                if b"event: message_start" in chunk and fault == "no-start":
                    continue
                if b"event: content_block_start" in chunk:
                    if fault in ("thinking", "tool_use", "refusal"):
                        chunk = chunk.replace(
                            b'"type": "text"', json.dumps({"type": fault}).encode()[1:-1])
                    if fault == "ping":
                        yield b'event: ping\ndata: {"type":"ping"}\n\n'
                if b"event: content_block_stop" in chunk:
                    if fault == "no-block-stop":
                        continue
                    if fault == "late-block-stop":
                        delayed = chunk
                        continue
                    if fault == "wrong-index":
                        chunk = chunk.replace(b'"index": 0', b'"index": 1')
                    if fault == "double-block-stop":
                        yield chunk
                if b"event: message_delta" in chunk:
                    if fault == "late-block-stop":
                        yield chunk
                        yield delayed
                        continue
                    if fault in ("double-final", "conflict"):
                        yield chunk
                        if fault == "conflict":
                            chunk = chunk.replace(b'"output_tokens": 4', b'"output_tokens": 5')
                if b"event: message_stop" in chunk and fault in ("double-stop", "after-stop"):
                    yield chunk
                    yield chunk if fault == "double-stop" else b'event: ping\ndata: {"type":"ping"}\n\n'
                    continue
                if fault == "no-stop" and b"message_stop" in chunk:
                    return
                yield chunk.replace(b"end_turn", b"max_tokens") if fault == "limit" else chunk

    async def wire(ticket, req):
        with (root/"calls").open("a") as f:
            f.write(ticket.request_id+"\n")
        if crash == "dispatch":
            os._exit(44)
        if fault == "timeout":
            raise httpx.ReadTimeout("offline")
        return httpx.Response(200, stream=Response([] if fault == "empty" else ["one", "two"], fault))

    with rt.exclusive(root):
        rt.parent(root, spec["binding"])
        batch = rt.claim(root, spec, None, rt.rows(root/"journal")[1:-1])
        if caps:
            batch.path.write_text(json.dumps(dict(caps=LIMITS | caps, grant=None))+"\n")
        if crash == "claimed":
            os._exit(44)
        if crash == "reserved":
            batch.audit = lambda _: os._exit(44)
        rt.execute(batch, wire)


@pytest.mark.parametrize("fault,status", [
    *[(fault, "FAIL") for fault in ("no-start", "no-block-stop", "double-block-stop",
                                    "late-block-stop", "double-final", "double-stop",
                                    "after-stop", "wrong-index", "thinking", "tool_use", "refusal")],
    ("conflict", "UNKNOWN"), ("ping", "RETEST_PASS"), ("", "RETEST_PASS"), ("limit", "FAIL"), ("empty", "FAIL"),
                                          ("no-stop", "FAIL"), ("drop", "UNKNOWN"), ("timeout", "UNKNOWN"),
                                          ("partial", "UNKNOWN")])
def test_protocol(parent, fault, status):
    root, spec = parent
    if status != "RETEST_PASS":
        with pytest.raises((Stop, RuntimeError)):
            attempt(parent, fault)
    else:
        attempt(parent)
    folder = root/RETEST
    result = rt.read(folder/"protocol.json")
    assert result["stream_retest"] == status
    assert result["combined_smoke_gate"] == ("PASS_AFTER_RETEST" if status == "RETEST_PASS" else "BLOCKED")
    account = rt.read(folder/"accounting.json")
    assert account["requests"] == 3
    assert account["peak"] == 287400 + (0 if status == "UNKNOWN" else 9648)
    assert account["outstanding"] == ([209920000] if status == "UNKNOWN" else [])
    assert rt.rows(folder/"journal")[1]["upper"] == 209920000
    with pytest.raises(FileExistsError):
        attempt(parent)
    assert len((root/"calls").read_text().splitlines()) == 1
    assert rt.parent(root, spec["binding"]) == spec["reconciled"]
    with pytest.raises(Stop):
        runner.continue_batch(root, {}, None)


@pytest.mark.parametrize("cap", ["batch", "session"])
def test_inherited_peak(parent, cap):
    with pytest.raises(Stop, match="budget"):
        attempt(parent, caps={cap: 210207399})
    assert not (parent[0]/"calls").exists()


def worker(parent, crash):
    try:
        attempt(parent, crash=crash)
    except FileExistsError:
        os._exit(45)


@pytest.mark.parametrize("crash", [None, "claimed", "reserved", "dispatch"])
def test_process_exclusion(parent, crash):
    ctx = mp.get_context("fork")
    procs = [ctx.Process(target=worker, args=(parent, crash)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(25)
    assert sorted(p.exitcode for p in procs) == [44 if crash else 0, 45]
    with pytest.raises(FileExistsError):
        attempt(parent)
    calls = parent[0]/"calls"
    assert (len(calls.read_text().splitlines()) if calls.exists() else 0) == int(crash in (None, "dispatch"))


@pytest.mark.parametrize("field", ["commit", "tree", "journal", "outstanding"])
def test_bad_parent(parent, field, monkeypatch):
    root, spec = parent
    if field == "journal":
        (root/"journal").write_text("tamper")
    elif field == "outstanding":
        p = root/"smoke-accounting.json"
        p.write_text(json.dumps(rt.read(p) | {"outstanding": [1]}))
        monkeypatch.setitem(rt.ORIGINAL, p.name, rt.sha(p))
    else:
        monkeypatch.setattr(rt, field.upper(), "changed")
    with pytest.raises(Stop):
        rt.parent(root, spec["binding"])


@pytest.mark.parametrize("field", ["missing", "commit", "content", "max_tokens"])
def test_invalid_approval(parent, field, monkeypatch):
    root, spec = parent
    path = root.parent/"invalid"
    monkeypatch.setattr(runner, "proposal", lambda *a: spec)
    expected = spec | {"authorized": True}
    invalid = json.loads(json.dumps(expected))
    if field == "commit":
        invalid["binding"]["commit"] = "changed"
    elif field != "missing":
        request_data = invalid["reconciled"]["request"]
        if field == "content":
            request_data["messages"][0]["content"] = "changed"
        else:
            request_data[field] = 512
    if field != "missing":
        rt.persist(path.parent, path.name, invalid)
        path.chmod(0o600)
    monkeypatch.setenv("RR_APPROVED_SHA256", rt.digest(expected))
    if path.exists():
        with pytest.raises(Stop):
            runner.check_approval(path, expected)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "offline")
    with pytest.raises(Stop):
        runner.approved_provider(root, RETEST, path, {})
    assert not (root/RETEST).exists()


def test_stopped_batch(tmp_path):
    batch = Batch.start(tmp_path/"journal", "offline")
    batch.halt("Stop")
    old = rt.sha(batch.path)
    with pytest.raises(Stop, match="already stopped"):
        batch.reserve("smoke", "smoke", {}, lambda: pytest.fail("unexpected admission"))
    assert rt.sha(batch.path) == old


def test_combined_receipt_is_separate(parent):
    root, spec = parent
    # Synthetic parent, no credentials or live transport. Exercise read-only gate validation.
    attempt(parent)
    folder = root/RETEST
    signed = spec | {"authorized": True}
    claim = dict(approval=rt.digest(signed), spec=signed)
    (folder/"claim.json").write_text(json.dumps(claim))
    header, *events = rt.rows(folder/"journal")
    header.update(grant=rt.digest(spec["binding"]), approval=claim["approval"])
    (folder/"journal").write_text("".join(json.dumps(e)+"\n" for e in [header, *events]))
    receipt = rt.receipt(root, spec["binding"])
    assert receipt["parent"]["requests"] == 2
    assert "protocol.json" in receipt["retest"]
    (folder/"accounting.json").write_text("{}")
    with pytest.raises(Stop):
        rt.receipt(root, spec["binding"])


def test_claim_not_reissued(parent, monkeypatch):
    root, spec = parent
    attempt(parent)
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **kw: "")
    with pytest.raises(Stop, match="already claimed"):
        runner.proposal(root, RETEST, {})


def test_exact_budget_edge(parent):
    attempt(parent, caps=dict(session=210207400, batch=210207400))
    assert len((parent[0]/"calls").read_text().splitlines()) == 1


def test_scores_pin_blocks_inspect_and_business(parent, monkeypatch):
    root, spec = parent
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **kw: "")
    monkeypatch.setattr(sys, "argv", ["product_eval", str(root), "--inspect", RETEST])
    (root/"smoke-scores.json").write_text('[{"status":"PASS"}]')
    with pytest.raises(Stop, match="original evidence"):
        runner.main()
    for check in (rt.parent, rt.receipt):
        with pytest.raises(Stop, match="original evidence"):
            check(root, spec["binding"])
    assert not (root/RETEST).exists()


def test_scores_pin_blocks_continuation(parent):
    from types import SimpleNamespace

    root, spec = parent
    attempt(parent)
    (root/"smoke-scores.json").write_text("[] ")
    provider = SimpleNamespace(phase="business", grant=rt.digest(spec["binding"]))
    with pytest.raises(Stop, match="original evidence"):
        runner.continue_batch(root, {}, provider, spec | {"phase": "business", "authorized": True})
    assert not (root/"business").exists()


def test_ledger_token_mismatch(parent):
    import sqlite3
    attempt(parent)
    folder = parent[0]/RETEST
    with sqlite3.connect(folder/"retest.sqlite") as db:
        db.execute("UPDATE entries SET cache_read_tokens=cache_read_tokens+1")
    with pytest.raises(Stop, match="ledger mismatch"):
        rt.verify(folder, rt.rows(folder/"journal")[1:], rt.read(folder/"protocol.json"))


@pytest.mark.parametrize("fault", [None, "timeout", "missing", "cancel", "settlement"])
def test_parallel_stages_wait_for_settlement(tmp_path, fault):
    batch = Batch.start(tmp_path / "journal", "offline", requests=2)
    ledger = RetailLedger(tmp_path / "ledger.sqlite", 2.5, 2, 8, model=MODEL,
                          settlement_policy="deepseek_flash_cache_20261024")
    entered, release, competing = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []
    fixture = Fixture("missing" if fault == "missing" else None)

    async def wire(ticket, request):
        calls.append(ticket.stage)
        if ticket.stage == "confirm":
            entered.set()
            await release.wait()
            if fault == "timeout":
                raise httpx.ReadTimeout("offline")
        else:
            with batch.locked() as (_, _, rows):
                assert rows[1]["settled"] == rows[0]["request"]
        return await fixture(ticket, request)

    async def run():
        sdk = client(batch, ledger, "one", wire, trace=tmp_path / "trace")

        async def ask(stage, data):
            if stage == "plan":
                competing.set()
            return await sdk.for_stage(stage).messages.create(
                model=MODEL, max_tokens=400, messages=[dict(role="user", content=json.dumps(data))])

        if fault == "settlement":
            def broken(*args):
                raise RuntimeError("offline")
            ledger.settle_success = broken
        try:
            first = asyncio.create_task(ask("confirm", {"pending_actions": [{"op_id": "test"}]}))
            await asyncio.wait_for(entered.wait(), 5)
            second = asyncio.create_task(ask("plan", {"latest_customer_message": "确认"}))
            await competing.wait()
            waiting = not second.done()
            if fault == "cancel":
                first.cancel()
            release.set()
            results = await asyncio.gather(first, second, return_exceptions=True)
            with batch.locked() as (_, _, rows):
                assert waiting
                if fault:
                    assert isinstance(results[0], BaseException)
                    assert isinstance(results[1], Stop)
                    assert calls == ["confirm"]
                    assert len(rows) == 2 and "stop" in rows[-1]
                    assert "UNKNOWN" in [r["state"] for r in rt.rows(tmp_path / "trace")]
                else:
                    assert all(not isinstance(r, BaseException) for r in results)
                    assert calls == ["confirm", "plan"]
                    assert len(rows) == 4 and rows[-1]["settled"] == rows[2]["request"]
            if fault:
                with pytest.raises(Stop):
                    Batch(batch.path).check()
        finally:
            await sdk.aclose()

    asyncio.run(run())


def test_before_transport_loss_freezes_unsent(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from core.retail_web_attempt import current_attempt
    from evaluation.postgres_ledger import PostgresLedger

    # Reuse the PostgreSQL Ledger's zero-charge transition on an isolated local ledger.
    class LocalWebLedger(RetailLedger):
        settle_unsent = PostgresLedger.settle_unsent

    ledger = LocalWebLedger(tmp_path / "ledger.sqlite", 2.5, 2, 8, model=MODEL,
                            settlement_policy="deepseek_flash_cache_20261024")
    with ledger._tx() as conn:
        conn.execute("CREATE TABLE web_model_reservations(request_id TEXT, attempt_id TEXT, dispatch_seq INT)")
    batch = Batch.start(tmp_path / "journal", "offline")
    wire = Fixture()
    dispatch = dict(attempt_id="attempt", dispatch_id="dispatch", dispatch_seq=1)
    registry = Mock()
    registry.before_transport.side_effect = PermissionError("offline")
    web = SimpleNamespace(issue=Mock(return_value=dispatch), complete=Mock(),
                          registry=registry, principal=None, attempt=None)

    async def run():
        sdk = client(batch, ledger, "one", wire, trace=tmp_path / "trace")
        token = current_attempt.set(web)
        try:
            for error in (PermissionError, Stop):
                with pytest.raises(error):
                    await sdk.messages.create(model=MODEL, max_tokens=400,
                                              messages=[dict(role="user", content="确认")])
        finally:
            current_attempt.reset(token)
            await sdk.aclose()

    asyncio.run(run())
    web.issue.assert_called_once()
    web.complete.assert_called_once_with(dispatch, "not_executed")
    assert not wire.calls
    _, reserved, closed = rt.rows(batch.path)
    assert closed["settled"] == reserved["request"] and closed["unsent"] and closed["stop"]
    assert closed["paid"] == closed["local"] == 0
    states = [row["state"] for row in rt.rows(tmp_path / "trace")]
    assert "PROVEN_NOT_SENT" in states and "DISPATCH_STARTED" not in states
