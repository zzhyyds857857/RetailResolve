"""两阶段写操作的不变量与各类写操作主路径；需要 τ² 公开种子，缺失时跳过。"""
import json

import pytest

from agents.retail_tools import is_execution_attempt
from evaluation.harness import config as cfg
from mcp_tools.retail_store import RetailStore

pytestmark = pytest.mark.skipif(not cfg.SEED_PATH.exists(), reason="缺少 τ² retail 公开种子")
YES = "Yes, please proceed."


@pytest.fixture()
def seed():
    return json.loads(cfg.SEED_PATH.read_text(encoding="utf-8"))


def _store(tmp_path):
    return RetailStore(tmp_path / "s.db", cfg.SEED_PATH, language="en")


def _bind(store, seed, user_id, conv="c"):
    store.begin_turn("u", conv)
    assert store.find_user_by_email("u", conv, seed["users"][user_id]["email"])["success"]


def _order(seed, status, predicate=lambda o, u: True):
    for order in seed["orders"].values():
        user = seed["users"][order["user_id"]]
        if order["status"] == status and predicate(order, user):
            return order, user
    raise AssertionError("种子中没有符合条件的订单")


def _prepare_and_display(store, tool, args, conv="c"):
    turn = store.current_turn("u", conv)
    prepared = store.write_action("u", conv, tool, args, "")
    assert prepared["success"] and prepared["action_status"] == "pending_confirmation", prepared
    assert store.mark_pending_displayed("u", conv, prepared["op_id"], turn, False)
    return prepared


def test_prepare_changes_nothing_and_same_turn_cannot_execute(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "delivered")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "item_ids": [order["items"][0]["item_id"]],
            "payment_method_id": order["payment_history"][0]["payment_method_id"]}
    before = store.business_snapshot()
    store.write_action("u", "c", "return_delivered_order_items", args, "")
    # 未展示的详情不能执行；同一轮再次调用只会重新生成详情。
    again = store.write_action("u", "c", "return_delivered_order_items", args, YES)
    assert again["action_status"] == "pending_confirmation"
    assert store.business_snapshot() == before


def test_confirmed_execution_happens_once(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "delivered")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "item_ids": [order["items"][0]["item_id"]],
            "payment_method_id": order["payment_history"][0]["payment_method_id"]}
    _prepare_and_display(store, "return_delivered_order_items", args)
    store.begin_turn("u", "c")
    done = store.write_action("u", "c", "return_delivered_order_items", args, YES)
    assert done["success"] and done["status"] == "return requested"
    from agents.retail_response_guard import constrain_response

    event = next(e for e in store.list_events("u", "c") if e["event_type"] == "return_requested")
    for language, label in (("en", "original payment method"), ("zh", "原支付方式")):
        reply = constrain_response(
            "Refund definitely arrived.", traces=[], events=[event], pending_before=[], pending_after=[],
            turn=store.current_turn("u", "c"), bound_user_id=user["user_id"], language=language,
        ).text
        assert label in reply and args["payment_method_id"] not in reply
        assert ("have not been verified" if language == "en" else "尚未核实") in reply
    repeat = store.write_action("u", "c", "return_delivered_order_items", args, YES)
    assert repeat.get("action_status") != "executed" and not repeat.get("success")


def test_rejected_decision_blocks_execution(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "pending")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "reason": "no longer needed"}
    prepared = _prepare_and_display(store, "cancel_pending_order", args)
    turn = store.begin_turn("u", "c")
    store.record_confirmation_decisions("u", "c", turn, [{"op_id": prepared["op_id"], "approved": False}], "test")
    result = store.write_action("u", "c", "cancel_pending_order", args, YES)
    assert result["error_code"] == "confirmation_required"
    assert store.business_snapshot()["orders"][order["order_id"]]["status"] == "pending"


def test_state_change_after_display_requires_new_confirmation(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "pending", lambda o, u: True)
    _bind(store, seed, user["user_id"])
    address = {"address1": "1 Test St", "address2": "", "city": "Austin", "state": "TX", "country": "USA", "zip": "78701"}
    _prepare_and_display(store, "modify_pending_order_address", {"order_id": order["order_id"], **address})
    cancel = {"order_id": order["order_id"], "reason": "ordered by mistake"}
    store.begin_turn("u", "c")
    store.write_action("u", "c", "cancel_pending_order", cancel, "")
    # 取消详情替换了同订单的地址详情，旧详情不能再执行。
    store.begin_turn("u", "c")
    result = store.write_action("u", "c", "modify_pending_order_address", {"order_id": order["order_id"], **address}, YES)
    assert result.get("action_status") == "pending_confirmation"


def test_other_users_order_is_rejected(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "pending")
    other = next(u for u in seed["users"].values() if u["user_id"] != user["user_id"])
    _bind(store, seed, other["user_id"])
    result = store.write_action("u", "c", "cancel_pending_order",
                                {"order_id": order["order_id"], "reason": "no longer needed"}, "")
    assert not result["success"]


def test_cancel_non_pending_is_rejected_before_preview(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "delivered")
    _bind(store, seed, user["user_id"])
    before = store.business_snapshot()
    result = store.write_action("u", "c", "cancel_pending_order",
                                {"order_id": order["order_id"], "reason": "no longer needed"}, "")
    assert not result["success"]
    assert store.active_pending("u", "c") == []
    assert store.business_snapshot() == before


def _variant(seed, item):
    variants = seed["products"][item["product_id"]]["variants"]
    return next((v for v in variants.values() if v["available"] and v["item_id"] != item["item_id"]), None)


@pytest.mark.parametrize("tool", ["exchange_delivered_order_items", "cancel_pending_order", "modify_pending_order_items",
                                  "modify_pending_order_address", "modify_pending_order_payment", "modify_user_address"])
def test_each_write_kind_main_path(tmp_path, seed, tool):
    store = _store(tmp_path)
    status = "delivered" if tool == "exchange_delivered_order_items" else "pending"
    if tool in {"exchange_delivered_order_items", "modify_pending_order_items"}:
        order, user = _order(seed, status, lambda o, u: _variant(seed, o["items"][0]) is not None)
        new = _variant(seed, order["items"][0])
        args = {"order_id": order["order_id"], "item_ids": [order["items"][0]["item_id"]],
                "new_item_ids": [new["item_id"]], "payment_method_id": order["payment_history"][0]["payment_method_id"]}
    elif tool == "modify_pending_order_payment":
        order, user = _order(seed, status, lambda o, u: any(
            p["id"] != o["payment_history"][0]["payment_method_id"] and p["source"] != "gift_card"
            for p in u["payment_methods"].values()))
        target = next(p["id"] for p in user["payment_methods"].values()
                      if p["id"] != order["payment_history"][0]["payment_method_id"] and p["source"] != "gift_card")
        args = {"order_id": order["order_id"], "payment_method_id": target}
    elif tool == "cancel_pending_order":
        order, user = _order(seed, status)
        args = {"order_id": order["order_id"], "reason": "ordered by mistake"}
    else:
        order, user = _order(seed, status)
        args = {"address1": "9 New Rd", "address2": "Apt 2", "city": "Boston", "state": "MA", "country": "USA",
                "zip": "02108"}
        args = {"user_id": user["user_id"], **args} if tool == "modify_user_address" else {"order_id": order["order_id"], **args}
    _bind(store, seed, user["user_id"])
    _prepare_and_display(store, tool, args)
    pending = store.active_pending("u", "c")
    assert is_execution_attempt(tool, args, pending)
    store.begin_turn("u", "c")
    done = store.write_action("u", "c", tool, args, YES)
    assert done["success"] and done["action_status"] == "executed", done
    assert any(e["event_type"].endswith("_executed") for e in store.list_events("u", "c"))


def test_batch_confirmed_actions_survive_each_others_refunds(tmp_path, seed):
    def two_pending_by_gift_card(user):
        orders = [seed["orders"][o] for o in user["orders"] if seed["orders"][o]["status"] == "pending"
                  and seed["orders"][o]["payment_history"][0]["payment_method_id"].startswith("gift_card")]
        return orders[:2] if len(orders) >= 2 else None
    user = next(u for u in seed["users"].values() if two_pending_by_gift_card(u))
    first, second = two_pending_by_gift_card(user)
    store = _store(tmp_path)
    _bind(store, seed, user["user_id"])
    turn = store.current_turn("u", "c")
    ops = [store.write_action("u", "c", "cancel_pending_order", {"order_id": o["order_id"], "reason": "no longer needed"}, "")
           for o in (first, second)]
    for op in ops:
        assert store.mark_pending_displayed("u", "c", op["op_id"], turn, False)
    turn = store.begin_turn("u", "c")
    store.record_confirmation_decisions("u", "c", turn, [{"op_id": op["op_id"], "approved": True} for op in ops], "test")
    # 同批确认的第一笔退款改了礼品卡余额，第二笔仍按已展示详情执行。
    for o in (first, second):
        done = store.write_action("u", "c", "cancel_pending_order", {"order_id": o["order_id"], "reason": "no longer needed"}, YES)
        assert done.get("action_status") == "executed", done


def test_outside_change_after_display_still_blocks_execution(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "pending")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "reason": "no longer needed"}
    _prepare_and_display(store, "cancel_pending_order", args)
    changed = dict(order, items=order["items"][:-1] or order["items"], status="pending (item modified)")
    with store._tx() as connection:
        connection.execute("UPDATE orders SET payload=? WHERE order_id=?",
                           (json.dumps(changed, sort_keys=True), order["order_id"]))
    store.begin_turn("u", "c")
    result = store.write_action("u", "c", "cancel_pending_order", args, YES)
    assert result.get("action_status") != "executed"


def test_interrupted_turn_records_only_user_and_never_displays_preview(tmp_path, seed):
    store = _store(tmp_path)
    order, user = _order(seed, "pending")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "reason": "no longer needed"}
    before = store.business_snapshot()
    prepared = store.write_action("u", "c", "cancel_pending_order", args, "")
    turn = store.current_turn("u", "c")
    message = "Cancel this order."
    rows = [{"role": "user", "kind": "user", "content": [{"type": "text", "text": message}]}]
    stop = {"stage": "profile", "error_type": "BudgetStopExceeded", "first_event_id": 0}

    for _ in range(2):
        store.save_interrupted_turn("u", "c", turn, message, rows, stop)

    pending, = store.active_pending("u", "c")
    assert pending["op_id"] == prepared["op_id"] and pending["status"] == "prepared"
    assert store.visible_history("u", "c") == [{"role": "user", "content": message}]
    assert [row["kind"] for row in store.conversation_log("u", "c")] == ["user"]
    assert [row["event_type"] for row in store.list_events("u", "c")].count("turn_interrupted") == 1
    assert store.business_snapshot() == before


def test_preview_display_rolls_back_if_publication_fails(tmp_path, seed, monkeypatch):
    import sqlite3

    store = _store(tmp_path)
    order, user = _order(seed, "pending")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "reason": "no longer needed"}
    prepared = store.write_action("u", "c", "cancel_pending_order", args, "")
    turn = store.current_turn("u", "c")
    real_event = store._event

    def broken_event(*args, **kwargs):
        raise sqlite3.OperationalError("synthetic display event failure")

    def publish():
        return store.publish_turn("u", "c", turn, "Cancel this order.", prepared["display_text"],
                                  [], {}, {prepared["op_id"]: False})

    monkeypatch.setattr(store, "_event", broken_event)
    with pytest.raises(sqlite3.OperationalError):
        publish()
    assert store.visible_history("u", "c") == []
    assert store.active_pending("u", "c")[0]["status"] == "prepared"

    monkeypatch.setattr(store, "_event", real_event)
    assert publish() == []
    assert store.active_pending("u", "c")[0]["status"] == "displayed"
    assert store.visible_history("u", "c")[-1]["content"] == prepared["display_text"]


@pytest.mark.parametrize("withdrawn", [False, True])
def test_closed_cancel_confirmation_requires_display_and_preserves_new_requests(tmp_path, seed, withdrawn):
    from mcp_tools.retail_store import closed_cancel_confirmation

    store = _store(tmp_path)
    order, user = _order(seed, "pending")
    order_id = order["order_id"]
    args = {"order_id": order_id, "reason": "ordered by mistake"}
    _bind(store, seed, user["user_id"])
    preview = _prepare_and_display(store, "cancel_pending_order", args)
    confirm = f"确认，按已展示详情取消订单 {order_id}。"
    assert closed_cancel_confirmation(confirm, store.list_events("u", "c")) is None
    store.begin_turn("u", "c")
    if withdrawn:
        assert store.cancel_pending("u", "c", "user_withdrawal", op_ids=[preview["op_id"]]) == 1
        confirm = f"我确认按刚才已撤回的预览取消订单 {order_id}。请勿新建申请。"
    else:
        assert store.write_action("u", "c", "cancel_pending_order", args, YES)["action_status"] == "executed"

    history = store.list_events("u", "c")
    receipt = closed_cancel_confirmation(confirm, history)
    assert receipt["op_id"] == preview["op_id"]
    assert receipt["event_type"] == ("cancel_cancelled" if withdrawn else "cancel_executed")
    assert closed_cancel_confirmation(confirm, store.list_events("u", "another")) is None
    assert closed_cancel_confirmation(confirm.replace(order_id, "#W9999999"), history) is None
    assert closed_cancel_confirmation(confirm+"另请取消另一单。", history) is None
    assert closed_cancel_confirmation(confirm.replace("确认", "不确认"), history) is None
    if withdrawn:
        store.begin_turn("u", "c")
        changed_args = {**args, "reason": "no longer needed"}
        blocked = store.write_action("u", "c", "cancel_pending_order", changed_args, confirm)
        assert blocked["error_code"] == "new_request_declined"
        assert not store.active_pending("u", "c")
        fresh = f"我现在重新申请取消订单 {order_id}，请先展示取消详情。"
        assert closed_cancel_confirmation(fresh, history) is None
        pending = store.write_action("u", "c", "cancel_pending_order", args, fresh)
        assert pending["action_status"] == "pending_confirmation" and pending["op_id"] != preview["op_id"]


def test_legacy_cny_preview_is_invalidated_without_updating_original(tmp_path, seed):
    from contextlib import closing

    order, user = _order(seed, "pending")
    store = RetailStore(tmp_path / "s.db", cfg.SEED_PATH, language="zh")
    _bind(store, seed, user["user_id"])
    args = {"order_id": order["order_id"], "reason": "ordered by mistake"}
    before = store.business_snapshot()
    preview = _prepare_and_display(store, "cancel_pending_order", args)
    assert "美元" in store.active_pending("u", "c")[0]["display_text"]
    with store._tx() as db:
        stale = "退款金额：¥624.05"
        db.execute("UPDATE pending_actions SET display_text=? WHERE op_id=?", (stale, preview["op_id"]))
    store.begin_turn("u", "c")
    assert not store.active_pending("u", "c")
    result = store.write_action("u", "c", "cancel_pending_order", args, "确认，按这些办理")
    assert result.get("action_status") == "pending_confirmation"
    assert result["op_id"] != preview["op_id"]
    assert store.business_snapshot() == before
    with closing(store._connect()) as db:
        row = db.execute("SELECT status, display_text FROM pending_actions WHERE op_id=?", (preview["op_id"],)).fetchone()
    assert tuple(row) == ("cancelled", stale)
