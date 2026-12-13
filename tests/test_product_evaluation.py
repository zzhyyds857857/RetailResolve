import asyncio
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
