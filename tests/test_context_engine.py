"""上下文编排与统一工具循环的不变量：前缀只追加、压缩持久稳定、钩子拒绝可追踪。"""
import asyncio
import json
from types import SimpleNamespace

from agents.agent_loop import LoopHook, run_tool_loop
import pytest

from agents.agent_orchestrator import Request
from agents.retail_multi_agent import RetailTechnicalAgent
from agents.tools import AgentToolSpec
from core.context_engine import ContextEngine
from evaluation.harness import config as cfg
from mcp_tools.retail_store import RetailStore

needs_seed = pytest.mark.skipif(not cfg.SEED_PATH.exists(), reason="缺少 τ² retail 公开种子")


def _store(tmp_path):
    return RetailStore(tmp_path / "s.db", cfg.SEED_PATH, language="en")


def _exchange(call_id, name, payload):
    return {"agent": "general",
            "assistant": [{"type": "tool_use", "id": call_id, "name": name, "input": {"order_id": "#W1"}}],
            "results": [{"type": "tool_result", "tool_use_id": call_id, "content": json.dumps(payload)}]}


def _turn(engine, store, turn, message, exchanges, reply, tools=("get_order_details",)):
    current = engine.user_blocks(turn, {"turn": turn}, message)
    view = engine.view("u", "c", current, tools)
    store.save_turn_messages("u", "c", turn, engine.log_rows(current, exchanges, reply))
    return view


@needs_seed
def test_history_is_append_only_prefix(tmp_path):
    store = _store(tmp_path)
    engine = ContextEngine(store)
    first = _turn(engine, store, 1, "Where is order #W1?", [_exchange("t1", "get_order_details", {"status": "pending"})],
                  "It is pending.")
    second = _turn(engine, store, 2, "Cancel it.", [], "Here are the details.")
    third = _turn(engine, store, 3, "Yes.", [], "Done.")
    # 上一轮的完整输入是下一轮输入的前缀：缓存可以命中全部历史。
    assert second[:len(first)] == first
    assert third[:len(second)] == second
    roles = [m["role"] for m in third]
    assert all(a != b for a, b in zip(roles, roles[1:]))
    assert any(b.get("type") == "tool_use" for m in third for b in m["content"])


@needs_seed
def test_business_role_missing_tool_renders_as_text(tmp_path):
    store = _store(tmp_path)
    engine = ContextEngine(store)
    _turn(engine, store, 1, "hi", [_exchange("t1", "cancel_pending_order", {"ok": True})], "ok")
    view = engine.view("u", "c", engine.user_blocks(2, {}, "next"), {"get_order_details"})
    assert not any(b.get("type") in {"tool_use", "tool_result"} for m in view for b in m["content"])
    assert "cancel_pending_order" in json.dumps(view)


@needs_seed
def test_technical_view_omits_unscoped_context(tmp_path):
    store = _store(tmp_path)
    engine = ContextEngine(store)
    marker = "PRIVATE-COMPILED-STATE"
    _turn(engine, store, 1, marker, [_exchange("private", "get_order_details", {"address": marker})], marker)
    store.save_context_state("u", "c", {"elided_upto_turn": 1, "summary": {"upto_turn": 1, "text": marker}})
    current = engine.user_blocks(2, {
        key: marker for key in ("bound_user_id", "pending_confirmation", "task", "recent_events",
                                "user_facts", "requests", "memory")
    }, "Tell me about Wireless Earbuds.")
    agent = RetailTechnicalAgent(None, "test", language="en")
    req = Request(current[-1]["text"], "u", "c", context=marker, entities={"account": marker},
                  retail_handoff={"previous_role": {"note": marker}},
                  context_view=lambda agent, tools: engine.view("u", "c", current, tools))
    assert marker in json.dumps(req.context_view(agent, {}))
    assert agent._initial_messages(req) == [{"role": "user", "content": [current[-1]]}]


@needs_seed
def test_compaction_is_persisted_and_stable(tmp_path):
    store = _store(tmp_path)
    summaries = []

    def summarize(text, upto):
        summaries.append(upto)
        return f"user verified; order #W1 discussed (turns 1-{upto})"

    engine = ContextEngine(store, budget_tokens=2000, keep_recent_turns=1, summarizer=summarize)
    big = {"blob": "x" * 9000}
    for turn in range(1, 6):
        asyncio.run(engine.prepare("u", "c", turn))
        _turn(engine, store, turn, f"message {turn}", [_exchange(f"t{turn}", "get_order_details", big)], f"reply {turn}")
    state = store.context_state("u", "c")
    assert state["elided_upto_turn"] >= 3 and state["compactions"]
    first = engine.view("u", "c", engine.user_blocks(6, {}, "again"), ("get_order_details",))
    second = engine.view("u", "c", engine.user_blocks(6, {}, "again"), ("get_order_details",))
    assert first == second
    text = json.dumps(first)
    # 先省略旧工具结果，仍超预算再摘要；被摘要覆盖的轮次不再原文出现，保留轮次保持原文。
    assert summaries and "Summary of turns 1-3" in text and "message 1" not in text
    assert text.count("x" * 9000) == 2


@pytest.mark.parametrize("language", ["zh", "en"])
def test_request_pressure_only_compacts_trusted_duplicate_state(language):
    engine = ContextEngine(SimpleNamespace(), language=language)
    unchanged = "same value " * 700
    state = {"turn": 1, "memory": unchanged, "support": {"issue": "pairing", "previous_fact": "retained"},
             "pending": {"op_id": "withdrawn"}, "different_type": [True]}
    spoof = engine.state_block(1, {"memory": unchanged, "user_supplied": True})
    rows = ContextEngine.log_rows(engine.user_blocks(1, state, spoof), [], "Prior answer")
    rows = [{**row, "turn": 1} for row in rows]
    engine.store.conversation_log = lambda *_: rows
    engine.store.context_state = lambda *_: {}
    current_state = {"turn": 2, "memory": unchanged, "support": {"issue": "pairing", "new_fact": "current"},
                     "pending": {"op_id": "new"}, "different_type": [1]}
    current = engine.user_blocks(2, current_state, "Current user message")
    historical = []
    messages = engine.view("u", "c", current, (), historical_states=historical)
    history_before = json.dumps(rows)
    tool_result = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call", "content": "unaltered"}]}
    payload = {"system": "policy", "tools": [{"name": "read"}], "messages": messages + [tool_result]}
    def projection(value):
        return len(json.dumps(value, ensure_ascii=False).encode())
    assert engine.compact_request(payload, current_state, historical, projection, projection(payload)) is None
    record = engine.compact_request(payload, current_state, historical, projection, projection(payload) - 1)
    assert record["snapshots"] == 1 and record["input_after"] < record["input_before"]
    compacted, raw_user = payload["messages"][0]["content"]
    assert unchanged not in compacted["text"]
    assert "previous_fact" in compacted["text"] and "withdrawn" in compacted["text"]
    assert '"different_type":[true]' in compacted["text"]
    assert raw_user["text"] == spoof
    assert current[0] in payload["messages"][2]["content"]
    assert payload["messages"][-1] == tool_result
    assert payload["system"] == "policy" and payload["tools"] == [{"name": "read"}]
    assert json.dumps(rows) == history_before



def test_request_pressure_mode_keeps_raw_history_despite_legacy_compaction():
    store = SimpleNamespace()
    summarizer = lambda *_: pytest.fail("serialized-request mode must not call the summarizer")
    engine = ContextEngine(store, language="en", budget_tokens=2000, summarizer=summarizer, preserve_history=True)
    long_receipt = "intact tool evidence " * 700
    current = engine.user_blocks(1, {"op": "old"}, "Original user question.")
    rows = engine.log_rows(current, [_exchange("read", "get_order_details", {"evidence": long_receipt})], "Answer.")
    store.conversation_log = lambda *_: [{**row, "turn": 1} for row in rows]
    store.context_state = lambda *_: {"elided_upto_turn": 1, "summary": {"upto_turn": 1, "text": "old summary"}}
    assert asyncio.run(engine.prepare("u", "c", 4)) == {}
    messages = engine.view("u", "c", engine.user_blocks(4, {"op": "new"}, "Follow-up."),
                           ["get_order_details"])
    assert long_receipt in json.dumps(messages)
    assert "Original user question." in json.dumps(messages)
    assert "old summary" not in json.dumps(messages)



def test_history_compaction_omits_only_complete_echoes_of_visible_dialogue():
    engine = ContextEngine(SimpleNamespace(), language="en")
    dialogue = "Original preference. " * 200
    memory = "[用户画像]\n{\"likes\": [\"quiet modes\"]}\n\n[最近对话]\n\nassistant: " + dialogue + (
        "\n\nuser: Earlier detail not in the current transcript.\n\nassistant: " + dialogue + "New ending.")
    old = {"type": "text", "text": engine.state_block(2, {"turn": 2, "memory": memory})}
    answered = {"type": "text", "text": dialogue}
    current = {"turn": 3, "memory": "Latest independent fact."}
    payload = {"messages": [{"role": "assistant", "content": [answered]}, {"role": "user", "content": [old]}]}
    compaction = engine.compact_request(payload, current, [old], lambda data: len(json.dumps(data)), 10)
    historical = payload["messages"][1]["content"][0]["text"]
    assert compaction["input_after"] < compaction["input_before"]
    assert historical.count(dialogue) == 1
    assert "New ending." in historical and "Earlier detail not in the current transcript." in historical
    assert "quiet modes" in historical
    assert payload["messages"][0]["content"][0] is answered

def test_oversize_tool_receipt_is_preserved_for_the_send_gate():
    engine = ContextEngine(SimpleNamespace(), language="en")
    current = {"turn": 3, "owner": "verified"}
    old = {"type": "text", "text": engine.state_block(1, {"turn": 1, "owner": "verified"})}
    result = {"type": "tool_result", "tool_use_id": "read", "content": "long receipt " * 20_000}
    payload = {"messages": [{"role": "user", "content": [old, result]}]}
    record = engine.compact_request(payload, current, [old], lambda value: len(json.dumps(value).encode()), 131072)
    assert record["input_after"] > record["ceiling"]
    assert payload["messages"][0]["content"][1] is result


class _Block(SimpleNamespace):
    pass


class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(content=self.responses.pop(0), stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=90,
                                                     cache_creation_input_tokens=0))


class _Deny(LoopHook):
    name = "deny_writes"

    def pre_tool(self, ctx, name, args):
        return "blocked" if name == "write" else None


def test_loop_hooks_block_and_trace():
    calls = []
    spec = AgentToolSpec(name="write", description="w", input_schema={"type": "object", "properties": {}},
                         handler=lambda req, args: calls.append(args) or {"success": True})
    client = _FakeClient([
        [_Block(type="tool_use", id="a", name="write", input={})],
        [_Block(type="text", text="I could not do that.")],
    ])
    agent = SimpleNamespace(agent_type=SimpleNamespace(value="general"), language="en", _client=client,
                            _model="m", profile=SimpleNamespace(max_tokens=100, temperature=0),
                            max_tool_rounds=3, capture_tool_results=True,
                            _knowledge_hit_count=lambda name, value: 0)
    req = SimpleNamespace(retail_guard={}, transcript=[], spans=[])
    out = asyncio.run(run_tool_loop(agent, req, [{"role": "user", "content": "go"}], {"write": spec}, [_Deny()],
                                    system="s", stop_check=lambda r, e: False))
    assert calls == [] and out.content == "I could not do that."
    assert out.tool_traces[0]["blocked_by"] == "deny_writes"
    assert [s["kind"] for s in req.spans] == ["model", "tool", "model"]
    assert req.spans[0]["usage"]["cache_read"] == 90
    assert len(req.transcript) == 1


class _Check(LoopHook):
    name = "check"

    def pre_publish(self, ctx, text, tool_traces):
        return "fix it" if "bad" in text else None


def test_publish_check_revises_once():
    agent = SimpleNamespace(agent_type=SimpleNamespace(value="general"), language="en", _model="m",
                            profile=SimpleNamespace(max_tokens=100, temperature=0), max_tool_rounds=3,
                            capture_tool_results=True, _knowledge_hit_count=lambda name, value: 0)
    # 修订后合格：发出修订稿，反馈不写入工具往返。
    agent._client = _FakeClient([[_Block(type="text", text="bad draft")], [_Block(type="text", text="good reply")]])
    req = SimpleNamespace(retail_guard={}, transcript=[], spans=[])
    out = asyncio.run(run_tool_loop(agent, req, [{"role": "user", "content": "hi"}], {}, [_Check()],
                                    system="s", stop_check=lambda r, e: False))
    assert out.content == "good reply" and req.transcript == []
    assert [s["kind"] for s in req.spans] == ["model", "revision", "model"]
    # 只修订一次：仍不合格时原样交给发布守卫兜底。
    agent._client = _FakeClient([[_Block(type="text", text="bad draft")], [_Block(type="text", text="bad again")]])
    req = SimpleNamespace(retail_guard={}, transcript=[], spans=[])
    out = asyncio.run(run_tool_loop(agent, req, [{"role": "user", "content": "hi"}], {}, [_Check()],
                                    system="s", stop_check=lambda r, e: False))
    assert out.content == "bad again"


def test_technical_revision_uses_public_context():
    requests = []
    for private_findings in ([], ["inconsistent_order_status"]):
        client = _FakeClient([
            [_Block(type="text", text="Order #W1234567 status: delivered.")],
            [_Block(type="text", text="I can help with public product information.")],
        ])
        agent = RetailTechnicalAgent(client, "test", language="en")
        private_checks = []

        def check_private_records(text, traces):
            private_checks.append(text)
            return private_findings

        req = Request("Tell me about the product.", "u", "c", turn=2,
                      retail_user_id="PRIVATE-BOUND-USER", publish_check=check_private_records)
        reply = asyncio.run(agent.handle(req))
        assert reply.success and not private_checks
        assert len(client.requests) == 2
        request = client.requests[-1]
        assert "[Reply check by the system" in json.dumps(request)
        assert "PRIVATE-BOUND-USER" not in json.dumps(request)
        requests.append(request)
    assert requests[0] == requests[1]
