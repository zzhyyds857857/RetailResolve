"""Offline tests for estimates, final SDK observation and context views."""
import asyncio
from copy import deepcopy
import json

import httpx
import pytest

from agents.retail_runtime import RetailRuntimeConfig
from agents.runtime_profiles import ProfileError
from core.context_engine import ContextEngine
from core.context_selection import selected_product, select_request, tool_pairs_valid
from core.token_estimator import (
    ADAPTER, MODEL, Calibration, CalibratedTokenizerEstimator, CharacterEstimator,
    ModelTokenizerEstimator, TokenEstimate, input_usage, product_estimator,
)
from core.token_observation import WireTokenObserver
from evaluation.retail_budget import BudgetExceeded
from evaluation.retail_ledger import build_budgeted_client
from evaluation.token_estimation_eval import split, usable_rows
from monitor import live_events
from test_retail_ledger import make_ledger

ORDER = "#W1234567"
PRODUCT = "1111111111"
OTHER = "2222222222"
TEXT = f"Review {ORDER} and product {PRODUCT}"
STATE = {"bound_user_id": "bound", "pending_confirmation": None, "requests": {
    "items": [{"id": "g1", "kind": "return", "status": "open", "order_id": ORDER}],
}}


def receipt(turn, name, input_data, data):
    call_id = f"toolu_{turn}"
    return [
        {"turn": turn, "kind": "tool_call", "role": "assistant", "content": [
            {"type": "tool_use", "name": name, "id": call_id, "input": input_data},
        ]},
        {"turn": turn, "kind": "tool_result", "role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call_id, "content": json.dumps(data)},
        ]},
    ]


class History:
    def __init__(self, rows):
        self.rows = rows

    def conversation_log(self, *_):
        return deepcopy(self.rows)


def catalog(turn, product=OTHER):
    return receipt(turn, "get_product_details", {"product_id": product}, {
        "success": True, "product": {"product_id": int(product), "name": "sample", "variants": ["catalog detail" * 350]},
    })


def test_product_projection_preserves_protocol_transactions_and_log():
    rows = [*catalog(1), *catalog(2, PRODUCT),
            *receipt(3, "get_order_details", {"order_id": ORDER}, {"state": "refund_registered"}), *catalog(4)]
    pristine = deepcopy(rows)
    engine = ContextEngine(History(rows), preserve_history=True, budget_tokens=128)
    candidates, snapshots = {}, []
    current = engine.user_blocks(5, STATE, TEXT)
    messages = engine.view("session", "conv", current, ("get_product_details", "get_order_details"),
                           historical_states=snapshots, public_candidates=candidates, before_turn=4)
    request = {"model": MODEL, "system": "protected policy", "messages": messages}
    assert tool_pairs_valid(messages)
    choice = select_request(engine, request, STATE, snapshots, candidates, selected_product(TEXT, STATE, "billing"))
    assert choice["selected"] == 1 and choice["input_after"] < choice["input_before"]
    assert tool_pairs_valid(request["messages"])
    results = {block["tool_use_id"]: json.loads(block["content"])
               for msg in request["messages"] for block in msg["content"] if block["type"] == "tool_result"}
    assert "Historical public catalog snapshot" in results["toolu_1"]["note"]
    assert results["toolu_2"]["product"]["variants"]
    assert results["toolu_3"] == {"state": "refund_registered"}
    assert results["toolu_4"]["product"]["variants"]
    assert TEXT in str(request["messages"]) and request["system"] == "protected policy"
    assert rows == pristine


@pytest.mark.parametrize("change", ["pending_confirmation", "unmatched", "multiple", "unknown", "no_identity"])
def test_task_ambiguity_retains_catalog_details(change):
    state = deepcopy(STATE)
    if change == "unmatched":
        state["requests"]["unmatched_operations"] = [{"order": ORDER}]
    elif change == "multiple":
        state["requests"]["items"].append({"status": "open", "order_id": "#W7654321"})
    elif change == "unknown":
        state["recent_events"] = [{"kind": "unknown_write"}]
    elif change == "no_identity":
        state["bound_user_id"] = None
    else:
        state[change] = {"awaiting": True}
    assert selected_product(TEXT, state, "billing") is None
    assert selected_product(TEXT, STATE, "technical") is None
    assert selected_product(f"review {PRODUCT}", STATE, "billing") is None
    assert selected_product(f"{TEXT} plus {OTHER}", STATE, "general") is None


def test_invalid_tool_protocol_returns_unmodified_view():
    engine = ContextEngine(History([]), preserve_history=True, budget_tokens=1)
    request = {"messages": [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "missing", "content": "orphan"},
    ]}]}
    expected = deepcopy(request)
    result = select_request(engine, request, {}, [], {}, PRODUCT)
    assert result["fallback"] == "tool_protocol_unverified"
    assert request == expected


@pytest.mark.parametrize("model,url,path,cause", [
    (MODEL, "https://invalid.test", None, "unsupported_endpoint_or_model"),
    ("other", "https://api.deepseek.com/anthropic", None, "unsupported_endpoint_or_model"),
    (MODEL, "https://[malformed", None, "unsupported_endpoint_or_model"),
    (MODEL, "https://api.deepseek.com/anthropic", None, "tokenizer_not_configured"),
    (MODEL, "https://api.deepseek.com/anthropic", "missing.json", "tokenizer_unavailable_or_unverified"),
])
def test_local_asset_fallback(model, url, path, cause):
    estimate = product_estimator(model, url, path).estimate({
        "model": model, "messages": [{"role": "user", "content": "双语 and JSON"}],
        "tools": [{"input_schema": {"type": "object"}}],
    })
    assert estimate.tokens > 0 and estimate.fallback == cause and estimate.soft_tokens is None


def test_pinned_resource_hash_and_calibration(tmp_path):
    local = tmp_path / "tokenizer.json"
    local.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        ModelTokenizerEstimator(local)

    class Fixed:
        identity = ADAPTER

        def estimate(self, body):
            return TokenEstimate(100, "test", ADAPTER, None, None, 0)

    output = CalibratedTokenizerEstimator(Fixed(), Calibration(MODEL, ADAPTER, "test", .9, 1.05)).estimate({})
    assert (output.tokens, output.soft_tokens) == (90, 105)
    long = CalibratedTokenizerEstimator(Fixed(), Calibration(MODEL, ADAPTER, "test", .9, 1.05, 50)).estimate({})
    assert long.soft_tokens is None and long.fallback == "outside_calibration_length"
    with pytest.raises(ValueError):
        CalibratedTokenizerEstimator(Fixed(), Calibration(MODEL, "stale", "test", .9, 1.05))
    with pytest.raises(ValueError):
        CharacterEstimator(float("nan"))
    assert input_usage({"input_tokens": 0, "cache_read_input_tokens": 30,
                        "cache_creation_input_tokens": 2, "output_tokens": 100}) == 32


def test_public_runtime_strategy_and_historical_defaults(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("RETAIL_INPUT_CNY_PER_MTOK", "1")
    monkeypatch.setenv("RETAIL_OUTPUT_CNY_PER_MTOK", "1")
    monkeypatch.setenv("RETAIL_CONTEXT_STRATEGY", "shadow")
    monkeypatch.delenv("RETAIL_RUNTIME_PROFILE", raising=False)
    assert RetailRuntimeConfig.from_product_env().context_strategy == "shadow"
    assert RetailRuntimeConfig.from_env().context_strategy == "legacy"
    monkeypatch.setenv("RETAIL_CONTEXT_STRATEGY", "bad")
    with pytest.raises(ProfileError, match="RETAIL_CONTEXT_STRATEGY"):
        RetailRuntimeConfig.from_product_env()


def test_paired_events_validate_usage_and_uniqueness(tmp_path):
    assert {split(f"S{idx:02}") for idx in range(1, 13)} == {"calibration", "test"}
    row = {"batch": "batch", "session": "session", "seq": 1, "task": "S01", "turn": 1,
           "body": {"model": MODEL, "messages": []}, "usage": {"input_tokens": 10}}
    path = tmp_path / "paired.jsonl"
    path.write_text("\n".join(map(json.dumps, [row, {**row, "usage": None}, {**row, "body": {"model": MODEL}}])), encoding="utf-8")
    rows, excluded = usable_rows(path)
    assert rows == [row] and excluded["invalid"] == 2
    path.write_text("\n".join(map(json.dumps, (row, row))), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        usable_rows(path)


def test_shadow_preserves_sdk_body_ledger_and_hard_rejection(tmp_path):
    async def run():
        payloads, events, estimates = [], [], []

        class Recorder(CharacterEstimator):
            def estimate(self, body):
                estimates.append(body)
                return super().estimate(body)

        def transport(request):
            payloads.append(request.content)
            return httpx.Response(200, json={
                "id": "msg_offline", "type": "message", "role": "assistant", "model": MODEL,
                "content": [{"type": "text", "text": "offline"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 9, "output_tokens": 2, "cache_read_input_tokens": 3},
            })

        settled = []
        observer = WireTokenObserver(Recorder())
        request = {"model": MODEL, "max_tokens": 100, "system": "private prompt",
                   "messages": [{"role": "user", "content": "测试"}]}
        for idx, active in enumerate((None, observer)):
            ledger = make_ledger(tmp_path, path=tmp_path / f"{idx}.db", model=MODEL)
            http = httpx.AsyncClient(transport=httpx.MockTransport(transport), trust_env=False)
            client = build_budgeted_client("fake", "https://offline.invalid", ledger, "agent",
                                           thinking={"type": "disabled"}, http_client=http, wire_observer=active)
            try:
                with live_events.capture(events.append):
                    await client.for_stage("plan").messages.create(**request)
                summary = ledger.summary()
                settled.append({key: summary[key] for key in ("requests", "spent_cny", "reservation_bound_violations")})
            finally:
                await client.aclose()
        assert len(payloads) == 2 and payloads[0] == payloads[1]
        assert estimates == [json.loads(payloads[1])]
        assert estimates[0]["thinking"] == {"type": "disabled"}
        assert settled[0] == settled[1]
        sample, = [e["data"]["token_estimate"] for e in events if "token_estimate" in e["data"]]
        assert sample["stage"] == "plan" and sample["actual_input_tokens"] == 12
        assert sample["conservative_upper_tokens"] > 12
        assert "private prompt" not in str(sample)
        hard = make_ledger(tmp_path, path=tmp_path / "stop.db", model=MODEL, budget_cny=0.000001)
        http = httpx.AsyncClient(transport=httpx.MockTransport(transport), trust_env=False)
        client = build_budgeted_client("fake", "https://offline.invalid", hard, "agent",
                                       http_client=http, wire_observer=observer)
        try:
            with pytest.raises(BudgetExceeded):
                await client.messages.create(**request)
            assert len(payloads) == 2 and len(estimates) == 1
        finally:
            await client.aclose()

    asyncio.run(run())


class _MemoryContextStore:
    """Asset-free in-memory stand-in implementing ContextEngine's store contract."""

    def __init__(self):
        self._logs = []
        self._cstate = {}

    def conversation_log(self, client, conv):
        return deepcopy(self._logs)

    def save_turn_messages(self, client, conv, turn, rows):
        for row in rows:
            self._logs.append({**deepcopy(row), "turn": turn})

    def context_state(self, client, conv):
        return deepcopy(self._cstate)

    def save_context_state(self, client, conv, state):
        self._cstate = deepcopy(state)


@pytest.mark.parametrize("language", ["zh", "en"])
def test_long_dialogue_compaction_preserves_protocol_prefix_and_business_facts(language):
    store = _MemoryContextStore()
    summaries = []

    def deterministic_summarizer(transcript_text, upto):
        summaries.append((upto, transcript_text))
        return (
            f"Summary turns 1-{upto}: verified user u_demo; "
            "Order #W9800000 AirPods 4 CNY 899.00 OP-RET-001 return requested; "
            "Order #W9800001 HomePod mini CNY 1299.00 OP-CAN-002 pending cancel."
        )

    engine = ContextEngine(
        store,
        language=language,
        budget_tokens=2000,
        keep_recent_turns=2,
        summarizer=deterministic_summarizer,
    )
    all_tools = ("get_order_details", "get_product_details", "return_delivered_order_items", "cancel_pending_order")
    partial_tools = ("get_order_details",)
    big_blob = "detail-" + ("x" * 2400)

    previous_view = None
    previous_cstate = {}

    for turn in range(1, 19):
        compaction = asyncio.run(engine.prepare("u_demo", "conv_long", turn))
        cstate_now = store.context_state("u_demo", "conv_long")

        # Simulate realistic multi-turn goal switches:
        # T1-T6 troubleshooting + lookups, T7-T10 return #W9800000,
        # T11-T14 switch to cancel #W9800001, T15-T18 follow-up on both orders.
        if turn <= 6:
            active_goal = {"order_id": "#W9800000", "kind": "troubleshoot", "status": "open"}
            msg = f"Turn {turn}: AirPods 4 issue on #W9800000"
        elif turn <= 10:
            active_goal = {"order_id": "#W9800000", "kind": "return", "op_id": "OP-RET-001", "amount_cny": "899.00"}
            msg = f"Turn {turn}: Return #W9800000 OP-RET-001"
        elif turn <= 14:
            active_goal = {"order_id": "#W9800001", "kind": "cancel", "op_id": "OP-CAN-002", "amount_cny": "1299.00"}
            msg = f"Turn {turn}: Switch to cancel #W9800001 OP-CAN-002"
        else:
            active_goal = {
                "order_id": "#W9800001",
                "kind": "cancel",
                "op_id": "OP-CAN-002",
                "prior_return": {"order_id": "#W9800000", "op_id": "OP-RET-001", "amount_cny": "899.00"},
            }
            msg = f"Turn {turn}: Check #W9800000 and #W9800001 status"

        state = {"turn": turn, "bound_user_id": "u_demo", "active_goal": active_goal}
        current = engine.user_blocks(turn, state, msg)
        view = engine.view("u_demo", "conv_long", current, all_tools)
        view_repeat = engine.view("u_demo", "conv_long", current, all_tools)

        # Idempotent render for same turn & state
        assert view == view_repeat
        # Strict Anthropic tool_use / tool_result pairing and role alternation on every turn
        assert tool_pairs_valid(view), f"invalid tool pairs at turn {turn}"
        roles = [m["role"] for m in view]
        assert all(a != b for a, b in zip(roles, roles[1:])), f"non-alternating roles at turn {turn}: {roles}"

        # Partial-tool role view (e.g., role without write tools) must also maintain valid protocol & alternation
        partial_view = engine.view("u_demo", "conv_long", current, partial_tools)
        assert tool_pairs_valid(partial_view), f"invalid partial tool pairs at turn {turn}"
        partial_roles = [m["role"] for m in partial_view]
        assert all(a != b for a, b in zip(partial_roles, partial_roles[1:]))

        # Prefix stability on non-compaction turns: prior messages before previous turn's
        # final user prompt remain an exact prefix when elision/summary anchors did not move.
        if previous_view is not None and not compaction and cstate_now == previous_cstate:
            assert view[:len(previous_view)] == previous_view

        # Record realistic exchanges (including parallel multi-tool calls on even turns)
        exchanges = []
        if turn % 2 == 0:
            exchanges.append({
                "agent": "billing" if turn >= 7 else "general",
                "assistant": [
                    {"type": "tool_use", "id": f"call_{turn}_a", "name": "get_order_details",
                     "input": {"order_id": "#W9800000" if turn <= 10 else "#W9800001"}},
                    {"type": "tool_use", "id": f"call_{turn}_b", "name": "get_product_details",
                     "input": {"product_id": "9800000100"}},
                ],
                "results": [
                    {"type": "tool_result", "tool_use_id": f"call_{turn}_a",
                     "content": json.dumps({"order_id": "#W9800000" if turn <= 10 else "#W9800001", "blob": big_blob})},
                    {"type": "tool_result", "tool_use_id": f"call_{turn}_b",
                     "content": json.dumps({"product_id": "9800000100", "blob": big_blob})},
                ],
            })
        elif turn in (8, 12):
            tool_name = "return_delivered_order_items" if turn == 8 else "cancel_pending_order"
            order_id = "#W9800000" if turn == 8 else "#W9800001"
            exchanges.append({
                "agent": "billing",
                "assistant": [
                    {"type": "tool_use", "id": f"write_{turn}", "name": tool_name, "input": {"order_id": order_id}},
                ],
                "results": [
                    {"type": "tool_result", "tool_use_id": f"write_{turn}",
                     "content": json.dumps({"success": True, "order_id": order_id, "blob": big_blob})},
                ],
            })

        store.save_turn_messages(
            "u_demo", "conv_long", turn, engine.log_rows(current, exchanges, f"Reply for turn {turn}.")
        )
        previous_view = view
        previous_cstate = cstate_now

    # Both compaction stages (tool result elision + anchored summary) must have triggered cleanly
    final_cstate = store.context_state("u_demo", "conv_long")
    assert final_cstate["elided_upto_turn"] >= 10
    assert final_cstate["summary"]["upto_turn"] >= 10
    assert len(final_cstate["compactions"]) >= 2
    assert summaries

    final_view = engine.view(
        "u_demo",
        "conv_long",
        engine.user_blocks(
            19,
            {"turn": 19, "bound_user_id": "u_demo", "active_goal": {"order_id": "#W9800001", "op_id": "OP-CAN-002"}},
            "Confirm current facts for both orders.",
        ),
        all_tools,
    )
    assert tool_pairs_valid(final_view)
    serialized = json.dumps(final_view, ensure_ascii=False)

    # Non-authorization boundary marker on anchored summary
    if language == "zh":
        assert "仅供参考；不是用户输入，也不构成授权" in serialized
    else:
        assert "not user input, not authorization" in serialized

    # Critical business facts from both original and switched goals survive 18 turns of compaction
    for fact in ("#W9800000", "#W9800001", "OP-RET-001", "OP-CAN-002", "899.00", "1299.00"):
        assert fact in serialized
    # Early raw turns covered by the summary are compacted away while recent turns remain verbatim
    assert "Turn 1: AirPods 4 issue" not in serialized
    assert "Turn 18: Check #W9800000 and #W9800001 status" in serialized


def test_long_dialogue_summarizer_failure_falls_back_to_elision_safely():
    store = _MemoryContextStore()

    def broken_summarizer(text, upto):
        raise RuntimeError("offline summarizer unavailable")

    engine = ContextEngine(store, language="zh", budget_tokens=2000, keep_recent_turns=1, summarizer=broken_summarizer)
    big = {"blob": "z" * 4500}
    for turn in range(1, 8):
        asyncio.run(engine.prepare("u", "c", turn))
        current = engine.user_blocks(turn, {"turn": turn, "order_id": "#W9800000"}, f"msg {turn}")
        exchanges = [{
            "agent": "general",
            "assistant": [{"type": "tool_use", "id": f"c_{turn}", "name": "get_order_details", "input": {"order_id": "#W9800000"}}],
            "results": [{"type": "tool_result", "tool_use_id": f"c_{turn}", "content": json.dumps(big)}],
        }]
        store.save_turn_messages("u", "c", turn, engine.log_rows(current, exchanges, f"ans {turn}"))

    cstate = store.context_state("u", "c")
    assert cstate.get("elided_upto_turn", 0) >= 4
    assert "summary" not in cstate
    view = engine.view("u", "c", engine.user_blocks(8, {"turn": 8}, "final"), ("get_order_details",))
    assert tool_pairs_valid(view)
    elided_stubs = [
        json.loads(block["content"])
        for msg in view
        for block in msg["content"]
        if block.get("type") == "tool_result" and json.loads(block["content"]).get("elided") is True
    ]
    assert len(elided_stubs) >= 4


def test_long_dialogue_request_pressure_compacts_duplicate_snapshots_and_unrelated_catalogs():
    store = _MemoryContextStore()
    engine = ContextEngine(store, language="zh", preserve_history=True, budget_tokens=2000)
    shared_memory = "重复历史偏好说明 " * 120
    for turn in range(1, 16):
        state = {"turn": turn, "bound_user_id": "u_demo", "memory": shared_memory,
                 "requests": {"items": [{"id": "g1", "kind": "return", "status": "open", "order_id": ORDER}]}}
        current = engine.user_blocks(turn, state, f"第{turn}轮消息")
        if turn in (2, 5, 9):
            pid = OTHER if turn != 9 else PRODUCT
            exchanges = [{
                "agent": "billing",
                "assistant": [{"type": "tool_use", "id": f"cat_{turn}", "name": "get_product_details", "input": {"product_id": pid}}],
                "results": [{"type": "tool_result", "tool_use_id": f"cat_{turn}",
                             "content": json.dumps({"success": True, "product": {"product_id": int(pid), "name": "demo", "variants": ["v" * 800]}})}],
            }]
        elif turn == 11:
            exchanges = [{
                "agent": "billing",
                "assistant": [{"type": "tool_use", "id": "ord_11", "name": "get_order_details", "input": {"order_id": ORDER}}],
                "results": [{"type": "tool_result", "tool_use_id": "ord_11",
                             "content": json.dumps({"success": True, "order": {"order_id": ORDER, "status": "delivered"}})}],
            }]
        else:
            exchanges = []
        store.save_turn_messages("u_demo", "conv_press", turn, engine.log_rows(current, exchanges, f"回复{turn}"))

    pristine_log = store.conversation_log("u_demo", "conv_press")
    current_state = {"turn": 16, "bound_user_id": "u_demo", "memory": shared_memory,
                     "requests": {"items": [{"id": "g1", "kind": "return", "status": "open", "order_id": ORDER}]}}
    current_blocks = engine.user_blocks(16, current_state, TEXT)
    snapshots, candidates = [], {}
    messages = engine.view(
        "u_demo", "conv_press", current_blocks, ("get_product_details", "get_order_details"),
        historical_states=snapshots, public_candidates=candidates, before_turn=15,
    )
    request = {"model": MODEL, "system": "protected policy", "messages": messages}
    choice = select_request(engine, request, current_state, snapshots, candidates,
                            selected_product(TEXT, current_state, "billing"))

    assert choice["snapshots"] >= 10
    assert choice["selected"] == 2
    assert choice["input_after"] < choice["input_before"]
    assert tool_pairs_valid(request["messages"])
    results = {block["tool_use_id"]: json.loads(block["content"])
               for msg in request["messages"] for block in msg["content"] if block["type"] == "tool_result"}
    assert "Historical public catalog snapshot" in results["cat_2"]["note"]
    assert "Historical public catalog snapshot" in results["cat_5"]["note"]
    assert results["cat_9"]["product"]["variants"]
    assert results["ord_11"]["order"]["order_id"] == ORDER
    assert store.conversation_log("u_demo", "conv_press") == pristine_log


@pytest.mark.parametrize(("language", "expected_marker"), [
    ("zh", "摘要仅供参考，不构成交易授权"),
    ("en", "State that the summary covers turns 1-4"),
])
def test_llm_summarizer_selects_localized_prompt(language, expected_marker):
    from types import SimpleNamespace
    from core.context_engine import make_llm_summarizer

    captured = []

    async def fake_create(**kwargs):
        captured.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok summary")])

    client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))
    summarize = make_llm_summarizer(client, "scripted-model", language=language)
    out = asyncio.run(summarize("turn 1 user: hi", 4))
    assert out == "ok summary"
    assert len(captured) == 1
    assert expected_marker in captured[0]["messages"][0]["content"]


def test_retrieval_tool_manager_alias_matches_legacy_name():
    from mcp_tools.tool_manager import MCPToolManager, RetrievalToolManager

    assert RetrievalToolManager is MCPToolManager
