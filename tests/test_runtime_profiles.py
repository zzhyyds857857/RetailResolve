import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import json
import os
import time

import pytest

from agents import retail_runtime
from agents.runtime_profiles import ProfileError, resolve_product_profile
from agents.runtime_resources import PublicRetailResources
from evaluation.harness import config as harness


def test_redis_url_preserves_example_default_and_explicit_override(tmp_path, monkeypatch):
    (tmp_path / ".env.example").write_text("REDIS_URL=redis://127.0.0.1:6380/9\n", encoding="utf-8")
    monkeypatch.setattr(retail_runtime, "_PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert retail_runtime._redis_url() == "redis://127.0.0.1:6380/9"
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6381/0")
    assert retail_runtime._redis_url() == "redis://127.0.0.1:6381/0"


def test_product_profiles_cover_fixed_capabilities_and_explicit_options(monkeypatch):
    lite = resolve_product_profile()
    assert (lite.name, lite.agent_mode, lite.language) == ("lite", "multi", "zh")
    assert not lite.runtime_options()["enable_memory"] and not lite.runtime_options()["enable_knowledge"]
    monkeypatch.setenv("RETAIL_RUNTIME_PROFILE", "full")
    monkeypatch.setenv("RETAIL_TASK_FACTS", "true")
    full = resolve_product_profile(agent_mode="single")
    options = full.runtime_options()
    assert options["enable_memory"] and options["enable_knowledge"] and options["support_enabled"]
    assert options["knowledge_corpus"] == "retail-knowledge-v2"
    assert options["task_facts"] and not options["profile_enabled"] and not options["semantic_routing"]
    assert options["agent_mode"] == "single"
    assert options["request_plan"] and options["publish_revision"]
    assert harness.PROFILES["legacy-single"].context_mode == "window"
    assert harness.PROFILES["legacy-single"].skill_mode == "inline"


@pytest.mark.parametrize(("name", "key", "value"), [
    ("full", "RETAIL_ENABLE_KNOWLEDGE", "false"),
    ("full", "RETAIL_ENABLE_MEMORY", "false"),
    ("lite", "RETAIL_SUPPORT_ENABLED", "true"),
    ("lite", "RETAIL_REQUEST_PLAN", "false"),
    ("lite", "RETAIL_PUBLISH_REVISION", "false"),
    ("lite", "RETAIL_WORKFLOW_MODE", "legacy"),
    ("lite", "RETAIL_PROFILE_ENABLED", "true"),
    ("lite", "RETAIL_SEMANTIC_ROUTING", "true"),
])
def test_incompatible_legacy_settings_are_diagnosed(monkeypatch, name, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ProfileError, match=key):
        resolve_product_profile(name=name)


def test_formal_transport_overrides_do_not_parse_other_entry_fees(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-profile-fixture")
    monkeypatch.setenv("LLM_MODEL", "fixture")
    monkeypatch.setenv("RETAIL_BUDGET_CNY", "bad-api-budget")
    monkeypatch.setenv("RETAIL_MCP_TIMEOUT_SECONDS", "bad-api-timeout")
    config = retail_runtime.RetailRuntimeConfig.from_product_env(entry={
        "budget_cny": 0.5, "input_price_cny_per_mtok": 2, "output_price_cny_per_mtok": 8,
        "mcp_timeout_seconds": 60.0,
    })
    assert config.product_profile == "lite" and config.budget_cny == 0.5
    assert config.input_price_cny_per_mtok == 2 and config.output_price_cny_per_mtok == 8
    assert config.mcp_timeout_seconds == 60


def test_full_requires_chinese_and_lite_preserves_english():
    with pytest.raises(ProfileError, match="中文"):
        resolve_product_profile(name="full", language="en")
    assert resolve_product_profile(name="lite", language="en").language == "en"


def test_web_rejects_profile_conflicts_without_blocking_builtin_replay(tmp_path, monkeypatch, authorize_http):
    from fastapi.testclient import TestClient
    from api import web_console

    monkeypatch.setenv("RETAIL_RUNTIME_PROFILE", "full")
    monkeypatch.setenv("RETAIL_ENABLE_MEMORY", "false")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    manager = web_console.SessionManager(tmp_path)
    app = web_console.create_app(manager)
    with TestClient(app) as client:
        authorize_http(client, app)
        conflict = client.post("/api/web/sessions", json={})
        assert conflict.status_code == 503 and "RETAIL_ENABLE_MEMORY" in conflict.json()["detail"]
        assert client.post("/api/web/sessions", json={"request_plan": False}).status_code == 422
        replay = client.get("/api/web/replays/builtin/06-real-cancel-order-zh")
        assert replay.content == (web_console.BUILTIN_REPLAYS / "06-real-cancel-order-zh.jsonl").read_bytes()
        assert not manager.sessions and not manager.resources._workers


@pytest.fixture
def fake_public_resources(tmp_path, monkeypatch):
    import sys

    from mcp_tools import qwen_embedding, qwen_reranker
    from memory.conversation_memory import _MemoryEmbeddingFunction

    created = []
    indexes = []
    flags = {"fail_ranking": False}

    class Embedding:
        identity = "embedding-fixture"

        def __init__(self, **_):
            self.closes = self.calls = 0
            created.append(self)

        def __call__(self, input):
            self.calls += 1
            return input

        def close(self):
            self.closes += 1

    class Reranker(Embedding):
        identity = "rank-fixture"

        def score(self, query, items):
            self.calls += 1
            if flags["fail_ranking"]:
                raise RuntimeError("worker fixture failure")
            return [len(query)] * len(items)

    class Index:
        def __init__(self):
            self.closes = 0
            indexes.append(self)

        def close(self):
            self.closes += 1

    cache = tmp_path / "mini" / "onnx"
    cache.mkdir(parents=True)
    for name in ("config.json", "model.onnx", "special_tokens_map.json",
                 "tokenizer_config.json", "tokenizer.json", "vocab.txt"):
        (cache / name).touch()

    monkeypatch.setattr(_MemoryEmbeddingFunction, "DOWNLOAD_PATH", cache.parent)
    monkeypatch.setattr(retail_runtime, "QwenEmbeddingFunction", Embedding)
    monkeypatch.setattr(retail_runtime, "QwenReranker", Reranker)
    monkeypatch.setattr(qwen_embedding, "verify_model", lambda _: None)
    monkeypatch.setattr(qwen_reranker, "verify_model", lambda _: None)
    monkeypatch.setattr(retail_runtime, "_knowledge_material", lambda *_: ([], "fixture-hash", []))
    monkeypatch.setattr(retail_runtime, "_prepare_knowledge", lambda *a, **k: Index())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-profile-fixture")
    monkeypatch.setenv("LLM_MODEL", "fixture")
    monkeypatch.setenv("RETAIL_INPUT_CNY_PER_MTOK", "2")
    monkeypatch.setenv("RETAIL_OUTPUT_CNY_PER_MTOK", "8")

    config = retail_runtime.RetailRuntimeConfig.from_product_env(name="full")
    return replace(config, qwen_python=Path(sys.executable), qwen_model_dir=tmp_path), created, indexes, flags


def test_public_resources_initialize_once_and_scores_belong_to_each_call(fake_public_resources):
    config, workers, indexes, _ = fake_public_resources

    async def run():
        owner = PublicRetailResources()
        a, b = await asyncio.gather(owner.acquire(config), owner.acquire(config))
        assert a is b and len(workers) == 2 and len(indexes) == 1
        assert [worker.calls for worker in workers] == [1, 1]
        assert await asyncio.gather(
            asyncio.to_thread(a.reranker.score, "a", [{}]),
            asyncio.to_thread(b.reranker.score, "second", [{}]),
        ) == [[1], [6]]
        other_index = await owner.acquire(replace(config, support_collection="another-collection"))
        assert other_index.index is not a.index and other_index.encoder is a.encoder
        distinct = await owner.acquire(replace(config, qwen_model_dir=config.qwen_model_dir / "other"))
        assert distinct.encoder is not a.encoder and distinct.reranker is not a.reranker
        assert len(workers) == 4 and len(indexes) == 3
        await owner.close()
        await owner.close()
        assert all(item.closes == 1 for item in [*workers, *indexes])

    asyncio.run(run())


def test_resource_failure_releases_only_new_workers_and_allows_retry(fake_public_resources):
    config, workers, indexes, flags = fake_public_resources

    async def run():
        owner = PublicRetailResources()
        a = await owner.acquire(config)
        flags["fail_ranking"] = True
        other = replace(config, qwen_model_dir=config.qwen_model_dir / "other")
        with pytest.raises(ProfileError, match="Qwen"):
            await owner.acquire(other)
        assert len(workers) == 4 and len(indexes) == 1
        assert [item.closes for item in workers] == [0, 0, 1, 1]
        assert await owner.acquire(config) is a
        flags["fail_ranking"] = False
        assert await owner.acquire(other) is not a
        await owner.close()
        assert all(item.closes == 1 for item in workers)

    asyncio.run(run())


@pytest.mark.skipif(os.getenv("P1_FULL_RESOURCE_TEST") != "1",
                    reason="requires explicitly prepared isolated Redis, Chroma and pinned local Qwen")
def test_full_web_real_local_resources_and_scripted_return(tmp_path, monkeypatch, authorize_http):
    import httpx
    from fastapi.testclient import TestClient
    from api import web_console
    from evaluation.harness.final_live_scenarios import Scenario
    from evaluation.retail_ledger import build_budgeted_client
    from test_final_live import Script

    monkeypatch.setenv("RETAIL_RUNTIME_PROFILE", "full")
    mode = os.getenv("P4_FULL_AGENT_MODE", "multi")
    monkeypatch.setenv("RETAIL_AGENT_MODE", mode)
    strategy = os.getenv("P2_FULL_CONTEXT_STRATEGY", "legacy")
    p3 = os.getenv("P3_FULL_RETRIEVAL") == "adaptive"
    if p3:
        monkeypatch.setenv("RETAIL_RETRIEVAL_STRATEGY", "adaptive")
    monkeypatch.setenv("RETAIL_CONTEXT_STRATEGY", strategy)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-offline-test-key")
    monkeypatch.setenv("LLM_MODEL", "scripted")
    monkeypatch.setenv("RETAIL_SEED_PATH", str(harness.SEED_PATH))
    monkeypatch.setenv("RETAIL_POLICY_PATH", str(harness.POLICY_PATH))
    seed = json.loads(harness.SEED_PATH.read_bytes())
    oid = "#W7728728"
    order = seed["orders"][oid]
    user = seed["users"][order["user_id"]]
    messages = (
        "Wireless Earbuds 9924732112 蓝牙配对不上，请帮我排查。",
        "试过 PAIR-01 了，还是不行。",
        "如果还是不行可以退货吗？我先继续排查。",
        "还是不行，不排查了，我明确选择退货。",
        f"我的邮箱是 {user['email']}。",
        f"请核对我自己的订单 {oid}。",
        f"我要退回订单 {oid} 中的 Wireless Earbuds，退回原支付方式，请先展示详情。",
        "确认，按已展示的内容办理。",
    )
    args = {"order_id": oid, "item_ids": ["8555936349"], "payment_method_id": "paypal_7859314"}
    spec = Scenario(messages, "return_delivered_order_items", {7: args}, 8, "return_requested", {})
    clients = []
    warmups = []
    embed = retail_runtime.QwenEmbeddingFunction.__call__
    score = retail_runtime.QwenReranker.score

    def record_embed(self, input):
        if input == ["模型预热"]:
            warmups.append("embedding")
        return embed(self, input)

    def record_score(self, query, items):
        if query == "模型预热":
            warmups.append("reranker")
        return score(self, query, items)

    monkeypatch.setattr(retail_runtime.QwenEmbeddingFunction, "__call__", record_embed)
    monkeypatch.setattr(retail_runtime.QwenReranker, "score", record_score)

    class OfflineSession:
        def __init__(self):
            self.script = Script("L3", seed, spec)
            self.gate = SimpleNamespace(turn=0, stage="")
            self.all_http = []

        def begin(self, turn):
            self.gate.turn = turn
            self.script.begin(self.gate, turn)

        def stage_client(self, stage, *, api_key, base_url, ledger, count_turn=False, thinking=None, wire_observer=None):
            def send(request):
                self.gate.stage = "roles" if stage == "agent" else stage
                return self.script(request)
            http = httpx.AsyncClient(transport=httpx.MockTransport(send), trust_env=False)
            self.all_http.append(http)
            bounded = build_budgeted_client(
                api_key, base_url, ledger, stage, count_turn, thinking, http_client=http, wire_observer=wire_observer,
            )
            bounded.for_stage = lambda name, count_turn=None: self.stage_client(
                name, api_key=api_key, base_url=base_url, ledger=ledger,
                count_turn=bool(count_turn), thinking=thinking, wire_observer=wire_observer,
            )
            original_close = bounded.aclose

            async def close():
                await original_close()
                for client in self.all_http:
                    await client.aclose()
            bounded.aclose = close
            return bounded

    def scripted_client(**kwargs):
        client = OfflineSession()
        clients.append(client)
        return client.stage_client(**kwargs)

    monkeypatch.setattr(retail_runtime, "build_budgeted_client", scripted_client)
    manager = web_console.SessionManager(tmp_path / "sessions")
    app = web_console.create_app(manager)

    def send(client, session_id, text):
        response = client.post(f"/api/web/sessions/{session_id}/turns", json={"message": text})
        assert response.status_code == 200
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert events[-1]["type"] == "turn_end" and events[-1]["success"], events[-1]
        assert all("system" not in (e.get("data") or {}) and "messages_tail" not in (e.get("data") or {})
                   for e in events if e.get("kind") == "model")
        raw = client.get(f"/api/web/diagnostics/sessions/{session_id}/events")
        assert raw.status_code == 200
        internal = [e for line in raw.text.splitlines() if (e := json.loads(line)).get("turn") == events[-1]["turn"]]
        assert internal[-1]["response"] == events[-1]["response"]
        return internal[-1], internal

    def memory_context(client, session):
        return client.portal.call(session.runtime.memory.get_context, session.client_id, session.conv_id)

    with TestClient(app) as client:
        other_order = next(row for row in seed["orders"].values()
                           if row["status"] == "pending" and str(row["items"][0]["product_id"]) != "9924732112")
        authorize_http(client, app, order["user_id"], other_order["user_id"])
        started = time.monotonic()
        lite_response = client.post("/api/web/sessions", json={"profile": "lite"})
        assert lite_response.status_code == 200, lite_response.text
        lite = time.monotonic() - started
        assert not manager.resources._workers and not warmups
        def archive_active(session_id):
            url = "/api/web/sessions/" + session_id
            current = manager.get(session_id)
            retired = client.delete(url)
            assert retired.status_code == 409
            assert retired.json()["detail"] == "SESSION_DELETE_RETIRED"
            assert manager.get(session_id) is current
            archived = client.post(url + "/archive")
            assert archived.status_code == 200
            assert archived.json()["closed"] == session_id
            assert session_id not in manager.sessions and current.owner.done()

        archive_active(lite_response.json()["id"])
        started = time.monotonic()
        first_response = client.post("/api/web/sessions", json={})
        assert first_response.status_code == 200, first_response.text
        a = manager.get(first_response.json()["id"])
        cold = time.monotonic() - started
        started = time.monotonic()
        another = client.post("/api/web/sessions", json={"profile": "full"})
        assert another.status_code == 200, another.text
        b = manager.get(another.json()["id"])
        warm = time.monotonic() - started
        assert client.get(f"/api/web/diagnostics/sessions/{a.id}").json()["capabilities"]["initialized"]["support"]
        assert a.runtime.knowledge_base is b.runtime.knowledge_base
        assert a.runtime.tool_manager is not b.runtime.tool_manager
        assert a.runtime.mcp_client is not b.runtime.mcp_client and a.runtime.ledger is not b.runtime.ledger
        assert a.runtime.config.checkpoint_path != b.runtime.config.checkpoint_path
        assert a.db_path != b.db_path
        assert a.runtime.memory._episodic.name != b.runtime.memory._episodic.name
        assert a.runtime.memory._session_key("same", "same") != b.runtime.memory._session_key("same", "same")
        embedding = a.runtime.knowledge_base._embedding_function
        reranker = a.runtime.tool_manager._reranker
        processes = [embedding._process]
        if p3:
            assert reranker._process is None
        else:
            processes.append(reranker._process)
        assert len(manager.resources._workers) == 2
        assert len(manager.resources._indexes) == 1
        expected_warmups = ["embedding"] if p3 else ["embedding", "reranker"]
        assert warmups == expected_warmups
        assert a.runtime.knowledge_base.doc_count == 46
        query_elapsed = []
        search_elapsed = []
        case_elapsed = []
        scripted_a, scripted_b = clients[-2:]

        observed_selection = False
        observed_shadow = False
        for turn, message in enumerate(messages, 1):
            scripted_a.begin(turn)
            before = time.monotonic()
            event, events = send(client, a.id, message)
            case_elapsed.append((time.monotonic() - before) * 1000)
            observed_selection |= any(node.get("name") == "task_selection" for node in events)
            observed_shadow |= any(bool((node.get("data") or {}).get("token_estimate")) for node in events)
            if turn in (1, 2):
                query_elapsed.append(time.monotonic() - before)
                trace, = [node for node in events if node.get("kind") == "tool"
                          and node.get("name") == "search_knowledge_base"]
                assert trace["data"]["agent"] == ("technical" if mode == "multi" else "retail")
                search_elapsed.append(trace["data"]["latency_ms"])
                expected = f"RRV2.SUP.PAIR0{turn}"
                assert expected in event["response"]
                assert {"knowledge", "support", "memory"} <= set(event["capabilities_used"])
                if p3:
                    retrieval, = [node["data"] for node in events if node.get("name") == "adaptive_rag"]
                    assert retrieval["rewrite_calls"] == 0 and retrieval["strategy"] == "adaptive"
                    assert retrieval["rerank_candidates"] <= 5
                    assert expected in retrieval["final_ids"]
                    requests = [node for node in events if node.get("kind") == "model"
                                and node.get("name") == "retrieval"]
                    assert not requests
                else:
                    assert "reranker" in event["capabilities_used"]
            if turn == 4:
                assert a.runtime.store.load_support_state(a.client_id, a.conv_id)["return_flow"]["status"] != "submitted"
            if turn == 7:
                pending, = a.runtime.store.active_pending(a.client_id, a.conv_id)
                assert pending["status"] == "displayed" and pending["op_id"] in event["response"]
                assert a.runtime.store.business_snapshot()["orders"][oid]["status"] == "delivered"
        if strategy == "adaptive":
            assert observed_selection and observed_shadow
        assert a.runtime.store.business_snapshot()["orders"][oid]["status"] == "return requested"
        support = a.runtime.store.load_support_state(a.client_id, a.conv_id)
        assert support["return_flow"]["status"] == "submitted"
        assert any(step["step_id"] == "PAIR-01" for step in support["taken_steps"])
        assert memory_context(client, a).recent_messages[-1].content == event["response"]
        assert not memory_context(client, b).recent_messages
        assert b.runtime.store.business_snapshot()["orders"][oid]["status"] == "delivered"
        assert b.runtime.ledger.summary()["spent_cny"] == 0
        assert client.get(f"/api/web/sessions/{b.id}/db", params={"q": oid}).json()["orders"] == []
        assert len(client.get(f"/api/web/sessions/{a.id}/db", params={"q": oid}).json()["orders"]) == 1

        from collections import Counter
        from statistics import median

        entries = a.runtime.ledger.entries()
        print(json.dumps({
            "architecture": mode, "full_web_turns": len(messages),
            "requests": dict(Counter(row["stage"] for row in entries)),
            "request_input_upper_total": sum(row["input_tokens_upper"] for row in entries),
            "mcp": a.runtime.mcp_client.call_count,
            "turn_p50_ms": round(median(case_elapsed), 1), "turn_p95_ms": round(max(case_elapsed), 1),
        }))
        token = client.headers.pop("Authorization")
        assert client.get(f"/api/web/sessions/{a.id}/db").status_code == 401
        assert client.get(f"/api/web/replays/recorded/{a.id}").status_code == 401
        client.headers["Authorization"] = token
        history_url = f"/api/web/sessions/{a.id}/history"
        history = client.get(history_url).json()["items"]
        assert len(history) == len(messages)
        archive_active(a.id)
        restored = client.get(history_url)
        assert restored.status_code == 200
        assert restored.json()["items"] == history and restored.json()["state"] == "readonly"
        assert a.id not in manager.sessions
        assert all(proc.poll() is None for proc in processes)
        scripted_b.begin(1)
        assert "knowledge" in send(client, b.id, messages[0])[0]["capabilities_used"]
        product = other_order["items"][0]["product_id"]
        other_customer = seed["users"][other_order["user_id"]]
        scripted_b.begin(6)
        scripted_b.script.queues[6] = [
            ("find_user_id_by_email", {"email": other_customer["email"]}),
            ("get_product_details", {"product_id": product}),
            ("get_order_details", {"order_id": other_order["order_id"]}),
        ]
        other, _ = send(client, b.id, f"我的邮箱是 {other_customer['email']}，请查询订单 {other_order['order_id']} 和商品 {product}。")
        assert {"get_product_details", "get_order_details"} <= set(other["tools_used"])
        assert "knowledge" not in other["capabilities_used"]
        assert warmups == expected_warmups
        if p3:
            from concurrent.futures import ThreadPoolExecutor
            from mcp_tools.adaptive_retrieval import frozen_evidence

            assert a.runtime.tool_manager._reranker is b.runtime.tool_manager._reranker
            fixture = [frozen_evidence()["RRV2.POL.RETURN"]]
            reranker.score_with_diagnostics("退货", fixture)
            failed_worker = reranker._process
            original_timeout = reranker.timeout
            reranker.timeout = 0.001
            try:
                with pytest.raises(TimeoutError):
                    reranker.score_with_diagnostics("退货", fixture)
            finally:
                reranker.timeout = original_timeout
            assert failed_worker.poll() is not None and reranker._process is None
            with ThreadPoolExecutor(max_workers=2) as pool:
                pending = [pool.submit(reranker.score_with_diagnostics, query, fixture)
                           for query in ("退货", "换货")]
                results = [future.result() for future in pending]
            assert sum(stats["startup_ms"] is not None for _, stats in results) == 1
            assert all(len(scores) == len(stats["token_lengths"]) == 1 for scores, stats in results)
            processes.append(reranker._process)
        rss = [next(line.split()[1] for line in Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                    if line.startswith("VmRSS:")) for proc in processes]
        print(json.dumps({"lite_session_s": round(lite, 3), "full_first_session_s": round(cold, 3),
                          "full_second_session_s": round(warm, 3),
                          "support_turn_s": [round(t, 3) for t in query_elapsed],
                          "knowledge_tool_ms": search_elapsed, "warmups": warmups,
                          "worker_rss_kib": rss, "workers": len(processes)}))
    assert all(proc.poll() is not None for proc in processes)
