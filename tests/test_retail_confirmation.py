"""确认分类器：只采纳已知操作的明确判定，漏判默认不批准，失败时交由规则回退。"""
import asyncio

import pytest

from agents.retail_confirmation import classify_confirmations


class _Client:
    def __init__(self, text=None, error=None):
        self.text, self.error = text, error
        self.messages = self

    async def create(self, **kwargs):
        if self.error:
            raise self.error
        block = type("B", (), {"type": "text", "text": self.text})()
        return type("R", (), {"content": [block], "stop_reason": "end_turn"})()


PENDING = [{"op_id": "OP-1", "display_text": "cancel"}, {"op_id": "OP-2", "display_text": "address"}]


def test_unknown_and_missing_operations_are_not_approved():
    client = _Client('{"decisions": [{"op_id": "OP-1", "approved": true}, {"op_id": "OP-9", "approved": true}]}')
    result = asyncio.run(classify_confirmations(client, "m", "yes", "", PENDING))
    assert {r["op_id"]: r["approved"] for r in result} == {"OP-1": True, "OP-2": False}


def test_failure_returns_none_for_rule_fallback():
    assert asyncio.run(classify_confirmations(_Client(error=RuntimeError("x")), "m", "yes", "", PENDING)) is None
    assert asyncio.run(classify_confirmations(_Client("not json"), "m", "yes", "", PENDING)) is None


class _ScriptedModel:
    """Drive the normal Agent loops while leaving MCP and SQLite real."""

    def __init__(self):
        self.approved = False
        self.tool = None
        self.sequence = 0
        self.confirmation_inputs = []

    def client(self, ledger, stage, count_turn=False, thinking=None):
        from types import SimpleNamespace

        from evaluation.retail_ledger import BudgetedClient

        async def create(**kwargs):
            import json

            self.sequence += 1
            block = None
            if stage == "confirm":
                payload = json.loads(kwargs["messages"][-1]["content"])
                op_ids = [op["op_id"] for op in payload["pending_actions"]]
                self.confirmation_inputs.append(op_ids)
                text = json.dumps({"decisions": [
                    {"op_id": op_id, "approved": self.approved} for op_id in op_ids
                ]})
            elif stage == "intent":
                text = '{"intent":"refund","confidence":1,"reasoning":"scripted test"}'
            elif self.tool is not None:
                block = SimpleNamespace(type="tool_use", id=f"tool-{self.sequence}",
                                        name="cancel_pending_order", input=self.tool)
                self.tool = None
            else:
                text = "Please review the requested operation."
            return SimpleNamespace(
                content=[block or SimpleNamespace(type="text", text=text)],
                stop_reason="tool_use" if block else "end_turn",
                usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            )

        class Client(BudgetedClient):
            def for_stage(client, name, count_turn=None):
                return self.client(ledger, name, client.count_turn if count_turn is None else count_turn, thinking)

        return Client(SimpleNamespace(messages=SimpleNamespace(create=create)), ledger, stage, count_turn, thinking)


@pytest.fixture
def cancellation_runtime(tmp_path, monkeypatch):
    import json

    from agents import retail_runtime
    from evaluation.harness import config

    if not config.SEED_PATH.is_file() or not config.POLICY_PATH.is_file():
        pytest.skip("requires the local public retail seed and policy")
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    order = next(order for order in seed["orders"].values() if order["status"] == "pending")
    model = _ScriptedModel()
    for name, value in {
        "ANTHROPIC_API_KEY": "unused-test-key", "ANTHROPIC_BASE_URL": "", "LLM_MODEL": "scripted",
        "RETAIL_SEED_PATH": str(config.SEED_PATH), "RETAIL_POLICY_PATH": str(config.POLICY_PATH),
        "RETAIL_BUDGET_CNY": "1", "RETAIL_INPUT_CNY_PER_MTOK": "1", "RETAIL_OUTPUT_CNY_PER_MTOK": "1",
        "RETAIL_DB_PATH": str(tmp_path / "retail.sqlite"), "RETAIL_CHECKPOINT_PATH": str(tmp_path / "checkpoints.sqlite"),
        "RETAIL_BUDGET_LEDGER": str(tmp_path / "ledger.sqlite"), "RETAIL_EVENT_LOG": str(tmp_path / "events.jsonl"),
        "RETAIL_MCP_STDERR_LOG": str(tmp_path / "mcp.log"), "RETAIL_RUN_ID": "confirmation-test",
        "RETAIL_ENABLE_MEMORY": "false", "RETAIL_ENABLE_KNOWLEDGE": "false", "RETAIL_SUPPORT_ENABLED": "false",
        "RETAIL_TASK_FACTS": "false", "RETAIL_REQUEST_PLAN": "false", "RETAIL_SKILL_MODE": "inline",
        "RETAIL_WORKFLOW_MODE": "langgraph", "RETAIL_LANGUAGE": "en", "RETAIL_CONTEXT_MODE": "window",
    }.items():
        monkeypatch.setenv(name, value)

    def build_client(*, ledger, stage, count_turn=False, thinking=None, **_):
        return model.client(ledger, stage, count_turn, thinking)

    monkeypatch.setattr(retail_runtime, "build_budgeted_client", build_client)

    def build(mode, language="en"):
        monkeypatch.setenv("RETAIL_AGENT_MODE", mode)
        monkeypatch.setenv("RETAIL_LANGUAGE", language)
        return retail_runtime.build_retail_runtime(retail_runtime.RetailRuntimeConfig.from_env())

    return build, model, order, seed["users"][order["user_id"]]["email"]


@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("scenario", ["withdraw", "generic_yes", "reapply", "restart", "confirm"])
def test_cancel_order_confirmation_lifecycle(cancellation_runtime, mode, scenario):
    build, model, order, email = cancellation_runtime
    order_id = order["order_id"]
    args = {"order_id": order_id, "reason": "ordered by mistake"}

    async def scenario_run():
        runtime = build(mode)
        await runtime.start()
        try:
            runtime.store.begin_turn("client", "conv")
            assert runtime.store.find_user_by_email("client", "conv", email)["success"]
            before = runtime.store.business_snapshot()["orders"][order_id]

            def events(kind):
                return [e for e in runtime.store.list_events("client", "conv") if e["event_type"] == kind]

            async def send(message, *, propose=True, approved=False):
                model.tool = args if propose else None
                model.approved = approved
                return await runtime.service.handle_turn(message, "client", "conv")

            def displayed_id():
                pending = runtime.store.active_pending("client", "conv")
                assert len(pending) == 1 and pending[0]["status"] == "displayed"
                return pending[0]["op_id"]

            request = f"Please cancel order {order_id}; I ordered it by mistake."
            assert (await send(request)).tool_traces[0]["result"]["action_status"] == "pending_confirmation"
            original = displayed_id()
            assert runtime.store.business_snapshot()["orders"][order_id] == before

            if scenario == "confirm":
                await send("Not yet, please wait.")
                assert displayed_id() == original
                assert not events("cancel_executed")
                await send("Yes, please proceed with the cancellation.", approved=True)
                await send("Yes, go ahead.", approved=True)
                assert [event["op_id"] for event in events("cancel_executed")] == [original]
                assert runtime.store.business_snapshot()["orders"][order_id]["status"] == "cancelled"
                return

            mcp_before = runtime.mcp_client.call_count
            withdrawal = await send("Actually, never mind. Don't cancel the order.", approved=True)
            assert runtime.store.business_snapshot()["orders"][order_id] == before
            if scenario == "withdraw":
                assert withdrawal.workflow["resumed"]
                assert "cancel_return" in withdrawal.workflow["node_path"]
                assert model.confirmation_inputs == []
                assert runtime.mcp_client.call_count == mcp_before
                assert runtime.store.active_pending("client", "conv") == []
                assert [event["op_id"] for event in events("cancel_cancelled")] == [original]
                assert not events("cancel_executed")
                return

            if scenario == "restart":
                await runtime.close()
                runtime = build(mode)
                await runtime.start()

            if scenario in {"generic_yes", "restart"}:
                # Simulate a stale approval for the old operation even if the
                # classifier no longer sees it among the active records.
                next_turn = runtime.store.current_turn("client", "conv") + 1
                runtime.store.record_confirmation_decisions(
                    "client", "conv", next_turn, [{"op_id": original, "approved": True}], "test",
                )
                result = await send("Yes, go ahead.", approved=True)
                assert result.tool_traces and "cancel_pending_order" in result.tools_used
                assert not events("cancel_executed")
                assert runtime.store.business_snapshot()["orders"][order_id] == before
                assert [event["op_id"] for event in events("cancel_cancelled")] == [original]
                assert model.confirmation_inputs == []
                assert runtime.store.active_pending("client", "conv") == []
                return

            await send(request)
            renewed = displayed_id()
            assert renewed != original
            assert not events("cancel_executed")
            assert runtime.store.business_snapshot()["orders"][order_id] == before
            await send("Yes, please proceed with the cancellation.", approved=True)
            assert [event["op_id"] for event in events("cancel_executed")] == [renewed]
        finally:
            await runtime.close()

    asyncio.run(scenario_run())


def test_withdrawal_targets_preserve_other_orders_and_distinguish_delay():
    from mcp_tools.retail_store import withdrawal_targets

    pending = [
        {"op_id": "OP-1", "kind": "cancel", "order_id": "#W0000123"},
        {"op_id": "OP-2", "kind": "cancel", "order_id": "#W0000456"},
    ]
    assert withdrawal_targets("Don't cancel order #W0000123.", pending) == ["OP-1"]
    assert withdrawal_targets("Please withdraw all pending requests.", pending) == ["OP-1", "OP-2"]
    assert withdrawal_targets("Withdraw all pending requests for order #W0000123.", pending) == ["OP-1"]
    assert withdrawal_targets("Don't cancel order #W0000123. Don't return order #W0000456.", pending) == []
    assert withdrawal_targets("Never mind.", pending) == []
    assert withdrawal_targets("撤销刚才的申请，不要取消订单。", pending[:1]) == ["OP-1"]
    for message in (
        "No, not yet. Please wait.",
        "Yes, please cancel the order.",
        "Could you withdraw the cancellation request?",
        "You said don't cancel the order.",
        "确认取消订单",
    ):
        assert withdrawal_targets(message, pending[:1]) is None
    assert withdrawal_targets("Don't cancel order #W0000999.", pending) == []
    assert withdrawal_targets("不要取消订单了", pending[:1]) == ["OP-1"]
    assert withdrawal_targets("不要取消订单了", pending) == []
    with_return = [pending[0], {**pending[1], "kind": "return"}]
    assert withdrawal_targets("取消退货 #W0000456。", with_return) == ["OP-2"]
    assert withdrawal_targets("取消退货 #W0000123。", with_return) == []


def test_chinese_cancel_confirmation_rule_matches_only_the_displayed_action():
    from mcp_tools.retail_store import evaluate_confirmation

    cancel = {"op_id": "OP-1", "kind": "cancel", "order_id": "#W0000123"}
    other = {"op_id": "OP-2", "kind": "modify_address", "order_id": "#W0000456"}
    assert evaluate_confirmation("确认取消订单", cancel, [cancel]).approved
    assert not evaluate_confirmation("确认取消订单", other, [other]).approved
    assert not evaluate_confirmation("确认取消订单", cancel, [cancel, other]).approved
    assert evaluate_confirmation("确认取消订单 #W0000123", cancel, [cancel, other]).approved
    assert not evaluate_confirmation("不要取消订单了", cancel, [cancel]).approved


def test_chinese_confirmation_and_scoped_withdrawal(cancellation_runtime):
    import json

    from evaluation.harness.config import SEED_PATH

    build, model, _, _ = cancellation_runtime
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    orders_by_owner = {}
    for order in seed["orders"].values():
        if order["status"] == "pending":
            orders_by_owner.setdefault(order["user_id"], []).append(order)
    owner, orders = next((owner, orders) for owner, orders in orders_by_owner.items() if len(orders) >= 2)
    first, second = (order["order_id"] for order in orders[:2])

    async def run():
        runtime = build("multi", language="zh")
        classifier = runtime.service.confirmation_client
        # Also exercise deterministic confirmation when no classifier is available.
        runtime.service.confirmation_client = None
        await runtime.start()
        try:
            store = runtime.store
            store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", seed["users"][owner]["email"])["success"]

            async def send(order_id, message):
                model.tool = {"order_id": order_id, "reason": "ordered by mistake"}
                return await runtime.service.handle_turn(message, "client", "conv")

            for order_id in (first, second):
                result = await send(order_id, f"麻烦办理订单 {order_id} 的取消手续")
                assert len(result.prepared_op_ids) == 1
            pending = {p["order_id"]: p["op_id"] for p in store.active_pending("client", "conv")}

            calls_before = runtime.mcp_client.call_count
            ambiguous = await send(first, "不要取消订单了")
            assert not ambiguous.success and "请指明" in ambiguous.response
            assert {p["op_id"] for p in store.active_pending("client", "conv")} == set(pending.values())

            # The older return-flow heuristic must not withdraw unrelated orders.
            runtime.service.confirmation_client = classifier
            model.approved = True
            unclear = await send(first, f"请帮我取消退货 {first}")
            runtime.service.confirmation_client = None
            assert not unclear.success and "请指明" in unclear.response
            assert {p["op_id"] for p in store.active_pending("client", "conv")} == set(pending.values())

            await send(first, f"不要取消订单 {first} 了")
            assert runtime.mcp_client.call_count == calls_before
            assert [p["op_id"] for p in store.active_pending("client", "conv")] == [pending[second]]

            result = await send(second, "确认取消订单")
            assert "cancel_pending_order" in result.tools_used
            events = [(e["event_type"], e["op_id"]) for e in store.list_events("client", "conv")]
            assert ("cancel_cancelled", pending[first]) in events
            assert [op_id for kind, op_id in events if kind == "cancel_executed"] == [pending[second]]
            orders = store.business_snapshot()["orders"]
            assert orders[first]["status"] == "pending" and orders[second]["status"] == "cancelled"
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("winner", ["withdrawal", "execution"])
def test_withdrawal_and_write_transactions_report_the_winner(cancellation_runtime, monkeypatch, winner):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from threading import Event

    from mcp_tools.retail_store import RetailStore

    build, model, order, email = cancellation_runtime
    args = {"order_id": order["order_id"], "reason": "ordered by mistake"}
    tool = "cancel_pending_order"

    async def run():
        runtime = build("single")
        await runtime.start()
        try:
            store = runtime.store
            turn = store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", email)["success"]
            prepared = store.write_action("client", "conv", tool, args, "")
            op_id = prepared["op_id"]
            assert store.mark_pending_displayed("client", "conv", op_id, turn, False)
            stale = store.active_pending("client", "conv")[0]
            peer = RetailStore(store.db_path, store.seed_path, language="en")
            execution_turn = store.begin_turn("client", "conv")
            store.record_confirmation_decisions(
                "client", "conv", execution_turn, [{"op_id": op_id, "approved": True}], "test",
            )

            original_cancel = store.cancel_pending
            original_tx = store._tx
            original_peer_tx = peer._tx
            original_event = store._event
            original_peer_event = peer._event
            winner_has_lock = Event()
            loser_requests_lock = Event()

            def hold_transaction(event_writer, *event_args, **event_kwargs):
                event_writer(*event_args, **event_kwargs)
                winner_has_lock.set()
                assert loser_requests_lock.wait(10), "competing transaction never started"

            @contextmanager
            def competing_tx(transaction):
                assert winner_has_lock.wait(10), "winning transaction never reached its event"
                loser_requests_lock.set()
                with transaction() as connection:
                    yield connection

            def execute():
                return peer._execute_action("client", "conv", "cancel", stale, "Yes, go ahead.", execution_turn)

            def cancel(*pos, **kw):
                with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
                    if winner == "execution":
                        patch.setattr(peer, "_event", lambda *a, **k: hold_transaction(original_peer_event, *a, **k))
                        patch.setattr(store, "_tx", lambda: competing_tx(original_tx))
                    else:
                        patch.setattr(store, "_event", lambda *a, **k: hold_transaction(original_event, *a, **k))
                        patch.setattr(peer, "_tx", lambda: competing_tx(original_peer_tx))
                    future = pool.submit(execute)
                    count = original_cancel(*pos, **kw)
                    executed = future.result(timeout=15)
                    assert executed["success"] == (winner == "execution")
                    return count

            monkeypatch.setattr(store, "cancel_pending", cancel)
            model.approved = True
            calls_before = runtime.mcp_client.call_count
            result = await runtime.service.handle_turn("Don't cancel the order.", "client", "conv")

            events = [e["event_type"] for e in store.list_events("client", "conv") if e["op_id"] == op_id]
            assert runtime.mcp_client.call_count == calls_before
            assert store.active_pending("client", "conv") == []
            status = store.business_snapshot()["orders"][args["order_id"]]["status"]
            if winner == "withdrawal":
                assert status == "pending"
                assert events.count("cancel_cancelled") == 1 and "cancel_executed" not in events
                assert result.success and "withdrawn" in result.response
            else:
                assert status == "cancelled"
                assert events.count("cancel_executed") == 1 and "cancel_cancelled" not in events
                assert not result.success
                assert "was carried out as confirmed" in result.response
                assert "was withdrawn" not in result.response and "nothing was changed" not in result.response
        finally:
            await runtime.close()

    asyncio.run(run())
