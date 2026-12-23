"""Verify and optionally export the fixed Chinese Web demo with a scripted client."""

import json
import os
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agents import retail_runtime
from api import web_console
from evaluation.harness import config
from evaluation.retail_ledger import BudgetedClient

ORDER = "#W8770097"
WITHDRAW = f"请撤回刚才的申请，不要取消订单 {ORDER}。"


def test_chinese_scenarios_and_english_option(tmp_path):
    with TestClient(web_console.create_app(web_console.SessionManager(tmp_path))) as client:
        zh = client.get("/api/web/scenarios").json()
        en = client.get("/api/web/scenarios?language=en").json()
        assert client.get("/openapi.json").status_code == 404
    assert zh["greeting"] == web_console.GREETINGS["zh"]
    assert en["greeting"] == web_console.GREETINGS["en"]
    assert [s["id"] for s in zh["items"]] == [s["id"] for s in en["items"]]
    for chinese, english in zip(zh["items"], en["items"]):
        assert any("\u4e00" <= char <= "\u9fff" for char in chinese["messages"][0])
        assert chinese["messages"] != english["messages"]


@pytest.mark.parametrize("withdraw", [False, True], ids=["cancel", "withdraw"])
def test_fixed_chinese_demo(tmp_path, monkeypatch, withdraw, authorize_http):
    if not config.SEED_PATH.is_file() or not config.POLICY_PATH.is_file():
        pytest.skip("requires the frozen local retail seed and policy")

    seed = json.loads(config.SEED_PATH.read_text(encoding="utf-8"))
    before = seed["orders"][ORDER]
    owner = seed["users"][before["user_id"]]
    assert before["status"] == "pending"
    assert (owner["name"]["first_name"], owner["name"]["last_name"], owner["address"]["zip"]) == (
        "Ivan", "Santos", "75277",
    )
    assert ORDER in owner["orders"]

    request, confirmation, lookup = web_console.SCENARIO_MESSAGES_ZH["cancel"]
    cancel = ("cancel_pending_order", {"order_id": ORDER, "reason": "ordered by mistake"})
    read_order = ("get_order_details", {"order_id": ORDER})
    tools = deque([
        ("find_user_id_by_name_zip", {"first_name": "Ivan", "last_name": "Santos", "zip_code": "75277"}),
        read_order, ("load_skill", {"name": "cancel_pending_order"}), cancel,
    ])
    role_text = "我已核验身份，并准备了这笔订单的取消详情，请查看后再确认。"
    calls = []
    unexpected = []
    current = request

    class Script:
        def __init__(self, stage):
            self.stage = stage
            self.messages = self

        async def create(self, **kwargs):
            calls.append(self.stage)
            if self.stage == "plan":
                ops = {"add": [], "drop": [], "link": []}
                if current == request:
                    ops["add"] = [{"kind": "cancel", "order_id": ORDER, "quote": request.split("。")[1] + "。",
                                   "summary": f"取消订单 {ORDER}"}]
                if current == WITHDRAW:
                    ops["drop"] = [{"id": plan_id, "quote": f"不要取消订单 {ORDER}"}]
                block = SimpleNamespace(type="text", text=json.dumps(ops, ensure_ascii=False))
            elif self.stage == "intent":
                intent = "order_status" if current == lookup else "refund"
                block = SimpleNamespace(type="text", text=json.dumps({"intent": intent, "confidence": 1}))
            elif self.stage == "confirm":
                payload = json.loads(kwargs["messages"][-1]["content"])
                [pending] = payload["pending_actions"]
                assert current == confirmation and ORDER in pending["details"]
                block = SimpleNamespace(type="text", text=json.dumps({
                    "decisions": [{"op_id": pending["op_id"], "approved": True, "reason": "明确确认取消"}],
                }))
            elif self.stage == "composer":
                block = SimpleNamespace(type="text", text=role_text)
            elif self.stage == "roles":
                if tools:
                    name, inputs = tools.popleft()
                    assert name in {t["name"] for t in kwargs["tools"]}, name
                    if name == "load_skill":
                        system = kwargs["system"]
                        assert "## 业务操作 Skill" in system
                        assert "- cancel_pending_order: 取消整笔待处理订单" in system
                        assert "加载 Skill 不授予写权限" in system
                        spec = next(t for t in kwargs["tools"] if t["name"] == name)
                        assert spec["description"].startswith("加载业务操作 Skill")
                        assert inputs["name"] in spec["input_schema"]["properties"]["name"]["enum"]
                    if name == "cancel_pending_order" and current == request:
                        results = [
                            json.loads(part["content"])
                            for message in kwargs["messages"]
                            if isinstance(message["content"], list)
                            for part in message["content"] if part["type"] == "tool_result"
                        ]
                        [loaded] = [result for result in results if result.get("skill") == cancel[0]]
                        assert loaded["playbook"].startswith("# 操作指引")
                        assert "整单取消" in loaded["playbook"] and "禁止自动重试" in loaded["playbook"]
                        assert loaded["policy_text"].startswith("## Cancel pending order\n")
                    block = SimpleNamespace(type="tool_use", name=name, input=inputs, id=f"demo-{len(calls)}")
                else:
                    block = SimpleNamespace(type="text", text=role_text)
            else:
                unexpected.append(self.stage)
                raise AssertionError(f"Unexpected scripted stage: {self.stage}")
            return SimpleNamespace(content=[block], stop_reason="tool_use" if block.type == "tool_use" else "end_turn",
                                   usage=SimpleNamespace(input_tokens=0, output_tokens=0))

    def build_client(**kwargs):
        def for_stage(stage, count_turn=False):
            return BudgetedClient(Script(stage), kwargs["ledger"], stage, count_turn)
        client = for_stage(kwargs["stage"])
        client.for_stage = for_stage
        return client

    monkeypatch.setenv("ANTHROPIC_API_KEY", "offline-demo-unused-key")
    monkeypatch.setattr(retail_runtime, "build_budgeted_client", build_client)
    monkeypatch.setenv("LLM_MODEL", "scripted-zh-demo")
    from api import web_core
    monkeypatch.setattr(web_core, "asset_paths", lambda: (config.SEED_PATH, config.POLICY_PATH))
    manager = web_console.SessionManager(tmp_path / "sessions")

    app = web_console.create_app(manager)
    with TestClient(app) as client:
        authorize_http(client, app, before["user_id"])
        created = client.post("/api/web/sessions", json={"mode": "multi"}).json()
        assert created["language"] == "zh" and created["greeting"] == "您好，请问有什么可以帮您？"
        session = manager.get(created["id"])
        runtime = session.runtime
        assert runtime.service.language == "zh"
        url = f"/api/web/sessions/{created['id']}"

        def send(message):
            nonlocal current
            current = message
            with client.stream("POST", url + "/turns", json={"message": message}) as response:
                assert response.status_code == 200
                events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
            start, end = events[0], events[-1]
            assert start["type"] == "turn_start" and "message" not in start
            assert end["type"] == "turn_end", events
            diagnostics = client.get(f"/api/web/diagnostics/sessions/{session.id}").json()
            raw = [json.loads(line) for line in client.get(
                f"/api/web/diagnostics/sessions/{session.id}/events").text.splitlines()]
            guard = next(event for event in reversed(raw) if event.get("name") == "response_guard")
            saved = runtime.service.store.visible_history(session.client_id, session.conv_id)[-1]
            assert end["response"] == guard["data"]["final"] == saved["content"]
            customer = client.get(url + "/db").json()
            assert "response_guard" not in end
            assert not any(e.get("kind") == "guard" for e in events)
            return raw[-1], {**customer, "state": diagnostics["snapshot"],
                             "business": runtime.store.business_snapshot()}

        prepare, snap = send(request)
        assert prepare["success"] and snap["bound_user"] == before["user_id"]
        assert prepare["tools_used"] == ["find_user_id_by_name_zip", "get_order_details", "load_skill",
                                         "cancel_pending_order"]
        assert snap["business"]["orders"][ORDER] == before
        [pending] = snap["state"]["pending_actions"].values()
        op_id = pending["op_id"]
        assert pending["status"] == "displayed" and pending["display_text"] in prepare["response"]
        [goal] = snap["state"]["request_plan"]["plan"]["payload"]["goals"]
        plan_id = goal["id"]
        assert goal["order_id"] == ORDER and goal["status"] == "awaiting_confirmation"

        if withdraw:
            withdrawn, snap = send(WITHDRAW)
            assert withdrawn["success"] and not withdrawn["tools_used"]
            assert ORDER in withdrawn["response"] and "撤回" in withdrawn["response"]
            assert snap["state"]["pending_actions"][op_id]["status"] == "cancelled"
            tools.append(cancel)
            role_text = "之前的取消申请已撤回，请重新确认需求。"
            _, snap = send(confirmation)
            assert snap["business"]["orders"][ORDER] == before
            assert not any(e["event_type"] == "cancel_executed" for e in snap["state"]["retail_events"].values())
            assert calls.count("confirm") == 0 and not unexpected
            return

        tools.append(cancel)
        role_text = "订单已按确认取消。退款到账尚未核实。"
        executed, snap = send(confirmation)
        assert executed["success"] and executed["tools_used"] == ["cancel_pending_order"]
        assert all(part in executed["response"] for part in (ORDER, "已取消", "544.29", "PayPal", "尚未核实"))
        assert "paypal_6151711" not in executed["response"]
        decisions = list(snap["state"]["confirmation_decisions"].values())
        assert any(row["op_id"] == op_id and row["turn"] == 2 and row["approved"] for row in decisions)
        assert snap["state"]["pending_actions"][op_id]["status"] == "consumed"
        assert snap["state"]["request_plan"]["plan"]["payload"]["goals"][0]["status"] == "done"
        assert any(f.get("op_id") == op_id for f in executed["response_guard"]["facts"])

        tools.append(read_order)
        role_text = f"订单 {ORDER} 当前状态为已取消。沙箱记录了退款，现实中的退款是否到账尚未核实。"
        queried, snap = send(lookup)
        assert queried["success"] and queried["tools_used"] == ["get_order_details"]
        assert "已取消" in queried["response"] and "尚未核实" in queried["response"]
        final = snap["business"]["orders"][ORDER]
        assert final["status"] == "cancelled"
        refunds = final["payment_history"][len(before["payment_history"]):]
        assert refunds and all(r["transaction_type"] == "refund" for r in refunds)
        assert sum(r["amount"] for r in refunds) == sum(p["amount"] for p in before["payment_history"])
        writes = [e for e in snap["state"]["retail_events"].values() if e["event_type"] == "cancel_executed"]
        assert [(e["op_id"], e["order_id"]) for e in writes] == [(op_id, ORDER)]
        assert not tools and not unexpected
        assert runtime.ledger.summary()["spent_cny"] == 0

        replay = client.get(f"/api/web/replays/recorded/{created['id']}")
        assert replay.status_code == 200
        raw = [json.loads(line) for line in session.log_path.read_bytes().splitlines()]
        delivered = [json.loads(line) for line in replay.content.splitlines()]
        assert replay.content != session.log_path.read_bytes()
        assert delivered[0] == {
            key: raw[0][key] for key in ("type", "id", "mode", "language", "greeting")
        }
        assert [item["type"] for item in delivered] == [item["type"] for item in raw]
        for saved, exported in zip(raw[1:], delivered[1:], strict=True):
            assert {key: exported[key] for key in ("type", "seq", "turn", "ts")} == {
                key: saved[key] for key in ("type", "seq", "turn", "ts")
            }
            if exported["type"] == "turn_end":
                fields = ("response", "success", "operation_outcomes")
                assert {key: exported[key] for key in fields} == {key: saved[key] for key in fields}
                assert set(exported) <= {
                    "type", "seq", "turn", "ts", *fields, "snapshot", "primary_agent",
                }
                assert exported["snapshot"] == {"bound_user": None, "business": {}, "state": {}}

        if export := os.getenv("RETAIL_ZH_DEMO_EXPORT"):
            with Path(export).open("xb") as out:
                out.write(replay.content)
