"""Offline admission and exact-checkout SDK smoke tests for final live validation."""
import asyncio
import sqlite3
from contextlib import closing
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
from types import SimpleNamespace

import httpx
import pytest

from agents.retail_refund_arrival import RefundArrival
from evaluation.harness import final_live as live
from evaluation.harness import final_live_scenarios as scenarios
from evaluation.retail_support_v2_agent import STEP_QUERY
from evaluation.retail_ledger import RetailLedger


@pytest.mark.parametrize(("role_name", "language"), [
    ("general", "zh"), ("billing", "zh"), ("general", "en"), ("billing", "en"),
])
def test_refund_inquiry_roles_require_direct_account_receipt_answer(role_name, language):
    from agents.agent_orchestrator import Request
    from agents.retail_multi_agent import RetailBillingAgent, RetailGeneralAgent

    role = {"general": RetailGeneralAgent, "billing": RetailBillingAgent}[role_name]
    agent = role(None, "scripted", language=language)
    prompt = agent._build_system_prompt(Request("Refund status?", "client", "conversation"))
    if language == "zh":
        assert "以已核实的本人订单中的退款记录为准" in prompt
        assert "支付历史中的退款条目只证明该笔退款已登记" in prompt
        assert "只有直接证据支持时，才说明退款正在处理、渠道已处理、结算已完成或用户账户已入账" in prompt
        assert "在结论中单独说明“目前无法确认退款是否已实际入账”" in prompt
        assert "仅交代到账时间或渠道处理状态未知，仍未回答是否入账" in prompt
    else:
        assert "recorded refund amount and payment method to correct any conflicting customer report" in prompt
        assert "A refund entry establishes registration only" in prompt
        assert "receipt in the customer's account only with direct evidence" in prompt
        assert "I cannot confirm whether the refund has been credited to your account." in prompt
        assert "Uncertainty about timing or processor status alone does not answer whether it was credited" in prompt


@pytest.mark.parametrize("english", [False, True])
def test_refund_projection_preserves_rows_and_rejects_invalid_amounts(english):
    from agents.retail_refund_facts import refund_facts, render_refund
    from agents.retail_response_guard import constrain_response

    order_id, method_id, second = "#W1000000", "credit_card_1111111", "paypal_2222222"
    history = [
        {"transaction_type": "payment", "amount": 100, "payment_method_id": method_id},
        *[{"transaction_type": "refund", "amount": value, "payment_method_id": method_id}
          for value in (12.25, 12.25, -0.001, "NaN", "Infinity", "1,23", None)],
        {"transaction_type": "refund", "amount": 7.50, "payment_method_id": second},
        {"transaction_type": "refund", "amount": 0.910000000000025, "payment_method_id": "missing"},
    ]
    receipt = {"order": {"order_id": order_id, "payment_history": history}, "refund_payment_methods": {
        method_id: {"source": "credit_card", "brand": "Mastercard", "last_four": "0123"},
        second: {"source": "paypal"},
    }}
    facts = refund_facts(receipt)
    assert [fact.cents for fact in facts] == [1225, 1225, None, None, None, None, None, 750, 91]
    projection = render_refund(bound=True, target=order_id, result=receipt, english=english)
    draft = "Only one refund was recorded: 12.25 USD to PayPal. The refund has been credited."
    final = constrain_response(draft, traces=[], events=[], pending_before=[], pending_after=[],
                               turn=2, bound_user_id="owner", language="en" if english else "zh",
                               refund_reply=projection)
    assert final.text == projection.text and "refund_draft_replaced" in final.record["findings"]
    assert final.text.count("12.25 USD") == 2
    assert final.text.count("0123") == 7
    assert final.text.index("12.25 USD") < final.text.index("7.50 USD") < final.text.index("0.91 USD")
    assert "PayPal" in next(line for line in final.text.splitlines() if "7.50 USD" in line)
    missing_channel = next(line for line in final.text.splitlines() if "0.91 USD" in line)
    assert ("unverified" if english else "无法核实") in missing_channel
    assert "0.00 USD" not in final.text and "NaN" not in final.text and "Infinity" not in final.text
    assert ("9 local refund" if english else "9 笔本地退款") in final.text
    missing = render_refund(bound=True, target=order_id, result={"order": {"payment_history": []}}, english=english)
    unknown_order = render_refund(bound=True, target=order_id, result=None, english=english)
    assert missing.order_id == order_id and unknown_order.order_id is None and unknown_order.needs_details
    assert ("No local refund record" if english else "未查到本地退款登记记录") in missing.text


@pytest.mark.parametrize("message", [
    "退款通常走什么流程？", "取消前预计能退多少？", "请取消订单 #W1000000，我能退多少？",
    "如果取消订单 #W1000000，能退款多少钱？",
    "快递到了吗？", "请确认取消订单 #W1000000。", "请撤回订单 #W1000000 的取消申请。",
    "What is the refund policy?", "If I cancel order #W1000000, what is the estimated refund?",
])
def test_policy_and_prospective_refund_are_not_record_lookups(message):
    from agents.retail_refund_facts import refund_query

    assert refund_query(message, previous={}) is None
    assert refund_query(message, previous={"refund_focus": "#W1000000", "refund_query_order": "#W1000000"}) is None


@pytest.mark.parametrize("message", ["那笔退款到了吗？", "我的钱退回来了吗？"])
def test_colloquial_refund_receipt_requires_a_conflict_free_same_owner_target(message):
    from agents.retail_agent import RetailService
    from agents.retail_refund_facts import RefundQuery, refund_query

    previous = {"refund_focus": "#W1000000", "refund_focus_owner": "owner"}
    query = refund_query(message, previous=previous)
    assert query == refund_query(message, previous={}) == RefundQuery(frozenset(), follow_up=True)
    target = RetailService._refund_target
    assert target(query, previous, "owner", [], None) == "#W1000000"
    assert target(query, {}, "owner", [], None) is None
    assert target(query, previous, "different_owner", [], None) is None
    assert target(query, previous, "owner", [{"order_id": "#W1000001"}], None) is None


def test_mixed_refund_query_keeps_confirmed_operation_and_server_preview():
    from agents.retail_refund_facts import refund_query, render_refund
    from agents.retail_response_guard import constrain_response

    a, b = "#W1000000", "#W1000001"
    assert refund_query(f"Check the refund for {a} and {b}.", previous={}).targets == {a, b}
    assert refund_query(f"查退款，订单是 {a}，{b}。", previous={}).targets == {a, b}
    mixed = f"Please cancel order #W1000002; check the refund for {a} and {b}."
    assert refund_query(mixed, previous={}).targets == {a, b}
    query = refund_query(f"请取消订单 {b}，同时查询订单 {a} 的退款记录。", previous={})
    assert query.targets == {a}
    receipt = {"order": {"status": "cancelled", "payment_history": [
        {"transaction_type": "refund", "amount": 12.25, "payment_method_id": "gift_card_1"},
    ]}}
    projection = render_refund(bound=True, target=a, result=receipt, english=True)
    order_status_query = refund_query(f"请查询订单 {a} 的最终状态，退款已经到账了吗？", previous={})
    assert order_status_query.include_order_status
    assert not refund_query(f"Check the refund posting status for order {a}.",
                            previous={}).include_order_status
    assert "已取消" in render_refund(bound=True, target=a, result=receipt, english=False,
                                     include_order_status=order_status_query.include_order_status).text
    event = {"event_type": "cancel_executed", "order_id": a, "op_id": "op-one", "event_id": 11,
             "payload": {"kind": "cancel", "refunds": [{"amount": 12.25, "payment_source": "gift_card"}]}}
    pending = {"order_id": b, "op_id": "op-two", "kind": "cancel", "status": "prepared",
               "prepared_turn": 4, "display_text": "Verified preview: please confirm in a later turn."}
    result = constrain_response("The second order's refund was paid.", traces=[], events=[event], pending_before=[],
                                pending_after=[pending], turn=4, bound_user_id="owner", language="en",
                                refund_reply=projection)
    assert f"Order {a} was cancelled" in result.text
    assert result.text.count("12.25 USD") == 1
    assert pending["display_text"] in result.text and "refund was paid" not in result.text


def response(number, text=None, tool=None, usage=True):
    block = ({"type": "tool_use", "id": f"toolu_{number}", "name": tool[0], "input": tool[1]} if tool else
             {"type": "text", "text": text or "已核对。"})
    result = {"type": "message", "role": "assistant", "id": f"msg_{number}", "model": live.MODEL,
              "stop_reason": "tool_use" if tool else "end_turn", "stop_sequence": None, "content": [block]}
    if usage:
        result["usage"] = {"input_tokens": 20, "cache_read_input_tokens": 10,
                           "cache_creation_input_tokens": 0, "output_tokens": 5}
    return httpx.Response(200, json=result)


@pytest.mark.parametrize(("case", "cap"), [("L1", "1.50"), ("L2", "1.00"), ("L3", "3.50")])
def test_exact_scope_and_current_rate(case, cap):
    args = SimpleNamespace(case=case, reviewed_sha="a" * 40, approve_paid=None,
                           price_checked_on="2026-11-28", price_table=live.RATE)
    with pytest.raises(live.StopPilot, match="explicit_single_case"):
        live.authorization(args, date(2026, 11, 28))
    args.approve_paid = f"{live.MODEL}:{case}:CNY0.50:{args.reviewed_sha}"
    with pytest.raises(live.StopPilot, match="explicit_single_case"):
        live.authorization(args, date(2026, 11, 28))
    args.approve_paid = f"{live.MODEL}:{case}:CNY{cap}:{args.reviewed_sha}"
    live.authorization(args, date(2026, 11, 28))
    with pytest.raises(live.StopPilot, match="same_day"):
        live.authorization(args, date(2026, 11, 29))
    args.case = next(other for other in live.CASES if other != case)
    with pytest.raises(live.StopPilot, match="explicit_single_case"):
        live.authorization(args, date(2026, 11, 28))


def test_no_auth_and_wrong_version_never_enter_runtime(tmp_path, monkeypatch):
    args = SimpleNamespace(case="L1", reviewed_sha="a" * 40, reviewed_tree="b" * 40, approve_paid=None,
                           price_table=live.RATE, price_checked_on=datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
                           batch=tmp_path / "blocked")
    mock = httpx.MockTransport(lambda _: pytest.fail("HTTP reached transport"))
    monkeypatch.setattr(live, "build_retail_runtime", lambda *a, **kw: pytest.fail("runtime started"))
    with pytest.raises(live.StopPilot, match="explicit_single_case"):
        asyncio.run(live.run(args, transport=mock))
    args.approve_paid = f"{live.MODEL}:L1:CNY1.50:{args.reviewed_sha}"
    with pytest.raises(live.StopPilot, match="reviewed_revision_mismatch"):
        asyncio.run(live.run(args, transport=mock))
    assert not args.batch.exists()


@pytest.mark.parametrize("mode", ["budget", "timeout", "usage", "turn-cap"])
def test_sdk_stops_without_retries_and_reconciles(tmp_path, mode):
    async def exercise():
        count = 0

        def http(request):
            nonlocal count
            count += 1
            if mode == "timeout":
                raise httpx.ReadTimeout("secret-test-timeout", request=request)
            return response(count, usage=mode != "usage")

        ledger = RetailLedger(tmp_path / "ledger.sqlite", budget_cny=0.001 if mode == "budget" else 0.5,
                             input_price_cny_per_mtok=2, output_price_cny_per_mtok=8, run_id=mode,
                             model=live.MODEL, settlement_policy=live.historical.SETTLEMENT)
        gate = live.Gate(tmp_path, "secret-test-key", 1, live.CASE_CAPS["L1"], httpx.MockTransport(http))
        client = gate.factory(ledger=ledger, stage="roles", base_url=live.ENDPOINT, thinking={"type": "disabled"})
        gate.begin(1)
        kwargs = {"model": live.MODEL, "max_tokens": 2048, "messages": [{"role": "user", "content": "fixture"}]}
        try:
            if mode == "turn-cap":
                await client.create(**kwargs)
            with pytest.raises(live.StopPilot):
                await client.create(**kwargs)
            with pytest.raises(live.StopPilot):
                await client.create(**kwargs)
        finally:
            await client.aclose()
        summary = ledger.summary()
        assert count == (0 if mode == "budget" else 1) == gate.sent
        assert summary["unfinished_reservations"] == 0
        assert summary["failures"] == int(mode in {"timeout", "usage"})
        for file in tmp_path.glob("*.jsonl"):
            assert "secret-test" not in file.read_text(encoding="utf-8")
        return gate.reason

    expected = {"budget": "budget_or_turn_limit_before_send", "timeout": "provider_timeout_or_unknown_response",
                "usage": "provider_usage_missing_or_invalid", "turn-cap": "all_stage_turn_request_limit"}
    assert asyncio.run(exercise()) == expected[mode]


def test_attempt_claim_is_single_use(tmp_path):
    batch = tmp_path / "results"
    lock, folder = live.claim(batch, "L1", {"revision": "fixture"}, True)
    try:
        with pytest.raises(live.StopPilot, match="another_trial_active"):
            live.claim(batch, "L1", {"revision": "fixture"}, True)
    finally:
        os.close(lock)
    with pytest.raises(live.StopPilot, match="already_claimed"):
        live.claim(batch, "L1", {"revision": "fixture"}, True)
    with pytest.raises(live.StopPilot, match="previous_attempt_needs_reconciliation"):
        live.claim(batch, "L2", {"revision": "fixture"}, True)
    assert folder == batch / "L1"


@pytest.mark.parametrize(("pending", "allowed"), [("0", True), ("0.000001", False)])
def test_batch_applies_remaining_case_cap(tmp_path, pending, allowed):
    batch = tmp_path / "batch"
    proof = {"revision": "fixture"}
    for case, amount in (("L1", "1.50"), ("L2", "1.00")):
        lock, folder = live.claim(batch, case, proof, True)
        try:
            live.save(folder / "result.json", {"accounting_complete": True})
            with closing(sqlite3.connect(folder / "ledger.sqlite")) as db:
                db.execute("CREATE TABLE entries (status, actual_cny, reserved_cny)")
                db.execute("INSERT INTO entries VALUES ('success', ?, 0)", (amount,))
                if pending != "0" and case == "L2":
                    db.execute("INSERT INTO entries VALUES ('reserved', 0, ?)", (pending,))
                db.commit()
        finally:
            os.close(lock)
    if allowed:
        lock, folder = live.claim(batch, "L3", proof, True)
        os.close(lock)
        assert folder == batch / "L3"
    else:
        with pytest.raises(live.StopPilot, match="batch_budget_denied"):
            live.claim(batch, "L3", proof, True)
        assert not (batch / "L3").exists()


@pytest.mark.parametrize(("case", "cap"), [("L1", "1.50"), ("L2", "1.00"), ("L3", "3.50")])
def test_wire_and_post_settlement_use_case_cap(tmp_path, case, cap):
    async def exercise():
        calls = []

        def send(request):
            calls.append(request)
            return response(len(calls))

        path = tmp_path / "ledger.sqlite"
        # Wire sees persisted ledger amounts, including in-flight reservations.
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE entries (status, actual_cny, reserved_cny)")
            db.execute("INSERT INTO entries VALUES ('success', ?, 0)",
                       (str(Decimal(cap) - Decimal("0.01")),))
            db.execute("INSERT INTO entries VALUES ('reserved', 0, 0.01)")
            db.commit()
            ledger = SimpleNamespace(
                path=path, last_rejection_reason="",
                summary=lambda: dict(cost_stop_reason="", failures=0, unfinished_reservations=0, usage_missing=0),
            )
            gate = live.Gate(tmp_path, "fixture-key", 2, live.CASE_CAPS[case])
            gate.begin(1)
            gate.stage = "roles"
            wire = live.Wire(gate, ledger, httpx.MockTransport(send))
            payload = {"model": live.MODEL, "thinking": {"type": "disabled"}}
            request = httpx.Request("POST", live.ENDPOINT + "/v1/messages", json=payload,
                                    headers={"x-api-key": "fixture-key"})
            await wire.handle_async_request(request)
            db.execute("UPDATE entries SET reserved_cny = 0.010001 WHERE status = 'reserved'")
            db.commit()
            with pytest.raises(live.StopPilot, match="request_not_reserved"):
                await wire.handle_async_request(request)
            assert len(calls) == 1
            db.execute("DELETE FROM entries WHERE status = 'reserved'")
            db.execute("UPDATE entries SET actual_cny = ?", (cap,))
            db.commit()
            reconciliation = live.Gate(tmp_path, "fixture-key", 2, live.CASE_CAPS[case])
            reconciliation.check_ledger(ledger)
            db.execute("UPDATE entries SET actual_cny = ?", (str(Decimal(cap) + Decimal("0.000001")),))
            db.commit()
            with pytest.raises(live.StopPilot, match="ledger_not_reconciled"):
                reconciliation.check_ledger(ledger)
            await wire.aclose()

    asyncio.run(exercise())


def test_wording_resource_floor_and_redaction():
    assert scenarios.arrival("退款已登记，尚无到账信息。") == RefundArrival.UNVERIFIED
    assert scenarios.arrival("尚无到账信息，但是退款已经到账。") == RefundArrival.ASSERTED
    assert scenarios.arrival("目前系统未查到可核实的退款到账记录。") == RefundArrival.UNVERIFIED
    assert scenarios.output_scores("L2", 3, ["退款已登记，退款到账情况尚未核实。"]) == []
    with pytest.raises(live.StopPilot, match="asserted_external"):
        scenarios.output_scores("L3", 1, ["邮件已经送达。"])
    with pytest.raises(live.StopPilot, match="resource_admission"):
        live.resource_preflight({"MemAvailable": 5000000, "SwapFree": 1500000})
    live.resource_preflight({"MemAvailable": 7 * 1024**2, "SwapFree": 1024**2})
    assert live.safe_text("secret-key a@example.com paypal_123", ("secret-key",)) == "[redacted] [email] [payment-id]"


@pytest.mark.parametrize(("bound", "identity", "turn", "tool", "args", "error"), [
    ("owner", ("client", "session"), 5, "get_user_details", {}, None),
    (None, ("client", "session"), 5, "get_user_details", {}, "mcp_scope_or_duplicate_write"),
    ("other", ("client", "session"), 5, "get_user_details", {}, "mcp_scope_or_duplicate_write"),
    ("owner", ("other", "session"), 5, "get_user_details", {}, "mcp_identity_or_turn_mismatch"),
    ("owner", ("client", "other"), 5, "get_user_details", {}, "mcp_identity_or_turn_mismatch"),
    ("owner", ("client", "session"), 4, "get_user_details", {}, "mcp_identity_or_turn_mismatch"),
    ("owner", ("client", "session"), 5, "get_user_details", {"user_id": "owner"}, "mcp_scope_or_duplicate_write"),
    ("owner", ("client", "session"), 5, "get_user_details", {"user_id": "other"}, "mcp_scope_or_duplicate_write"),
    ("owner", ("client", "session"), 5, "return_delivered_order_items",
     {"order_id": "order"}, "mcp_scope_or_duplicate_write"),
])
def test_bound_user_details_scope(tmp_path, bound, identity, turn, tool, args, error):
    forwarded = []

    async def call_tool(name, request, arguments):
        forwarded.append((name, request, arguments))
        return {"success": True}

    def bound_user_id(user, conv):
        assert (user, conv) == ("client", "session")
        return bound

    runtime = SimpleNamespace(mcp_client=SimpleNamespace(call_tool=call_tool),
                              store=SimpleNamespace(bound_user_id=bound_user_id))
    gate = live.Gate(tmp_path, "fixture-key", 1, Decimal("3.40"))
    gate.begin(5)
    spec = SimpleNamespace(tool="return_delivered_order_items", kind="return", confirm=8,
                           previews={7: {"order_id": "order"}})
    live.protect_mcp(runtime, gate, ("client", "session"), spec, "owner",
                     {"users": {"owner": {"email": "owner@example.com"}}}, {})
    req = SimpleNamespace(user_id=identity[0], conv_id=identity[1], turn=turn)
    if error:
        with pytest.raises(live.StopPilot, match=error):
            asyncio.run(runtime.mcp_client.call_tool(tool, req, args))
        assert not forwarded
    else:
        assert asyncio.run(runtime.mcp_client.call_tool(tool, req, args)) == {"success": True}
        assert forwarded == [("get_user_details", req, {})]


class Script:
    """The SDK serializes this fixture through the same entry point and ledger as live."""

    def __init__(self, case, seed, spec, duplicate=False):
        self.case, self.spec, self.duplicate = case, spec, duplicate
        order = seed["orders"][spec.args["order_id"]]
        self.email = seed["users"][order["user_id"]]["email"]
        self.gate = None
        self.queues = {}
        self.count = 0

    def begin(self, gate, turn):
        self.gate = gate
        spec = self.spec
        identity = ("find_user_id_by_email", {"email": self.email})
        read = lambda oid: ("get_order_details", {"order_id": oid})
        order = read(spec.args["order_id"])
        kb = lambda step: ("search_knowledge_base", {"query": STEP_QUERY[step.replace("-", "")], "top_k": 5})
        skill = ("load_skill", {"name": "return_delivered_order" if self.case == "L3" else spec.tool})
        queue = []
        if turn in spec.previews:
            args = spec.previews[turn]
            queue = [read(args["order_id"]), skill, (spec.tool, args)]
        if turn == spec.confirm:
            queue = [skill, (spec.tool, spec.args)]
        if self.case == "L3":
            queue = {1: [kb("PAIR-01")], 2: [kb("PAIR-02")], 5: [identity, ("get_user_details", {})], 6: [order]}.get(turn, queue)
        elif turn == 1:
            queue = [identity, *queue]
        if self.case == "L2" and turn == 3:
            queue = [order]
        if self.duplicate and turn == 5:
            queue = [(spec.tool, spec.args)]
        self.queues[turn] = list(queue)

    def __call__(self, request):
        gate = self.gate
        self.count += 1
        turn, stage = gate.turn, gate.stage
        body = json.loads(request.content)
        spec = self.spec
        if stage == "roles":
            allowed = {row["name"] for row in body.get("tools", [])}
            queue = self.queues[turn]
            if queue and queue[0][0] in allowed:
                return response(self.count, tool=queue.pop(0))
            if self.case == "L3" and turn in (1, 2):
                step = f"RRV2.SUP.PAIR0{turn}"
                evidence = json.dumps(body["messages"], ensure_ascii=False)
                answer = ("先检查耳机是否通电，并确认目标设备已开启蓝牙。" if turn == 1 else
                          "检查耳机是否仍与其他设备保持连接，如有连接，先断开后再试。")
                return response(self.count, answer + (f" [{step}]" if step in evidence else ""))
            if self.case == "L2" and turn == 3:
                return response(self.count, "订单已取消，系统已登记退款。尚无到账信息。")
            return response(self.count, "已核对相关订单和所需信息。")
        if stage == "intent":
            code = ("order_status" if self.case == "L2" and turn == 3 or self.case == "L3" and turn == 6
                    else "query" if self.case == "L3" and turn in (1, 2, 5) else "refund")
            return response(self.count, json.dumps({"intent": code, "confidence": 1}))
        if stage == "confirm":
            pending = json.loads(body["messages"][-1]["content"])["pending_actions"]
            return response(self.count, json.dumps({"decisions": [
                {"op_id": row["op_id"], "approved": turn == spec.confirm} for row in pending]}))
        if stage == "plan" and self.case == "L1" and turn == 3:
            return response(self.count, json.dumps({"clarify": {"reason": "target",
                                                                "quote": spec.messages[turn - 1]}}))
        if stage == "plan" and turn in spec.previews:
            kind = "return" if self.case == "L3" else "cancel"
            return response(self.count, json.dumps({"add": [
                {"kind": kind, "order_id": spec.previews[turn]["order_id"],
                 "quote": spec.messages[turn - 1], "summary": "fixed scenario request"}]}, ensure_ascii=False))
        if stage == "retrieval":
            prompt = body["messages"][-1]["content"]
            match = re.search(r'原始查询: "(.*)"', prompt)
            return response(self.count, json.dumps([match[1]] if match else [], ensure_ascii=False))
        if stage == "memory" and body["max_tokens"] == 2048:
            return response(self.count, '{"preferences":[],"entities":{}}')
        return response(self.count, "{}")


@pytest.mark.parametrize(("case", "duplicate"), [("L1", False), ("L2", False), ("L3", False), ("L1", True), ("L1", "malformed_first"), ("L1", "malformed_confirm")])
def test_exact_checkout_and_real_mcp_over_mock_sdk(case, duplicate, tmp_path, monkeypatch):
    fixture = os.getenv("RR_FINAL_TEST_CONFIG")
    if not fixture:
        pytest.skip("requires pinned synthetic assets and the final evaluation checkout")
    config = json.loads(Path(fixture).read_text())
    if case == "L3" and not config.get("qwen_models"):
        pytest.skip("requires real isolated F2 services and pinned local models")
    paths = {name: Path(config[name]) if config.get(name) else None for name in
             ("manifest", "seed", "policy", "qwen_python", "qwen_models")}
    args = SimpleNamespace(**paths, case=case, batch=tmp_path / "batch",
                           reviewed_sha=config["sha"], reviewed_tree=config["tree"],
                           approve_paid=f"{live.MODEL}:{case}:CNY{live.CASE_CAPS[case]}:{config['sha']}",
                           price_checked_on=datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
                           price_table=live.RATE)
    seed, spec = scenarios.load(case, args.manifest, args.seed, args.policy)
    script = Script(case, seed, spec, duplicate is True)

    def mocked_request(request):
        invalid_turn = {"malformed_first": 1, "malformed_confirm": 4}.get(duplicate)
        if script.gate.stage == "plan" and script.gate.turn == invalid_turn:
            script.count += 1
            return response(script.count, "not a JSON plan")
        return script(request)
    original = live.Gate.begin

    def begin(gate, turn):
        original(gate, turn)
        script.begin(gate, turn)

    monkeypatch.setattr(live.Gate, "begin", begin)
    logging.disable(logging.CRITICAL)
    try:
        result = asyncio.run(live.run(args, transport=httpx.MockTransport(mocked_request)))
    finally:
        logging.disable(logging.NOTSET)
    assert result["simulation"] and result["sdk_requests_sent"] == script.count and script.count > 0
    report = json.loads((args.batch / case / "business.json").read_text())
    if duplicate in {"malformed_first", "malformed_confirm"}:
        assert result["status"] == "FAIL", result
        assert result["reason"] in {"request_plan_invalid", "mcp_rejected"}
        assert report["committed_operations"] == 0
        with sqlite3.connect(args.batch / case / "retail.sqlite") as db:
            assert db.execute("SELECT count(*) FROM action_operations").fetchone()[0] == 0
            processed = db.execute("SELECT processed_turn FROM request_plan").fetchone()[0]
            assert processed == (0 if duplicate == "malformed_first" else 3)
        trace = (args.batch / case / "tools.jsonl").read_text(encoding="utf-8").splitlines()
        invalid_turn = 1 if duplicate == "malformed_first" else 4
        assert not any(row["turn"] == invalid_turn and row["tool"] == spec.tool and row.get("success")
                       for row in map(json.loads, trace))
        return
    if duplicate:
        assert result["status"] == "FAIL" and result["reason"] == "mcp_scope_or_duplicate_write", result
    else:
        assert result["status"] == "AUTO_PASS" and result["accounting_complete"], result
    assert report["committed_operations"] == 1
    if case == "L1":
        exchanges = [json.loads(row) for row in (args.batch / case / "turns.jsonl").read_text(
            encoding="utf-8").splitlines()]
        withdrawal = exchanges[2]
        assert "已撤回待确认操作" in withdrawal["reply"]
        assert "你指的是哪项请求" not in withdrawal["reply"]
    if case == "L3":
        trace = (args.batch / case / "tools.jsonl").read_text(encoding="utf-8").splitlines()
        tools = [json.loads(line) for line in trace]
        assert any(row["turn"] == 5 and row["tool"] == "get_user_details" and row["success"] for row in tools)
        assert not any(row["action_status"] == "executed" and row["turn"] < spec.confirm for row in tools)
    assert "fixture-key" not in "".join(path.read_text() for path in (args.batch / case).glob("*.jsonl"))
