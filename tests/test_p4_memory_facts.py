import asyncio
import json
from statistics import median
from time import perf_counter
from types import SimpleNamespace

import pytest

from agents.retail_agent import RetailService
from agents.runtime_profiles import resolve_product_profile
from core.context_engine import ContextEngine
from mcp_tools.retail_store import RetailStore
from memory.conversation_memory import MsgRole
from memory.task_facts import is_social_turn
from test_memory import FakeCollection, FailingCollection, FilterCollection, make_manager


@pytest.fixture
def sqlite_store(tmp_path):
    seed = tmp_path / "seed.json"
    users = {f"user-{i}": {"user_id": f"user-{i}", "email": f"seed-{i}@example.com"} for i in range(500)}
    orders = {f"order-{i}": {"order_id": f"order-{i}", "user_id": f"user-{i // 2}", "status": "pending"}
              for i in range(1000)}
    products = {f"product-{i}": {"product_id": f"product-{i}"} for i in range(50)}
    seed.write_text(json.dumps({"users": users, "orders": orders, "products": products}), encoding="utf-8")
    return RetailStore(tmp_path / "retail.sqlite", seed, expected_seed_sha256="")


@pytest.mark.parametrize(("value", "enabled", "mode"), [
    ("false", False, "per_turn"), ("true", True, "per_turn"),
    ("per_turn", True, "per_turn"), ("event_driven", True, "event_driven"),
])
def test_fact_mode_product_entry(monkeypatch, value, enabled, mode):
    monkeypatch.setenv("RETAIL_TASK_FACTS", value)
    profile = resolve_product_profile(name="lite")
    assert profile.runtime_options()["task_facts"] is enabled
    assert profile.runtime_options()["task_facts_mode"] == mode


@pytest.mark.parametrize("text", [
    "No.", "Yes!", "Thanks, cancel the return.", "Hello, I want a refund.", "If it is free.",
    "Still no sound.", "Gift card.", "Withdraw the refund, but keep the exchange.",
    "\u4e0d\u7528\u4e86", "\u786e\u8ba4", "\u8c22\u8c22\uff0c\u6539\u9000\u5230\u793c\u54c1\u5361", "\u8c22\u8c22\uff1f",
])
def test_short_or_qualified_utterance_is_not_a_safe_skip(text):
    assert not is_social_turn(text)


@pytest.mark.parametrize(("mode", "expected"), [("off", 0), ("per_turn", 8), ("event_driven", 5)])
def test_fact_ablation_with_sqlite_restart(sqlite_store, mode, expected):
    turns = (
        "Hello!", "Return the blue kettle to PayPal.", "Thank you.",
        "Actually, send it to my gift card.", "Withdraw the kettle return, keep the exchange.",
        "Good afternoon.", "If it is free.", "Still no sound.",
    )
    calls = []

    async def create(**kwargs):
        value = json.loads(kwargs["messages"][0]["content"])
        text, ledger = value["latest_customer_message"], value["ledger"]
        calls.append(text)
        ops = {}
        if text == turns[1]:
            ops = {"add": [
                {"kind": "goal", "value": "kettle return", "quote": "Return the blue kettle"},
                {"kind": "payment", "value": "PayPal", "quote": "PayPal"},
            ]}
        elif text == turns[3]:
            payment = next(row for row in ledger if row["kind"] == "payment")
            ops = {"supersede": [{"id": payment["id"], "value": "gift card", "quote": "gift card"}]}
        elif text == turns[4]:
            goal = next(row for row in ledger if row["kind"] == "goal")
            ops = {"retract": [{"id": goal["id"], "quote": "Withdraw the kettle return"}]}
        elif text == turns[6]:
            ops = {"unresolved": [{"kind": "preference", "value": "free", "quote": "If it is free"}]}
        elif text == turns[7]:
            ops = {"add": [{"kind": "reason", "value": "no sound", "quote": "no sound"}]}
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps(ops))])

    async def run():
        store = sqlite_store
        client = None if mode == "off" else SimpleNamespace(messages=SimpleNamespace(create=create))
        for turn, message in enumerate(turns, 1):
            if turn == 5:
                store = RetailStore(store.db_path, store.seed_path, expected_seed_sha256="")
            service = RetailService(store, None, fact_client=client, task_facts_mode=mode)
            result = await service._update_facts(message, "customer", "case", turn)
            if client is None:
                assert result == {}
            else:
                repeated = await service._update_facts(message, "customer", "case", turn)
                assert repeated == {"skipped": "already_processed"}
                if mode == "event_driven" and turn in {1, 3, 6}:
                    assert result["skipped"] == "no_fact_change"
                else:
                    assert result["status"] == "extracted"
                    assert not result["rejected"]
        assert len(calls) == expected
        assert store.task_facts("another", "case") == ([], 0)
        assert store.task_facts("customer", "another") == ([], 0)
        facts, processed = store.task_facts("customer", "case")
        if client is None:
            assert (facts, processed) == ([], 0)
        else:
            assert processed == len(turns)
            assert {fact["value"]: fact["status"] for fact in facts} == {
                "kettle return": "retracted", "PayPal": "superseded", "gift card": "active",
                "free": "unresolved", "no sound": "active",
            }

    asyncio.run(run())


def test_failed_extraction_can_retry_same_turn(sqlite_store):
    attempts = iter(["invalid response", "{}"])

    async def create(**kwargs):
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=next(attempts))])

    async def run():
        client = SimpleNamespace(messages=SimpleNamespace(create=create))
        service = RetailService(sqlite_store, None, fact_client=client, task_facts_mode="event_driven")
        result = await service._update_facts("No.", "customer", "case", 1)
        assert result == {"error": "extraction_failed", "trigger": "conservative_fallback"}
        assert sqlite_store.task_facts("customer", "case") == ([], 0)
        result = await service._update_facts("No.", "customer", "case", 1)
        assert result["status"] == "extracted"
        assert sqlite_store.task_facts("customer", "case") == ([], 1)

    asyncio.run(run())


def test_no_query_still_recovers_pending_episode():
    class Collection(FilterCollection, FakeCollection):
        def __init__(self):
            FilterCollection.__init__(self)
            FakeCollection.__init__(self)

    async def run():
        first = make_manager(episodic=FailingCollection())
        for i in range(first.COMPRESS_AT):
            await first.add_message("customer", "case", MsgRole.USER, str(i))
        key = first._session_key("customer", "case") + ":outbox"
        assert len(await first._redis.hgetall(key)) == 1
        second = make_manager(redis_client=first._redis, episodic=Collection())
        result = await second.get_context("customer", "case", "Thanks!", recall_episodic=False,
                                          include_profile=False)
        assert result.summary
        assert result.relevant_history == []
        assert [message.content for message in result.recent_messages] == ["10", "11", "12", "13", "14"]
        assert len(second._episodic.added) == 1
        assert not await second._redis.hgetall(key)
        assert not second._episodic.calls

    asyncio.run(run())


@pytest.mark.parametrize(("mode", "queries"), [("off", 0), ("legacy", 32), ("on_demand", 4)])
def test_memory_ablation_on_published_dialogue(sqlite_store, mode, queries):
    async def run():
        store = sqlite_store
        marker = "Pairing originally failed on the blue earbuds."
        collection = FilterCollection()
        memory = None if mode == "off" else make_manager(episodic=collection)
        engine = ContextEngine(store, language="en", preserve_history=True)
        service = RetailService(store, None, memory=memory, memory_recall=mode, context_engine=engine,
                                product_runtime=True)
        role = SimpleNamespace(_transient_blocks=lambda _: [])
        checkpoints = {4, 8, 16, 32}
        sizes, elapsed, marker_copies = [], [], []
        for t in range(1, 33):
            message = ("What did I say about the blue earbuds earlier?" if t in checkpoints
                       else "Thanks!" if t > 1 else "Hello!")
            started = perf_counter()
            context = await service._prepare_turn(message, "customer", "case")
            view = context["request"].context_view(role, {})
            elapsed.append((perf_counter() - started) * 1000)
            payload = json.dumps(view, ensure_ascii=False)
            sizes.append(engine.estimate_tokens(view, {}))
            marker_copies.append(payload.count(marker))
            if t in checkpoints:
                assert marker in payload
                if mode != "off":
                    assert "matched" in payload
            if t == 2:
                assert payload.count(marker) == (2 if mode == "legacy" else 1)
            reply = marker if t == 1 else "I am here to help."
            rows = engine.log_rows(context["user_content"], [], reply)
            store.publish_turn("customer", "case", t, message, reply, rows, {}, {})
            if memory:
                await memory.add_message("customer", "case", MsgRole.USER, message)
                await memory.add_message("customer", "case", MsgRole.ASSISTANT, reply, compact=False)
        print(json.dumps({"memory": mode, "queries": len(collection.calls), "turns": 32,
                          "input_estimate_p50": median(sizes), "input_estimate_last": sizes[-1],
                          "redundant_marker_copies": sum(max(0, count - 1) for count in marker_copies),
                          "prepare_p50_ms": round(median(elapsed), 2),
                          "prepare_p95_ms": round(sorted(elapsed)[30], 2)}))
        assert len(collection.calls) == queries
        if mode == "on_demand":
            assert all(count == 1 for count in marker_copies[1:])
        if memory:
            assert len(memory._client.messages.calls) == 9

    asyncio.run(run())


def test_profile_read_gate_and_namespace(sqlite_store):
    class Documents:
        def __init__(self):
            self.rows = {}
            self.reads = []

        def upsert(self, *, ids, documents, metadatas):
            self.rows[ids[0]] = documents[0], metadatas[0]

        def get(self, *, ids, include):
            self.reads.append(ids[0])
            row = self.rows.get(ids[0])
            if row is None:
                return {"ids": [], "documents": [], "metadatas": []}
            return {"ids": ids, "documents": [row[0]], "metadatas": [row[1]]}

    async def run():
        from weakref import WeakValueDictionary
        from test_memory import FakeAnthropic

        profile = {"preferences": ["Historical refund preference: PayPal"], "entities": {}}
        manager = make_manager(client=FakeAnthropic(json.dumps(profile)))
        manager._profile = Documents()
        manager._profile_enabled = True
        manager._profile_locks = WeakValueDictionary()
        manager._uncertain_profile_writes = {}
        service = RetailService(sqlite_store, None, memory=manager, profile_enabled=True,
                                product_runtime=True, memory_recall="on_demand")
        await service._prepare_turn("Refund to my gift card.", "client", "unbound")
        assert not manager._profile.reads
        await manager.add_message("client", "prior", MsgRole.USER, "I usually prefer PayPal.")
        await manager.update_profile("client", "prior", profile_user_id="verified")
        assert len(manager._client.messages.calls) == 1
        assert manager._client.messages.calls[0]["max_tokens"] == 2048

        # Simulate an old document. The current store does not expire profiles by updated_at.
        key = manager._profile_doc_id("verified")
        _, metadata = manager._profile.rows[key]
        metadata["updated_at"] = "2000-01-01T00:00:00"
        same = await manager.get_context("client", "new", recall_episodic=False, profile_user_id="verified")
        assert same.user_profile == profile
        other = await manager.get_context("client", "new", recall_episodic=False, profile_user_id="other")
        assert not other.user_profile
        second = make_manager()
        second._profile = manager._profile
        second._key_prefix = "different-web-session"
        isolated = await second.get_context("client", "new", recall_episodic=False, profile_user_id="verified")
        assert not isolated.user_profile
        manager._profile.rows[key] = "invalid json", metadata
        damaged = await manager.get_context("client", "new", recall_episodic=False, profile_user_id="verified")
        assert not damaged.user_profile

    asyncio.run(run())
