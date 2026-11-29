"""Asset-free recovery admission, diagnostics, and D0 fixtures, all offline."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import errno
import json
import os
import socket
import ssl

import httpx
import pytest

from evaluation.harness import final_live as live
from evaluation.harness import final_live_d0 as d0
from evaluation.harness import final_live_recovery as recovery
from evaluation.retail_ledger import RetailLedger


def response(*, output="OK", usage=True):
    data = {"type": "message", "role": "assistant", "id": "msg-fixture", "model": live.MODEL,
            "stop_reason": "end_turn", "stop_sequence": None, "content": [{"type": "text", "text": output}]}
    if usage:
        data["usage"] = {"input_tokens": 10, "cache_read_input_tokens": 1,
                         "cache_creation_input_tokens": 0, "output_tokens": 2}
    return httpx.Response(200, json=data)


class BrokenBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        raise httpx.ReadError("private request content")
        yield b""


@pytest.mark.parametrize("kind,category", [
    ("dns", "dns_resolution_failed"), ("tcp", "tcp_connection_failed"), ("tls", "tls_handshake_failed"),
    ("certificate", "tls_certificate_failed"), ("connect", "connect_timeout"), ("read", "read_timeout"),
    ("write", "write_timeout"), ("401", "http_auth_or_permissions"), ("403", "http_auth_or_permissions"),
    ("429", "http_rate_limited"), ("503", "http_server_error"), ("body", "response_body_read_failed"),
    ("json", "response_json_invalid"), ("structure", "response_structure_invalid"),
    ("usage", "usage_missing_or_invalid"), ("unknown", "unknown_transport_error"), ("ok", None),
])
def test_wire_metadata_only_and_no_retry(tmp_path, kind, category):
    calls = []
    key = "sk-private-do-not-log"

    def handler(request):
        calls.append(request)
        marker = "private SDK detail"
        nested = {"dns": socket.gaierror(-2, marker), "tcp": OSError(errno.ECONNREFUSED, marker),
                  "tls": ssl.SSLEOFError(marker), "certificate": ssl.SSLCertVerificationError(marker)}
        if kind in nested:
            raise httpx.ConnectError(marker) from nested[kind]
        errors = {"connect": httpx.ConnectTimeout, "read": httpx.ReadTimeout,
                  "write": httpx.WriteTimeout, "unknown": RuntimeError}
        if kind in errors:
            raise errors[kind](marker)
        if kind.isdecimal():
            return httpx.Response(int(kind), json={"error": marker}, headers={"request-id": "req-fixture-123"})
        if kind == "body":
            return httpx.Response(503, stream=BrokenBody(), headers={"request-id": "req-fixture-123"})
        if kind == "json":
            return httpx.Response(200, content=b"invalid JSON")
        if kind == "structure":
            return httpx.Response(200, json=[])
        return response(usage=kind != "usage")

    async def run():
        ledger = RetailLedger(tmp_path / "ledger.sqlite", budget_cny=1.5, input_price_cny_per_mtok=2,
                              output_price_cny_per_mtok=8, run_id=kind, model=live.MODEL,
                              settlement_policy=live.historical.SETTLEMENT)
        gate = live.Gate(tmp_path, key, 14, live.CASE_CAPS["L1"], httpx.MockTransport(handler))
        client = gate.factory(ledger=ledger, stage="plan", base_url=live.ENDPOINT, thinking={"type": "disabled"})
        gate.begin(1)
        args = {"model": live.MODEL, "max_tokens": 8, "messages": [{"role": "user", "content": "private prompt"}]}
        try:
            if category is None:
                await client.create(**args)
            else:
                for _ in range(2):
                    with pytest.raises(live.StopPilot):
                        await client.create(**args)
        finally:
            await client.aclose()
        assert len(calls) == gate.sent == 1
        line = (tmp_path / "provider-diagnostics.jsonl").read_text()
        assert not any(value in line for value in (key, "private prompt", "private SDK detail", "private request"))
        audit = json.loads(line)
        assert audit["category"] == category and audit["transport_calls"] == 1
        assert audit["supplier_receipt"] == audit["supplier_charge"] == "unknown"
        if category is not None:
            assert audit["sdk_outer_type"] == "APIConnectionError"
            assert ledger.entries()[0]["actual_cny"] == ledger.entries()[0]["reserved_cny"]
        if kind == "body":
            assert audit["headers_received"] and not audit["body_read"] and audit["http_status"] == 503
            assert audit["provider_request_id"] == "req-fixture-123"

    asyncio.run(run())


@pytest.mark.parametrize("output,valid", [("OK", True), ("arbitrary secret payload", False)])
def test_d0_mock_one_send_and_no_agent_or_raw_text(tmp_path, output, valid):
    calls = []

    def handler(request):
        calls.append(request)
        return response(output=output)

    folder = tmp_path / "D0"
    result = asyncio.run(d0.diagnostic(folder, {"execution_sha": "fixture"}, "fixture-key",
                                       httpx.MockTransport(handler), simulated=True))
    assert len(calls) == result["sdk_transport_attempts"] == 1
    assert result["text"] == ("OK" if valid else None)
    assert result["local_cny"] == ("0.00003604" if valid else str(d0.RESERVED))
    assert result["supplier_accounting_complete"] is False
    assert "arbitrary secret" not in (folder / "result.json").read_text()
    with pytest.raises(FileExistsError):
        asyncio.run(d0.diagnostic(folder, {}, "fixture-key", httpx.MockTransport(handler), simulated=True))
    assert len(calls) == 1


def make_receipt(folder, subject, binding, **updates):
    batch, sha, local_hash, _ = binding
    supplier = folder / f"{subject}.provider"
    supplier.write_text("SYNTHETIC fixture only; never a supplier reconciliation.")
    record = {
        "activity": recovery.ACTIVITY, "subject": subject, "batch_id": batch, "execution_sha": sha,
        "local_evidence_sha256": local_hash, "currency": "CNY", "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "timezone": "UTC", "account_alias": "synthetic-account", "reviewer": "fixture-reviewer",
        "provider_reference": f"fixture-{subject}", "source": "official_usage_export",
        "provider_evidence_sha256": recovery.digest(supplier), "actual_cny": "0",
        "conclusion": "confirmed_not_charged", "scenario_review": "approved",
    }
    path = folder / f"{subject}.json"
    path.write_text(json.dumps({**record, **updates}))
    return path


@pytest.fixture
def activity(tmp_path, monkeypatch):
    history, receipts, root = (tmp_path / name for name in ("history", "receipts", "activity"))
    history.mkdir(mode=0o700)
    receipts.mkdir(mode=0o700)
    batch = history / "formal-batch"
    (batch / "L1").mkdir(parents=True)
    (batch / "batch.json").write_text(json.dumps({"execution_sha": recovery.HISTORY_SHA,
                                                   "execution_tree": recovery.BASE_TREE, "simulation": False}))
    (batch / "L1" / "result.json").write_text(json.dumps({
        "case": "L1", "status": "FAIL", "reason": "provider_timeout_or_unknown_response",
        "accounting_complete": False,
    }))
    manifest = history / "L1-SHA256SUMS"
    manifest.write_text("".join(f"{recovery.digest(file)}  {file.relative_to(history)}\n"
                                for file in sorted(batch.rglob("*.json"))))
    monkeypatch.setattr(recovery, "HISTORY_MANIFEST", recovery.digest(manifest))
    proof = {"execution_sha": "candidate", "execution_tree": "fixture"}
    return history, receipts, root, proof


def admit(activity, case, token=None, *, check_only=False):
    history, receipts, root, proof = activity
    return recovery.admit(case, proof, history, receipts, token, root=root, check_only=check_only)


def approval(activity, case):
    with admit(activity, case, check_only=True) as (_, record, _):
        return record["approval"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX activity lock")
@pytest.mark.parametrize("bad,expected", [
    ({"batch_id": "other"}, "binding"),
    ({"execution_sha": "wrong"}, "binding"),
    ({"local_evidence_sha256": "wrong"}, "binding"),
    ({"actual_cny": "-1"}, "amount"),
    ({"actual_cny": "NaN"}, "amount"),
    ({"provider_evidence_sha256": "wrong"}, "digest"),
    ({"conclusion": "unverified", "accounting_complete": True}, "unknown"),
])
def test_invalid_receipt_fails_closed(activity, bad, expected):
    history, receipts, _, _ = activity
    make_receipt(receipts, "historical-L1", recovery.historical_evidence(history), **bad)
    with pytest.raises(recovery.RecoveryDenied, match=expected):
        approval(activity, "D0")
    assert not activity[2].exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX activity lock")
def test_activity_lock_persistence_and_diagnostic_funding(activity, monkeypatch):
    history, receipts, root, proof = activity
    before = {p: p.read_bytes() for p in history.rglob("*") if p.is_file()}
    with pytest.raises(recovery.RecoveryDenied, match="evidence_missing"):
        approval(activity, "D0")
    historical = recovery.historical_evidence(history)
    make_receipt(receipts, "historical-L1", historical)
    with pytest.raises(recovery.RecoveryDenied, match="approval_required"):
        with admit(activity, "D0"):
            pass
    d0_token = approval(activity, "D0")
    with admit(activity, "D0", d0_token) as (_, slot, _):
        with pytest.raises(recovery.RecoveryDenied, match="another_recovery_trial_active"):
            approval(activity, "D0")
        result = asyncio.run(d0.diagnostic(root / "D0", proof, "fixture-key",
                                           httpx.MockTransport(lambda _: response()), simulated=True))
        recovery.save(slot / "outcome.json", {"case": "D0", "usable": True, "local_cny": result["local_cny"],
                  "result_sha256": recovery.digest(root / "D0" / "result.json")})
    with pytest.raises(recovery.RecoveryDenied, match="already_claimed"):
        approval(activity, "D0")
    with pytest.raises(recovery.RecoveryDenied, match="evidence_missing"):
        approval(activity, "L1")
    d0_binding = recovery.local_trial_evidence(root, "D0", proof, simulated=True)
    make_receipt(receipts, "D0", d0_binding, actual_cny="0.04", conclusion="charged")
    with admit(activity, "L1", check_only=True) as (_, check, _):
        assert Decimal(check["prior_cny"]) == Decimal("0.050034")
    monkeypatch.setattr(recovery, "TOTAL", Decimal("1.55"))
    with pytest.raises(recovery.RecoveryDenied, match="budget_denied"):
        approval(activity, "L1")
    monkeypatch.setattr(recovery, "TOTAL", Decimal("6.00"))
    l1_token = approval(activity, "L1")
    for entry, data in before.items():
        assert entry.read_bytes() == data
    (receipts / "D0.provider").write_text("tampered")
    with pytest.raises(recovery.RecoveryDenied, match="digest"):
        with admit(activity, "L1", l1_token):
            pass
    assert not (root / "slots" / "L1").exists()


def snapshot(root):
    return {str(path.relative_to(root)): (path.stat().st_mode, path.stat().st_mtime_ns,
                                           recovery.digest(path) if path.is_file() else None)
            for path in sorted(root.rglob("*"))}


@pytest.mark.skipif(os.name != "posix", reason="POSIX recovery activity")
def test_preview_never_initializes_or_changes_existing_state(activity):
    history, receipts, root, _ = activity
    materials = snapshot(history), snapshot(receipts)
    with pytest.raises(recovery.RecoveryDenied, match="recovery_evidence_missing"):
        approval(activity, "D0")
    assert not root.exists() and (snapshot(history), snapshot(receipts)) == materials
    make_receipt(receipts, "historical-L1", recovery.historical_evidence(history))
    materials = snapshot(history), snapshot(receipts)
    token = approval(activity, "D0")
    assert not root.exists()
    for following in ("L1", "L2", "L3"):
        with pytest.raises(recovery.RecoveryDenied, match="previous_attempt_needs_reconciliation"):
            approval(activity, following)
    assert not root.exists()
    (root / "slots").mkdir(mode=0o700, parents=True)
    root.chmod(0o700)
    lock = root / "activity.lock"
    lock.touch(mode=0o600)
    before = snapshot(root)
    assert approval(activity, "D0") == token
    assert snapshot(root) == before and (snapshot(history), snapshot(receipts)) == materials
    assert not list((root / "slots").iterdir())


@pytest.mark.skipif(os.name != "posix", reason="POSIX recovery activity")
@pytest.mark.parametrize("kind,reason", [
    ("bad-mode", "private_recovery_permissions_required"),
    ("missing-lock", "recovery_activity_lock_unavailable"),
    ("missing-slots", "private_recovery_directory_missing"),
    ("orphan", "recovery_activity_state_invalid"),
    ("unknown-state", "recovery_activity_state_invalid"),
    ("dangling", "private_recovery_path_required"),
])
def test_preview_fails_closed_on_incomplete_activity(activity, kind, reason):
    history, receipts, root, _ = activity
    make_receipt(receipts, "historical-L1", recovery.historical_evidence(history))
    if kind == "dangling":
        root.symlink_to(root.with_name("uninitialized"))
        with pytest.raises(recovery.RecoveryDenied, match=reason):
            approval(activity, "D0")
        assert root.is_symlink() and not root.resolve().exists()
        return
    root.mkdir(mode=0o700)
    if kind == "bad-mode":
        root.chmod(0o755)
    if kind != "missing-lock":
        (root / "activity.lock").touch(mode=0o600)
    if kind != "missing-slots":
        (root / "slots").mkdir(mode=0o700)
    if kind == "orphan":
        (root / "D0").mkdir(mode=0o700)
    if kind == "unknown-state":
        (root / "unexpected").touch()
    before = snapshot(root)
    with pytest.raises(recovery.RecoveryDenied, match=reason):
        approval(activity, "D0")
    assert snapshot(root) == before


@pytest.mark.skipif(os.name != "posix", reason="POSIX activity lock")
def test_stale_approval_is_checked_again_under_paid_lock(activity, monkeypatch):
    from contextlib import contextmanager

    history, receipts, root, _ = activity
    binding = recovery.historical_evidence(history)
    make_receipt(receipts, "historical-L1", binding)
    token = approval(activity, "D0")
    real_lock = recovery.activity_lock

    @contextmanager
    def changed_receipt(path, *, initialize):
        with real_lock(path, initialize=initialize):
            make_receipt(receipts, "historical-L1", binding, actual_cny="0.02", conclusion="charged")
            yield

    monkeypatch.setattr(recovery, "activity_lock", changed_receipt)
    with pytest.raises(recovery.RecoveryDenied, match="explicit_recovery_approval_required"):
        with admit(activity, "D0", token):
            pytest.fail("expired approval accepted")
    assert not list((root / "slots").iterdir())


@pytest.mark.skipif(os.name != "posix", reason="POSIX recovery activity")
@pytest.mark.parametrize("module", [live, d0])
def test_preview_entrypoints_never_read_or_prompt_for_credentials(activity, monkeypatch, capsys, module):
    import sys

    history, receipts, root, proof = activity
    make_receipt(receipts, "historical-L1", recovery.historical_evidence(history))
    monkeypatch.setattr(recovery, "local_root", lambda: root)
    monkeypatch.setattr(recovery, "checkout", lambda sha, tree: proof)
    monkeypatch.setattr(recovery, "prompt_activity_key", lambda: pytest.fail("credential prompt during preview"))
    monkeypatch.setattr(d0, "preflight", lambda: pytest.fail("network check during preview"))
    monkeypatch.setenv("RR_FINAL_DEEPSEEK_KEY", "unused-synthetic-legacy-credential")
    argv = ["entry", "--check-recovery", "--reviewed-sha", proof["execution_sha"], "--reviewed-tree",
            proof["execution_tree"], "--history", str(history), "--reconciliations", str(receipts)]
    monkeypatch.setattr(sys, "argv", argv + (["--case", "L1"] if module is live else []))
    # The formal entry must require prior D0 even when no official activity exists.
    assert module.main() == (2 if module is live else 0)
    output = json.loads(capsys.readouterr().out)
    assert "unused-synthetic-legacy-credential" not in json.dumps(output)
    if module is live:
        assert output["reason"] == "previous_attempt_needs_reconciliation"
    else:
        assert output["approval"] == approval(activity, "D0")
    assert not root.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX recovery activity")
@pytest.mark.parametrize("receipt_changes", [False, True])
def test_paid_d0_prompt_runs_only_after_review_and_does_not_export_key(activity, monkeypatch, capsys,
                                                                    receipt_changes):
    import sys

    history, receipts, root, proof = activity
    make_receipt(receipts, "historical-L1", recovery.historical_evidence(history))
    monkeypatch.setattr(recovery, "local_root", lambda: root)
    monkeypatch.setattr(recovery, "checkout", lambda sha, tree: proof)
    monkeypatch.setattr(recovery, "same_day", lambda *_: None)
    for name in recovery.AMBIENT_CREDENTIALS:
        monkeypatch.delenv(name, raising=False)
    token = approval(activity, "D0")
    secret = "invalid-synthetic-value-never-exported"
    calls = []

    def endpoint_preflight():
        calls.append("preflight")

    def terminal_input(label):
        assert label.startswith(recovery.RECOVERY_CREDENTIAL)
        calls.append("prompt")
        if receipt_changes:
            make_receipt(receipts, "historical-L1", recovery.historical_evidence(history),
                         actual_cny="0.02", conclusion="charged")
        return secret

    async def mocked_trial(folder, checked, key, delegate, *, simulated):
        assert key == secret and checked == proof and not simulated
        assert not recovery.AMBIENT_CREDENTIALS.intersection(os.environ)
        assert secret not in " ".join(sys.argv)
        assert (root / "slots" / "D0" / "admission.json").is_file()
        calls.append("mock")
        folder.mkdir()
        outcome = {"case": "D0", "status": "FAIL", "local_cny": "0.001088", "sdk_transport_attempts": 0}
        recovery.save(folder / "result.json", outcome)
        return outcome

    monkeypatch.setattr(d0, "preflight", endpoint_preflight)
    monkeypatch.setattr(recovery.getpass, "getpass", terminal_input)
    monkeypatch.setattr(d0, "diagnostic", mocked_trial)
    monkeypatch.setattr(d0, "new_transport", lambda: httpx.MockTransport(lambda _: pytest.fail("unexpected send")))
    args = ["entry", "--reviewed-sha", proof["execution_sha"], "--reviewed-tree", proof["execution_tree"],
            "--history", str(history), "--reconciliations", str(receipts)]
    monkeypatch.setattr(sys, "argv", args + ["--prompt-recovery-key"])
    assert d0.main() == 2 and not calls and not root.exists()
    monkeypatch.setattr(sys, "argv", args + ["--approve-paid", token])
    assert d0.main() == 2 and not calls and not root.exists()
    monkeypatch.setattr(sys, "argv", args + ["--approve-paid", token, "--prompt-recovery-key"])
    monkeypatch.setenv("RR_FINAL_DEEPSEEK_KEY", "synthetic-old-key")
    assert d0.main() == 2 and not calls and not root.exists()
    monkeypatch.delenv("RR_FINAL_DEEPSEEK_KEY")
    if receipt_changes:
        assert d0.main() == 2 and calls == ["preflight", "prompt"]
        assert not (root / "slots" / "D0").exists()
    else:
        assert d0.main() == 1 and calls == ["preflight", "prompt", "mock"]
    assert secret not in capsys.readouterr().out
    assert all(secret.encode() not in p.read_bytes() for p in root.rglob("*") if p.is_file())


@pytest.mark.skipif(os.name != "posix", reason="POSIX recovery activity")
def test_empty_or_echoing_recovery_prompt_rejects(monkeypatch):
    import warnings

    monkeypatch.setattr(recovery.getpass, "getpass", lambda _: "   ")
    with pytest.raises(recovery.RecoveryDenied, match="missing_recovery_credential"):
        recovery.prompt_activity_key()

    def would_echo(_):
        warnings.warn("cannot hide input", recovery.getpass.GetPassWarning)
        pytest.fail("echoing input reached")

    monkeypatch.setattr(recovery.getpass, "getpass", would_echo)
    with pytest.raises(recovery.RecoveryDenied, match="recovery_credential_input_unavailable"):
        recovery.prompt_activity_key()


@pytest.mark.parametrize("module", [live, d0])
@pytest.mark.parametrize("reason", ["reviewed_revision_mismatch", "checkout_dirty"])
def test_reviewed_checkout_is_required_before_prompt_or_admission(monkeypatch, capsys, module, reason):
    import sys

    reviewed = "a" * 40
    tree = "b" * 40

    def git(root, *args):
        if args == ("rev-parse", "--show-toplevel"):
            return str(root)
        if args == ("rev-parse", "HEAD"):
            return "c" * 40 if reason == "reviewed_revision_mismatch" else reviewed
        if args == ("rev-parse", "HEAD^{tree}"):
            return tree
        if args == ("rev-parse", f"{recovery.BASE}^{{tree}}"):
            return recovery.BASE_TREE
        if args == ("rev-parse", f"{recovery.PRODUCT}^{{tree}}"):
            return recovery.PRODUCT_TREE
        if args[0] == "merge-base":
            return ""
        if args[0] == "diff":
            return "M\tevaluation/harness/final_live.py"
        if args[0] == "ls-files":
            return "H evaluation/harness/final_live.py"
        if args[0] == "status":
            return " M evaluation/harness/final_live.py"
        pytest.fail(f"unexpected git command: {args}")

    monkeypatch.setattr(recovery, "git", git)
    monkeypatch.setattr(recovery, "admit", lambda *args, **kw: pytest.fail("admission before valid checkout"))
    monkeypatch.setattr(recovery, "prompt_activity_key", lambda: pytest.fail("credential prompted"))
    monkeypatch.setattr(d0, "preflight", lambda: pytest.fail("TLS reached"))
    today = datetime.now(recovery.timezone(recovery.timedelta(hours=8))).date().isoformat()
    argv = ["entry", "--reviewed-sha", reviewed, "--reviewed-tree", tree, "--prompt-recovery-key",
            "--approve-paid", "synthetic-approval", "--price-checked-on", today, "--price-table", recovery.RATE]
    if module is live:
        argv += ["--case", "L1", "--manifest", "fixture", "--seed", "fixture", "--policy", "fixture"]
    monkeypatch.setattr(sys, "argv", argv)
    assert module.main() == 2
    assert json.loads(capsys.readouterr().out)["reason"] == reason
