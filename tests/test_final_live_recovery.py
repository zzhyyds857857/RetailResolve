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
    with admit(activity, case, check_only=True) as (_, record):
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
    with admit(activity, "D0", d0_token) as (_, slot):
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
    with admit(activity, "L1", check_only=True) as (_, check):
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
