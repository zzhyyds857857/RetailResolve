"""Approved evidence and one persistent funding boundary for the recovery activity."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

from evaluation.harness.final_live_transport import MODEL


ACTIVITY = "retailresolve-final-live-recovery-v1"
BASE = "762465e3c6f8175f1740bdabcde32a1b87ebad98"
BASE_TREE = "bdde1937264215da8b118c6d5640282be167a3c0"
PRODUCT = "1ebef2201401fecbcd3c4f25c6f8bd35ccf695ec"
PRODUCT_TREE = "a74c3655de0d8e388d000aceb230ff2af07b9622"
HISTORY_SHA = "0c35abf4480440192f810d71c4143fdddd55b3cf"
HISTORY_MANIFEST = "4fca3c88a62c4a92658de73830f1d72d1be7fc92715e3e2c03e44f8e81a59df4"
HISTORY_AMOUNT = Decimal("0.010034")
HISTORY_ID = "first-L1-0c35abf"
KEY_ENV = "RR_FINAL_DEEPSEEK_KEY"
RATE = "CNY:peak:hit=0.04,miss=2,output=8:offpeak:hit=0.02,miss=1,output=4"
TOTAL = Decimal("6.00")
CAPS = {"D0": Decimal("0.05"), "L1": Decimal("1.50"), "L2": Decimal("1.00"), "L3": Decimal("3.40")}
ORDER = tuple(CAPS)
ALLOWED = {
    ".github/workflows/offline.yml", "agents/agent_orchestrator.py", "agents/retail_agent.py",
    "agents/retail_plan.py", "agents/retail_tools.py", "mcp_tools/retail_client.py",
    "docs/FINAL_LIVE_VALIDATION.md", "evaluation/harness/final_live.py", "evaluation/retail_ledger.py", "agents/agent_loop.py",
    "evaluation/harness/final_live_transport.py", "evaluation/harness/final_live_recovery.py",
    "evaluation/harness/final_live_d0.py", "tests/test_final_live.py",
    "tests/test_final_live_recovery.py", "tests/test_retail_plan.py", "tests/test_retail_task11_replay.py",
    "tests/test_zh_pilot.py",
}


class RecoveryDenied(RuntimeError):
    pass


def require(condition, reason):
    if not condition:
        raise RecoveryDenied(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, value):
    temp = path.with_suffix(".tmp")
    with temp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)
    sync(path.parent)


def git(root, *args):
    excluded = {KEY_ENV, "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "DEEPSEEK_API_KEY"}
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in excluded}
    try:
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
             "-C", str(root), *args], env=env, stderr=subprocess.DEVNULL, text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        raise RecoveryDenied("git_checkout_verification_failed") from None


def checkout(reviewed_sha, reviewed_tree):
    require(all(re.fullmatch(r"[0-9a-f]{40}", v or "") for v in (reviewed_sha, reviewed_tree)),
            "reviewed_sha_and_tree_required")
    root = Path(__file__).resolve().parents[2]
    require(Path(git(root, "rev-parse", "--show-toplevel")).resolve() == root, "unexpected_checkout_root")
    require(git(root, "rev-parse", "HEAD") == reviewed_sha and git(root, "rev-parse", "HEAD^{tree}") == reviewed_tree,
            "reviewed_revision_mismatch")
    require(git(root, "rev-parse", f"{BASE}^{{tree}}") == BASE_TREE
            and git(root, "rev-parse", f"{PRODUCT}^{{tree}}") == PRODUCT_TREE, "frozen_baseline_mismatch")
    git(root, "merge-base", "--is-ancestor", BASE, reviewed_sha)
    rows = [row.split("\t") for row in git(root, "diff", "--name-status", "--no-renames", BASE, reviewed_sha).splitlines()]
    require(bool(rows) and all(len(row) == 2 and row[0] in {"A", "M"} and row[1] in ALLOWED for row in rows),
            "recovery_scope_diff")
    require(all(row.startswith("H ") for row in git(root, "ls-files", "-v").splitlines()) and not
            git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching",
                "--ignore-submodules=none"), "checkout_dirty")
    return {"product_sha": PRODUCT, "product_tree": PRODUCT_TREE, "recovery_base": BASE,
            "execution_sha": reviewed_sha, "execution_tree": reviewed_tree,
            "changed_files": sorted(row[1] for row in rows)}


def local_root():
    require(os.name == "posix", "native_posix_activity_required")
    # Both paid commands share this activity root, regardless of checkout or HOME.
    return Path(os.sep) / "var" / "lib" / ACTIVITY


def private_dir(path, *, create=False):
    require(path.is_absolute() and path.resolve() == path, "private_recovery_path_required")
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        permissions = path.stat()
    except OSError:
        raise RecoveryDenied("private_recovery_directory_missing") from None
    require(path.is_dir() and permissions.st_uid == os.geteuid() and permissions.st_mode & 0o777 == 0o700,
            "private_recovery_permissions_required")


def regular(path):
    require(path.resolve() == path and path.is_file(), "recovery_evidence_missing")
    return path


def read_json(path):
    try:
        data = json.loads(regular(path).read_bytes())
    except (OSError, ValueError):
        raise RecoveryDenied("invalid_recovery_record") from None
    require(isinstance(data, dict), "invalid_recovery_record")
    return data


def historical_evidence(directory):
    require(directory is not None, "historical_evidence_required")
    private_dir(directory)
    manifest = regular(directory / "L1-SHA256SUMS")
    require(digest(manifest) == HISTORY_MANIFEST, "historical_manifest_mismatch")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split(maxsplit=1)
        require(name.startswith("formal-batch/") and ".." not in Path(name).parts,
                "historical_evidence_path_invalid")
        require(digest(regular(directory / name)) == expected, "historical_evidence_digest_mismatch")
    batch = read_json(directory / "formal-batch" / "batch.json")
    result = read_json(directory / "formal-batch" / "L1" / "result.json")
    require(batch.get("execution_sha") == HISTORY_SHA and batch.get("execution_tree") == BASE_TREE
            and not batch.get("simulation") and result.get("case") == "L1" and result.get("status") == "FAIL"
            and result.get("reason") == "provider_timeout_or_unknown_response"
            and result.get("accounting_complete") is False
            and not any((directory / "formal-batch" / slot).exists() for slot in ("L2", "L3")),
            "historical_batch_mismatch")
    return HISTORY_ID, HISTORY_SHA, HISTORY_MANIFEST, HISTORY_AMOUNT


def amount(value):
    require(isinstance(value, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,12})?", value),
            "invalid_reconciliation_amount")
    return Decimal(value)


def reviewed_receipt(directory, subject, evidence):
    batch_id, sha, local_hash, local_cost = evidence
    path = regular(directory / f"{subject}.json")
    receipt = read_json(path)
    require(all(receipt.get(k) == v for k, v in {
        "activity": ACTIVITY, "subject": subject, "batch_id": batch_id,
        "execution_sha": sha, "local_evidence_sha256": local_hash, "currency": "CNY",
    }.items()), "reconciliation_evidence_binding_mismatch")
    for field in ("account_alias", "reviewer", "provider_reference"):
        value = receipt.get(field)
        require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}", value),
                "reconciliation_confirmation_required")
    try:
        stamp = datetime.fromisoformat(receipt["reviewed_at"])
        zone = ZoneInfo(receipt["timezone"])
        require(stamp.utcoffset() is not None and stamp.utcoffset() == stamp.astimezone(zone).utcoffset()
                and stamp <= datetime.now(timezone.utc), "reconciliation_time_invalid")
    except (KeyError, ValueError, TypeError):
        raise RecoveryDenied("reconciliation_time_invalid") from None
    require(receipt.get("source") in {"official_usage_export", "official_support_confirmation"},
            "supplier_evidence_required")
    provider_file = regular(directory / f"{subject}.provider")
    require(provider_file.stat().st_size > 0 and receipt.get("provider_evidence_sha256") == digest(provider_file),
            "supplier_evidence_digest_mismatch")
    if subject in {"L1", "L2", "L3"}:
        require(receipt.get("scenario_review") == "approved", "previous_scenario_review_required")
    actual = amount(receipt.get("actual_cny"))
    require(receipt.get("conclusion") == ("charged" if actual else "confirmed_not_charged"),
            "supplier_accounting_unknown")
    return digest(path), receipt["account_alias"], receipt["provider_reference"], max(actual, local_cost)


def local_trial_evidence(root, slot, proof, *, simulated=False):
    claim = read_json(root / "slots" / slot / "admission.json")
    result_path = root / "slots" / slot / "outcome.json"
    result = read_json(result_path)
    require(claim.get("case") == slot and claim.get("proof") == proof
            and result.get("case") == slot and result.get("usable") is True,
            "previous_attempt_needs_reconciliation")
    evidence_path = root / ("D0/result.json" if slot == "D0" else f"supplemental/{slot}/result.json")
    require(digest(regular(evidence_path)) == result.get("result_sha256"), "previous_result_digest_mismatch")
    raw = read_json(evidence_path)
    require(raw.get("case") == slot and raw.get("simulation") is simulated, "previous_result_identity_mismatch")
    if slot == "D0":
        require(raw.get("status") == "VALID_RESPONSE_PENDING_SUPPLIER" and raw.get("sdk_transport_attempts") == 1
                and raw.get("text") == "OK" and isinstance(raw.get("usage"), dict), "diagnostic_response_not_verified")
    else:
        require(raw.get("status") in {"AUTO_PASS", "NEEDS_REVIEW"} and raw.get("accounting_complete") is True,
                "previous_attempt_needs_reconciliation")
    ledger = root / "supplemental" / slot / "ledger.sqlite"
    if slot != "D0":
        wal = ledger.with_name("ledger.sqlite-wal")
        require((not wal.exists() or regular(wal).stat().st_size == 0)
                and digest(regular(ledger)) == result.get("ledger_sha256"), "previous_ledger_digest_mismatch")
    cost = amount(result.get("local_cny"))
    require(cost <= CAPS[slot], "previous_budget_overrun")
    return ACTIVITY, proof["execution_sha"], digest(result_path), cost


def approval(case, proof, bundle):
    return f"{MODEL}:{case}:CNY{CAPS[case]}:{proof['execution_sha']}:{bundle}"


def same_day(price_date, rate):
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    require(price_date == today and rate == RATE, "provider_prices_need_same_day_review")


@contextmanager
def admit(case, proof, history, receipts, token, *, root=None, check_only=False):
    """Hold the single activity lock until the slot has settled or been abandoned."""
    import fcntl

    require(case in CAPS, "unknown_case")
    require(history is not None and receipts is not None, "historical_evidence_and_receipts_required")
    simulated = root is not None
    root = local_root() if root is None else root
    private_dir(root, create=True)
    private_dir(receipts)
    require(not receipts.is_relative_to(history) and not history.is_relative_to(root)
            and not root.is_relative_to(history),
            "reconciliation_must_be_independent")
    fd = os.open(root / "activity.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RecoveryDenied("another_recovery_trial_active") from None
        subjects = {"historical-L1": historical_evidence(history)}
        index = ORDER.index(case)
        slots = root / "slots"
        private_dir(slots, create=True)
        require(not any((slots / slot).exists() for slot in ORDER[index:]), "scenario_attempt_already_claimed")
        for prev in ORDER[:index]:
            subjects[prev] = local_trial_evidence(root, prev, proof, simulated=simulated)
        expected = {}
        used = Decimal(0)
        accounts = set()
        references = set()
        for subject, evidence in subjects.items():
            sha, account, reference, cost = reviewed_receipt(receipts, subject, evidence)
            require(reference not in references, "supplier_reference_reused")
            references.add(reference)
            expected[subject] = sha
            accounts.add(account)
            used += cost
        require(len(accounts) == 1, "supplier_reconciliation_account_mismatch")
        for prev in ORDER[:index]:
            prior = read_json(slots / prev / "admission.json").get("receipts")
            require(isinstance(prior, dict) and all(expected.get(k) == v for k, v in prior.items()),
                    "previous_reconciliation_changed")
        bundle = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
        require(used + CAPS[case] <= TOTAL, "recovery_activity_budget_denied")
        if check_only:
            yield root, {"approval": approval(case, proof, bundle), "prior_cny": str(used),
                         "next_cap_cny": str(CAPS[case]), "receipts": expected}
            return
        require(token == approval(case, proof, bundle), "explicit_recovery_approval_required")
        slot = slots / case
        private_dir(slot, create=True)
        sync(slots)
        save(slot / "admission.json", {"activity": ACTIVITY, "case": case, "proof": proof,
                                       "receipts": expected, "cap_cny": str(CAPS[case]), "prior_cny": str(used)})
        yield root, slot
    finally:
        os.close(fd)


def evidence_arguments(parser):
    parser.add_argument("--history", type=Path)
    parser.add_argument("--reconciliations", type=Path)
    parser.add_argument("--price-checked-on")
    parser.add_argument("--price-table")
    parser.add_argument("--approve-paid")
