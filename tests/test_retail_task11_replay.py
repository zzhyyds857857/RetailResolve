"""Replay the archived customer messages and model outputs through Web and real local MCP."""

import json
import re
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agents import retail_runtime
from api import web_console
from evaluation.harness import config
from evaluation.retail_ledger import BudgetedClient


def test_archived_task11_through_final_sse(tmp_path, monkeypatch):
    if not config.SEED_PATH.is_file() or not config.POLICY_PATH.is_file():
        pytest.skip("requires the local public retail seed and policy")
    path = Path(__file__).with_name("data") / "retail_task11_replay.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    scripts = {stage: deque(rows) for stage, rows in fixture["model_responses"].items()}

    class ScriptedModel:
        def __init__(self, stage):
            self.messages = self
            self.stage = stage

        async def create(self, **kwargs):
            assert scripts.get(self.stage), f"Unexpected model call at {self.stage}"
            row = scripts[self.stage].popleft()
            content = []
            for block in row["content"]:
                if block["type"] == "text":
                    text = block["text"]
                    if self.stage == "confirm":
                        # SQLite creates fresh op_ids in this isolated session. Keep
                        # the recorded decision and order; substitute only its key.
                        prompt = json.loads(kwargs["messages"][-1]["content"])
                        (pending,) = prompt["pending_actions"]
                        assert re.search(r"#W\d+", pending["details"])[0] in text
                        text = re.sub(r"OP-[a-f0-9]{12}", pending["op_id"], text)
                    block = {**block, "text": text}
                content.append(SimpleNamespace(**block))
            return SimpleNamespace(content=content, stop_reason=row["stop_reason"],
                                   usage=SimpleNamespace(input_tokens=100, output_tokens=20))

    def build_client(**options):
        def for_stage(stage, count_turn=False):
            return BudgetedClient(ScriptedModel(stage), options["ledger"], stage, count_turn)

        client = for_stage(options["stage"])
        client.for_stage = for_stage
        return client

    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-test-key")
    monkeypatch.setattr(retail_runtime, "build_budgeted_client", build_client)
    monkeypatch.setattr(config, "model_settings", lambda: {
        "model": "scripted", "base_url": "", "settlement_policy": "legacy",
    })
    monkeypatch.setattr(web_console, "asset_paths", lambda: (config.SEED_PATH, config.POLICY_PATH))

    manager = web_console.SessionManager(tmp_path / "sessions", runtime_factory=web_console.build_session_runtime)
    with TestClient(web_console.create_app(manager)) as client:
        session_id = client.post("/api/web/sessions", json={"mode": "multi", "language": "en"}).json()["id"]
        base = f"/api/web/sessions/{session_id}"
        responses = []
        guarded_responses = []
        rejected = []
        for message in fixture["customer_messages"]:
            with client.stream("POST", f"{base}/turns", json={"message": message}) as stream:
                events = [json.loads(line[6:]) for line in stream.iter_lines() if line.startswith("data: ")]
            result = events[-1]
            assert result["type"] == "turn_end" and result["success"], result
            responses.append(result["response"])
            rejected += [entry for event in events if event.get("name") == "request_plan_validate"
                         for entry in event["data"]["rejected"]]
            guard = next(event for event in events if event.get("name") == "response_guard")
            guarded_responses.append(guard["data"]["final"])
        snapshot = client.get(f"{base}/snapshots/6").json()
        other = client.post("/api/web/sessions", json={"mode": "multi", "language": "en"}).json()["snapshot"]
        assert not other["state"]["request_plan"] and not other["state"]["retail_events"]

    assert not any(scripts.values())
    assert [row["reason"] for row in rejected] == ["ambiguous_target"] * 5
    assert "not prepared yet" not in responses[-1]
    assert guarded_responses == responses
    assert "#W5490111: recorded as carried out" in responses[-1]
    assert "#W7387996: recorded as carried out" in responses[-1]
    assert "Their links to the numbered requests are unverified" in responses[-1]
    assert "Which request do you mean" not in responses[-1]
    assert "PENDING CONFIRMATION" in responses[2] and "PENDING CONFIRMATION" in responses[4]

    orders = snapshot["business"]["orders"]
    assert [(orders[order]["status"], orders[order]["return_payment_method_id"]) for order in
            ("#W5490111", "#W7387996")] == [("return requested", "credit_card_3124723"),
                                           ("return requested", "paypal_9497703")]
    state = snapshot["state"]
    events = [row for row in state["retail_events"].values() if row["event_type"] == "return_requested"]
    assert len(events) == 2
    plan = state["request_plan"]["plan"]["payload"]
    goal_ids = {"R4f7d1a2e", "R2a137e52"}
    assert {goal["id"] for goal in plan["goals"]} == goal_ids
    assert all(goal["order_id"] is None and goal["status"] == "open" for goal in plan["goals"])
    assert {(row["event_id"], row["op_id"], row["order_id"]) for row in plan["unmatched_operations"]} == {
        (row["event_id"], row["op_id"], row["order_id"]) for row in events
    }
    assert all(set(row["candidate_ids"]) == goal_ids for row in plan["unmatched_operations"])
