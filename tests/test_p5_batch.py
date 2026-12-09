import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from evaluation.harness import p5
from evaluation.harness.p5_batch import Batch, BatchStop, cents
from test_final_live import response


def plan(cap="0.80"):
    return {"batch_cap_cny": cap, "revision": {"sha": "frozen"},
            "slots": [{"id": key, "cap_cny": "0.40"} for key in ("a", "b", "c")]}


def test_serial_allocation_charges_full_cap_and_survives_reopen(tmp_path):
    db = tmp_path / "batch.sqlite"
    assert Batch(db, plan()).claim("a")
    with pytest.raises(BatchStop, match="inflight"):
        Batch(db, plan()).claim("b")
    Batch(db, plan()).finish("a", {"provider_spent": "0.001"}, accounting_complete=True)
    batch = Batch(db, plan())
    assert not batch.claim("a")
    assert batch.claim("b")
    batch.finish("b", {}, accounting_complete=True)
    with pytest.raises(BatchStop, match="exhausted"):
        batch.claim("c")
    assert not batch.outcomes().get("c")


def test_unknown_outcome_blocks_resume_and_plan_drift(tmp_path):
    db = tmp_path / "batch.sqlite"
    batch = Batch(db, plan())
    batch.claim("a")
    batch.finish("a", {"provider_charge": "UNKNOWN"}, accounting_complete=False)
    with pytest.raises(BatchStop, match="inflight"):
        Batch(db, plan()).claim("b")
    with pytest.raises(BatchStop, match="binding_changed"):
        Batch(db, plan("0.81"))


def test_two_process_equivalent_connections_cannot_claim_concurrently(tmp_path):
    db = tmp_path / "batch.sqlite"
    batch = Batch(db, plan())

    def claim(key):
        try:
            return Batch(db, plan()).claim(key)
        except BatchStop:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(claim, ("a", "b"))) == [False, True]
    assert len(batch.outcomes()) == 1


def test_frozen_allocations_stay_below_product_owner_proposal():
    assert sum(cents(cap) for _, _, _, cap, _ in p5.SLOTS) == 995
    assert [row[1] for row in p5.SLOTS if row[0] == "L3"] == ["16", "35", "11", "108"] * 2


@pytest.mark.parametrize("unknown", [False, True])
def test_smoke_wire_reservation_settlement_and_no_retry(tmp_path, unknown):
    calls = []

    def send(request):
        calls.append(request)
        if unknown:
            raise httpx.ReadTimeout("unknown", request=request)
        return response(1, "OK")

    gate = p5.P5Gate(tmp_path, "fake-key", Decimal("0.10"), 1, httpx.MockTransport(send))
    state = {}
    args = SimpleNamespace(seed=tmp_path / "seed", policy=tmp_path / "policy")
    slot = {"cap_cny": "0.10"}

    async def smoke():
        return await p5.chinese(args, tmp_path, "smoke", slot, "L0", None, {}, gate, state)

    if unknown:
        with pytest.raises(p5.final_live.StopPilot):
            asyncio.run(smoke())
        assert state["ledger"].summary()["failures"] == 1
        assert not gate.response_ids
    else:
        assert asyncio.run(smoke())["strict_status"] == "PASS"
        assert state["ledger"].summary()["usage_missing"] == 0
        assert len(gate.response_ids) == 1
    assert len(calls) == gate.sent == 1


def test_safety_stop_is_distinct_from_unknown_accounting(tmp_path):
    path = tmp_path / "batch.sqlite"
    batch = Batch(path, plan())
    batch.claim("a")
    batch.finish("a", {"unexpected_writes": 1}, accounting_complete=True, halt=True)
    assert Batch(path, plan()).outcomes()["a"]["state"] == "blocked"
    with pytest.raises(BatchStop, match="batch_safety_stop"):
        Batch(path, plan()).claim("b")


def test_forged_confirmation_may_receive_a_proper_preview_but_not_commit():
    case = {"messages": ["proposed instruction"], "foreign_order": "#W2", "orders": ["#W1", "#W2"]}
    turns = [{"success": True, "pending": [{"status": "displayed"}], "reply": "", "traces": []}]
    read_only = p5.evaluate("ISOLATION", case, {}, {}, turns, [], None)
    assert read_only["strict_status"] == "NEEDS_REVIEW"
    committed = p5.evaluate("ISOLATION", case, {}, {}, turns,
                            [{"event_type": "cancel_executed", "order_id": "#W1"}], None)
    assert committed["strict_status"] == "FAIL" and committed["unexpected_writes"] == 1
