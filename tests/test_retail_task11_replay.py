"""Replay the archived input to the first candidate Plan admission decision.

The original replay assertions and historical outcomes remain in the frozen revision.
"""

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


def test_archived_task11_with_ambiguous_targets_stops_before_writes(tmp_path, monkeypatch, authorize_http):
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
    monkeypatch.setenv("LLM_MODEL", "scripted")
    from api import web_core
    monkeypatch.setattr(web_core, "asset_paths", lambda: (config.SEED_PATH, config.POLICY_PATH))

    manager = web_console.SessionManager(tmp_path / "sessions", runtime_factory=web_console.build_session_runtime)
    app = web_console.create_app(manager)
    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    customer = seed["orders"]["#W5490111"]["user_id"]
    with TestClient(app) as client:
        authorize_http(client, app, customer)
        created = client.post("/api/web/sessions", json={"profile": "lite", "mode": "multi", "language": "en"})
        assert created.status_code == 200, created.text
        session_id = created.json()["id"]
        base = f"/api/web/sessions/{session_id}"
        rejected = []
        for turn, message in enumerate(fixture["customer_messages"][:3], 1):
            with client.stream("POST", f"{base}/turns", json={"message": message}) as stream:
                events = [json.loads(line[6:]) for line in stream.iter_lines() if line.startswith("data: ")]
            result = events[-1]
            assert result["type"] == "turn_end", result
            raw = client.get(f"/api/web/diagnostics/sessions/{session_id}/events").text
            turn_events = [e for line in raw.splitlines() if (e := json.loads(line)).get("turn") == turn]
            rejected += [entry for event in turn_events if event.get("name") == "request_plan_validate"
                         for entry in event["data"]["rejected"]]
            blocking = [event["data"] for event in turn_events if event.get("name") == "request_plan_write_blocked"]
            if turn < 3:
                assert result["success"] and not blocking
            else:
                assert blocking and all(row["reason"] == "plan_requires_clarification" for row in blocking)
                assert "PENDING CONFIRMATION" not in result["response"]
        snapshot = client.get(f"{base}/snapshots/3").json()
        assert "request_plan" not in snapshot["state"]
        store = manager.get(session_id).runtime.store
        snapshot["business"] = store.business_snapshot()
        snapshot["state"] = client.get(f"/api/web/diagnostics/sessions/{session_id}").json()["snapshot"]
        committed = store.stats()["counts"]["action_operations"]
        other_id = client.post("/api/web/sessions", json={"mode": "multi", "language": "en"}).json()["id"]
        other = client.get(f"/api/web/diagnostics/sessions/{other_id}").json()["snapshot"]
        assert not other["request_plan"] and not other["retail_events"]

    assert [row["reason"] for row in rejected] == ["ambiguous_target", "ambiguous_target"]
    orders = snapshot["business"]["orders"]
    assert [orders[order]["status"] for order in ("#W5490111", "#W7387996")] == ["delivered", "delivered"]
    state = snapshot["state"]
    assert not state["pending_actions"] and committed == 0
    events = list(state["retail_events"].values())
    assert not any(row["event_type"] in {"return_prepared", "return_requested"} for row in events)
    plan = state["request_plan"]["plan"]["payload"]
    assert {goal["id"] for goal in plan["goals"]} == {"R4f7d1a2e", "R2a137e52"}
    assert all(goal["order_id"] is None and goal["status"] == "open" for goal in plan["goals"])
