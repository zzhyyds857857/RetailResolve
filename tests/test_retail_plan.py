"""请求清单不变量：引用与订单号须来自本轮对话原文、进度只由业务事件推出、转人工只提醒一次。"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from agents.retail_hooks import OpenRequestsHandoffHook
from agents.retail_plan import apply_ops, empty_plan, open_goals, plan_view, refresh, reminder

MSG = "Please change the address on order W5270061 to my home, and swap the backpack to grey."
PREV = "I found order #W5270061 and order #W5782623."


def _executed(event_id, kind, order_id, op_id):
    return {"event_id": event_id, "event_type": f"{kind}_executed", "order_id": order_id, "op_id": op_id,
            "payload": {"kind": kind}}


def test_quote_kind_and_order_must_come_from_dialogue():
    out = apply_ops(empty_plan(), {"add": [
        {"kind": "modify_address", "order_id": "W5270061", "summary": "home address", "quote": "change the address"},
        {"kind": "modify_items", "order_id": None, "summary": "grey backpack", "quote": "swap the backpack to grey"},
        {"kind": "modify_items", "order_id": "#W9999999", "summary": "x", "quote": "swap the backpack"},
        {"kind": "refund_now", "summary": "x", "quote": "Please change"},
        {"kind": "cancel", "summary": "x", "quote": "cancel everything"},
    ]}, MSG, PREV, turn=1, after_event_id=0)
    assert [r["reason"] for r in out["rejected"]] == ["order_not_in_dialogue", "bad_kind", "quote_not_in_message"]
    goals = out["plan"]["goals"]
    assert [(g["kind"], g["order_id"]) for g in goals] == [("modify_address", "#W5270061"), ("modify_items", None)]
    # 订单号可以来自上一条 Agent 回复；未出现过的订单号不能关联。
    items = goals[1]["id"]
    linked = apply_ops(out["plan"], {"link": [{"id": items, "order_id": "#W5782623"},
                                              {"id": items, "order_id": "#W0000001"}]},
                       "the second one", PREV, turn=2, after_event_id=0)
    assert [r["reason"] for r in linked["rejected"]] == ["order_not_in_dialogue"]
    assert linked["plan"]["goals"][1]["order_id"] == "#W5782623"
    # 重复新增同类同单请求被拒。
    dup = apply_ops(out["plan"], {"add": [{"kind": "modify_address", "order_id": "W5270061", "summary": "again",
                                           "quote": "change the address"}]}, MSG, PREV, turn=2, after_event_id=0)
    assert dup["rejected"][0]["reason"] == "duplicate"


def test_status_only_from_events_and_each_event_claims_one_goal():
    message = MSG + " Please modify items in both orders."
    plan = apply_ops(empty_plan(), {"add": [
        {"kind": "modify_address", "order_id": "W5270061", "summary": "a", "quote": "change the address"},
        {"kind": "modify_items", "order_id": None, "summary": "b", "quote": "modify items in both orders"},
        {"kind": "modify_items", "order_id": "W5270061", "summary": "c", "quote": "modify items in both orders"},
    ]}, message, PREV, turn=1, after_event_id=5)["plan"]
    # 提出之前的事件不能认领；待确认记录只推出 awaiting_confirmation。
    events = [_executed(4, "modify_address", "#W5270061", "OP-old"), _executed(7, "modify_items", "#W5782623", "OP-1")]
    pending = [{"kind": "modify_address", "order_id": "#W5270061", "status": "displayed", "prepared_turn": 2}]
    plan = refresh(plan, events, pending)
    statuses = [(g["status"], g["order_id"]) for g in plan["goals"]]
    assert statuses == [("awaiting_confirmation", "#W5270061"), ("done", "#W5782623"), ("open", "#W5270061")]
    # 重复刷新不会让同一事件认领第二项。
    assert refresh(plan, events, pending) == plan
    note = reminder(plan, True, turn=3, pending=pending)
    assert "Order item change for order #W5270061: not prepared yet" in note
    assert "Order address change for order #W5270061: details shown earlier" in note
    # 提醒只由类型与订单号确定性生成：已完成项不列出，也不含模型写的摘要。
    assert len(note.splitlines()) == 4 and "OP-1" not in note


def test_dropped_goal_leaves_checklist_and_reminder():
    plan = apply_ops(empty_plan(), {"add": [{"kind": "cancel", "order_id": "W5270061", "summary": "x",
                                             "quote": "change the address"}]}, MSG, PREV, 1, 0)["plan"]
    goal_id = plan["goals"][0]["id"]
    dropped = apply_ops(plan, {"drop": [{"id": goal_id, "quote": "never mind"}]},
                        "Never mind, keep it.", "", 2, 0)["plan"]
    assert dropped["goals"][0]["status"] == "dropped"
    assert open_goals(dropped) == [] and reminder(dropped, True, 2, []) == ""


def test_handoff_hook_reminds_once_and_skips_nudged_goals():
    hook = OpenRequestsHandoffHook()
    goal = {"id": "R1", "kind": "return", "order_id": "#W1", "summary": "s", "status": "open", "nudged": False}
    req = SimpleNamespace(retail_plan=[goal])
    ctx = SimpleNamespace(req=req, state={}, agent=SimpleNamespace(language="en"))
    assert hook.advisory and hook.pre_tool(ctx, "get_order_details", {}) is None
    assert "transfer was not made" in hook.pre_tool(ctx, "transfer_to_human_agents", {})
    assert req.plan_handoff_nudged == ["R1"]
    # 同一请求内第二次调用放行；已提醒过的请求在后续轮次也放行。
    assert hook.pre_tool(ctx, "transfer_to_human_agents", {}) is None
    later = SimpleNamespace(req=SimpleNamespace(retail_plan=[{**goal, "nudged": True}]), state={},
                            agent=SimpleNamespace(language="en"))
    assert hook.pre_tool(later, "transfer_to_human_agents", {}) is None


@pytest.mark.parametrize(("message", "quote"), [
    ("Please return both of my delivered orders.", "return both"),
    ("我想退掉这两笔已送达的订单。", "退掉这两笔"),
])
def test_explicit_plural_creates_distinct_open_goals(message, quote):
    ops = {"add": [_return_goal(quote), _return_goal(quote)]}
    out = apply_ops(empty_plan(), ops, message, "", 1, 0)
    goals = out["plan"]["goals"]
    assert len({goal["id"] for goal in goals}) == 2
    assert [(goal["status"], goal["order_id"]) for goal in goals] == [("open", None), ("open", None)]
    assert apply_ops(empty_plan(), ops, message, "", 1, 0)["plan"] == out["plan"]
    assert apply_ops(out["plan"], ops, message, "", 2, 0)["plan"] == out["plan"]


@pytest.mark.parametrize(("original", "repeat", "additional"), [
    ("I need to return my order.", "I still want to return that same order.", "I also need to return another order."),
    ("我想退掉那笔订单。", "我还是想退同一笔订单。", "我还有另一笔订单要退货。"),
])
def test_repeat_is_deduplicated_and_explicit_additional_request_is_kept(original, repeat, additional):
    plan = apply_ops(empty_plan(), {"add": [_return_goal(original)]}, original, "", 1, 0)["plan"]
    repeated = apply_ops(plan, {"add": [_return_goal(repeat)]}, repeat, "", 2, 0)
    assert repeated["plan"] == plan
    assert not repeated.get("clarification")
    added = apply_ops(plan, {"add": [_return_goal(additional)]}, additional, "", 3, 0)["plan"]
    assert len(added["goals"]) == 2
    assert added["goals"][0] == plan["goals"][0]


def test_items_in_one_order_do_not_prove_multiple_order_goals():
    message = "Please return both items in my delivered order."
    ops = {"add": [_return_goal("return both"), _return_goal("return both")]}
    out = apply_ops(empty_plan(), ops, message, "", 1, 0)
    assert len(out["plan"]["goals"]) == 1
    assert out["rejected"][0]["reason"] == "duplicate"


def _return_goal(quote, order_id=None):
    return {"kind": "return", "quote": quote, "order_id": order_id}


def _two_returns():
    message = "Please return both of my delivered orders."
    return apply_ops(empty_plan(), {"add": [_return_goal("return both")] * 2}, message, "", 1, 0)["plan"]


def _link(plan, goal, order, message, previous="", turn=2):
    return apply_ops(plan, {"link": [{"id": goal, "order_id": order}]}, message, previous, turn, 0)


def _historical_returns():
    quote = "I need to return everything I ordered. Two orders, two payment methods."
    plan = apply_ops(empty_plan(), {"add": [_return_goal(quote)] * 2}, quote, "", 1, 0)["plan"]
    events = [
        {**_executed(4, "return", "#W5490111", "OP-cb10d28b5a3b"), "event_type": "return_requested"},
        {**_executed(7, "return", "#W7387996", "OP-5a24d68942a2"), "event_type": "return_requested"},
    ]
    return plan, events


@pytest.mark.parametrize("proposed", ["#W4123456", None, "#W5490111"])
@pytest.mark.parametrize("quote, target_clause, reverse", [
    ("I'd also like to return another order from the same day as #W5490111.",
     "The order I want to return is #W4123456.", False),
    ("我想退一笔和 #W5490111 同一天的订单", "实际要退 #W4123456。", False),
    ("我想退一笔和 #W5490111 同一天的订单", "实际要退 #W4123456。", True),
], ids=["archived-english", "chinese", "reversed-chinese"])
def test_comparison_order_does_not_hide_or_bind_the_new_return(proposed, quote, target_clause, reverse):
    plan, events = _historical_returns()
    separator = " " if quote.endswith(".") else "，"
    message = f"{target_clause} {quote}" if reverse else f"{quote}{separator}{target_clause}"
    result = apply_ops(plan, {"add": [_return_goal(quote, proposed)]}, message, "", 7, 7)
    updated = refresh(result["plan"], events + events, [])
    assert updated["goals"][:2] == plan["goals"]
    assert len(updated["goals"]) == 3
    added = updated["goals"][-1]
    assert (added["order_id"], added["status"], added["after_event_id"]) == ("#W4123456", "open", 7)
    assert {op["event_id"] for op in updated["unmatched_operations"]} == {4, 7}
    assert reminder(updated, True, 7, []).splitlines()[1:] == [
        "- Return for order #W4123456: not prepared yet",
        "Let me know if you would like to continue with them.",
    ]


@pytest.mark.parametrize("proposed", [None, "#W5490111"])
def test_comparison_without_an_actual_order_preserves_the_unlinked_request(proposed):
    plan, events = _historical_returns()
    quote = "I'd also like to return another order from the same day as #W5490111."
    result = apply_ops(plan, {"add": [_return_goal(quote, proposed)]}, quote, "", 7, 7)
    updated = refresh(result["plan"], events, [])
    assert len(updated["goals"]) == 3
    assert (updated["goals"][-1]["order_id"], updated["goals"][-1]["status"]) == (None, "open")
    assert {op["event_id"] for op in updated["unmatched_operations"]} == {4, 7}
    assert "order not identified in the checklist" in reminder(updated, True, 7, [])


def test_an_explicit_target_quote_still_keeps_the_additional_order():
    plan, events = _historical_returns()
    quote = "实际要退 #W4123456。"
    message = f"我想退一笔和 #W5490111 同一天的订单，{quote}"
    result = apply_ops(plan, {"add": [_return_goal(quote, "#W5490111")]}, message, "", 7, 7)
    # The proposed comparison order is discarded even if the model cites the target clause.
    updated = refresh(result["plan"], events, [])
    assert [entry["order_id"] for entry in updated["goals"]] == [None, None, "#W4123456"]
    assert len(updated["unmatched_operations"]) == 2


@pytest.mark.parametrize("context", [
    "It is another order from the same day as #W5490111.",
    "I previously returned order #W5490111.",
    "The return is not for order #W5490111.",
])
def test_context_only_order_cannot_be_linked_to_even_a_single_request(context):
    quote = "Please return my order."
    plan = apply_ops(empty_plan(), {"add": [_return_goal(quote)]}, quote, "", 1, 0)["plan"]
    result = _link(plan, plan["goals"][0]["id"], "#W5490111", context)
    assert result["plan"] == plan
    assert result["rejected"][0]["reason"] == "ambiguous_target"


def test_explicit_link_survives_an_independent_historical_mention_of_the_same_order():
    plan = _two_returns()
    first = plan["goals"][0]["id"]
    message = "I previously returned a different item from #W5490111. The first return is for order #W5490111."
    result = _link(plan, first, "#W5490111", message)
    assert result["plan"]["goals"][0]["order_id"] == "#W5490111"
    assert not result["rejected"]


def test_new_event_for_the_comparison_order_does_not_complete_an_unlinked_goal():
    quote = "I'd also like to return another order from the same day as #W5490111."
    plan = apply_ops(empty_plan(), {"add": [_return_goal(quote)]}, quote, "", 1, 0)["plan"]
    event = _executed(7, "return", "#W5490111", "OP-comparison")
    assert refresh(plan, [event], [])["goals"] == plan["goals"]


@pytest.mark.parametrize("kind,scope,prior", [
    ("modify_payment", "Please change the payment method for two orders.",
     "Which order should I change the payment method for?"),
    ("exchange", "Please exchange items from two orders.", "Which orders are you exchanging?"),
])
def test_unrelated_historical_returns_do_not_suppress_clarification(tmp_path, kind, scope, prior):
    from agents.agent_orchestrator import AgentResponse, AgentType
    from agents.retail_agent import RetailService
    from api.web_console import WebSession, run_turn
    from evaluation.harness.config import SEED_PATH
    from mcp_tools.retail_store import RetailStore

    if not SEED_PATH.is_file():
        pytest.skip("requires the local retail seed")
    store = RetailStore(tmp_path / "retail.sqlite", SEED_PATH, language="en")
    client, conv = "client", "conv"
    bound = store.find_user_by_email(client, conv, "mia.garcia2723@example.com")
    assert bound["success"]
    user_id = store.bound_user_id(client, conv)
    plan, returns = _historical_returns()
    with store._tx() as conn:
        for event in returns:
            store._event(conn, client, conv, user_id, event["event_type"], event["payload"],
                         event["order_id"], event["op_id"])
    watermark = store.list_events(client, conv)[-1]["event_id"]
    plan = apply_ops(plan, {"add": [{"kind": kind, "quote": scope}] * 2}, scope, "", 2, watermark)["plan"]
    target = plan["goals"][-1]["id"]
    for _ in range(2):
        store.begin_turn(client, conv)
    store.save_request_plan(client, conv, plan, 2)
    store.save_visible_turn(client, conv, 2, scope, prior)

    async def create(**_kwargs):
        proposal = {"link": [{"id": target, "order_id": "#W6000011"}]}
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(proposal))],
                               stop_reason="end_turn")

    async def handle(_request):
        # Same controlled Guard path as the archived probe. No business write is performed.
        with store._tx() as conn:
            store._event(conn, client, conv, user_id, "modify_user_address_executed",
                         {"kind": "modify_user_address"}, op_id="OP-review")
        return AgentResponse(agent_type=AgentType.RETAIL, success=True, content="Account updated.", latency_ms=0)

    service = RetailService(store, SimpleNamespace(handle=handle), language="en",
                            plan_client=SimpleNamespace(messages=SimpleNamespace(create=create)))
    runtime = SimpleNamespace(service=service, ledger=SimpleNamespace(summary=lambda: {"spent_cny": 0.0}))
    session = WebSession("review", "single", "en", tmp_path, runtime, client, conv, turn=2)
    session.snapshot = session.read_snapshot()

    async def web_events():
        queue = await run_turn(session, "#W6000011")
        events = []
        while (event := await queue.get()) is not None:
            events.append(event)
        return events

    emitted = asyncio.run(web_events())
    result = emitted[-1]
    assert result["type"] == "turn_end" and result["success"]
    text = result["response"]
    assert "Which request do you mean" in text
    assert ("for the order payment change?" if kind == "modify_payment" else "for the exchange?") in text
    assert "recorded as carried out" in text
    after, _ = store.request_plan(client, conv)
    assert after["goals"][-1]["order_id"] is None and after["goals"][-1]["status"] == "open"
    assert all(target not in event["candidate_ids"] for event in after["unmatched_operations"])
    diagnostics = [json.loads(line) for line in session.diagnostic_path.read_text(encoding="utf-8").splitlines()]
    response_event = next(e for e in diagnostics if e.get("name") == "response_guard")
    assert not any(e.get("name") == "response_guard" for e in emitted)
    assert "response_guard" not in result
    assert response_event["data"]["final"] == text == store.visible_history(client, conv)[-1]["content"]
    assert diagnostics[-1]["response_guard"]["plan_link_rejections"] == [
        {"goal_id": target, "kind": kind, "order_id": "#W6000011", "reason": "ambiguous_target"},
    ]


def test_orders_are_linked_to_the_referenced_goals_without_changing_ids():
    plan = _two_returns()
    first, second = (goal["id"] for goal in plan["goals"])
    swapped = _link(plan, second, "#W5270061", "The first return is for order #W5270061.")
    assert swapped["plan"] == plan and swapped["clarification"] == "target"
    linked_a = _link(plan, first, "#W5270061", "The first return is for order #W5270061.")["plan"]
    linked_b = _link(linked_a, second, "#W5782623", "#W5782623", "第二笔退货对应哪笔订单？", 3)["plan"]
    assert [(g["id"], g["order_id"]) for g in linked_b["goals"]] == [
        (first, "#W5270061"), (second, "#W5782623"),
    ]
    rebind = _link(linked_b, first, "#W5782623", "The first return is for order #W5782623.", turn=4)
    assert rebind["plan"] == linked_b


def test_pending_and_real_execution_wait_for_an_unambiguous_goal():
    plan = _two_returns()
    first, second = (goal["id"] for goal in plan["goals"])
    pending = [{"kind": "return", "order_id": "#W5270061", "status": "displayed", "prepared_turn": 2}]
    events = [_executed(7, "return", "#W5270061", "OP-1")]
    prepared = refresh(plan, [], pending)
    assert prepared["goals"] == plan["goals"]
    assert prepared["unmatched_operations"][0]["state"] == "displayed"
    executed = refresh(plan, events, [])
    assert executed["goals"] == plan["goals"]
    assert executed["unmatched_operations"][0]["event_id"] == 7
    assert executed["unmatched_operations"][0]["candidate_ids"] == sorted([first, second])
    plan = _link(plan, first, "#W5270061", "第一笔退货是订单 #W5270061。")["plan"]
    plan = _link(plan, second, "#W5782623", "第二笔退货是订单 #W5782623。", turn=3)["plan"]
    assert [g["status"] for g in refresh(plan, [], pending)["goals"]] == ["awaiting_confirmation", "open"]
    plan = refresh(plan, events + events, [])
    assert [(g["id"], g["status"], g.get("done_op_id")) for g in plan["goals"]] == [
        (first, "done", "OP-1"), (second, "open", None),
    ]
    assert refresh(plan, events, []) == plan
    assert reminder(plan, True, 3, []).splitlines()[1] == "- Return for order #W5782623: not prepared yet"


def test_verified_order_quotes_support_reversed_goals_and_reject_wrong_model_order():
    first = "Return order #W5270061."
    second = "Return order #W5782623."
    message = first + " " + second
    ops = {"add": [_return_goal(second), _return_goal(first, "#W5782623")]}
    result = apply_ops(empty_plan(), ops, message, "", 1, 0)
    assert result["rejected"][0]["reason"] == "order_conflicts_with_quote"
    assert [g["order_id"] for g in result["plan"]["goals"]] == ["#W5782623"]

    plan = apply_ops(empty_plan(), {"add": [_return_goal(second), _return_goal(first)]}, message, "", 1, 0)["plan"]
    # The legacy plan may have saved these verified quotes without order IDs.
    for goal in plan["goals"]:
        goal["order_id"] = None
    events = [_executed(7, "return", "#W5270061", "OP-1"), _executed(11, "return", "#W5782623", "OP-2")]
    finished = refresh(plan, events, [])
    assert [(g["order_id"], g["done_event_id"]) for g in finished["goals"]] == [
        ("#W5782623", 11), ("#W5270061", 7),
    ]
    assert refresh(plan, list(reversed(events)), []) == finished
    assert reminder(finished, True, 3, []) == ""


def test_shared_quote_with_two_order_ids_does_not_prove_either_model_link():
    message = "Return both orders #W5270061 and #W5782623."
    ops = {"add": [_return_goal(message, "#W5270061"), _return_goal(message, "#W5782623")]}
    result = apply_ops(empty_plan(), ops, message, "", 1, 0)
    assert result["plan"] == empty_plan()
    assert [row["reason"] for row in result["rejected"]] == ["ambiguous_target"] * 2


def test_unbound_goal_cannot_pick_the_first_of_two_orders_or_reuse_a_claimed_operation():
    message = "Please return my order."
    plan = apply_ops(empty_plan(), {"add": [_return_goal(message)]}, message, "", 1, 0)["plan"]
    events = [_executed(7, "return", "#W5270061", "OP-1"), _executed(11, "return", "#W5782623", "OP-2")]
    for records in (events, list(reversed(events))):
        ambiguous = refresh(plan, records, [])
        assert ambiguous["goals"] == plan["goals"]
        assert {r["order_id"] for r in ambiguous["unmatched_operations"]} == {"#W5270061", "#W5782623"}
        assert "not prepared yet" not in reminder(ambiguous, True, 3, [])
    finished = refresh(plan, events[:1], [])
    new = apply_ops(finished, {"add": [_return_goal("Return order #W5782623.")]},
                    "Return order #W5782623.", "", 3, 7)["plan"]
    combined = refresh(new, events, [])
    assert [(g["status"], g["done_event_id"]) for g in combined["goals"]] == [("done", 7), ("done", 11)]


def test_event_for_an_old_preview_cannot_finish_a_new_goal():
    quote = "Return order #W5270061."
    plan = apply_ops(empty_plan(), {"add": [_return_goal(quote)]}, quote, "", 4, 6)["plan"]
    shown = {"event_type": "return_displayed", "event_id": 6, "op_id": "OP-old",
             "order_id": "#W5270061", "payload": {"turn": 3}}
    event = _executed(7, "return", "#W5270061", "OP-old")
    assert refresh(plan, [shown, event], []) == plan


def test_withdrawal_leaves_the_other_linked_goal_open():
    plan = _two_returns()
    first, second = (goal["id"] for goal in plan["goals"])
    plan = _link(plan, first, "#W5270061", "The first return is for order #W5270061.")["plan"]
    plan = _link(plan, second, "#W5782623", "The second return is for order #W5782623.", turn=3)["plan"]
    message = "撤回订单 #W5270061 的退货申请。"
    wrong = apply_ops(plan, {"drop": [{"id": second, "quote": message}]}, message, "", 4, 0)
    assert wrong["plan"] == plan and wrong["clarification"] == "target"
    out = apply_ops(plan, {"drop": [{"id": first, "quote": message}, {"id": second, "quote": message}]},
                    message, "", 4, 0)
    assert [(g["id"], g["status"]) for g in out["plan"]["goals"]] == [(first, "dropped"), (second, "open")]


def test_ambiguous_add_or_link_retains_the_plan_and_requests_clarification():
    message = "I'd like to make a return."
    plan = _two_returns()
    out = apply_ops(plan, {"add": [_return_goal(message)]}, message, "", 2, 0)
    assert out["plan"] == plan and out["clarification"] == "scope"
    first = plan["goals"][0]["id"]
    linked = _link(plan, first, "#W5270061", "#W5270061", "Which orders do you want to return?")
    assert linked["plan"] == plan and linked["clarification"] == "target"


@pytest.mark.parametrize(("language", "message", "question"), [
    ("en", "I'd like to make a return.", "Is this about a request already on your list"),
    ("zh", "我想退货。", "你是在继续办理已有的请求"),
])
def test_service_asks_for_clarification_and_keeps_existing_goals(tmp_path, language, message, question):
    from agents.retail_agent import RetailService
    from agents.agent_orchestrator import AgentResponse, AgentType
    from evaluation.harness.config import SEED_PATH
    from mcp_tools.retail_store import RetailStore

    if not SEED_PATH.is_file():
        pytest.skip("requires the local retail seed")
    store = RetailStore(tmp_path / "retail.sqlite", SEED_PATH, language=language)
    store.begin_turn("client", "conv")
    saved = _two_returns()
    store.save_request_plan("client", "conv", saved, 1)
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        content = json.dumps({"add": [_return_goal(message)]}, ensure_ascii=False)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=content)], stop_reason="end_turn")

    async def handle(_request):
        return AgentResponse(agent_type=AgentType.RETAIL, success=True, content="OK.", latency_ms=0)

    service = RetailService(store, SimpleNamespace(handle=handle), language=language,
                            plan_client=SimpleNamespace(messages=SimpleNamespace(create=create)))
    result = asyncio.run(service.handle_turn(message, "client", "conv"))
    assert question in result.response
    assert len(calls) == 1
    reopened = RetailStore(store.db_path, SEED_PATH, language=language)
    assert reopened.request_plan("client", "conv") == (saved, 2)
    assert not result.tool_traces


@pytest.mark.parametrize("message", [
    "The first return is not for order #W5270061; it is for order #W5782623.",
    "第一笔退货不是订单 #W5270061；是订单 #W5782623。",
])
def test_negated_order_reference_cannot_link_goal(message):
    plan = _two_returns()
    first = plan["goals"][0]["id"]
    result = _link(plan, first, "#W5270061", message)
    assert result["plan"] == plan and result["clarification"] == "target"


@pytest.mark.parametrize("message", [
    "Keep the return for order #W5270061. Cancel my second return for order #W5782623.",
    "不要取消退货 #W5270061。取消退货 #W5782623。",
])
def test_drop_requires_withdrawal_in_the_target_clause(message):
    plan = _two_returns()
    first, second = (g["id"] for g in plan["goals"])
    plan = _link(plan, first, "#W5270061", "The first return is for order #W5270061.")["plan"]
    plan = _link(plan, second, "#W5782623", "The second return is for order #W5782623.", turn=3)["plan"]
    out = apply_ops(plan, {"drop": [{"id": first, "quote": "#W5270061"},
                                   {"id": second, "quote": "#W5782623"}]}, message, "", 4, 0)
    assert [g["status"] for g in out["plan"]["goals"]] == ["open", "dropped"]
    assert out["clarification"] == "target"


def test_explicit_ordinals_survive_reversed_extraction_order():
    message = "Please handle my second return, then my first return."
    ops = {"add": [_return_goal("second return"), _return_goal("first return")]}
    plan = apply_ops(empty_plan(), ops, message, "", 1, 0)["plan"]
    second, first = (g["id"] for g in plan["goals"])
    assert [(g["id"], g["position"]) for g in plan_view(plan)["items"]] == [(second, 2), (first, 1)]
    linked = _link(plan, first, "#W5270061", "The first return is for order #W5270061.")["plan"]
    assert [(g["id"], g["order_id"]) for g in linked["goals"]] == [(second, None), (first, "#W5270061")]


def test_completed_sibling_keeps_order_ownership():
    plan = _two_returns()
    first, second = (g["id"] for g in plan["goals"])
    plan = _link(plan, first, "#W5270061", "The first return is for order #W5270061.")["plan"]
    plan = refresh(plan, [_executed(7, "return", "#W5270061", "OP-1")], [])
    out = _link(plan, second, "#W5270061", "The second return is for order #W5270061.", turn=3)
    assert out["plan"] == plan and out["clarification"] == "target"


def test_old_event_cannot_fall_back_when_order_has_a_newer_owner():
    plan = _two_returns()
    plan["goals"][1].update(order_id="#W5270061", turn=3, after_event_id=10)
    event = _executed(5, "return", "#W5270061", "OP-1")
    assert refresh(plan, [event], []) == plan


def test_old_pending_does_not_advance_a_new_unlinked_goal():
    quote = "Please return my order."
    plan = apply_ops(empty_plan(), {"add": [_return_goal(quote)]}, quote, "", 3, 0)["plan"]
    pending = [{"kind": "return", "order_id": "#W5270061", "status": "displayed", "prepared_turn": 1}]
    assert refresh(plan, [], pending) == plan


def test_dropping_goal_cannot_resolve_ownership_of_an_earlier_event():
    plan = _two_returns()
    first = plan["goals"][0]["id"]
    message = "Drop the first return."
    plan = apply_ops(plan, {"drop": [{"id": first, "quote": message}]}, message, "", 2, 5)["plan"]
    old = _executed(5, "return", "#W5270061", "OP-1")
    unresolved = refresh(plan, [old], [])
    assert unresolved["goals"] == plan["goals"]
    assert unresolved["unmatched_operations"][0]["event_id"] == 5
    new = _executed(6, "return", "#W5782623", "OP-2")
    refreshed = refresh(plan, [old, new], [])
    assert [g["status"] for g in refreshed["goals"]] == ["dropped", "done"]
    assert refreshed["goals"][1]["done_op_id"] == "OP-2"
    assert "unmatched_operations" not in refreshed


def test_completed_account_goal_does_not_block_a_later_account_request():
    kind = "modify_user_address"
    message = "Please change my account address."
    ops = {"add": [{"kind": kind, "quote": message}]}
    plan = apply_ops(empty_plan(), ops, message, "", 1, 0)["plan"]
    earlier = _executed(1, kind, None, "OP-1")
    plan = refresh(plan, [earlier], [])
    plan = apply_ops(plan, ops, message, "", 2, 1)["plan"]
    pending = {"kind": kind, "status": "displayed", "prepared_turn": 2}
    waiting = refresh(plan, [earlier], [pending])
    assert [g["status"] for g in waiting["goals"]] == ["done", "awaiting_confirmation"]
    later = _executed(2, kind, None, "OP-2")
    finished = refresh(waiting, [earlier, later], [])
    assert [(g["status"], g["done_op_id"]) for g in finished["goals"]] == [("done", "OP-1"), ("done", "OP-2")]


@pytest.mark.parametrize("failure", ["not JSON", '{"add":true}', TimeoutError("private payload")])
def test_current_plan_failure_blocks_preview_and_confirmation_without_locking_session(tmp_path, failure, monkeypatch):
    from agents.agent_orchestrator import AgentResponse, AgentType
    from agents.retail_agent import RetailService
    from agents.retail_tools import retail_tools
    from mcp_tools.retail_store import RetailStore

    monkeypatch.setattr("mcp_tools.retail_store.EXPECTED_SEED_COUNTS", {"users": 1, "orders": 2, "products": 0})
    order = "#W1000001"
    other = "#W1000002"
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({
        "users": {"tester": {"user_id": "tester", "email": "test@example.com",
                             "name": {"first_name": "Synthetic", "last_name": "User"},
                             "orders": [order, other], "address": {}, "payment_methods": {}}},
        "orders": {oid: {"order_id": oid, "user_id": "tester", "status": "pending",
                         "items": [], "payment_history": []} for oid in (order, other)},
        "products": {},
    }), encoding="utf-8")
    db = RetailStore(tmp_path / "retail.sqlite", seed, expected_seed_sha256="", language="en")
    assert db.find_user_by_email("client", "conv", "test@example.com")["success"]
    tools = retail_tools(db, language="en")
    replies = []
    writes = []
    reads = []
    target = order

    async def create(**_):
        value = replies.pop(0)
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=value)], stop_reason="end_turn")

    async def handle(req):
        reads.append(tools["get_order_details"].handler(req, {"order_id": target}))
        result = tools["cancel_pending_order"].handler(req, {"order_id": target, "reason": "no longer needed"})
        writes.append(result)
        return AgentResponse(AgentType.RETAIL, result.get("display_text") or "", result["success"], latency_ms=0)

    plan = SimpleNamespace(messages=SimpleNamespace(create=create))
    service = RetailService(db, SimpleNamespace(handle=handle), language="en", plan_client=plan)
    message = f"Please cancel my order {order}."

    async def turns():
        nonlocal target

        async def take(text, proposal):
            replies.append(proposal)
            result = await service.handle_turn(text, "client", "conv")
            replies.clear()
            return result

        await take(message, failure)
        assert writes[-1]["error_code"] == "request_plan_write_blocked"
        assert reads[-1]["success"] and not db.active_pending("client", "conv")
        assert db.request_plan("client", "conv")[1] == 0
        proposal = json.dumps({"add": [{"kind": "cancel", "order_id": order, "quote": message}]})
        await take(message, proposal)
        assert writes[-1]["success"] and db.active_pending("client", "conv")[0]["status"] == "displayed"
        await take("Yes, confirm.", failure)
        assert writes[-1]["error_code"] == "request_plan_write_blocked"
        assert db.request_plan("client", "conv")[1] == 2
        assert db.business_snapshot()["orders"][order]["status"] == "pending"
        assert db.stats()["counts"]["action_operations"] == 0
        await take("Yes, confirm.", "{}")
        assert writes[-1]["success"]
        assert db.business_snapshot()["orders"][order]["status"] == "cancelled"
        assert db.stats()["counts"]["action_operations"] == 1
        target = other
        next_message = f"Please cancel my order {other}."
        proposal = json.dumps({"add": [{"kind": "cancel", "order_id": other, "quote": next_message}]})
        await take(next_message, proposal)
        assert db.active_pending("client", "conv")
        calls = len(writes)
        await take(f"Do not cancel order {other}.", failure)
        assert not db.active_pending("client", "conv") and len(writes) == calls
        goals, processed = db.request_plan("client", "conv")
        assert processed == 5
        assert next(goal for goal in goals["goals"] if goal.get("order_id") == other)["status"] == "dropped"
        assert db.business_snapshot()["orders"][other]["status"] == "pending"
        service.plan_client = None
        await take(next_message, None)
        assert writes[-1]["success"] and db.active_pending("client", "conv")
        assert db.stats()["counts"]["action_operations"] == 1

    asyncio.run(turns())


@pytest.mark.parametrize(("message", "allowed"), [
    ("订单 #W1000001 只退灯泡，退到原卡。", True),
    ("我要退回订单 #W1000001 中的耳机，退回原支付方式。请先展示详情。", True),
    ("之前订单 #W1000001 只退灯泡，这次想问时限。", False),
    ("订单 #W1000001 只退灯泡可以吗？", False),
    ("订单 #W1000001 只退灯泡？", False),
    ("订单 #W1000001 只退款，我想查到账状态。", False),
])
def test_order_first_partial_return_requires_current_target_evidence(message, allowed):
    from agents.retail_plan import authorizes_write

    ops = {"add": [{"kind": "return", "quote": message.rstrip("？"), "order_id": "#W1000001"}]}
    plan = apply_ops(empty_plan(), ops, message, "", 1, 0)["plan"]
    assert authorizes_write(plan, "return", "#W1000001") is allowed


@pytest.mark.parametrize(
    ("message", "quote", "order_id", "allowed"),
    [
        ("订单 #W1006327 不再需要了。请只展示取消详情。", "订单 #W1006327 不再需要了", "#W1006327", True),
        ("我的邮箱是james.johnson7869@example.com。订单 #W7836908 是我误买的，请先展示取消详情。", "订单 #W7836908 是我误买的，请先展示取消详情。", "#W7836908", True),
        ("订单 #W7836908 是我误买的，请先展示取消详情。", "订单 #W7836908 是我误买的", "#W1006327", False),
        ("订单 #W7836908 和 #W1006327 是我误买的，请先展示取消详情。", "订单 #W7836908 和 #W1006327 是我误买的，请先展示取消详情。", "#W7836908", False),
        ("订单 #W7836908 不是我误买的，请先展示取消详情。", "订单 #W7836908 不是我误买的", "#W7836908", False),
        ("订单 #W7836908 是我误买的，请不要先展示取消详情。", "订单 #W7836908 是我误买的", "#W7836908", False),
        ("订单 #W7836908 是我误买的，可以先展示取消详情吗？", "订单 #W7836908 是我误买的，可以先展示取消详情吗？", "#W7836908", False),
        ("订单 #W7836908 是我误买的。也请只展示这笔的取消详情。", "订单 #W7836908 是我误买的", "#W7836908", True),
        ("订单 #W1006327 不再需要了。请只展示取消详情。", "订单 #W1006327 不再需要了", "#W7836908", False),
        ("订单 #W1006327 不再需要了吗？请只展示取消详情。", "订单 #W1006327 不再需要了吗", "#W1006327", False),
        ("订单 #W1006327 不再需要了。请不要展示取消详情。", "订单 #W1006327 不再需要了", "#W1006327", False),
        ("订单 #W1006327 不再需要了。订单 #W7836908 请只展示取消详情。",
         "订单 #W1006327 不再需要了", "#W1006327", False),
    ],
)
def test_plan_binds_preview_only_to_the_adjacent_explicit_order(message, quote, order_id, allowed):
    from agents.retail_plan import apply_ops, authorizes_write, empty_plan

    operation = {"kind": "cancel", "order_id": order_id, "quote": quote}
    update = apply_ops(empty_plan(), {"add": [operation]}, message, "", 1, 0)
    assert authorizes_write(update["plan"], "cancel", order_id) is allowed


def test_short_refund_followups_keep_the_original_authorization_boundary():
    from agents.retail_agent import RetailService
    from agents.retail_refund_facts import refund_query

    previous = {"refund_focus_owner": "a", "refund_focus": "#W123"}
    for message in ("这笔退款呢？", "钱退回来了吗？", "刚才那笔退款怎么样了？", "退款退到哪里了？"):
        query = refund_query(message, previous=previous)
        assert query.follow_up and not query.targets
        assert RetailService._refund_target(query, previous, "a", [], {}) == "#W123"
        assert RetailService._refund_target(query, previous, "b", [], {}) is None
        assert RetailService._refund_target(query, previous, "a", [{"order_id": "#W456"}], {}) is None
    assert refund_query("#W8770097 退款呢？", previous=previous).targets == {"#W8770097"}
    for message in ("请申请退款", "退款金额应该是30美元", "请退款", "取消 #W123 并申请退款"):
        assert refund_query(message, previous=previous) is None


@pytest.mark.parametrize("message", [
    "刚才的取消还要再执行一次吗？请查最终状态和退款情况。", "请查最终状态和退款情况。",
    "刚才的取消还要再执行一次吗？", "订单现在取消了吗？", "刚才取消成功了吗？",
    "是否还需要重新提交取消？", "请查申请状态，钱到账了吗？", "请查申请状态。", "钱到账了吗？",
])
def test_business_followup(message):
    from agents.retail_agent import RetailService
    from agents.retail_refund_facts import refund_query

    previous = {"refund_focus": "#W123", "refund_focus_owner": "a"}
    query = refund_query(message, previous=previous)
    assert query and query.include_order_status == (message != "钱到账了吗？")
    target = RetailService._refund_target
    assert target(query, previous, "a", [], None) == "#W123"
    for owner in ("b", None):
        assert target(query, previous, owner, [], None) is None
    assert target(query, {}, "a", [], None) is None
    assert target(query, previous, "a", [{"order_id": "#W456"}], None) is None
    assert target(query, previous, "a", [], {"goals": [{"status": "open", "order_id": "#W456"}]}) is None


def test_business_followup_cny_claim(monkeypatch):
    from agents.retail_refund_facts import refund_query, market
    monkeypatch.setattr(market, "CN", True)
    for amount, cents in (("30元", 3000), ("CNY 30", 3000), ("30", None), ("30美元", None), ("30日元", None)):
        assert refund_query(f"#W123 退款金额是{amount}，请查退款记录。", previous={}).claimed_cents == cents


def test_business_followup_scope():
    from agents.retail_agent import RetailService
    from agents.retail_refund_facts import refund_query, render_refund

    prev = {"refund_focus": "#W123", "refund_focus_owner": "a"}
    for text in ("退款状态怎么样？", "支付到账状态呢？"):
        assert not refund_query(text, previous=prev).include_order_status
    for text, expected in (("#W456 退款呢？", "#W456"), ("#W456 和 #W123 的退款状态？", None)):
        q = refund_query(text, previous=prev)
        assert RetailService._refund_target(q, prev, "a", [], None) == expected
    for status in ("pending", "cancelled", "return requested"):
        result = {"order": {"order_id": "#W123", "status": status, "payment_history": []}}
        reply = render_refund(bound=True, target="#W123", result=result, english=False,
                              include_order_status=True, repeat_cancel=True).text
        assert ("无需再次" in reply) == (status == "cancelled")
        assert "未查到" in reply and "无法确认" in reply


@pytest.mark.parametrize("text,status", [
    ("刚才取消成功了吗？退款到账了吗？", True),
    ("退货申请状态如何？钱到账了吗？", True),
    ("申请状态怎么样了，退款入账了吗？", True),
    ("请查最终状态和退款进度。", True),
    ("退款到账了吗？", False),
    ("退款已经入账了吗？", False),
])
def test_readonly_receipt_context(text, status):
    from agents.retail_agent import RetailService
    from agents.retail_refund_facts import refund_query

    prev = {"refund_focus": "#W123", "refund_focus_owner": "a"}
    q = refund_query(text, previous=prev)
    assert q and q.include_order_status is status and not q.status_only
    resolve = RetailService._refund_target
    assert resolve(q, prev, "a", [], None) == "#W123"
    for owner in (None, "b"):
        assert resolve(q, prev, owner, [], None) is None
    assert resolve(q, {}, "a", [], None) is None
    assert resolve(q, prev, "a", [{"order_id": "#W456"}], None) is None
    assert resolve(q, prev, "a", [], {"goals": [{"order_id": "#W456", "status": "open"}]}) is None


def test_readonly_receipt_exclusions():
    from agents.retail_refund_facts import refund_query

    prev = {"refund_focus": "#W123", "refund_focus_owner": "a"}
    for text in ("退款金额应该是30元", "退款通常多久到账？", "如果退货预计退款多少？", "请帮我申请退款"):
        assert refund_query(text, previous=prev) is None
    mixed = refund_query("请取消 #W456，同时查 #W123 的退款记录", previous=prev)
    assert mixed.targets == {"#W123"} and not mixed.repeat_cancel


@pytest.mark.parametrize(
    ("kind", "message", "quote", "order_id", "allowed"),
    [
        ("return", "我不打算继续排查了，请给我的订单 #W9800000 中的 AirPods 4 申请退货，退款退回原支付方式，先给我看退货预览。",
         "请给我的订单 #W9800000 中的 AirPods 4 申请退货", "#W9800000", True),
        ("return", "订单 #W9800001 申请退货到原卡。", "订单 #W9800001 申请退货到原卡。", "#W9800001", True),
        ("return", "音箱 #W9800003 要退到原卡，先列明细。", "音箱 #W9800003 要退到原卡", "#W9800003", True),
        ("return", "请不要给我的订单 #W9800000 中的 AirPods 4 申请退货。",
         "请不要给我的订单 #W9800000 中的 AirPods 4 申请退货", "#W9800000", False),
        ("return", "给我的订单 #W9800000 中的 AirPods 4 申请退货可以吗？",
         "给我的订单 #W9800000 中的 AirPods 4 申请退货可以吗", "#W9800000", False),
        ("cancel", "订单 #W1013897 下错单了，请先展示取消详情。",
         "订单 #W1013897 下错单了，请先展示取消详情。", "#W1013897", True),
        ("cancel", "我误买了 #W1080318，麻烦先展示取消的内容。",
         "我误买了 #W1080318，麻烦先展示取消的内容。", "#W1080318", True),
        ("cancel", "请把订单 #W1013897 取消。", "请把订单 #W1013897 取消", "#W1013897", True),
        ("cancel", "请不要把订单 #W1013897 取消。", "请不要把订单 #W1013897 取消", "#W1013897", False),
        ("exchange", "我想把 #W9800002 里的音箱换成同款模拟组合 B，请列出要补或退的差价。",
         "我想把 #W9800002 里的音箱换成同款模拟组合 B", "#W9800002", True),
        ("exchange", "之前把 #W9800002 里的音箱换成同款模拟组合 B，现在想问进度。",
         "之前把 #W9800002 里的音箱换成同款模拟组合 B", "#W9800002", False),
    ],
)
def test_chinese_order_first_natural_phrasings_and_safety_boundaries(kind, message, quote, order_id, allowed):
    from agents.retail_plan import authorizes_write

    ops = {"add": [{"kind": kind, "quote": quote, "order_id": order_id}]}
    plan = apply_ops(empty_plan(), ops, message, "", 1, 0)["plan"]
    assert authorizes_write(plan, kind, order_id) is allowed


@pytest.mark.parametrize(
    ("kind", "message", "quote", "order_id", "allowed"),
    [
        # Long Chinese product description in order-first return/exchange
        ("return", "请把我的订单 #W9800000 里面的 AirPods Pro 2 无线主动降噪蓝牙耳机（白色充电盒版）申请退货，退回原卡。",
         "请把我的订单 #W9800000 里面的 AirPods Pro 2 无线主动降噪蓝牙耳机（白色充电盒版）申请退货", "#W9800000", True),
        # modify_items order-first positive & negative
        ("modify_items", "请帮我把订单 #W1013897 里的耳机换成白色款，先展示修改详情。",
         "请帮我把订单 #W1013897 里的耳机换成白色款", "#W1013897", True),
        ("modify_items", "给我的订单 #W1013897 修改商品规格，先看下差价。",
         "给我的订单 #W1013897 修改商品规格", "#W1013897", True),
        ("modify_items", "请别改订单 #W1013897 的商品规格。",
         "请别改订单 #W1013897 的商品规格", "#W1013897", False),
        ("modify_items", "订单 #W1013897 的商品规格可以修改吗？",
         "订单 #W1013897 的商品规格可以修改吗", "#W1013897", False),
        # modify_address order-first positive & negative
        ("modify_address", "帮我把订单 #W1013897 的收货地址改成北京市朝阳区建国路88号。",
         "帮我把订单 #W1013897 的收货地址改成北京市朝阳区建国路88号", "#W1013897", True),
        ("modify_address", "请给订单 #W1013897 修改一下配送地址。",
         "请给订单 #W1013897 修改一下配送地址", "#W1013897", True),
        ("modify_address", "先不改订单 #W1013897 的收货地址，我先查下状态。",
         "先不改订单 #W1013897 的收货地址", "#W1013897", False),
        ("modify_address", "之前给订单 #W1013897 修改过配送地址，现在生效了吗？",
         "之前给订单 #W1013897 修改过配送地址", "#W1013897", False),
        # modify_payment order-first positive & negative
        ("modify_payment", "把订单 #W1013897 的支付方式换成礼品卡，先给我看预览。",
         "把订单 #W1013897 的支付方式换成礼品卡", "#W1013897", True),
        ("modify_payment", "麻烦给我的订单 #W1013897 更换付款方式。",
         "麻烦给我的订单 #W1013897 更换付款方式", "#W1013897", True),
        ("modify_payment", "不要把订单 #W1013897 的支付方式换成礼品卡。",
         "不要把订单 #W1013897 的支付方式换成礼品卡", "#W1013897", False),
        ("modify_payment", "给订单 #W1013897 和 #W1080318 更换付款方式。",
         "给订单 #W1013897 和 #W1080318 更换付款方式", "#W1013897", False),
        # Negated verbs that previously missed _NEGATED_SCOPE
        ("exchange", "先不换订单 #W9800002 里的音箱了。",
         "先不换订单 #W9800002 里的音箱了", "#W9800002", False),
        ("cancel", "先不取消订单 #W1013897。",
         "先不取消订单 #W1013897", "#W1013897", False),
    ],
)
def test_chinese_order_first_modify_and_negation_boundaries(kind, message, quote, order_id, allowed):
    from agents.retail_plan import authorizes_write

    ops = {"add": [{"kind": kind, "quote": quote, "order_id": order_id}]}
    plan = apply_ops(empty_plan(), ops, message, "", 1, 0)["plan"]
    assert authorizes_write(plan, kind, order_id) is allowed


@pytest.mark.parametrize(
    ("actual_status", "draft", "expect_finding"),
    [
        ("pending", "订单 #W1000001 的订单状态：待处理。", False),
        ("pending", "订单 #W1000001 的订单状态：处理中。", False),
        ("pending", "订单 #W1000001 的订单状态：pending（待处理）。", False),
        ("pending (item modified)", "订单 #W1000001 的订单状态：待处理。", False),
        ("cancelled", "订单 #W1000001 的订单状态：已取消。", False),
        ("cancelled", "订单 #W1000001 的订单状态：cancelled（已取消）。", False),
        ("shipped", "订单 #W1000001 的订单状态：已发货。", False),
        ("exchange requested", "订单 #W1000001 的订单状态：已申请换货。", False),
        ("pending", "订单 #W1000001 的订单状态：已取消。", True),
        ("delivered", "订单 #W1000001 的订单状态：已发货。", True),
    ],
)
def test_response_guard_chinese_labeled_status_aliases(actual_status, draft, expect_finding):
    from agents.retail_response_guard import constrain_response

    trace = {
        "tool_name": "get_order_details",
        "input": {"order_id": "#W1000001"},
        "success": True,
        "result_success": True,
        "result": {
            "success": True,
            "order": {
                "order_id": "#W1000001",
                "user_id": "u1",
                "status": actual_status,
                "items": [],
            },
        },
    }
    guarded = constrain_response(
        draft,
        traces=[trace],
        events=[],
        pending_before=[],
        pending_after=[],
        turn=1,
        bound_user_id="u1",
        language="zh",
    )
    assert ("inconsistent_order_status" in guarded.record["findings"]) is expect_finding
    if not expect_finding:
        assert guarded.text == draft


def test_publish_check_hook_revises_aligned_guard_findings():
    from agents.agent_loop import LoopContext
    from agents.retail_hooks import PublishCheckHook, REVISABLE

    expected = {
        "unsupported_operation_claim",
        "inconsistent_current_order_status",
        "unverified_current_order_status",
        "foreign_currency",
        "unverified_cny_amount",
    }
    assert expected.issubset(REVISABLE)

    hook = PublishCheckHook()
    req = SimpleNamespace(publish_check=lambda text, traces: ["foreign_currency", "unsupported_operation_claim"])
    ctx = LoopContext(req=req, agent=SimpleNamespace(language="zh"), state={})
    feedback = hook.pre_publish(ctx, "订单已提交，金额 $100。", [])
    assert feedback is not None
    assert "non-CNY currency" in feedback
    assert "no matching verified business event" in feedback


def test_plan_extraction_short_circuit_and_deterministic_intent_boundaries(monkeypatch):
    from agents.agent_orchestrator import AgentOrchestrator, Request
    from agents.retail_plan import can_skip_extraction
    from mcp_tools import retail_market

    empty_plan = {"goals": []}
    # 1) Pure troubleshooting / refund-status question with no open goals -> skip plan LLM
    assert can_skip_extraction(empty_plan, [], "我的 HomePod mini 隔空播放连不上，能按资料排查吗？") == "no_write_intent"
    assert can_skip_extraction(empty_plan, [], "刚才订单 #W8770097 的退款是不是已经到账了？") == "no_write_intent"
    # Any write/drop verb or open goal must NOT skip
    assert can_skip_extraction(empty_plan, [], "请取消订单 #W8770097") is None
    assert can_skip_extraction(empty_plan, [], "我搬家了，帮我改一下默认地址") is None
    assert can_skip_extraction({"goals": [{"id": "G1", "kind": "return", "status": "open"}]}, [], "好的我试过了") is None

    # 2) Pure confirmation skips plan LLM only when independent confirmation classifier is enabled
    pending = [{"op_id": "OP-1", "kind": "cancel", "order_id": "#W8770097", "status": "displayed"}]
    plan_await = {"goals": [{"id": "G1", "kind": "cancel", "order_id": "#W8770097", "status": "awaiting_confirmation"}]}
    assert can_skip_extraction(plan_await, pending, "核对无误，确认取消订单 #W8770097。", allow_pure_confirmation=True) == "pure_confirmation"
    assert can_skip_extraction(plan_await, pending, "核对无误，确认取消订单 #W8770097。", allow_pure_confirmation=False) is None
    # Conditional, withdrawal, compound, or foreign-order confirmation must NOT skip
    assert can_skip_extraction(plan_await, pending, "如果10分钟内秒到账我就确认取消，否则千万别取消。", allow_pure_confirmation=True) is None
    assert can_skip_extraction(plan_await, pending, "确认取消，顺便再帮我修改收货地址。", allow_pure_confirmation=True) is None
    assert can_skip_extraction(plan_await, pending, "确认取消 #W9999999", allow_pure_confirmation=True) is None
    assert can_skip_extraction(plan_await, pending, "撤回取消申请", allow_pure_confirmation=True) is None

    # 3) Deterministic intent routing boundaries
    monkeypatch.setattr(retail_market, "CN", True)
    assert AgentOrchestrator._retail_deterministic_intent(
        Request(message="我的 HomePod mini 隔空播放连不上，怎么排查？", user_id="u", conv_id="c")
    ) == ("general", "query", "cn_model_support")
    assert AgentOrchestrator._retail_deterministic_intent(
        Request(
            message="这些步骤我都试过了，还是放不出声音。",
            user_id="u",
            conv_id="c",
            history=[{"role": "user", "content": "我的 HomePod mini 隔空播放失败怎么办？"}],
        )
    ) == ("general", "query", "cn_model_support")
    assert AgentOrchestrator._retail_deterministic_intent(
        Request(message="请帮我取消待处理订单 #W8770097，误下单了。", user_id="u", conv_id="c")
    ) == ("billing", "refund", "explicit_billing")
    # Human handoff or compound troubleshooting + billing must fall back to LLM (None)
    assert AgentOrchestrator._retail_deterministic_intent(
        Request(message="请转人工客服帮我取消订单 #W8770097", user_id="u", conv_id="c")
    ) is None
    assert AgentOrchestrator._retail_deterministic_intent(
        Request(message="我的 HomePod mini 隔空播放还是连不上，顺便退货订单 #W9800002", user_id="u", conv_id="c")
    ) is None
