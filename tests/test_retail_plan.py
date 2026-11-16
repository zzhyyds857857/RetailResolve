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
