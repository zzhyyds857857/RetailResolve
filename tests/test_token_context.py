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
