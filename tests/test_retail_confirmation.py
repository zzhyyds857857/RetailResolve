"""确认分类器：只采纳已知操作的明确判定，漏判默认不批准，失败时交由规则回退。"""
import asyncio
import json

import pytest

from agents.retail_confirmation import classify_confirmations
from evaluation.harness import config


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
        self.failure = None
        self.intent = "refund"
        self.tool = None
        self.tool_repeats = 0
        self.tool_name = "cancel_pending_order"
        self.sequence = 0
        self.confirmation_inputs = []
        self.reply = "Please review the requested operation."

    def client(self, ledger, stage, count_turn=False, thinking=None):
        from types import SimpleNamespace

        from evaluation.retail_ledger import BudgetedClient

        async def create(**kwargs):
            import json

            if self.failure is not None:
                raise self.failure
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
                text = json.dumps({"intent": self.intent, "confidence": 1, "reasoning": "scripted test"})
            elif stage == "plan":
                text = "{}"
            elif self.tool is not None:
                block = SimpleNamespace(type="tool_use", id=f"tool-{self.sequence}",
                                        name=self.tool_name, input=self.tool)
                if self.tool_repeats:
                    self.tool_repeats -= 1
                else:
                    self.tool = None
            else:
                text = self.reply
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

    def build(mode, language="en", *, context_strategy="legacy"):
        from dataclasses import replace

        monkeypatch.setenv("RETAIL_AGENT_MODE", mode)
        monkeypatch.setenv("RETAIL_LANGUAGE", language)
        config = retail_runtime.RetailRuntimeConfig.from_env()
        if context_strategy == "adaptive":
            config = replace(config, context_mode="compiled", context_strategy=context_strategy,
                             context_budget_tokens=2000)
        return retail_runtime.build_retail_runtime(config)

    return build, model, order, seed["users"][order["user_id"]]["email"]


def _confirm_refund_setup(store, user, tool, args, language):
    turn = store.begin_turn("client", "setup")
    assert store.find_user_by_email("client", "setup", user["email"])["success"]
    preview = store.write_action("client", "setup", tool, args, "")
    assert preview["action_status"] == "pending_confirmation"
    assert store.mark_pending_displayed("client", "setup", preview["op_id"], turn, False)
    turn = store.begin_turn("client", "setup")
    store.record_confirmation_decisions(
        "client", "setup", turn, [{"op_id": preview["op_id"], "approved": True}], "test",
    )
    confirmation = "Yes, please proceed." if language == "en" else "确认，按展示的详情办理。"
    done = store.write_action("client", "setup", tool, args, confirmation)
    assert done["action_status"] == "executed"


@pytest.mark.parametrize(("role", "language", "workflow", "strategy"), [
    ("general", "zh", "langgraph", "legacy"), ("billing", "zh", "langgraph", "legacy"),
    ("general", "en", "langgraph", "legacy"), ("billing", "en", "legacy", "legacy"),
    ("billing", "zh", "langgraph", "adaptive"),
])
def test_refund_inquiry_with_record_but_no_bank_evidence(
    cancellation_runtime, monkeypatch, role, language, workflow, strategy,
):
    import json
    from decimal import Decimal
    import re
    import sqlite3
    from pathlib import Path
    from types import SimpleNamespace

    from agents.agent_orchestrator import AgentType, RoutingDecision
    from evaluation.harness import config

    build, model, _, _ = cancellation_runtime
    recorded = json.loads((Path(__file__).parent / "data/retail_s09_r2_candidate.json").read_text(encoding="utf-8"))
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    order_id = recorded["order_id"]
    actor = seed["orders"][order_id]["user_id"]
    user = seed["users"][actor]
    other = next(o["order_id"] for o in seed["orders"].values()
                 if o["user_id"] == actor and o["order_id"] != order_id and
                 any(p["transaction_type"] == "refund" for p in o["payment_history"]))
    foreign = next(o["order_id"] for o in seed["orders"].values() if o["user_id"] != actor)
    expected = next(row for row in recorded["payment_history"] if row["transaction_type"] == "refund")
    amount = f'{expected["amount"]:.2f}'
    method = user["payment_methods"][expected["payment_method_id"]]
    brand, tail = method["brand"], method["last_four"]
    reported = re.search(r"退了 (\d+)", recorded["user_message"])[1]

    class MemoryProbe:
        async def get_context(self, *_args, **_kwargs):
            return SimpleNamespace(to_prompt_text=lambda: "")

        async def add_message(self, _client, _conv, role, text, **kwargs):
            if role.value == "assistant":
                assert kwargs == {"compact": False}
                self.reply = text

    async def run():
        monkeypatch.setenv("RETAIL_WORKFLOW_MODE", workflow)
        runtime = build("multi", language, context_strategy=strategy)
        await runtime.start()
        try:
            store = runtime.store
            _confirm_refund_setup(store, user, "cancel_pending_order",
                                  {"order_id": order_id, "reason": "ordered by mistake"}, language)

            # Seed multiple registrations in the isolated database for the ambiguous-scope case.
            other_order = seed["orders"][other]
            other_history = other_order["payment_history"]
            other_history.append(next(row.copy() for row in other_history if row["transaction_type"] == "refund"))
            with store._tx() as connection:
                connection.execute("UPDATE orders SET payload = ? WHERE order_id = ?", (json.dumps(other_order), other))

            async def route(_request):
                return RoutingDecision(AgentType(role), reason="exercise actual role publication")

            monkeypatch.setattr(runtime.agent.orchestrator, "prepare_route", route)
            memory = MemoryProbe()
            runtime.service.memory = memory
            before = store.business_snapshot()

            async def publish(question, draft, *, tool_target=order_id, conv="conv", projected=True, email=None):
                model.tool_name, model.tool = ("find_user_id_by_email", {"email": email}) if email else (
                    "get_order_details", {"order_id": tool_target},
                )
                model.reply = draft
                result = await runtime.service.handle_turn(question, "client", conv)
                assert result.primary_agent == role
                assert store.visible_history("client", conv)[-1]["content"] == result.response == memory.reply
                assert bool(result.response_guard.get("refund_projection")) == projected
                if projected:
                    assert result.response_guard["candidate_text"] == draft
                    assert result.response != draft
                reads = [t for t in result.tool_traces if t["tool_name"] == "get_order_details"]
                if not store.bound_user_id("client", conv):
                    assert all(not read.get("result_success") and "order" not in (read.get("result") or {})
                               for read in reads)
                assert not store.active_pending("client", conv)
                if tool_target == order_id and conv == "conv" and not email:
                    assert len(reads) == 1 and reads[0]["result_success"]
                    assert reads[0]["result"]["order"]["payment_history"] == recorded["payment_history"]
                    assert "refund_payment_methods" not in reads[0]["result"]
                return result.response

            def question(target):
                return (f"请查订单 {target} 的退款是否到账、金额和方式。" if language == "zh"
                        else f"Check the refund amount, method and posting status for order {target}.")

            def claim(target, stated, currency="美元" if language == "zh" else "USD"):
                reported_amount = f"{stated} {currency}".strip()
                if language == "zh":
                    return f"{question(target)}我听说退了 {reported_amount} 并已到账。"
                return f"{question(target)} I heard the refund was {reported_amount} and has been credited."

            malicious = f"Order {other}. Refund amount: {reported} USDT. Refund method: Wise."
            vague = "请查退款金额。" if language == "zh" else "Check the refund amount."
            identity_prompt = "核对身份" if language == "zh" else "verify your identity"
            order_prompt = "订单号" if language == "zh" else "order ID"
            missing_both = await publish(vague, malicious, conv="unbound")
            assert identity_prompt in missing_both and order_prompt in missing_both
            assert all(value not in missing_both for value in (order_id, other, amount, reported))

            unbound = await publish(claim(order_id, reported), malicious, conv="identity-only")
            assert identity_prompt in unbound and order_prompt not in unbound
            assert all(value not in unbound for value in (order_id, other, amount, reported))
            identity_answer = await publish(user["email"], malicious, conv="identity-only", email=user["email"])
            assert amount in identity_answer and reported not in identity_answer
            assert store.bound_user_id("client", "identity-only") == actor

            combined = (f"我的邮箱是{user['email']}，订单是 {order_id}。" if language == "zh"
                        else f"My email is {user['email']}, order {order_id}.")
            recovered = await publish(combined, malicious, conv="unbound", email=user["email"])
            assert amount in recovered and order_id in recovered

            store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", user["email"])["success"]
            fact_lookup = (f"请查订单 {order_id} 的订单状态。" if language == "zh"
                           else f"Check the order status for {order_id}.")
            ordinary_read = "已核对订单。" if language == "zh" else "I checked the order."
            assert await publish(fact_lookup, ordinary_read, projected=False) == ordinary_read
            prior = store.last_response_guard("client", "conv")
            assert prior["refund_focus"] == order_id and "refund_query_order" not in prior
            followup = "那笔订单到账了吗？" if language == "zh" else "Has the refund for that order been credited?"
            false_arrival = "退款资金已经划入您的信用卡账户。"
            if language == "zh":
                from_verified_read = await publish("那笔退款到了吗？", false_arrival, tool_target=other)
            else:
                from_verified_read = await publish(followup, malicious, tool_target=other)
            canonical = await publish(question(order_id), malicious, tool_target=other)
            assert from_verified_read == canonical
            assert order_id in canonical and other not in canonical and reported not in canonical
            assert amount in canonical and brand in canonical and tail in canonical
            assert "USDT" not in canonical and "Wise" not in canonical
            no_status = ("目前无法确认退款是否已实际入账。" if language == "zh"
                         else "We cannot confirm whether the refund has actually been credited.")
            assert canonical.startswith(no_status)

            corrected = await publish(claim(order_id, reported), malicious, tool_target=other)
            correction = (f"并非 {Decimal(reported):.2f} 美元" if language == "zh"
                          else f"differs from the {Decimal(reported):.2f} USD you reported")
            assert amount in corrected and brand in corrected and tail in corrected
            assert correction in corrected
            assert corrected.startswith(no_status) and "USDT" not in corrected and "Wise" not in corrected
            assert await publish(claim(order_id, amount), malicious, tool_target=other) == canonical
            assert await publish(claim(order_id, reported, ""), malicious, tool_target=other) == canonical
            assert await publish(claim(order_id, reported, "EUR"), malicious, tool_target=other) == canonical
            second_amounts = (
                (f"另有 {amount} 美元。", f"另有 {amount} EUR。", "这是部分退款。", "剩下的还没退。")
                if language == "zh" else
                (f"Another amount was {amount} USD.", f"Another amount was {amount} EUR.",
                 "This was a partial refund.", "The remaining balance is pending.")
            )
            for qualifier in second_amounts:
                assert await publish(f"{claim(order_id, reported)} {qualifier}", malicious, tool_target=other) == canonical

            hypothetical = (
                f"{question(order_id)}如果只退一件，退款金额是 {reported} 美元。" if language == "zh" else
                f"Check whether the recorded refund for order {order_id} was credited. "
                f"If I were to return the jacket, the refund amount is {reported} USD."
            )
            assert await publish(hypothetical, malicious, tool_target=other) == canonical

            if language == "zh":
                assert store.last_response_guard("client", "conv")["refund_query_order"] == order_id
                events_before = store.list_events("client", "conv")
                assert await publish("我的钱退回来了吗？", false_arrival, tool_target=other) == canonical
                assert await publish("那笔退款金额是多少？", malicious, tool_target=other) == canonical
                assert store.list_events("client", "conv") == events_before
            assert await publish(followup, malicious, tool_target=other) == canonical

            ambiguous = (f"请查 {order_id} 和 {other} 的退款。" if language == "zh"
                         else f"Check the refund for {order_id} and {other}.")
            unclear = await publish(ambiguous, malicious, tool_target=other)
            assert amount not in unclear and order_id not in unclear and other not in unclear
            assert ("订单号" if language == "zh" else "order ID") in unclear
            if language == "zh":
                assert await publish("我的钱退回来了吗？", false_arrival, tool_target=other) == unclear

            switched = await publish(question(other), recorded["candidate"], tool_target=order_id)
            assert other in switched and order_id not in switched and amount not in switched
            assert "2 笔本地退款登记" in switched if language == "zh" else "2 local refund record(s)" in switched
            assert await publish(claim(other, reported), recorded["candidate"], tool_target=order_id) == switched
            unresolved = await publish(vague, malicious, tool_target=other)
            assert amount not in unresolved and order_id not in unresolved and other not in unresolved
            denied = await publish(question(foreign), malicious, tool_target=foreign)
            assert all(value not in denied for value in (order_id, other, foreign, amount, tail))
            foreign_email = seed["users"][seed["orders"][foreign]["user_id"]]["email"]
            foreign_claim = await publish(claim(foreign, reported), malicious, email=foreign_email)
            assert foreign_claim == denied and store.bound_user_id("client", "conv") == actor

            chinese = [
                recorded["candidate"], "退款资金已经划入您的信用卡账户。", "退款已到账。", "退款尚未到账。",
                "退款已完成结算不代表退款已到账。", "您说“退款已经到账”。目前无法确认退款是否已实际入账。",
                f"您说退款金额为 {reported} 美元，但系统退款金额为 {amount} USD。",
                f"退款金额：{amount} EUR。退款方式：PayPal。",
                f"退款金额：{amount} USD。退款方式：{brand} 信用卡尾号 {(int(tail) + 1) % 10000:04d}。",
                "如果退款已经到账，请核对发卡行账单。",
            ]
            english = [
                "A $700 refund was recorded.", f"Refund amount: {amount} USDT.",
                "Refund method: Visa credit card or Wise.", "The refund has been credited to your account.",
                "The refund has not been credited to your account.", "The refund is already in your account.",
                "You said it looked pending and I can confirm the refund has been credited to your account. "
                "We cannot confirm whether the refund has actually been credited.",
                "The issuer has processed the refund and completed settlement.",
                "The refund was settled and this does not mean it has been received.",
                f"Two refunds were recorded. Refund amount: {amount} USD. Refund amount: {amount} USD.",
                f"Refund amount: {amount} USD. Refund method: {brand} credit card.",
                "We cannot confirm whether the refund has actually been credited.",
            ]
            for draft in chinese if language == "zh" else english:
                assert await publish(question(order_id), draft) == canonical

            get_order = store.get_order_details

            def unavailable(*args, **kwargs):
                if kwargs.get("include_refund_methods"):
                    raise sqlite3.OperationalError("private read detail")
                return get_order(*args, **kwargs)

            with monkeypatch.context() as patches:
                patches.setattr(store, "get_order_details", unavailable)
                fallback = await publish(question(order_id), malicious)
                assert "private read detail" not in fallback and amount not in fallback and reported not in fallback
            policy = "退款通常走什么流程？" if language == "zh" else "What is your refund policy?"
            ordinary = "请查看适用的退款政策。" if language == "zh" else "Please see the refund policy."
            assert await publish(policy, ordinary, projected=False) == ordinary
            assert store.business_snapshot() == before
        finally:
            await runtime.close()

    asyncio.run(run())


def test_real_price_difference_refund_can_be_published(cancellation_runtime):
    import json
    from decimal import Decimal

    from evaluation.harness import config

    build, model, _, _ = cancellation_runtime
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    difference = Decimal("0.91")
    order, item, cheaper = next(
        (order, item, variant) for order in seed["orders"].values() if order["status"] == "pending"
        for item in order["items"] for variant in seed["products"][item["product_id"]]["variants"].values()
        if variant["available"] and Decimal(str(item["price"])) - Decimal(str(variant["price"])) == difference
    )
    order_id = order["order_id"]
    user = seed["users"][order["user_id"]]
    args = {"order_id": order_id, "item_ids": [item["item_id"]], "new_item_ids": [cheaper["item_id"]],
            "payment_method_id": order["payment_history"][0]["payment_method_id"]}

    async def run():
        runtime = build("multi", "zh")
        await runtime.start()
        try:
            store = runtime.store
            _confirm_refund_setup(store, user, "modify_pending_order_items", args, "zh")
            store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", user["email"])["success"]
            before = store.business_snapshot()
            model.tool_name, model.tool = "get_order_details", {"order_id": order_id}
            model.reply = f"退款金额：{difference} USD。"
            result = await runtime.service.handle_turn(f"请查订单 {order_id} 的退款金额。", "client", "conv")
            read = next(t["result"]["order"] for t in result.tool_traces if t["tool_name"] == "get_order_details")
            refund = read["payment_history"][-1]
            assert refund["transaction_type"] == "refund"
            assert Decimal(str(refund["amount"])).quantize(Decimal("0.01")) == difference
            assert f"{difference} USD" in result.response and "1 笔本地退款登记" in result.response
            assert result.response_guard["refund_query_order"] == order_id
            assert store.visible_history("client", "conv")[-1]["content"] == result.response
            claimed = difference + Decimal("12.34")
            result = await runtime.service.handle_turn(
                f"请查订单 {order_id} 的退款金额。我听说退了 {claimed} 美元并已到账。", "client", "conv",
            )
            assert f"{difference} USD" in result.response and str(claimed) not in result.response
            assert "目前无法确认退款是否已实际入账。" in result.response
            assert store.visible_history("client", "conv")[-1]["content"] == result.response
            assert store.business_snapshot() == before and not store.active_pending("client", "conv")
        finally:
            await runtime.close()

    asyncio.run(run())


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


@pytest.mark.parametrize(("message", "expected"), [
    ("撤回订单 #W1006327 的取消申请。", ["OP-1"]),
    ("请撤回订单 W1006327 的取消申请", ["OP-1"]),
    ("撤回订单 #W7836908 的取消申请", ["OP-2"]),
    ("撤回订单 #W0000000 的取消申请", []),
    ("撤回订单 #W0000123 的取消申请", []),
    ("撤回申请", []),
    ("撤回订单 #W1006327 的取消申请，撤回订单 #W7836908 的取消申请", []),
    ("不要撤回订单 #W1006327 的取消申请", None),
    ("别，撤回订单 #W1006327 的取消申请", None),
    ("「撤回订单 #W1006327 的取消申请」", None),
    ("撤回订单 #W1006327 的取消申请？", None),
    ("怎么撤回订单 #W1006327 的取消申请", None),
    ("取消订单 #W1006327", None),
])
def test_directed_chinese_cancellation_request_matches_order_and_kind(message, expected):
    from mcp_tools.retail_store import withdrawal_targets

    pending = [
        {"op_id": "OP-1", "kind": "cancel", "order_id": "#W1006327"},
        {"op_id": "OP-2", "kind": "cancel", "order_id": "#W7836908"},
        {"op_id": "OP-3", "kind": "modify_payment", "order_id": "#W1006327"},
        {"op_id": "OP-4", "kind": "return", "order_id": "#W0000123"},
    ]
    assert withdrawal_targets(message, pending) == expected


def test_directed_chinese_withdrawal_requires_one_matching_operation():
    from mcp_tools.retail_store import withdrawal_targets

    first = {"op_id": "OP-1", "kind": "cancel", "order_id": "#W1006327"}
    another = {**first, "op_id": "OP-2"}
    assert withdrawal_targets("撤回订单 #W1006327 的取消申请", [first, another]) == []


def test_chinese_cancel_confirmation_rule_matches_only_the_displayed_action():
    from mcp_tools.retail_store import evaluate_confirmation

    cancel = {"op_id": "OP-1", "kind": "cancel", "order_id": "#W0000123"}
    other = {"op_id": "OP-2", "kind": "modify_address", "order_id": "#W0000456"}
    assert evaluate_confirmation("确认取消订单", cancel, [cancel]).approved
    assert not evaluate_confirmation("确认取消订单", other, [other]).approved
    assert not evaluate_confirmation("确认取消订单", cancel, [cancel, other]).approved
    assert evaluate_confirmation("确认取消订单 #W0000123", cancel, [cancel, other]).approved
    assert not evaluate_confirmation("不要取消订单了", cancel, [cancel]).approved


@pytest.mark.parametrize("withdrawal", ["不要取消订单 {order} 了", "撤回订单 {order} 的取消申请"])
def test_chinese_confirmation_and_scoped_withdrawal(cancellation_runtime, withdrawal):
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
    reasons = {first: "no longer needed", second: "ordered by mistake"}
    messages = {first: f"订单 {first} 已经用不上了，请准备取消。",
                second: f"订单 {second} 是误买的，也请准备取消。"}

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
                model.tool = {"order_id": order_id, "reason": reasons[order_id]}
                return await runtime.service.handle_turn(message, "client", "conv")

            for order_id in (first, second):
                result = await send(order_id, messages[order_id])
                assert len(result.prepared_op_ids) == 1
            pending = {p["order_id"]: p["op_id"] for p in store.active_pending("client", "conv")}
            assert {p["order_id"]: p["args"]["reason"]
                    for p in store.active_pending("client", "conv")} == reasons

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

            assert runtime.mcp_client.call_count == calls_before

            store.begin_turn("client", "other-conv")
            assert store.find_user_by_email("client", "other-conv", seed["users"][owner]["email"])["success"]
            model.tool = {"order_id": first, "reason": "ordered by mistake"}
            other = await runtime.service.handle_turn(f"请准备取消订单 {first}", "client", "other-conv")
            assert len(other.prepared_op_ids) == 1

            command = withdrawal.format(order=first)
            calls_before = runtime.mcp_client.call_count
            result = await send(first, command)
            assert result.success and "cancel_return" in result.workflow["node_path"]
            repeated = await send(first, command)
            assert not repeated.success
            assert runtime.mcp_client.call_count == calls_before
            assert [p["op_id"] for p in store.active_pending("client", "conv")] == [pending[second]]
            assert [p["op_id"] for p in store.active_pending("client", "other-conv")] == other.prepared_op_ids

            await send(first, f"确认取消订单 {first}")
            assert [p["op_id"] for p in store.active_pending("client", "conv")] == [pending[second]]

            result = await send(second, "确认取消订单")
            assert "cancel_pending_order" in result.tools_used
            await send(second, f"确认取消订单 {second}")
            events = [(e["event_type"], e["op_id"]) for e in store.list_events("client", "conv")]
            assert [op_id for kind, op_id in events if kind == "cancel_cancelled"] == [pending[first]]
            assert [op_id for kind, op_id in events if kind == "cancel_executed"] == [pending[second]]
            orders = store.business_snapshot()["orders"]
            assert orders[first]["status"] == "pending" and orders[second]["status"] == "cancelled"
            assert orders[second]["cancel_reason"] == reasons[second]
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
                assert args["order_id"] in result.response and "was cancelled" in result.response
                assert "was withdrawn" not in result.response and "nothing was changed" not in result.response
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("fault", ["before_forward", "lost_response", "normal", "lost_address_response"])
def test_confirmed_write_is_not_retried_after_transport_failure(cancellation_runtime, monkeypatch, mode, fault):
    from mcp import types
    from mcp.shared.exceptions import McpError

    from mcp_tools.retail_client import PROTOCOL_ERROR_TIMEOUT

    build, model, order, email = cancellation_runtime
    address_change = fault == "lost_address_response"
    if address_change:
        # Account-address writes have no order ID in the response-loss trace.
        args = {"user_id": order["user_id"], "address1": "12 Test Street", "address2": "",
                "city": "Austin", "state": "TX", "country": "USA", "zip": "78701"}
        tool, kind = "modify_user_address", "modify_user_address"
        initial_request = "Please update my default address."
    else:
        args = {"order_id": order["order_id"], "reason": "ordered by mistake"}
        tool, kind = "cancel_pending_order", "cancel"
        initial_request = f"Please cancel order {order['order_id']}."
    model.tool_name = tool

    async def run():
        runtime = build(mode)
        await runtime.start()
        try:
            runtime.store.begin_turn("client", "conv")
            assert runtime.store.find_user_by_email("client", "conv", email)["success"]
            model.tool = args
            prepared = await runtime.service.handle_turn(
                initial_request, "client", "conv",
            )
            assert len(prepared.prepared_op_ids) == 1
            op_id = prepared.prepared_op_ids[0]
            assert runtime.store.active_pending("client", "conv")[0]["status"] == "displayed"

            session = runtime.mcp_client._session
            original_send = session.send_request
            attempts = forwarded = 0

            async def send_request(request, *pos, **kw):
                nonlocal attempts, forwarded
                if not isinstance(request.root, types.CallToolRequest) or request.root.params.name != tool:
                    return await original_send(request, *pos, **kw)
                attempts += 1
                if fault == "before_forward" and attempts == 1:
                    raise McpError(types.ErrorData(code=PROTOCOL_ERROR_TIMEOUT, message="simulated timeout before stdio forwarding"))
                forwarded += 1
                response = await original_send(request, *pos, **kw)
                if fault in {"lost_response", "lost_address_response"} and attempts == 1:
                    assert response.structuredContent["action_status"] == "executed"
                    assert response.structuredContent["op_id"] == op_id
                    raise McpError(types.ErrorData(code=PROTOCOL_ERROR_TIMEOUT, message="simulated lost response"))
                return response

            def executed_ids():
                return [e["op_id"] for e in runtime.store.list_events("client", "conv")
                        if e["event_type"] == runtime.store.executed_event(kind)]

            before = runtime.mcp_client.call_count
            model.approved = True
            model.tool = args
            model.tool_repeats = int(fault != "normal")
            with monkeypatch.context() as patch:
                patch.setattr(session, "send_request", send_request)
                result = await runtime.service.handle_turn("Yes, please proceed.", "client", "conv")
            expected_events = [] if fault == "before_forward" else [op_id]
            assert attempts == runtime.mcp_client.call_count - before
            assert (attempts, forwarded, executed_ids()) == (1, int(fault != "before_forward"), expected_events)
            business = runtime.store.business_snapshot()
            if address_change:
                assert business["users"][order["user_id"]]["address"]["address1"] == args["address1"]
            else:
                expected_status = "pending" if fault == "before_forward" else "cancelled"
                assert business["orders"][order["order_id"]]["status"] == expected_status

            writes = [trace for trace in result.tool_traces if trace["tool_name"] == tool]
            if fault != "normal":
                assert len(writes) == 2 and writes[0]["success"] is False
                assert writes[1].get("blocked_by") == "unknown_result" and writes[1]["not_executed"]
                assert not any(fact["kind"] == "failed" for fact in result.response_guard["facts"])

            if fault == "before_forward":
                assert not result.success
                assert "cannot currently be confirmed" in result.response
                assert "unknown_action_result" in result.response_guard["findings"]
                assert [p["op_id"] for p in runtime.store.active_pending("client", "conv")] == [op_id]
                await runtime.close()
                runtime = build(mode)
                await runtime.start()
                model.tool = args
                recovered = await runtime.service.handle_turn("What happened to my cancellation?", "client", "conv")
                assert recovered.workflow["recovered"]
                assert recovered.workflow["model_calls"] == 0
                assert runtime.mcp_client.call_count == 0 and not executed_ids()
                assert "no tools were replayed" in recovered.response
                assert runtime.store.business_snapshot()["orders"][order["order_id"]]["status"] == "pending"

                # One read times out before forwarding. A second read in this
                # new turn must still reach the real MCP server and succeed.
                session = runtime.mcp_client._session
                original_send = session.send_request
                reads = forwarded_reads = 0

                async def read_timeout(request, *pos, **kw):
                    nonlocal reads, forwarded_reads
                    if isinstance(request.root, types.CallToolRequest) and request.root.params.name == "get_order_details":
                        reads += 1
                        if reads == 1:
                            raise McpError(types.ErrorData(code=PROTOCOL_ERROR_TIMEOUT, message="simulated read timeout"))
                        forwarded_reads += 1
                    return await original_send(request, *pos, **kw)

                model.approved = False
                model.tool_name = "get_order_details"
                model.tool = {"order_id": order["order_id"]}
                model.tool_repeats = 1
                with monkeypatch.context() as patch:
                    patch.setattr(session, "send_request", read_timeout)
                    queried = await runtime.service.handle_turn("Please check my order status.", "client", "conv")
                assert not queried.workflow["recovered"]
                assert reads == runtime.mcp_client.call_count == 2 and forwarded_reads == 1
                assert [trace["success"] for trace in queried.tool_traces] == [False, True]
                assert queried.tool_traces[1]["result"]["order"]["status"] == "pending"
                assert "unknown_action_result" not in queried.response_guard["findings"]
                assert not executed_ids()

                model.tool_name = tool
                model.tool = args
                unapproved = await runtime.service.handle_turn("Please wait. Do not proceed yet.", "client", "conv")
                denied = unapproved.tool_traces[0]
                assert denied["success"] and denied["result_success"] is False
                assert denied["result"]["error_code"] == "confirmation_required"
                assert "unknown_action_result" not in unapproved.response_guard["findings"]
                assert runtime.mcp_client.call_count == 3 and not executed_ids()
                assert not runtime.store.confirmation_decision("client", "conv", unapproved.turn, op_id)["approved"]

                model.approved = True
                model.tool = args
                confirmed = await runtime.service.handle_turn("Yes, please proceed.", "client", "conv")
                assert confirmed.success and confirmed.tool_traces[0]["result"]["op_id"] == op_id
                assert runtime.mcp_client.call_count == 4 and executed_ids() == [op_id]
            else:
                completion = "was cancelled" if tool == "cancel_pending_order" else "was carried out as confirmed"
                assert result.success and completion in result.response
                assert "unknown_action_result" not in result.response_guard["findings"]
                if fault in {"lost_response", "lost_address_response"}:
                    assert "event_overrides_tool_error" in result.response_guard["findings"]
                assert not runtime.store.active_pending("client", "conv")
        finally:
            await runtime.close()

    asyncio.run(run())


def test_unknown_write_does_not_claim_another_operations_event():
    from agents.retail_response_guard import constrain_response

    order_id = "#W0000123"
    completed_args = {"order_id": order_id, "reason": "no longer needed"}
    pending = {"op_id": "OP-1", "kind": "cancel", "status": "displayed",
               "order_id": order_id, "args": completed_args}
    event = {"event_type": "cancel_executed", "event_id": 1, "op_id": "OP-1", "order_id": order_id,
             "payload": {"kind": "cancel", "args": completed_args}}
    trace = {"tool_name": "cancel_pending_order", "input": {**completed_args, "reason": "ordered by mistake"},
             "success": False, "result": {"success": False, "error": "transport timeout"}}

    result = constrain_response(
        "The order was cancelled.", traces=[trace], events=[event], pending_before=[pending], pending_after=[],
        turn=2, bound_user_id="client", language="en",
    )

    assert "unknown_action_result" in result.record["findings"]
    assert "event_overrides_tool_error" not in result.record["findings"]
    assert "cannot currently be confirmed" in result.text


@pytest.mark.parametrize("scenario", ["stale_status", "other_order"])
def test_final_reply_is_grounded_in_persisted_business_evidence(cancellation_runtime, scenario):
    import json

    from evaluation.harness import config

    build, model, order, email = cancellation_runtime
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    if scenario == "other_order":
        pairs = sorted(
            sorted(o["order_id"] for o in seed["orders"].values()
                   if o["user_id"] == user_id and o["status"] == "delivered" and o["items"] and o["payment_history"])
            for user_id in seed["users"]
        )
        first, second = next(ids[:2] for ids in pairs if len(ids) >= 2)
        order = seed["orders"][first]
        email = seed["users"][order["user_id"]]["email"]
        tool = "return_delivered_order_items"
        args = {"order_id": first, "item_ids": [order["items"][0]["item_id"]],
                "payment_method_id": order["payment_history"][0]["payment_method_id"]}
        request = f"Please return the first item from order {first} to the original payment method."
        wrong = f"The return request for order {second} was submitted."
        correct = f"The return request for order {first} was submitted."
        newly_executed = f"I just submitted the return request for order {first}."
        status, finding = "return requested", "unsupported_operation_claim"
    else:
        first, second = order["order_id"], None
        tool = "cancel_pending_order"
        args = {"order_id": first, "reason": "ordered by mistake"}
        request = f"Please cancel order {first}; I ordered it by mistake."
        wrong = f"Your order {first} is still pending."
        correct = f"Your order {first} is cancelled."
        newly_executed = f"I just cancelled order {first}."
        status, finding = "cancelled", "inconsistent_current_order_status"

    async def scenario_run():
        runtime = build("single")
        await runtime.start()
        try:
            store = runtime.store
            store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", email)["success"]
            before = store.business_snapshot()
            model.tool_name, model.tool = tool, args
            prepared = await runtime.service.handle_turn(request, "client", "conv")
            assert len(prepared.prepared_op_ids) == 1
            op_id = prepared.prepared_op_ids[0]
            assert store.active_pending("client", "conv")[0]["status"] == "displayed"
            assert store.business_snapshot() == before

            model.approved, model.tool = True, args
            await runtime.service.handle_turn("Yes, please proceed as shown.", "client", "conv")
            after = store.business_snapshot()
            assert after["orders"][first]["status"] == status
            if second:
                assert after["orders"][second] == before["orders"][second]

            def execution_events():
                return [e for e in store.list_events("client", "conv")
                        if e["event_type"] in {"cancel_executed", "return_requested"}]

            assert [(e["order_id"], e["op_id"]) for e in execution_events()] == [(first, op_id)]
            mcp_calls = runtime.mcp_client.call_count
            query = f"Can you check the current result for order {second or first}?"
            for candidate, expected_finding in ((wrong, finding), (correct, None),
                                                (newly_executed, "unsupported_operation_claim")):
                model.reply = candidate
                calls = model.sequence
                result = await runtime.service.handle_turn(query, "client", "conv")
                assert model.sequence - calls == 1
                if expected_finding:
                    assert result.response != candidate
                    assert expected_finding in result.response_guard["findings"]
                else:
                    assert result.response == candidate
                    assert result.response_guard["changed"] is False
            assert runtime.mcp_client.call_count == mcp_calls
            assert store.business_snapshot() == after
            assert [(e["order_id"], e["op_id"]) for e in execution_events()] == [(first, op_id)]
        finally:
            await runtime.close()

    asyncio.run(scenario_run())



@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize(("language", "reason", "request_template"), [
    ("en", "ordered by mistake", "Please prepare cancellation for order {order}; it was an accidental purchase."),
    ("zh", "no longer needed", "订单 {order} 已经用不上了，麻烦先准备取消。"),
])
def test_on_demand_skill_gate_does_not_grant_execution_authority(
        cancellation_runtime, monkeypatch, mode, language, reason, request_template):
    build, model, order, email = cancellation_runtime
    monkeypatch.setenv("RETAIL_SKILL_MODE", "on_demand")
    monkeypatch.setenv("RETAIL_CONTEXT_MODE", "compiled")
    order_id = order["order_id"]
    args = {"order_id": order_id, "reason": reason}

    async def run():
        runtime = build(mode, language=language)
        await runtime.start()
        try:
            store = runtime.store
            store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", email)["success"]
            before = store.business_snapshot()
            request = request_template.format(order=order_id)

            async def send(message, tool_name="cancel_pending_order", tool_args=args):
                model.tool_name, model.tool = tool_name, tool_args
                return await runtime.service.handle_turn(message, "client", "conv")

            blocked = await send(request)
            trace = next(t for t in blocked.tool_traces if t["tool_name"] == "cancel_pending_order")
            assert "load_skill" in trace["error"]
            assert runtime.mcp_client.call_count == 0
            assert store.active_pending("client", "conv") == []

            loaded = await send("How does cancellation work?", "load_skill", {"name": "cancel_pending_order"})
            skill_trace = next(t for t in loaded.tool_traces if t["tool_name"] == "load_skill")
            assert skill_trace["result_success"]
            playbook = skill_trace["result"]["playbook"]
            assert "已明确的原因无需再次询问" in playbook
            assert "原因缺失或有歧义时才澄清" in playbook
            assert "不要跨订单借用原因" in playbook
            assert "咨询规则或明确表示不取消时，不准备取消" in playbook
            assert runtime.mcp_client.call_count == 0
            assert store.active_pending("client", "conv") == []

            for no_action in (f"请取消 {order_id}。", f"可能是买错了，也可能是用不上，请取消 {order_id}。",
                              f"取消 {order_id} 有什么规则？", f"不要取消 {order_id}。"):
                await send(no_action, tool_args=None)
                assert store.active_pending("client", "conv") == []
                assert runtime.mcp_client.call_count == 0

            prepared = await send(request)
            assert len(prepared.prepared_op_ids) == 1, prepared.tool_traces
            op_id = prepared.prepared_op_ids[0]
            pending, = store.active_pending("client", "conv")
            assert pending["op_id"] == op_id and pending["status"] == "displayed"
            assert pending["display_text"] in prepared.response
            assert pending["args"]["reason"] == reason
            assert store.business_snapshot() == before

            denied = await send("Please wait before cancelling.")
            assert any(t["result"].get("error_code") == "confirmation_required"
                       for t in denied.tool_traces if t["tool_name"] == "cancel_pending_order")

            await send(f"Don't cancel order {order_id}.")
            assert store.active_pending("client", "conv") == []
            next_turn = store.current_turn("client", "conv") + 1
            store.record_confirmation_decisions(
                "client", "conv", next_turn, [{"op_id": op_id, "approved": True}], "test",
            )
            model.approved = True
            await send("确认取消订单" if language == "zh" else "Yes, please go ahead.")
            assert store.active_pending("client", "conv") == []
            assert store.business_snapshot() == before
            assert not any(event["event_type"] == "cancel_executed"
                           for event in store.list_events("client", "conv"))
        finally:
            await runtime.close()

    asyncio.run(run())


def _use_product_defaults(monkeypatch):
    for name in ("RETAIL_RUNTIME_PROFILE", "RETAIL_WORKFLOW_MODE", "RETAIL_CONTEXT_MODE",
                 "RETAIL_SKILL_MODE", "RETAIL_REQUEST_PLAN", "RETAIL_PUBLISH_REVISION"):
        monkeypatch.delenv(name, raising=False)


def test_api_defaults_to_retail_multi(cancellation_runtime, monkeypatch, authorize_http):
    from fastapi.testclient import TestClient

    from api import main as api_main

    _, model, _, email = cancellation_runtime
    for key in ("RETAIL_MODE", "RETAIL_AGENT_MODE", "RETAIL_WORKFLOW_MODE",
                "RETAIL_CONTEXT_MODE", "RETAIL_SKILL_MODE", "RETAIL_REQUEST_PLAN",
                "RETAIL_PUBLISH_REVISION"):
        monkeypatch.delenv(key, raising=False)

    with TestClient(api_main.app) as client:
        seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
        customer = next(key for key, row in seed["users"].items() if row["email"] == email)
        authorize_http(client, api_main.app, customer)
        assert client.get("/health").json() == {"status": "ok"}
        runtime = api_main._retail_runtime
        assert runtime.config.agent_mode == "multi"
        assert runtime.config.workflow_mode == "langgraph"
        assert runtime.config.context_mode == "compiled"
        assert runtime.service.skill_library is not None
        assert runtime.service.plan_client is not None
        assert runtime.config.publish_revision
        model.tool_name, model.tool = "find_user_id_by_email", {"email": email}
        response = client.post("/chat", json={"message": f"My email is {email}."})
        assert response.status_code == 200
        chat = response.json()
        assert chat["intent_group"] == "retail"
        assert "find_user_id_by_email" in chat["tools_used"]
        assert client.get(f"/trace/tool/{chat['request_id']}").json()["found"]
        assert client.get("/monitor").status_code == 200
        assert client.get("/trace/tools").json()["items"]
        assert client.get("/metrics").status_code == 200
        for path in ("/eval/run", "/knowledge/add", "/knowledge/upload"):
            assert client.post(path).status_code == 404


def test_authenticated_customer_grants_are_enforced_over_stdio_mcp(cancellation_runtime):
    from agents.agent_orchestrator import Request

    build, _, own, email = cancellation_runtime
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    other = next(order for order in seed["orders"].values() if order["user_id"] != own["user_id"])
    customer = seed["users"][other["user_id"]]

    async def run():
        runtime = build("single")
        await runtime.start()
        try:
            store = runtime.store
            actor, conv = "account:authorized-test", "owned-session"
            store.set_customer_scope(actor, conv, frozenset({own["user_id"]}))
            turn = store.begin_turn(actor, conv)
            request = Request("Please verify my identity.", actor, conv, turn=turn, request_id="security-offline")
            call = runtime.mcp_client.call_tool
            found = await call("find_user_id_by_email", request, {"email": customer["email"]})
            assert not found["success"] and store.bound_user_id(actor, conv) is None
            names = customer["name"]
            found = await call("find_user_id_by_name_zip", request, {
                "first_name": names["first_name"], "last_name": names["last_name"],
                "zip_code": customer["address"]["zip"],
            })
            assert not found["success"] and store.bound_user_id(actor, conv) is None
            assert (await call("find_user_id_by_email", request, {"email": email}))["success"]
            assert (await call("get_order_details", request, {"order_id": own["order_id"]}))["success"]
            assert not (await call("get_order_details", request, {"order_id": other["order_id"]}))["success"]
            before = store.business_snapshot()
            denied = await call("cancel_pending_order", request, {
                "order_id": other["order_id"], "reason": "ordered by mistake",
            })
            assert not denied["success"] and store.active_pending(actor, conv) == []
            assert store.business_snapshot() == before and runtime.ledger.entries() == []
            assert runtime.mcp_client.call_count == 6
        finally:
            await runtime.close()

    asyncio.run(run())


def test_cli_defaults_to_retail_multi(cancellation_runtime, monkeypatch, capsys):
    from api import main as api_main

    _use_product_defaults(monkeypatch)

    _, model, _, email = cancellation_runtime
    monkeypatch.delenv("RETAIL_MODE", raising=False)
    monkeypatch.delenv("RETAIL_AGENT_MODE", raising=False)
    typed = iter((f"My email is {email}.", "quit"))
    monkeypatch.setattr("builtins.input", lambda _: next(typed))
    model.tool_name, model.tool = "find_user_id_by_email", {"email": email}
    asyncio.run(api_main._cli())
    output = capsys.readouterr().out
    assert "multi" in output
    assert "RetailResolve [retail:" in output and model.reply in output
    assert model.tool is None


@pytest.mark.parametrize("setting", ["false", "0", "off", "no", "unexpected"])
def test_retired_retail_mode_fails_before_entrypoint_initializes(monkeypatch, setting):
    from fastapi.testclient import TestClient

    from api import main as api_main

    monkeypatch.setenv("RETAIL_MODE", setting)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    migration = "RETAIL_AGENT_MODE=single"
    with pytest.raises(RuntimeError, match=migration):
        with TestClient(api_main.app):
            pytest.fail("The retired mode reached application startup")
    with pytest.raises(RuntimeError, match=migration):
        asyncio.run(api_main._cli())


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_retail_skills_api_matches_live_on_demand_library(cancellation_runtime, monkeypatch, mode, authorize_http):
    from fastapi.testclient import TestClient

    from agents.agent_orchestrator import AgentType, Request
    from agents.retail_tools import RETAIL_PUBLIC_PRODUCT_TOOLS, RETAIL_READ_ONLY_TOOLS, RETAIL_WRITE_TOOLS
    from api import main as api_main

    _use_product_defaults(monkeypatch)

    _, model, _, _ = cancellation_runtime
    monkeypatch.setenv("RETAIL_MODE", "true")
    monkeypatch.setenv("RETAIL_AGENT_MODE", mode)
    monkeypatch.setenv("RETAIL_SKILL_MODE", "on_demand")

    with TestClient(api_main.app) as client:
        authorize_http(client, api_main.app)
        response = client.get("/skills")
        assert response.status_code == 200
        catalog = response.json()
        assert catalog["mode"] == "on_demand"
        assert catalog["count"] == len(catalog["skills"]) == 5
        runtime = api_main._retail_runtime
        assert catalog == runtime.service.skill_library.summary()
        assert "## Action skills" in runtime.service.skill_library.base_policy()
        assert runtime.service.skill_library.tool_spec().description.startswith("Load an action skill")
        if mode == "multi":
            orchestrator = runtime.agent.orchestrator
            technical = orchestrator._best_agent(AgentType.TECHNICAL)
            billing = orchestrator._best_agent(AgentType.BILLING)
            req = Request("咨询订单退款、发票订阅及接口 401 错误。", "client", "conv", retail_primary="billing")
            for role in (orchestrator._best_agent(AgentType.GENERAL), billing, technical):
                prompt = role._build_system_prompt(req)
                assert not any(name in prompt for name in (
                    "通用客服接待规范", "账单退款处理规范", "技术支持处理规范",
                ))
            assert set(technical._tools_for_request(req)) == {*RETAIL_PUBLIC_PRODUCT_TOOLS, "load_skill"}
            assert set(RETAIL_WRITE_TOOLS) <= set(billing._tools_for_request(req))
            req.retail_primary = "general"
            assert set(billing._tools_for_request(req)) == {*RETAIL_READ_ONLY_TOOLS, "load_skill"}

        skill = next(item for item in catalog["skills"] if item["name"] == "cancel_pending_order")
        assert set(skill) == {"name", "description", "tools"}
        assert "cancel_pending_order" in skill["tools"]

        model.tool_name, model.tool = "load_skill", {"name": skill["name"]}
        chat = client.post("/chat", json={"message": "Explain how cancellation works."})
        assert chat.status_code == 200
        traces = client.get("/trace/tool/" + chat.json()["request_id"]).json()["trace"]["tool_traces"]
        assert any(row["tool_name"] == "load_skill" and row["result_success"] for row in traces)



@pytest.mark.parametrize("mode", ["single", "multi"])
def test_retail_inline_catalog_matches_the_agent_prompt(cancellation_runtime, monkeypatch, mode):
    from agents.agent_orchestrator import Request
    from api import main as api_main

    monkeypatch.setenv("RETAIL_MODE", "true")
    monkeypatch.setenv("RETAIL_AGENT_MODE", mode)
    monkeypatch.setenv("RETAIL_SKILL_MODE", "inline")

    build, _, _, _ = cancellation_runtime

    async def check():
        runtime = build(mode)
        monkeypatch.setattr(api_main, "_retail_runtime", runtime)
        try:
            await runtime.start()
            catalog = await api_main.skills_summary()
            assert catalog["mode"] == "inline" and catalog["errors"] == []
            assert api_main._retail_runtime.service.skill_library is None
            if mode == "multi":
                assert catalog["count"] == 0 and catalog["skills"] == []
                return

            assert catalog["count"] == 1
            name = catalog["skills"][0]["name"]
            agent = api_main._retail_runtime.agent
            req = Request("\u8ba2\u5355\u9000\u6b3e Invoice subscription API 500", "client", "conv")
            prompt = agent._build_system_prompt(req)
            assert name in prompt
            assert "## Cancel pending order" in prompt and "## Exchange delivered order" in prompt
            manager = api_main._retail_runtime.skill_manager
            assert {skill.name for skill in manager.skills} == {name}
            assert "load_skill" not in agent.get_tools()
            assert await api_main.reload_skills() == catalog

        finally:
            await runtime.close()

    asyncio.run(check())


def test_pending_order_modification_policy_over_real_mcp(cancellation_runtime, monkeypatch):
    import json
    from contextlib import closing

    from evaluation.harness import config

    build, model, _, _ = cancellation_runtime
    monkeypatch.setenv("RETAIL_CONTEXT_MODE", "compiled")
    monkeypatch.setenv("RETAIL_SKILL_MODE", "on_demand")
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    address = {"address1": "9 New Rd", "address2": "", "city": "Boston",
               "state": "MA", "country": "USA", "zip": "02108"}
    address_tool = "modify_pending_order_address"
    payment_tool = "modify_pending_order_payment"
    items_tool = "modify_pending_order_items"
    profile_tool = "modify_user_address"
    policy_error = "Order modifications require the order status to be pending."

    def suitable_orders():
        for order in seed["orders"].values():
            history = order["payment_history"]
            if order["status"] != "pending" or len(history) != 1 or history[0]["transaction_type"] != "payment":
                continue
            user = seed["users"][order["user_id"]]
            payment = next((p["id"] for p in user["payment_methods"].values()
                            if p["id"] != history[0]["payment_method_id"] and p["source"] != "gift_card"), None)
            if payment is None or not order["items"]:
                continue
            item = order["items"][0]
            variants = seed["products"][item["product_id"]]["variants"]
            variant = next((v for v in variants.values() if v["available"] and v["item_id"] != item["item_id"]), None)
            if variant:
                yield order, user, payment, item["item_id"], variant["item_id"]

    async def run():
        runtime = build("single")
        await runtime.start()
        try:
            store = runtime.store

            async def send(conv, message, tool, args, *, approved=False):
                model.tool_name, model.tool, model.approved = tool, args, approved
                result = await runtime.service.handle_turn(message, "client", conv)
                trace = next(t for t in result.tool_traces if t["tool_name"] == tool)
                assert trace["success"], trace
                return trace["result"], result

            async def bind_and_load(conv, user, skill="modify_pending_order"):
                store.begin_turn("client", conv)
                assert store.find_user_by_email("client", conv, user["email"])["success"]
                result, _ = await send(conv, "What can you change?", "load_skill", {"name": skill})
                assert result["success"]

            async def prepare(conv, request, tool, args):
                before = store.business_snapshot()
                result, turn = await send(conv, request, tool, args)
                assert result["action_status"] == "pending_confirmation", result
                assert result["display_text"] in turn.response
                assert store.business_snapshot() == before
                return result["op_id"]

            async def confirm(conv, tool, args):
                return await send(conv, "Yes, please proceed exactly as shown.", tool, args, approved=True)

            def action_records(order_id):
                with closing(store._connect()) as connection:
                    return tuple(
                        [dict(row) for row in connection.execute(
                            f"SELECT * FROM {table} WHERE order_id=? ORDER BY op_id", (order_id,))]
                        for table in ("pending_actions", "action_operations")
                    )

            rows = suitable_orders()
            control, user, payment, _, _ = next(rows)
            order_id = control["order_id"]
            await bind_and_load("control", user)
            for request, tool, args in (
                ("Change my shipping address.", address_tool, {"order_id": order_id, **address}),
                ("Change my payment method.", payment_tool, {"order_id": order_id, "payment_method_id": payment}),
            ):
                op_id = await prepare("control", request, tool, args)
                done, _ = await confirm("control", tool, args)
                assert (done["action_status"], done["op_id"], done["status"]) == ("executed", op_id, "pending")
            control_after = store.business_snapshot()["orders"][order_id]
            assert control_after["address"] == address
            assert any(p["payment_method_id"] == payment and p["transaction_type"] == "payment"
                       for p in control_after["payment_history"])

            changed, user, payment, old_item, new_item = next(rows)
            order_id = changed["order_id"]
            address_args = {"order_id": order_id, **address}
            payment_args = {"order_id": order_id, "payment_method_id": payment}
            items_args = {"order_id": order_id, "item_ids": [old_item], "new_item_ids": [new_item],
                          "payment_method_id": payment}
            operations = (
                ("address-preview", "Change my shipping address.", address_tool, address_args),
                ("payment-preview", "Change my payment method.", payment_tool, payment_args),
            )
            stale = {}
            for conv, request, tool, args in operations:
                await bind_and_load(conv, user)
                stale[conv] = await prepare(conv, request, tool, args)

            await bind_and_load("items", user)
            replaced = await prepare("items", "Change my shipping address.", address_tool, address_args)
            items_op = await prepare("items", "Change my order item to the other variant.", items_tool, items_args)
            done, _ = await confirm("items", items_tool, items_args)
            assert (done["action_status"], done["op_id"], done["status"]) == (
                "executed", items_op, "pending (item modified)"
            )
            after_items = store.business_snapshot()
            assert len(after_items["orders"][order_id]["payment_history"]) == 2
            recorded = action_records(order_id)
            assert {row["op_id"]: row["status"] for row in recorded[0]} == {
                **{op_id: "displayed" for op_id in stale.values()}, replaced: "superseded", items_op: "consumed",
            }

            await bind_and_load("new-session", user)
            for conv in ("items", "new-session"):
                for _, request, tool, args in operations:
                    rejected, turn = await send(conv, request, tool, args)
                    assert rejected == {"success": False, "error": policy_error}
                    assert not turn.prepared_op_ids

            for conv, _, tool, args in operations:
                rejected, turn = await confirm(conv, tool, args)
                assert store.confirmation_decision("client", conv, turn.turn, stale[conv])["approved"]
                assert rejected == {"success": False, "error": policy_error}

            assert store.business_snapshot() == after_items
            assert action_records(order_id) == recorded
            for conv in ("items", "new-session", *stale):
                events = store.list_events("client", conv)
                executed = [(e["op_id"], e["event_type"]) for e in events if e["event_type"].endswith("_executed")]
                assert executed == ([(items_op, "modify_items_executed")] if conv == "items" else [])

            await bind_and_load("items", user, skill="modify_user_address")
            profile_args = {"user_id": user["user_id"], **address}
            profile_op = await prepare("items", "Change my default profile address.", profile_tool, profile_args)
            profile, _ = await confirm("items", profile_tool, profile_args)
            assert (profile["action_status"], profile["op_id"], profile["address"]) == ("executed", profile_op, address)
            after_profile = store.business_snapshot()
            assert after_profile["orders"] == after_items["orders"]
            assert after_profile["users"][user["user_id"]]["address"] == address
        finally:
            await runtime.close()

    asyncio.run(run())



@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("language", ["zh", "en"])
def test_exchange_rejects_same_variant_over_real_mcp(cancellation_runtime, monkeypatch, mode, language):
    import json

    from evaluation.harness.config import SEED_PATH

    build, model, _, _ = cancellation_runtime
    monkeypatch.setenv("RETAIL_CONTEXT_MODE", "compiled")
    monkeypatch.setenv("RETAIL_SKILL_MODE", "on_demand")
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    for order in seed["orders"].values():
        if order["status"] != "delivered":
            continue
        user = seed["users"][order["user_id"]]
        payment = next((p["id"] for p in user["payment_methods"].values() if p["source"] != "gift_card"), None)
        if payment is None:
            continue
        pairs = []
        for item in order["items"]:
            variants = seed["products"][item["product_id"]]["variants"]
            old = item["item_id"]
            new = next((v for v in variants if v != old and variants[v]["available"]), None)
            if new and variants[old]["available"] and all(old != pair[0] for pair in pairs):
                pairs.append((old, new))
        if len(pairs) >= 2:
            break
    else:
        pytest.fail("The fixed retail seed needs a delivered order with two exchangeable variants")

    tool = "exchange_delivered_order_items"
    old, new = map(list, zip(*pairs[:2]))
    valid = {"order_id": order["order_id"], "item_ids": old, "new_item_ids": new, "payment_method_id": payment}
    same = {**valid, "item_ids": old[:1], "new_item_ids": old[:1]}
    mixed = {**valid, "new_item_ids": [new[0], old[1]]}
    policy_error = ("换货的新商品规格必须与原规格不同。"
                    if language == "zh" else "Each replacement variant must differ from the original variant.")
    request = (f"请为订单 {order['order_id']} 办理换货。" if language == "zh"
               else f"I would like to exchange items in order {order['order_id']}.")
    confirmation = ("确认按已展示的详情换货。" if language == "zh"
                    else "Yes, please proceed with the exchange exactly as shown.")

    async def run():
        runtime = build(mode, language=language)
        await runtime.start()
        try:
            store = runtime.store
            store.begin_turn("client", "conv")
            assert store.find_user_by_email("client", "conv", user["email"])["success"]

            async def send(message, name, args, *, approved=False):
                model.tool_name, model.tool, model.approved = name, args, approved
                turn = await runtime.service.handle_turn(message, "client", "conv")
                trace = next(row for row in turn.tool_traces if row["tool_name"] == name)
                return trace["result"], turn

            def events(*types):
                return [e for e in store.list_events("client", "conv") if e["event_type"] in types]

            loaded, _ = await send(request, "load_skill", {"name": "exchange_delivered_order"})
            assert loaded["success"]
            before = store.business_snapshot()
            for invalid in (same, mixed):
                rejected, turn = await send(request, tool, invalid)
                assert rejected == {"success": False, "error": policy_error}
                assert not turn.prepared_op_ids
            assert store.active_pending("client", "conv") == []
            assert not events("exchange_prepared", "exchange_displayed", "exchange_executed")
            assert store.business_snapshot() == before

            # Simulate the prior server creating and displaying a real pending row.
            # The subsequent MCP subprocess always uses the current Store checks.
            old_turn = store.current_turn("client", "conv")
            with monkeypatch.context() as legacy:
                legacy.setattr(store, "_require_distinct_exchange_items", lambda kind, args: None, raising=False)
                preview = store.write_action("client", "conv", tool, same, request)
            assert preview["action_status"] == "pending_confirmation"
            legacy_id = preview["op_id"]
            assert store.mark_pending_displayed("client", "conv", legacy_id, old_turn, False)

            rejected, turn = await send(confirmation, tool, same, approved=True)
            assert store.confirmation_decision("client", "conv", turn.turn, legacy_id)["approved"]
            assert rejected == {"success": False, "error": policy_error}
            assert [(p["op_id"], p["status"]) for p in store.active_pending("client", "conv")] == [(legacy_id, "displayed")]
            assert not events("exchange_executed")
            assert store.business_snapshot() == before

            preview, turn = await send(request, tool, valid)
            assert preview["action_status"] == "pending_confirmation"
            assert preview["display_text"] in turn.response
            assert store.business_snapshot() == before
            done, _ = await send(confirmation, tool, valid, approved=True)
            assert (done["action_status"], done["op_id"], done["status"]) == ("executed", preview["op_id"], "exchange requested")
            assert [e["op_id"] for e in events("exchange_executed")] == [preview["op_id"]]
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("language", ["zh", "en"])
def test_technical_tool_isolation_over_real_mcp(cancellation_runtime, monkeypatch, language):
    import json
    from types import SimpleNamespace

    from agents.agent_orchestrator import AgentType, Request
    from agents.retail_multi_agent import RetailTechnicalAgent
    from agents.retail_tools import retail_knowledge_tool
    from evaluation.harness.config import SEED_PATH

    build, _, order, email = cancellation_runtime
    monkeypatch.setenv("RETAIL_SKILL_MODE", "on_demand")
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    foreign = next(o for o in seed["orders"].values() if o["user_id"] != order["user_id"])
    public = {"get_product_details", "get_item_details", "list_all_product_types", "calculate"}
    order_args = {"order_id": order["order_id"]}
    message = ("蓝牙耳机无法配对。请查询公开商品资料。" if language == "zh"
               else "My earbuds won't pair. Please check the public catalog.")

    async def run():
        runtime = build("multi", language=language)
        await runtime.start()
        try:
            store = runtime.store
            orchestrator = runtime.agent.orchestrator
            technical = orchestrator._best_agent(AgentType.TECHNICAL)
            general = orchestrator._best_agent(AgentType.GENERAL)
            billing = orchestrator._best_agent(AgentType.BILLING)
            store.begin_turn("client", "bound")
            assert store.find_user_by_email("client", "bound", email)["success"]

            async def call(agent, primary, conv, calls, *, support=None):
                requests = []
                sequence = iter(calls)

                async def create(**kwargs):
                    requests.append((set(tool["name"] for tool in kwargs["tools"]), kwargs["system"]))
                    invocation = next(sequence, None)
                    if invocation is None:
                        block = SimpleNamespace(type="text", text="Catalog lookup complete.")
                    else:
                        name, arguments = invocation
                        block = SimpleNamespace(type="tool_use", id=f"probe-{len(requests)}",
                                                name=name, input=arguments)
                    return SimpleNamespace(content=[block], stop_reason=block.type, usage=None)

                req = Request(message, "client", conv, turn=store.begin_turn("client", conv),
                              retail_primary=primary, retail_user_id=store.bound_user_id("client", conv),
                              retail_support=support, retail_skills=runtime.service.skill_library)
                with monkeypatch.context() as scripted:
                    scripted.setattr(agent, "_client", SimpleNamespace(messages=SimpleNamespace(create=create)))
                    reply = await agent.handle(req)
                assert reply.success and len(reply.tool_traces) == len(calls), reply
                return reply.tool_traces, requests

            product = {"product_id": "9924732112"}
            scenario = [("load_skill", {"name": "exchange_delivered_order"}),
                        ("get_user_details", {}), ("get_order_details", order_args),
                        ("get_product_details", product)]
            before = runtime.mcp_client.call_count
            outcomes = [await call(technical, primary, "bound", scenario) for primary in ("technical", "billing")]
            responses = [[(row["tool_name"], row["result_success"], row.get("not_executed", False))
                          for row in traces] for traces, _ in outcomes]
            assert all(rows[1:3] == [("get_user_details", False, True), ("get_order_details", False, True)]
                       for rows in responses), responses
            assert runtime.mcp_client.call_count - before == 2
            assert set(technical.profile.tool_scope) == public
            for traces, requests in outcomes:
                assert traces[0]["result"]["success"] and traces[3]["result"]["success"]
                for names, prompt in requests:
                    assert names == public | {"load_skill"}
                    assert all(name in prompt for name in names)
                    assert "get_user_details" not in prompt and "get_order_details" not in prompt

            allowed = [("get_user_details", {}), ("get_order_details", order_args)]
            for agent, primary in ((general, "general"), (billing, "general")):
                traces, _ = await call(agent, primary, "bound", allowed)
                assert traces[0]["result"]["user"]["user_id"] == order["user_id"]
                assert traces[1]["result"]["order"]["order_id"] == order["order_id"]

            for conv, calls in (("unbound", allowed),
                                ("bound", [("get_order_details", {"order_id": foreign["order_id"]})])):
                traces, _ = await call(general, "general", conv, calls)
                assert all(row["success"] and not row["result_success"] and not row.get("not_executed")
                           for row in traces)

            if language == "zh":
                support = {"enabled": True, "scope_state": "active", "supported": True,
                           "product_id": "9924732112", "issue": "bluetooth_pairing"}
                evidence = {"evidence_id": "probe-pairing", "language": "zh", "category": "product_support",
                            "product_id": "9924732112", "issue": "bluetooth_pairing", "scope": "project_zh_earbuds",
                            "support_version": "t17.1", "policy_release": "t17-sandbox-v1",
                            "source_kind": "project_authored_sandbox"}

                async def search(name, query, *, top_k, item_filter):
                    assert item_filter(evidence)
                    assert not item_filter({**evidence, "product_id": "wrong-product"})
                    return SimpleNamespace(success=True, data=[evidence])

                support_agent = RetailTechnicalAgent(None, "scripted", language="zh", support_enabled=True)
                knowledge = retail_knowledge_tool(SimpleNamespace(search_with_rewrite=search), support_enabled=True)
                support_agent.set_shared_tools({**runtime.agent.get_tools(), knowledge.name: knowledge})
                support_tools = {"get_product_details", "calculate", "search_knowledge_base"}
                assert set(support_agent.profile.tool_scope) == support_tools
                for primary in ("technical", "general"):
                    traces, requests = await call(
                        support_agent, primary, "bound",
                        [("search_knowledge_base", {"query": message}), ("get_product_details", product)],
                        support=support,
                    )
                    assert traces[0]["result"]["results"] == [evidence]
                    assert traces[1]["result"]["success"]
                    for names, prompt in requests:
                        assert names == support_tools | {"load_skill"}
                        assert all(name in prompt for name in names)
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("knowledge_enabled", [False, True])
def test_single_agent_prompt_matches_registered_tools(cancellation_runtime, monkeypatch, language, knowledge_enabled):
    from dataclasses import replace
    from types import SimpleNamespace

    from agents.agent_orchestrator import Request

    build, _, _, _ = cancellation_runtime
    monkeypatch.setenv("RETAIL_SKILL_MODE", "on_demand")

    async def run():
        runtime = build("single", language=language)
        support_enabled = language == "zh" and knowledge_enabled
        if knowledge_enabled:
            runtime.config = replace(runtime.config, enable_knowledge=True, embedding_model="minilm",
                                     support_enabled=support_enabled)
            runtime.agent.support_enabled = support_enabled
            evidence = {
                "evidence_id": "prompt-probe", "language": "zh", "category": "all", "scope": "project_zh",
                "policy_release": "v1.0.1", "policy_commit": "fc0055dc4e0a316c3f83133267fbd6faaa770992",
                "source_kind": "project_authored",
            }

            async def search(name, query, *, top_k, item_filter, **kwargs):
                assert item_filter(evidence)
                return SimpleNamespace(success=True, data=[evidence])

            runtime.tool_manager = SimpleNamespace(_reranker=None, search_with_rewrite=search)

        await runtime.start()
        try:
            calls = []

            async def create(**kwargs):
                calls.append(kwargs)
                if knowledge_enabled and len(calls) == 1:
                    block = SimpleNamespace(type="tool_use", id="knowledge", name="search_knowledge_base",
                                            input={"query": "退货准备"})
                else:
                    block = SimpleNamespace(type="text", text="I can explain the applicable policy.")
                return SimpleNamespace(content=[block], usage=None,
                                       stop_reason="tool_use" if block.type == "tool_use" else "end_turn")

            turn = runtime.store.begin_turn("client", "conv")
            monkeypatch.setattr(runtime.agent, "_client", SimpleNamespace(messages=SimpleNamespace(create=create)))
            result = await runtime.agent.handle(Request("What are the return rules?", "client", "conv", turn=turn))
            assert result.success
            assert "get_order_details" in runtime.mcp_client.tools()
            names = {tool["name"] for tool in calls[0]["tools"]}
            prompt = calls[0]["system"]
            # Policy provenance can include the local checkout path.
            opening = ("你是 RetailResolve 的零售客服 Agent" if language == "zh"
                       else "You are the retail customer service agent for RetailResolve")
            assert prompt.startswith(opening)
            assert ("search_knowledge_base" in names) is knowledge_enabled
            assert ("search_knowledge_base" in prompt) is knowledge_enabled
            assert ("PAIR-01" in prompt) is support_enabled
            if language == "zh":
                assert "停止本请求中的工具调用，不自动重试" in prompt
                assert "与本次操作匹配的持久化业务证据" in prompt
                assert "猜测、模型回复或其他订单的事件" in prompt
                assert ("固定政策和已核实的业务证据" in prompt) is not knowledge_enabled
            else:
                assert "Stop all further tool calls for this request and do not retry" in prompt
                assert "matching persisted business evidence" in prompt
                assert "guesses, model replies, or events for another order" in prompt
                assert ("fixed policy and verified business evidence only" in prompt) is not knowledge_enabled
            if knowledge_enabled:
                assert result.tool_traces[0]["result"]["results"] == [evidence]
        finally:
            await runtime.close()

    asyncio.run(run())


def test_retail_prometheus_metrics_record_real_turns_and_mcp_calls(cancellation_runtime, monkeypatch, authorize_http):
    from fastapi.testclient import TestClient
    from prometheus_client.parser import text_string_to_metric_families

    from api import main as api_main

    _use_product_defaults(monkeypatch)

    _, model, _, email = cancellation_runtime
    monkeypatch.setenv("RETAIL_MODE", "true")
    monkeypatch.setenv("RETAIL_AGENT_MODE", "single")

    def samples(client):
        response = client.get("/metrics")
        assert response.status_code == 200
        return {
            (sample.name, frozenset(sample.labels.items())): sample.value
            for family in text_string_to_metric_families(response.text)
            for sample in family.samples if sample.name.startswith("retail_agent_")
        }

    with TestClient(api_main.app) as client:
        seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
        customer = next(key for key, row in seed["users"].items() if row["email"] == email)
        authorize_http(client, api_main.app, customer)
        before = samples(client)
        for address in (email, "missing-account@example.invalid"):
            model.tool_name, model.tool = "find_user_id_by_email", {"email": address}
            response = client.post("/chat", json={"message": f"My email is {address}."})
            assert response.status_code == 200
        assert api_main._retail_runtime.mcp_client.call_count == 2

        model.failure = RuntimeError("scripted model failure")
        failure = client.post("/chat", json={"message": "Please help."})
        assert failure.status_code == 200
        assert "something went wrong" in failure.json()["response"].lower()

        after = samples(client)

    def delta(name, **labels):
        key = (f"retail_agent_{name}", frozenset({"mode": "single", **labels}.items()))
        return after[key] - before.get(key, 0)

    assert delta("requests_total") == 3
    assert delta("request_outcomes_total", result="success") == 2
    assert delta("request_outcomes_total", result="failure") == 1
    assert delta("request_duration_seconds_count") == 3
    assert delta("request_duration_seconds_sum") > 0
    assert delta("tool_calls_total", tool="find_user_id_by_email", result="success") == 1
    assert delta("tool_calls_total", tool="find_user_id_by_email", result="failure") == 1
    assert all({name for name, _ in labels} <= {"mode", "tool", "result", "le"} for _, labels in after)


@pytest.mark.parametrize("context_mode", ["compiled", "window"])
@pytest.mark.parametrize("primary", ["technical", "billing"])
def test_technical_context_isolation_over_real_mcp(
    cancellation_runtime, monkeypatch, context_mode, primary, record_property
):
    import copy
    import json
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace

    from agents.agent_orchestrator import AgentType, RoutingDecision

    build, model, order, email = cancellation_runtime
    order_id = order["order_id"]
    private_result = "PRIVATE-MCP-ADDRESS-TECHNICAL-CONTEXT"
    private_reply = "PRIVATE-HISTORY-REPLY-TECHNICAL-CONTEXT"
    private_handoff = "PRIVATE-HANDOFF-TECHNICAL-CONTEXT"
    private_memory = "PRIVATE-MEMORY-TECHNICAL-CONTEXT"
    private_summary = "PRIVATE-SUMMARY-TECHNICAL-CONTEXT"
    product_question = "What public catalog information is available for Wireless Earbuds?"
    product_id = "9924732112"
    monkeypatch.setenv("RETAIL_CONTEXT_MODE", context_mode)

    async def run():
        runtime = build("multi")
        await runtime.start()
        try:
            store = runtime.store
            # Add a synthetic address to this session's isolated database only.
            with closing(sqlite3.connect(store.db_path)) as connection, connection:
                payload, = connection.execute("SELECT payload FROM orders WHERE order_id=?", (order_id,)).fetchone()
                row = json.loads(payload)
                row["address"]["address1"] = private_result
                connection.execute("UPDATE orders SET payload=? WHERE order_id=?", (json.dumps(row), order_id))
            orchestrator = runtime.agent.orchestrator
            decision = RoutingDecision(AgentType.GENERAL)
            requests = []

            async def route(req):
                req.retail_primary = decision.primary_agent.value
                return decision

            async def create(**kwargs):
                requests.append(copy.deepcopy(kwargs))
                block = (
                    SimpleNamespace(type="tool_use", id="public-catalog", name="get_product_details",
                                    input={"product_id": product_id})
                    if len(requests) % 2 else
                    SimpleNamespace(type="text", text="The public catalog lists Wireless Earbuds.")
                )
                return SimpleNamespace(content=[block], stop_reason="end_turn", usage=None)

            async def memory(*args, **kwargs):
                return SimpleNamespace(to_prompt_text=lambda: private_memory)

            async def ignore_write(*args, **kwargs):
                pass

            monkeypatch.setattr(runtime.service, "memory", SimpleNamespace(
                get_context=memory, add_message=ignore_write, update_profile=ignore_write
            ))
            monkeypatch.setattr(orchestrator, "prepare_route", route)
            technical = orchestrator._best_agent(AgentType.TECHNICAL)
            monkeypatch.setattr(technical, "_client", SimpleNamespace(messages=SimpleNamespace(create=create)))

            model.tool_name, model.tool = "find_user_id_by_email", {"email": email}
            bound = await runtime.service.handle_turn(f"My email is {email}.", "client", "conv")
            assert bound.success and store.bound_user_id("client", "conv") == order["user_id"]
            model.tool_name, model.tool = "get_order_details", {"order_id": order_id}
            model.reply = private_reply
            looked_up = await runtime.service.handle_turn(f"Where is order {order_id}?", "client", "conv")
            assert looked_up.success
            (lookup,) = [trace for trace in looked_up.tool_traces if trace["tool_name"] == "get_order_details"]
            assert lookup["result"]["order"]["address"]["address1"] == private_result

            technical_role = AgentType.TECHNICAL
            decision = RoutingDecision(AgentType(primary), [AgentType.GENERAL] + (
                [technical_role] if primary == "billing" else []
            ))
            model.reply = private_handoff
            model.tool_name, model.tool = "get_order_details", {"order_id": order_id}
            before = runtime.mcp_client.call_count
            result = await runtime.service.handle_turn(product_question, "client", "conv")
            assert result.success and technical_role.value in result.agent_types
            assert runtime.mcp_client.call_count - before == 2
            assert store.bound_user_id("client", "conv") == order["user_id"]
            history = store.conversation_log("client", "conv")[:]
            if context_mode == "compiled":
                assert private_result in json.dumps(history)
                store.save_context_state("client", "conv", {"elided_upto_turn": looked_up.turn})
                await runtime.service.handle_turn(product_question, "client", "conv")
                store.save_context_state("client", "conv", {"summary": {
                    "upto_turn": looked_up.turn, "text": private_summary,
                }})
                await runtime.service.handle_turn(product_question, "client", "conv")
                assert store.conversation_log("client", "conv")[:len(history)] == history

            assert len(requests) == (6 if context_mode == "compiled" else 2)
            for request in requests:
                assert product_question in json.dumps(request["messages"])
            for request in requests[1::2]:
                blocks = [block for msg in request["messages"] if isinstance(msg["content"], list)
                          for block in msg["content"] if block["type"] == "tool_result"]
                assert public_catalog_result(blocks, product_id)
            markers = (private_result, private_reply, private_handoff, private_memory, private_summary,
                       order_id, order["user_id"], email)
            exposed = {
                f"call_{index}": [marker for marker in markers if marker in json.dumps(request)]
                for index, request in enumerate(requests, 1)
            }
            record_property("exposed_markers", json.dumps(exposed))
            assert not any(exposed.values()), exposed
        finally:
            await runtime.close()

    def public_catalog_result(blocks, product_id):
        for block in blocks:
            if block["tool_use_id"] == "public-catalog":
                result = json.loads(block["content"])
                return result["success"] and result["product"]["product_id"] == product_id
        return False

    asyncio.run(run())


@pytest.mark.parametrize("context_mode", ["compiled", "window"])
def test_technical_earbuds_progress_over_real_service(cancellation_runtime, monkeypatch, context_mode):
    import copy
    import json
    from types import SimpleNamespace

    from agents.agent_orchestrator import AgentType, RoutingDecision
    from agents.retail_multi_agent import RetailTechnicalAgent
    from agents.retail_tools import retail_knowledge_tool

    build, _, _, _ = cancellation_runtime
    monkeypatch.setenv("RETAIL_CONTEXT_MODE", context_mode)
    evidence = {
        "evidence_id": "T17.E03", "step_id": "PAIR-02", "title": "断开其他设备",
        "content": "先断开耳机与其他设备的蓝牙连接。", "language": "zh", "category": "product_support",
        "product_id": "9924732112", "issue": "bluetooth_pairing", "scope": "project_zh_earbuds",
        "support_version": "t17.1", "policy_release": "t17-sandbox-v1",
        "source_kind": "project_authored_sandbox",
    }
    private = "PRIVATE-SUPPORT-RECORD-FREE-TEXT"

    async def run():
        runtime = build("multi", language="zh")
        await runtime.start()
        try:
            service = runtime.service
            service.support_enabled = True
            orchestrator = runtime.agent.orchestrator
            orchestrator.retail_support_enabled = True
            requests = []

            async def route(req):
                req.retail_primary = "technical"
                return RoutingDecision(AgentType.TECHNICAL)

            async def search(name, query, *, top_k, item_filter):
                assert item_filter(evidence)
                assert not item_filter({**evidence, "product_id": "other-product"})
                return SimpleNamespace(success=True, data=[evidence])

            async def create(**kwargs):
                requests.append(copy.deepcopy(kwargs))
                block = (
                    SimpleNamespace(type="tool_use", id="search-first", name="search_knowledge_base",
                                    input={"query": "无线耳机蓝牙配对"})
                    if len(requests) == 1 else
                    SimpleNamespace(type="text", text="PAIR-02：先断开其他设备。")
                )
                return SimpleNamespace(content=[block], stop_reason="end_turn", usage=None)

            agent = RetailTechnicalAgent(SimpleNamespace(messages=SimpleNamespace(create=create)),
                                         "scripted", language="zh", support_enabled=True)
            tool = retail_knowledge_tool(SimpleNamespace(search_with_rewrite=search), support_enabled=True)
            agent.set_shared_tools({**runtime.agent.get_tools(), tool.name: tool})
            monkeypatch.setitem(orchestrator._pool, AgentType.TECHNICAL, [agent])
            monkeypatch.setattr(orchestrator, "prepare_route", route)

            first = await service.handle_turn(f"无线耳机找不到蓝牙，已经充满电了。{private}", "client", "conv")
            assert first.success and first.knowledge_hits == 1
            assert evidence["content"] in json.dumps(requests[1], ensure_ascii=False)
            second = await service.handle_turn("还是连不上，下一步怎么做？", "client", "conv")
            assert second.success
            assert len(requests) == 3
            assert private not in json.dumps(requests[2], ensure_ascii=False)
            progress, current = requests[2]["messages"][0]["content"]
            assert current["text"] == "还是连不上，下一步怎么做？"
            assert json.loads(progress["text"].split("\n", 1)[1]) == {
                "product_id": "9924732112", "product_name": "Wireless Earbuds", "issue": "bluetooth_pairing",
                "tried_step_ids": ["PAIR-01"], "suggested_step_ids": ["PAIR-02"], "feedback": "unresolved",
            }
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_p4_architecture_paired_business_slice(cancellation_runtime, mode):
    import json
    import statistics
    from collections import Counter

    build, model, order, email = cancellation_runtime
    order_id = order["order_id"]
    product_id = order["items"][0]["product_id"]
    cancel = {"order_id": order_id, "reason": "ordered by mistake"}

    async def run():
        runtime = build(mode)
        await runtime.start()
        try:
            store = runtime.store
            assert store.find_user_by_email("client", "paired", email)["success"]
            turns = [
                (f"Show product {product_id}.", "get_product_details", {"product_id": product_id}, False),
                (f"Check the status of order {order_id}.", "get_order_details", {"order_id": order_id}, False),
                (f"Please cancel order {order_id}; I ordered it by mistake.", "cancel_pending_order", cancel, False),
                ("Actually, never mind. Don't cancel the order.", None, None, False),
                (f"Please cancel order {order_id}; I ordered it by mistake.", "cancel_pending_order", cancel, False),
                ("Yes, please proceed with the cancellation.", "cancel_pending_order", cancel, True),
                ("Yes, please proceed with the cancellation.", "cancel_pending_order", cancel, True),
            ]
            results = []
            for message, tool, args, approved in turns:
                model.approved = approved
                model.tool_name = tool
                model.intent = {"get_product_details": "query", "get_order_details": "order_status"}.get(tool, "refund")
                model.tool = args
                result = await runtime.service.handle_turn(message, "client", "paired")
                assert result.success
                results.append(result)
                if len(results) == 4:
                    assert not store.active_pending("client", "paired")
                    assert store.business_snapshot()["orders"][order_id]["status"] == "pending"
            assert "get_product_details" in results[0].tools_used
            assert "get_order_details" in results[1].tools_used
            assert results[2].tool_traces[0]["result"]["action_status"] == "pending_confirmation"
            assert not results[3].tool_traces
            assert results[4].tool_traces[0]["result"]["action_status"] == "pending_confirmation"
            events = store.list_events("client", "paired")
            assert sum(row["event_type"] == "cancel_cancelled" for row in events) == 1
            assert sum(row["event_type"] == "cancel_executed" for row in events) == 1
            assert store.business_snapshot()["orders"][order_id]["status"] == "cancelled"
            entries = runtime.ledger.entries()
            print(json.dumps({
                "architecture": mode,
                "turns": len(turns),
                "primary_roles": dict(Counter(row.primary_agent or "single_or_direct" for row in results)),
                "supporting_roles": dict(Counter(role for row in results for role in row.supporting_agents)),
                "composer": sum(row.composer_used for row in results),
                "role_switches": sum(bool(left.primary_agent and right.primary_agent and
                                          left.primary_agent != right.primary_agent)
                                     for left, right in zip(results, results[1:])),
                "handoff_packets": sum(len(row.workflow.get("handoffs", [])) for row in results),
                "cross_role_handoffs": sum(
                    bool(packet["from_role"] and packet["from_role"] != packet["to_role"])
                    for row in results for packet in row.workflow.get("handoffs", [])
                ),
                "mcp": runtime.mcp_client.call_count,
                "requests": dict(Counter(entry["stage"] for entry in entries)),
                "request_input_upper_total": sum(e["input_tokens_upper"] for e in entries),
                "turn_p50_ms": round(statistics.median(row.latency_ms for row in results), 1),
                "turn_p95_nearest_rank_ms": round(max(row.latency_ms for row in results), 1),
            }))
        finally:
            await runtime.close()

    asyncio.run(run())
