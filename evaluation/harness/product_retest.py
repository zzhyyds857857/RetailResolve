"""One exception for the pinned, fully settled live-final truncation."""
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import time

from evaluation.retail_ledger import RetailLedger
from .product_budget import Batch, FIELDS, LIMITS, MODEL, RETEST, SESSION_CNY, Stop, client, retest_payload

ORIGINAL = {
    "journal": "7ae998fe6815246145d7f70f2c63743684e8d3195180742e9c8831bd303135d0",
    "smoke.sqlite": "3e2f1505695078b9f8a8f18fe2207754b6d4fa4f2a8cf014bb7c4366f10dff0d",
    "smoke-accounting.json": "ad48089ad492ac393edd6379716d441298596da999c22b72472868cf352d4f00",
    "../wire-smoke.jsonl": "4d1ab5cb7ce8acbc22b7ad6cdc97a482d89f7ba8c814d150608ce904d30d3f06",
    "../approval-smoke.json": "c035d0c90cc5a89afc7726a34026a2d87856bf727626f40bae8bcd86c170b64b",
}
COMMIT = "19b1ba22dcfd3b6eada8184e3afe4fec8c0c6927"
TREE = "f51468e3757908c0f47091ae93dc158cd72f28d4"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    return list(map(json.loads, path.read_bytes().splitlines()))


def parent(root, binding):
    if any(sha(root/k) != v for k, v in ORIGINAL.items()):
        raise Stop("original evidence changed")
    approval = read(root.parent/"approval-smoke.json")
    old = approval["binding"]
    header, tool, first, stream, second, stop = rows(root/"journal")
    account = read(root/"smoke-accounting.json")
    if (root.name != "live-final" or old["directory"] != str(root) or old["batch_id"] != root.name
            or old["commit"] != COMMIT or old["tree"] != TREE or old["terms"] != binding["terms"]
            or any(v != binding["assets"][k] for k, v in old["assets"].items() if k != "files")
            or header["grant"] != digest(old) or header["caps"] != LIMITS or stop.get("stop") != "Stop"
            or first["settled"] != tool["request"] or second["settled"] != stream["request"]
            or first["paid"] + second["paid"] != 287400 or account["peak"] != 287400
            or account["outstanding"] or account["requests"] != 2):
        raise Stop("unreconciled parent")
    # Pinned wire and database hashes identify the verified probe and max_tokens failure.
    return dict(original=old, hashes=ORIGINAL, tool=tool["request"], failed=stream["request"],
                peak=account["peak"], outstanding=[], requests=2, request=retest_payload(), limit=1)


@contextmanager
def exclusive(root):
    import fcntl
    with (root/"journal").open("rb") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def persist(folder, name, data):
    with (folder/name).open("x") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    sync(folder)


def sync(folder):
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def claim(root, spec, provider, history, *, business=False):
    if provider and (not spec["authorized"] or provider.grant != digest(spec["binding"])
                     or provider.phase != ("business" if business else RETEST)):
        raise Stop("wrong claim")
    folder = root/("business" if business else RETEST)
    folder.mkdir(mode=0o700)
    sync(root)
    persist(folder, "claim.json", dict(approval=digest(spec), spec=spec))
    batch = Batch(folder/"journal", provider)
    batch.history = history
    batch.retest = not business
    with batch.path.open("x") as f:
        batch._append(f, dict(grant=provider.grant if provider else None, caps=LIMITS,
                              approval=digest(spec), inherited=len(history)//2))
    sync(folder)
    return batch


async def stream_once(batch, wire, result):
    folder = batch.path.parent
    ledger = RetailLedger(folder/"retest.sqlite", SESSION_CNY, 2, 8, model=MODEL,
                          settlement_policy="deepseek_flash_cache_20261024")
    sdk = client(batch, ledger, "smoke", wire, RETEST)
    pieces = result["deltas"]
    try:
        payload = retest_payload()
        reply = await sdk.messages.stream_text(
            lambda text: pieces.append([time.monotonic_ns(), text]) if text.strip() else None,
            model=MODEL, messages=payload["messages"], max_tokens=256)
        result.update(end=time.monotonic_ns(), stop_reason=reply.stop_reason)
    finally:
        await sdk.aclose()


def accounting(history, events):
    paid = [r for r in history + events if "paid" in r]
    return dict(requests=2 + sum("request" in e for e in events),
                peak=sum(e["paid"] for e in paid), local=sum(e["local"] for e in paid),
                outstanding=[e["upper"] for e in events if "request" in e and
                             not any(p["settled"] == e["request"] for p in paid)])


def verify(folder, events, result):
    if len(events) != 2 or not result["deltas"] or result["deltas"][0][0] >= result["end"]:
        raise Stop("incomplete retest")
    ticket, paid = events
    dispatch, *frames = [row["data"] for row in rows(folder/"wire.jsonl")]
    deltas = [f for f in frames if f["type"] == "message_delta"]
    if (dispatch.get("state") != "DISPATCH_STARTED" or dispatch["payload"] != retest_payload()
            or dispatch["request"] != ticket["request"] or not ticket["stream"]
            or ticket["sid"] != "smoke" or ticket["upper"] != 209920000
            or ticket["stage"] != RETEST or paid["settled"] != ticket["request"]
            or result.get("stop_reason") != "end_turn" or len(deltas) != 1
            or deltas[0]["delta"]["stop_reason"] != "end_turn" or frames[-1]["type"] != "message_stop"
            or not paid["provider"]["final"] or paid["tokens"][1] > 256
            or [deltas[0]["usage"][field] for field in FIELDS] != paid["tokens"]
            or paid["paid"] != sum(n * rate for n, rate in zip(paid["tokens"], (200, 800, 4, 0)))):
        raise Stop("stream protocol")
    db = sqlite3.connect((folder/"retest.sqlite").as_uri()+"?mode=ro", uri=True)
    try:
        entry, = db.execute("SELECT request_id, status, usage_present, actual_cny FROM entries")
        if entry[:3] != (paid["settled"], "success", 1) or round(entry[3]*1e8) != paid["local"]:
            raise Stop("ledger mismatch")
    finally:
        db.close()


def execute(batch, wire=None):
    folder = batch.path.parent
    result = dict(original_tool_smoke="PASS", original_stream_smoke="FAIL",
                  stream_retest="FAIL", combined_smoke_gate="BLOCKED", deltas=[])
    try:
        asyncio.run(stream_once(batch, wire, result))
        verify(folder, rows(batch.path)[1:], result)
        result.update(stream_retest="RETEST_PASS", combined_smoke_gate="PASS_AFTER_RETEST")
    finally:
        account = accounting(batch.history, rows(batch.path)[1:])
        if account["outstanding"]:
            result["stream_retest"] = "UNKNOWN"
        persist(folder, "accounting.json", account)
        persist(folder, "protocol.json", result)


def receipt(root, binding):
    folder = root/RETEST
    original = parent(root, binding)
    claim_data = read(folder/"claim.json")
    spec = claim_data["spec"]
    history = rows(root/"journal")[1:-1]
    header, *events = rows(folder/"journal")
    result = read(folder/"protocol.json")
    if accounting(history, events)["outstanding"]:
        raise Stop("unresolved retest reservation")
    verify(folder, events, result)
    if (spec != dict(binding=binding, phase=RETEST, authorized=True, scope=[RETEST], reconciled=original)
            or header["grant"] != digest(binding) or header["caps"] != LIMITS
            or claim_data["approval"] != digest(spec) or header["approval"] != digest(spec)
            or result["combined_smoke_gate"] != "PASS_AFTER_RETEST" or result["stream_retest"] != "RETEST_PASS"
            or read(folder/"accounting.json") != accounting(history, events)):
        raise Stop("invalid combined receipt")
    return dict(parent=original, retest={k: sha(folder/k) for k in (
        "journal", "claim.json", "wire.jsonl", "accounting.json", "protocol.json", "retest.sqlite")})
