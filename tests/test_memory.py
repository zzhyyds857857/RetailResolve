import asyncio
import json
from collections import defaultdict
from types import SimpleNamespace
from weakref import WeakValueDictionary

import pytest

from memory.conversation_memory import MemoryManager, MsgRole
from memory.redis_protocol import APPEND, COMPRESS


class FakeRedis:
    """In-memory substitute for service-level tests. Redis evaluates the scripts in integration tests."""

    def __init__(self):
        self.lists = defaultdict(list)
        self.values = {}
        self.hashes = defaultdict(dict)

    async def lrange(self, key, start, end):
        items = self.lists[key]
        return items[start:] if end == -1 else items[start:end + 1]

    def pipeline(self, transaction):
        assert transaction
        redis = self
        commands = []

        class Pipeline:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                pass

            def get(self, key):
                commands.append((redis.values.get, key))

            def lrange(self, *args):
                commands.append((None, args))

            async def execute(self):
                return [fn(key) if fn else await redis.lrange(*key) for fn, key in commands]

        return Pipeline()

    async def eval(self, operation, numkeys, *args):
        keys = args[:numkeys]
        if operation == APPEND:
            working, version = keys
            message, stamp, _ = args[numkeys:]
            self.lists[working].insert(0, message)
            self.values[version] = stamp
            return len(self.lists[working])

        assert operation == COMPRESS
        working, summary, version, outbox = keys
        stamp, prior, size, merged, batch, episode, _, capacity, keep = args[numkeys:]
        if (self.values.get(version) != stamp or self.values.get(summary, "") != prior
                or len(self.lists[working]) != size):
            return 0
        if len(self.hashes[outbox]) >= capacity:
            return -1
        self.hashes[outbox][batch] = episode
        self.values.update({summary: merged, version: batch})
        self.lists[working] = self.lists[working][:keep]
        return 1

    async def hlen(self, key):
        return len(self.hashes[key])

    async def hgetall(self, key):
        return dict(self.hashes[key])

    async def hdel(self, key, field):
        self.hashes[key].pop(field, None)


class FakeCollection:
    def __init__(self):
        self.added = []

    def upsert(self, **kwargs):
        self.added.append(kwargs)

    def query(self, **kwargs):
        return {"documents": []}


class FilterCollection:
    def __init__(self):
        self.calls = []

    def query(self, **kwargs):
        self.calls.append(kwargs)
        return {"documents": [["matched"] * 5]}


class FailingCollection:
    def upsert(self, **kwargs):
        raise RuntimeError("chroma unavailable")


class FakeMessages:
    def __init__(self, response="摘要", error=None, started=None, release=None):
        self.response = response
        self.error = error
        self.started = started
        self.release = release
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.started is not None:
            self.started.set()
        if self.release is not None:
            await self.release.wait()
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.response)]
        )


class FakeAnthropic:
    def __init__(self, response="摘要", error=None, started=None, release=None):
        self.messages = FakeMessages(
            response=response,
            error=error,
            started=started,
            release=release,
        )


def make_manager(redis_client=None, episodic=None, client=None):
    manager = MemoryManager.__new__(MemoryManager)
    manager._redis = redis_client or FakeRedis()
    manager._episodic = episodic or FakeCollection()
    manager._profile = FakeCollection()
    manager._client = client or FakeAnthropic()
    manager._model = "test-model"
    manager._episode_target = "fake-test-backend"
    return manager


def test_episodic_search_combines_user_and_conversation_filters():
    collection = FilterCollection()
    manager = MemoryManager.__new__(MemoryManager)
    manager._episodic = collection

    docs = asyncio.run(
        manager._search_episodic("user-1", "conv-1", "query")
    )

    assert docs == ["matched"]
    assert collection.calls[0]["where"] == {
        "$and": [{"user_id": "user-1"}, {"conv_id": "conv-1"}]
    }


def test_compression_keeps_latest_five_in_ascending_order():
    manager = make_manager()

    async def scenario():
        for index in range(15):
            await manager.add_message(
                "user-1", "conv-1", MsgRole.USER, f"m{index}"
            )
        return await manager._get_working_memory("user-1", "conv-1")

    messages = asyncio.run(scenario())

    assert [message.content for message in messages] == [
        "m10",
        "m11",
        "m12",
        "m13",
        "m14",
    ]
    assert manager._redis.values[f"{manager._session_key('user-1', 'conv-1')}:summary"] == "摘要"
    assert len(manager._episodic.added) == 1


def test_concurrent_append_is_not_lost_during_compression():
    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        manager = make_manager(
            client=FakeAnthropic(started=started, release=release)
        )

        for index in range(14):
            await manager.add_message(
                "user-1", "conv-1", MsgRole.USER, f"m{index}"
            )

        compressing = asyncio.create_task(
            manager.add_message("user-1", "conv-1", MsgRole.USER, "m14")
        )
        await started.wait()

        manager.COMPRESS_AT = 100
        await asyncio.wait_for(
            manager.add_message("user-1", "conv-1", MsgRole.USER, "m15"), timeout=1,
        )
        release.set()
        await compressing

        assert manager._episodic.added == []
        return await manager._get_working_memory("user-1", "conv-1")

    messages = asyncio.run(scenario())

    assert [message.content for message in messages] == [f"m{index}" for index in range(16)]


def test_summary_failure_preserves_working_memory():
    manager = make_manager(client=FakeAnthropic(error=RuntimeError("llm down")))

    async def scenario():
        for index in range(15):
            await manager.add_message(
                "user-1", "conv-1", MsgRole.USER, f"m{index}"
            )
        return await manager._get_working_memory("user-1", "conv-1")

    messages = asyncio.run(scenario())

    assert [message.content for message in messages] == [
        f"m{index}" for index in range(15)
    ]
    assert f"{manager._session_key('user-1', 'conv-1')}:summary" not in manager._redis.values
    assert manager._episodic.added == []


def test_empty_summary_preserves_working_memory():
    manager = make_manager(client=FakeAnthropic(response=""))

    async def scenario():
        for index in range(15):
            await manager.add_message(
                "user-1", "conv-1", MsgRole.USER, f"m{index}"
            )
        return await manager._get_working_memory("user-1", "conv-1")

    messages = asyncio.run(scenario())

    assert len(messages) == 15
    assert f"{manager._session_key('user-1', 'conv-1')}:summary" not in manager._redis.values
    assert manager._episodic.added == []


def test_episodic_storage_failure_preserves_pending_episode():
    manager = make_manager(episodic=FailingCollection())
    session = manager._session_key("user-1", "conv-1")

    async def scenario():
        for index in range(15):
            await manager.add_message(
                "user-1", "conv-1", MsgRole.USER, f"m{index}"
            )
        return await manager._get_working_memory("user-1", "conv-1")

    messages = asyncio.run(scenario())
    assert [message.content for message in messages] == [f"m{index}" for index in range(10, 15)]
    assert manager._redis.values[f"{session}:summary"] == "摘要"
    pending, = manager._redis.hashes[f"{session}:outbox"].values()
    assert json.loads(pending)["document"] == "摘要"


def test_recovery_compresses_the_whole_backlog_after_summary_failure():
    manager = make_manager(client=FakeAnthropic(error=RuntimeError("llm down")))
    key = manager._wm_key("user-1", "conv-1")

    async def scenario():
        for index in range(21):
            await manager.add_message(
                "user-1", "conv-1", MsgRole.USER, f"m{index}"
            )

        raw_backlog = list(manager._redis.lists[key])
        window = await manager._get_working_memory("user-1", "conv-1")

        manager._client.messages.error = None
        manager._client.messages.response = "恢复摘要"
        await manager.add_message("user-1", "conv-1", MsgRole.USER, "m21")

        summary_prompts = [
            call["messages"][0]["content"]
            for call in manager._client.messages.calls
            if "总结以下对话" in call["messages"][0]["content"]
        ]
        return (
            raw_backlog,
            window,
            await manager._get_working_memory("user-1", "conv-1"),
            summary_prompts,
            manager._redis.values.get(f"{manager._session_key('user-1', 'conv-1')}:summary"),
            list(manager._episodic.added),
        )

    raw_backlog, window, messages, prompts, summary, episodic = asyncio.run(
        scenario()
    )

    assert len(raw_backlog) == 21
    assert [message.content for message in window] == [
        f"m{index}" for index in range(1, 21)
    ]
    assert [message.content for message in messages] == [
        "m17", "m18", "m19", "m20", "m21"
    ]
    assert len(prompts) > 1
    recovery_prompt = prompts[-1]
    expected_input = "\n".join(f"user: m{index}" for index in range(17))
    assert expected_input in recovery_prompt
    assert summary == "恢复摘要"
    assert len(episodic) == 1


def test_versioned_identity_keeps_components_and_unicode_distinct():
    manager = make_manager()
    identities = [
        ("a:b", "c"), ("a", "b:c"), ("", "c"), ("a", ""),
        ("é", "c"), ("e\u0301", "c"),
    ]
    assert len({manager._wm_key(*pair) for pair in identities}) == len(identities)
    assert manager._wm_key("a:b", "c").startswith("memory:v2:session:")
    first = manager._profile_doc_id("a")
    manager._key_prefix = "a:"
    assert manager._profile_doc_id("") != first


@pytest.mark.parametrize("invalid", [None, 3, "label\0suffix", "\ud800"])
def test_invalid_identity_is_rejected_without_coercion(invalid):
    with pytest.raises((TypeError, ValueError)):
        make_manager()._wm_key(invalid, "conversation")


@pytest.mark.parametrize("raw", [
    '[]', '[{"preferences":[],"entities":{}}]', '{"preferences":[]}',
    '{"preferences":[],"entities":{},"unexpected":[]}',
    '{"preferences":"scalar","entities":{}}',
    '{"preferences":[1],"entities":{}}',
    '{"preferences":[" "],"entities":{}}',
    '{"preferences":[],"entities":{"products":"scalar"}}',
    '{"preferences":[],"entities":{"products":[null]}}',
    '{"preferences":[],"entities":{"products":["ok"],"products":["duplicate"]}}',
    '{"preferences":["\\ud800"],"entities":{}}',
    json.dumps({"preferences": ["a" * 201], "entities": {}}),
    json.dumps({"preferences": ["x"] * 21, "entities": {}}),
    json.dumps({"preferences": [], "entities": {"group": ["x"] * 21}}),
    json.dumps({"preferences": [], "entities": {str(i): [] for i in range(11)}}),
])
def test_profile_rejects_invalid_shape_and_limits(raw):
    from memory.profile_validation import InvalidProfile, parse_profile

    with pytest.raises(InvalidProfile):
        parse_profile(raw)


def test_profile_accepts_existing_preference_and_entity_lists():
    from memory.profile_validation import parse_profile

    expected = {"preferences": ["用中文"], "entities": {"产品": ["earbuds"], "问题类型": []}}
    assert parse_profile(json.dumps(expected)) == expected


def test_profile_keeps_user_lock_until_cancelled_write_finishes():
    from memory.conversation_memory import _StoredProfile

    async def scenario():
        manager = make_manager(client=FakeAnthropic(response='{"preferences":[],"entities":{}}'))
        manager._profile_enabled = True
        manager._profile_locks = WeakValueDictionary()
        manager._uncertain_profile_writes = {}
        entered = asyncio.Event()
        release = asyncio.Event()
        reads = []
        stored = None

        async def read_profile(user_id):
            reads.append(stored)
            return stored

        async def write_profile(user_id, conv_id, document):
            nonlocal stored
            if conv_id == "first":
                entered.set()
                await release.wait()
            stored = _StoredProfile(json.loads(document), conv_id)

        manager._read_profile = read_profile
        manager._write_profile = write_profile
        for conv_id in ("first", "second"):
            await manager.add_message("user", conv_id, MsgRole.USER, "synthetic")
        first = asyncio.create_task(manager.update_profile("user", "first"))
        await asyncio.wait_for(entered.wait(), timeout=1)
        first.cancel()
        second = asyncio.create_task(manager.update_profile("user", "second"))
        try:
            await asyncio.sleep(0)
            assert reads == [None]
            assert not first.done()
        finally:
            release.set()
            results = await asyncio.gather(first, second, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)
        assert results[1] is None
        assert reads[1].write_id == "first"
        assert stored.write_id == "second"
        assert not any(lock.locked() for lock in manager._profile_locks.values())

    asyncio.run(scenario())


def test_profile_serialization_uses_the_same_byte_limit_as_reading():
    from memory.profile_validation import MAX_PROFILE_BYTES, parse_profile, serialize_profile

    profile = {
        "preferences": ["中😀é\"\\\n"] + ["a" * 200] * 19,
        "entities": {f"group{i}": ["b" * 200] * 20 for i in range(3)},
    }
    profile["entities"]["extra"] = ["x", "x", "x"]
    size = len(serialize_profile(profile).encode())
    remaining = MAX_PROFILE_BYTES - size
    for index in range(3):
        added = min(remaining, 199)
        profile["entities"]["extra"][index] += "x" * added
        remaining -= added
    assert remaining == 0
    encoded = serialize_profile(profile)
    assert len(encoded.encode()) == MAX_PROFILE_BYTES
    assert parse_profile(encoded) == profile


@pytest.mark.parametrize("tokens", [768, 1024])
def test_memory_preserves_snapshot_when_summary_budget_stops(tokens):
    from evaluation.retail_budget import BudgetStopExceeded

    async def scenario():
        manager = make_manager()
        user, conv = "user", "session"
        key = manager._session_key(user, conv)
        if tokens == 1024:
            manager._redis.values[f"{key}:summary"] = "old summary"
        regular = manager._client.messages.create

        async def stop(**kwargs):
            if kwargs["max_tokens"] == tokens:
                raise BudgetStopExceeded("synthetic")
            return await regular(**kwargs)

        manager._client.messages.create = stop
        for i in range(14):
            await manager.add_message(user, conv, MsgRole.USER, f"note {i}")
        with pytest.raises(BudgetStopExceeded):
            await manager.add_message(user, conv, MsgRole.USER, "latest")
        assert len(manager._redis.lists[f"{key}:wm"]) == 15
        assert manager._episodic.added == []

    asyncio.run(scenario())
