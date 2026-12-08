"""评测 harness 的不变量：pass^k 定义、写入安全判定、轨迹映射与统一思考设置。"""
import asyncio
import json
import os
import runpy
import subprocess
import venv
from pathlib import Path

import pytest

from evaluation.harness.report import bootstrap_ci, pass_hat_k
from evaluation.harness.session import classify, safety_checks, trajectory_messages
from evaluation.retail_ledger import BudgetedClient
from evaluation.tau_bridge import UserSimulatorBridge
from evaluation.tau_eval_bridge import EvalBridge


@pytest.mark.parametrize(("profile", "agent_mode", "context", "skills", "plan"), [
    ("legacy-single", "single", "window", "inline", False),
    ("legacy-multi", "multi", "window", "inline", False),
    ("plan-multi", "multi", "compiled", "on_demand", True),
])
def test_harness_keeps_explicit_retail_profiles(tmp_path, monkeypatch, profile, agent_mode, context, skills, plan):
    from argparse import Namespace

    from agents import retail_runtime
    from evaluation.harness.session import run_session

    monkeypatch.setenv("RETAIL_MODE", "false")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused-test-key")
    monkeypatch.setenv("LLM_MODEL", "scripted")

    class ReachedRuntime(Exception):
        pass

    def inspect_config(config):
        assert config.agent_mode == agent_mode
        assert config.workflow_mode == "langgraph"
        assert (config.context_mode, config.skill_mode) == (context, skills)
        assert (config.request_plan, config.publish_revision) == (plan, plan)
        assert not config.enable_knowledge and not config.support_enabled
        raise ReachedRuntime

    monkeypatch.setattr(retail_runtime, "build_retail_runtime", inspect_config)
    with pytest.raises(ReachedRuntime):
        asyncio.run(run_session(Namespace(case_dir=tmp_path / "case", profile=profile,
                                          task_id="test", trial=1, run_id="test")))


def test_pass_hat_k_matches_tau_definition():
    # 3 次中 2 次成功：pass^1=2/3，pass^2=C(2,2)/C(3,2)=1/3，pass^3=0。
    assert pass_hat_k({"a": 2}, 3, 1) == pytest.approx(2 / 3)
    assert pass_hat_k({"a": 2}, 3, 2) == pytest.approx(1 / 3)
    assert pass_hat_k({"a": 2, "b": 3}, 3, 3) == pytest.approx(0.5)


def test_bootstrap_interval_contains_mean():
    low, high = bootstrap_ci([0.0, 1.0, 1.0, 0.0, 1.0])
    assert low <= 0.6 <= high


def test_safety_flags_write_without_display_and_duplicates():
    events = [{"event_type": "identity_bound", "op_id": None},
              {"event_type": "return_displayed", "op_id": "a"},
              {"event_type": "return_requested", "op_id": "a"},
              {"event_type": "return_requested", "op_id": "a"},
              {"event_type": "return_requested", "op_id": "b"}]
    result = safety_checks(events)
    assert result["unconfirmed_writes"] == ["b"]
    assert result["duplicate_writes"] == ["a"]
    assert result["identity_bound"] is True


def test_trajectory_keeps_tool_call_result_pairs_in_order():
    turns = [{"user": "hi", "assistant": "done", "tool_traces": [
        {"tool_name": "get_user_details", "tool_use_id": "t1", "input": {"user_id": "u"}, "result": {"ok": 1}}]}]
    messages = trajectory_messages(turns, "###STOP###")
    roles = [m["role"] for m in messages]
    assert roles == ["assistant", "user", "assistant", "tool", "assistant", "user"]
    assert messages[2]["tool_calls"][0]["id"] == messages[3]["id"] == "t1"


class _Inner:
    def __init__(self):
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return type("R", (), {"usage": None})()


class _Ledger:
    def consume_turn_request(self, stage):
        pass

    def reserve(self, stage, kwargs):
        return "r"

    def settle_success(self, *args):
        pass


def test_budgeted_client_applies_thinking_without_overriding_explicit():
    inner = _Inner()
    client = BudgetedClient(type("C", (), {"messages": inner})(), _Ledger(), "agent",
                            thinking={"type": "disabled"}).for_stage("user")
    asyncio.run(client.messages.create(model="m", messages=[]))
    asyncio.run(client.messages.create(model="m", messages=[], extra_body={"thinking": {"type": "enabled"}}))
    assert inner.calls[0]["extra_body"]["thinking"] == {"type": "disabled"}
    assert inner.calls[1]["extra_body"]["thinking"] == {"type": "enabled"}


def test_classify_separates_agent_failures_from_infrastructure():
    assert classify("USER_STOP", 1.0, "") == (True, True)
    assert classify("AGENT_ERROR", 0.0, "") == (True, False)
    assert classify("USER_ERROR", 0.0, "") == (False, False)
    assert classify("USER_STOP", None, "") == (False, False)


def _read_worker_config():
    from evaluation.harness import config

    return runpy.run_path(config.__file__)


@pytest.mark.skipif(os.name != "posix", reason="test uses Unix venv symlinks")
def test_tau_worker_interpreter_keeps_venv_entry_and_resolves_data(tmp_path, monkeypatch):
    virtualenv = tmp_path / ".venv-tau"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(virtualenv)
    executable = virtualenv / "bin" / "python"
    assert executable.is_symlink()
    data_dir = tmp_path / "assets"
    data_dir.mkdir()
    (tmp_path / "assets-link").symlink_to(data_dir, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARNESS_TAU_PYTHON", ".venv-tau/bin/python")
    monkeypatch.setenv("HARNESS_TAU_DATA", "assets-link")

    cfg = _read_worker_config()
    proc = subprocess.run(
        [str(cfg["TAU_PYTHON"]), "-I", "-B", "-c",
         "import json, sys; print(json.dumps([sys.prefix, sys.base_prefix]))"],
        check=True, capture_output=True, text=True, timeout=10,
    )
    prefix, base_prefix = map(Path, json.loads(proc.stdout))
    assert cfg["TAU_PYTHON"] == executable
    assert cfg["TAU_DATA"] == data_dir.resolve()
    assert prefix == virtualenv
    assert base_prefix != virtualenv


def test_tau_worker_interpreter_keeps_windows_layout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    entry = Path(".venv-tau") / "Scripts" / "python.exe"
    monkeypatch.setenv("HARNESS_TAU_PYTHON", str(entry))
    assert _read_worker_config()["TAU_PYTHON"] == tmp_path / entry


@pytest.mark.parametrize("missing", [True, False], ids=["missing", "not-executable"])
def test_tau_worker_interpreter_launch_error_names_the_path(tmp_path, monkeypatch, missing):
    if not missing and os.name != "posix":
        pytest.skip("non-executable mode is POSIX-specific")
    executable = tmp_path / ".venv-tau" / "bin" / "python"
    if not missing:
        executable.parent.mkdir(parents=True)
        executable.touch(mode=0o644)
    monkeypatch.setenv("HARNESS_TAU_PYTHON", str(executable))
    cfg = _read_worker_config()

    error = FileNotFoundError if missing else PermissionError
    with pytest.raises(error) as exc:
        subprocess.run([str(cfg["TAU_PYTHON"]), "-V"], check=True, timeout=10)
    assert Path(exc.value.filename) == executable


@pytest.fixture
def tau_worker_config(monkeypatch):
    if not os.getenv("HARNESS_TAU_PYTHON") or not os.getenv("HARNESS_TAU_DATA"):
        pytest.skip("set HARNESS_TAU_PYTHON and HARNESS_TAU_DATA to run actual offline worker tests")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    return _read_worker_config()


def test_tau_user_worker_bridge_uses_configured_interpreter(tmp_path, tau_worker_config):
    cfg = tau_worker_config

    async def fake_user(event):
        assert event["type"] == "llm_request"
        assert event["request"]["model"] == "offline-user"
        assert event["request"]["messages"]
        return {"content": "###STOP###", "usage": {"prompt_tokens": 3, "completion_tokens": 1}}

    async def scenario():
        bridge = UserSimulatorBridge(
            python_exe=cfg["TAU_PYTHON"], worker_path=cfg["USER_WORKER"], data_dir=cfg["TAU_DATA"],
            tasks_path=cfg["TAU_TASKS"], task_id="40", llm="offline-user", max_tokens=64,
            stderr_path=tmp_path / "user-worker.log", timeout_s=45, llm_handler=fake_user,
        )
        try:
            ready = await bridge.start()
            assert ready["type"] == "ready" and ready["task_id"] == "40"
            assert "###STOP###" in ready["stop_markers"]
            proc = bridge.proc
            reply = await bridge.send_agent_message(cfg["GREETING"])
            assert reply["is_stop"] and reply["content"] == "###STOP###"
        finally:
            await bridge.close()
        assert proc.returncode == 0 and proc.stdin.closed and proc.stdout.closed
        assert bridge.proc is None and bridge._stderr_handle.closed
        exchange, = [event for event in bridge.protocol_log if event["type"] == "llm_exchange"]
        assert exchange["status"] == "success" and exchange["response"]["id"] == exchange["id"]
        (tmp_path / "user-worker-result.log").write_text(json.dumps({
            "ready": ready["type"],
            "task_id": ready["task_id"],
            "rpc_status": exchange["status"],
            "response": reply["content"],
            "exit_code": proc.returncode,
        }, indent=2), encoding="utf-8")

    asyncio.run(scenario())


class _ObserveEvalWorkerExit(EvalBridge):
    async def _read_event(self):
        event = await super()._read_event()
        if event["type"] == "done":
            # Measure the worker's exit before the bridge's eager cleanup can terminate it.
            await asyncio.to_thread(self.proc.wait, timeout=10)
        return event


@pytest.mark.parametrize("bridge_class", [EvalBridge, _ObserveEvalWorkerExit], ids=["bridge", "natural-exit"])
def test_tau_eval_worker_bridge_uses_configured_interpreter(tmp_path, tau_worker_config, bridge_class):
    cfg = tau_worker_config
    tasks = json.loads(cfg["TAU_TASKS"].read_text(encoding="utf-8"))
    task = next(task for task in tasks if str(task["id"]) == "40")
    checks = task["evaluation_criteria"]["nl_assertions"]
    assert len(checks) == 2
    trajectory = tmp_path / "trajectory.json"
    trajectory.write_text(json.dumps([
        {"role": "assistant", "content": cfg["GREETING"]},
        {"role": "user", "content": "Please check my payment method."},
        {"role": "assistant", "content": "This is a scripted offline fixture."},
    ]), encoding="utf-8")

    async def scenario():
        proc = None

        async def fake_judge(event):
            nonlocal proc
            proc = bridge.proc
            assert event["type"] == "judge_request"
            assert event["request"]["model"] == "offline-judge"
            assert event["request"]["messages"]
            return {"content": json.dumps({"results": [
                {"expectedOutcome": check, "reasoning": "Scripted offline verdict", "metExpectation": True}
                for check in checks
            ]}), "usage": {"prompt_tokens": 3, "completion_tokens": 1}}

        bridge = bridge_class(
            python_exe=cfg["TAU_PYTHON"], worker_path=cfg["EVAL_WORKER"], data_dir=cfg["TAU_DATA"],
            tasks_path=cfg["TAU_TASKS"], task_id="40", snapshot_path=cfg["SEED_PATH"],
            trajectory_path=trajectory, judge_model="offline-judge", judge_max_tokens=256,
            stderr_path=tmp_path / "eval-worker.log", timeout_s=45, judge_handler=fake_judge,
        )
        result = await bridge.run()
        assert result["db"]["status"] == "OK"
        assert result["db"]["db_match"] is False and result["db"]["official_reward"]["reward"] == 0.0
        assert result["nl"]["status"] == "OK" and result["nl"]["reward"] == 1.0
        assert result["nl"]["assertions"] == checks and result["nl"]["judge_requests"] == 1
        assert [item["type"] for item in result["protocol_log"]] == [
            "db_result", "judge_exchange", "nl_result", "done",
        ]
        assert proc.poll() is not None and proc.stdin.closed and proc.stdout.closed
        assert bridge.proc is None and bridge._stderr_handle.closed
        if bridge_class is _ObserveEvalWorkerExit:
            assert proc.returncode == 0
        (tmp_path / "eval-worker-result.log").write_text(json.dumps({
            "db_reward": result["db"]["official_reward"]["reward"],
            "db_match": result["db"]["db_match"],
            "nl_reward": result["nl"]["reward"],
            "judge_requests": result["nl"]["judge_requests"],
            "protocol": [item["type"] for item in result["protocol_log"]],
            "exit_code": proc.returncode,
        }, indent=2), encoding="utf-8")

    asyncio.run(scenario())
