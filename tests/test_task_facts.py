"""事实账本不变量：引用须逐字来自本轮消息、改口保留取代关系、无效操作被拒。"""
import asyncio
from types import SimpleNamespace

import pytest

from memory.task_facts import MAX_ACTIVE, MAX_OPS, apply_ops, extract, quoted, state_view

MSG1 = "I want to return the blue kettle and refund it to my PayPal."
MSG2 = "Actually, send the refund to my gift card instead."


def test_quote_must_come_from_message():
    assert quoted("refund it to my paypal", MSG1)
    assert quoted("I’d", "I'd like")
    assert not quoted("refund to my visa", MSG1)


def test_change_of_mind_supersedes_and_keeps_history():
    first = apply_ops([], {"add": [
        {"kind": "item", "subject": "item", "value": "blue kettle", "quote": "the blue kettle"},
        {"kind": "payment", "subject": "refund destination", "value": "PayPal", "quote": "refund it to my PayPal"},
        {"kind": "payment", "subject": "x", "value": "Visa", "quote": "my Visa please"},
    ]}, MSG1, 1)
    assert len(first["facts"]) == 2 and first["rejected"][0]["reason"] == "quote_not_in_message"
    paypal = next(f for f in first["facts"] if f["value"] == "PayPal")
    second = apply_ops(first["facts"], {"supersede": [
        {"id": paypal["id"], "value": "gift card", "quote": "send the refund to my gift card"},
        {"id": "Fmissing", "value": "cash", "quote": "send the refund"},
    ]}, MSG2, 2)
    assert [r["reason"] for r in second["rejected"]] == ["unknown_or_inactive_fact"]
    view = state_view(second["facts"])
    assert {f["value"] for f in view["current"]} == {"blue kettle", "gift card"}
    assert view["changed_mind"] == [{"turn": 2, "kind": "payment", "subject": "refund destination",
                                     "old": "PayPal", "new": "gift card"}]
    # 已取代的事实不能再被取代。
    third = apply_ops(second["facts"], {"supersede": [{"id": paypal["id"], "value": "Visa", "quote": "gift card"}]},
                      MSG2, 3)
    assert third["rejected"][0]["reason"] == "unknown_or_inactive_fact"


@pytest.mark.parametrize("action, batch", [
    ("add", 42),
    ("unresolved", None),
    ("supersede", {"id": "some-fact"}),
    ("retract", "some-fact"),
])
def test_invalid_batch_is_rejected_without_discarding_valid_siblings(action, batch):
    add = {"kind": "item", "value": "blue kettle", "quote": "blue kettle"}
    ops = {action: batch}
    valid_action = "unresolved" if action == "add" else "add"
    ops[valid_action] = [add]
    result = apply_ops([], ops, MSG1, 1)
    assert [fact["value"] for fact in result["facts"]] == ["blue kettle"]
    assert [(row["action"], row["reason"]) for row in result["rejected"]] == [
        (action, "malformed_operations"),
    ]


@pytest.mark.parametrize("action, fields", [
    ("add", {"kind": ["item"], "value": "blue kettle", "quote": "blue kettle"}),
    ("add", {"kind": "item", "value": 42, "quote": "blue kettle"}),
    ("add", {"kind": "item", "value": "blue kettle", "quote": ["blue kettle"]}),
    ("add", {"kind": "item", "value": "blue kettle"}),
    ("unresolved", {"kind": "item", "subject": {}, "value": "blue kettle", "quote": "blue kettle"}),
    ("supersede", {"id": [], "value": "blue kettle", "quote": "blue kettle"}),
    ("retract", {"id": {}, "quote": "blue kettle"}),
    ("retract", {"id": "existing", "value": "unexpected", "quote": "blue kettle"}),
    ("retract", False),
])
def test_invalid_operation_shape_never_changes_existing_facts(action, fields):
    existing = apply_ops([], {"add": [{"kind": "item", "value": "blue kettle", "quote": "blue kettle"}]}, MSG1, 1)
    result = apply_ops(existing["facts"], {action: [fields]}, MSG1, 2)
    assert result["facts"] == existing["facts"]
    assert result["accepted"] == []
    assert [row["reason"] for row in result["rejected"]] == ["malformed"]


def test_fact_operation_and_active_capacity_limits_are_preserved():
    row = {"kind": "item", "value": "blue kettle", "quote": "blue kettle"}
    facts = []
    for turn in range(1, 5):
        result = apply_ops(facts, {"add": [row] * (MAX_OPS + 1)}, MSG1, turn)
        assert len(result["accepted"]) == MAX_OPS
        facts = result["facts"]
    assert sum(fact["status"] == "active" for fact in facts) == MAX_ACTIVE
    assert facts[0]["status"] == "expired"
    result = apply_ops(facts, {"add": [{**row, "value": "x" * 241}]}, MSG1, 5)
    assert result["facts"] == facts and result["rejected"][0]["reason"] == "bad_value"


def test_valid_json_array_does_not_supply_a_fact_batch():
    async def create(**kwargs):
        return SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="text", text='[{"add": []}]'),
        ])

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    assert asyncio.run(extract(client, "scripted", [], "", MSG1)) is None
