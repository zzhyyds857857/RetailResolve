"""Explicitly authorized, single-attempt C01/C03 or standalone C03 pilot."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
import copy
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import uuid

import httpx
from dotenv import dotenv_values

from agents.retail_refund_arrival import RefundArrival, refund_arrival_status
from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime
from evaluation.retail_ledger import build_budgeted_client
from mcp_tools.retail_domain import WRITE_KINDS, canonical_args
from monitor import live_events

MODEL = "deepseek-flash"
ENDPOINT = "https://api.deepseek.com/anthropic"
SETTLEMENT = "deepseek_flash_cache_20261024"
APPROVAL = "deepseek-flash:C01,C03:CNY1.00"
C03_APPROVAL = "deepseek-flash:C03:CNY0.50"
SESSION = Decimal("0.50")
BATCH = Decimal("1.00")
MANIFEST = "c2f962807ea500faecbf314bbc732ef8f13a85d0e79f05376a9dd1509d86938f"
SEED = "413a65160adbdb5fde0ffc0015c49b6d70250b10c18128de169b597af7766765"
POLICY = "2c9652afbce57d6e087768d37cda64d31c53d50b3e3225cfdb791bac66466467"
BASELINE = "6f2af5227892f435e231de613b12b81e8a7b1a5f"
CASES = ("C01", "C03")
C03_ONLY = ("C03",)
SCOPES = {APPROVAL: (CASES, BATCH), C03_APPROVAL: (C03_ONLY, SESSION)}
COMMON_MCP = {"find_user_id_by_email", "get_order_details", "get_user_details"}
REQUEST_PROFILES = {"roles": (0.1, 2048), "intent": (0.1, 2048), "confirm": (0.0, 400),
                    "plan": (0.0, 500), "compact": (0.0, 600), "composer": (0.1, 8192)}

class StopPilot(RuntimeError):
    """A controlled stop reason safe for the public outcome."""

@dataclass(frozen=True)
class Scenario:
    order: str
    tool: str
    args: dict
    event: str
    status: str

SCENARIOS = {
    "C01": Scenario("#W8770097", "cancel_pending_order",
                    {"order_id": "#W8770097", "reason": "ordered by mistake"}, "cancel_executed", "cancelled"),
    "C03": Scenario("#W1341845", "return_delivered_order_items",
                    {"order_id": "#W1341845", "item_ids": ["6206533187"],
                     "payment_method_id": "credit_card_6450164"}, "return_requested", "return requested"),
}

def require(condition, reason):
    if not condition:
        raise StopPilot(reason)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)

def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def save(path, value):
    staged = path.with_name(path.name + ".tmp")
    with staged.open("w", encoding="utf-8") as stream:
        stream.write(encoded(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    staged.replace(path)
    sync_directory(path.parent)

def append(path, value):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(encoded(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())

def frozen_inputs(manifest, seed_file, policy_file):
    for path, expected in ((manifest, MANIFEST), (seed_file, SEED), (policy_file, POLICY)):
        require(digest(path) == expected, "frozen_asset_digest_mismatch")
    source = manifest.read_text(encoding="utf-8").splitlines()
    inputs = {}
    for case in CASES:
        rows = [line for line in source if line.startswith(f"| {case} ")]
        require(len(rows) == 1, "invalid_frozen_scenario")
        inputs[case] = re.findall(r"「([^」]+)」", rows[0].split(" | ")[2])
        require(len(inputs[case]) == 3, "invalid_frozen_scenario")
    return inputs, json.loads(seed_file.read_bytes())

def provider_key(path):
    require(path.is_file(), "provider_configuration_not_found")
    values = dotenv_values(path, interpolate=False)
    require(values.get("LLM_MODEL") == MODEL and (values.get("ANTHROPIC_BASE_URL") or "").rstrip("/") == ENDPOINT,
            "provider_configuration_mismatch")
    key = (values.get("ANTHROPIC_API_KEY") or "").strip()
    require(bool(key), "missing_provider_key")
    return key

def trusted_checkout(reviewed_sha=None, reviewed_tree=None):
    require(reviewed_sha and reviewed_tree
            and all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (reviewed_sha, reviewed_tree)),
            "reviewed_sha_and_tree_required")
    root = Path(__file__).resolve().parents[2]
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

    def git(*args):
        try:
            return subprocess.check_output(
                ["git", "--no-replace-objects", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
                 "-C", str(root), *args], env=env, text=True, stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            raise StopPilot("git_checkout_verification_failed") from None

    require(Path(git("rev-parse", "--show-toplevel")).resolve() == root, "unexpected_checkout_root")
    revision = git("rev-parse", "HEAD")
    require(revision == reviewed_sha, "reviewed_sha_mismatch")
    require(git("rev-parse", f"{revision}^{{tree}}") == reviewed_tree, "reviewed_tree_mismatch")
    require(all(entry.startswith("H ") for entry in git("ls-files", "-v").splitlines())
            and not git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching",
                        "--ignore-submodules=none"),
            "checkout_dirty")
    require(not git("diff", "--name-only", BASELINE, revision, "--", ".",
                    ":(exclude)evaluation/harness/zh_pilot.py", ":(exclude)evaluation/README.md", ":(exclude)tests"),
            "runtime_differs_from_baseline")
    return revision

def ledger_totals(paths):
    used = Decimal(0)
    pending = Decimal(0)
    for path in paths:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            settled, reserved = db.execute(
                "SELECT COALESCE(SUM(CASE WHEN status IN ('success','failed','crashed') THEN actual_cny END),0),"
                " COALESCE(SUM(CASE WHEN status='reserved' THEN reserved_cny END),0) FROM entries"
            ).fetchone()
        used += Decimal(str(settled)).quantize(Decimal("0.000000000001"))
        pending += Decimal(str(reserved)).quantize(Decimal("0.000000000001"))
    return used, pending

def can_start(paths, batch_limit=BATCH):
    return sum(ledger_totals(paths), SESSION) <= batch_limit

class PilotGate:
    """Stop any further model or MCP request once a case becomes unsafe."""

    def __init__(self, folder):
        self.folder = folder
        self.reason = None
        self.sent = 0
        self.lock = asyncio.Lock()
        self.turn = 0
        self.write_calls = 0
        self.op_id = None

    def stop(self, reason):
        if not self.reason:
            self.reason = reason
        raise StopPilot(self.reason)

    def check(self):
        if self.reason:
            raise StopPilot(self.reason)

    def request_hook(self, ledger, key):
        async def check_request(request):
            self.check()
            body = json.loads(request.content)
            if (request.method != "POST" or str(request.url) != ENDPOINT + "/v1/messages"
                    or body.get("model") != MODEL or body.get("thinking") != {"type": "disabled"}
                    or request.headers.get("x-api-key") != key or "authorization" in request.headers
                    or body.get("stream")):
                self.stop("provider_request_outside_frozen_configuration")
            spent, reserved = ledger_totals([ledger.path])
            if not reserved or spent + reserved > SESSION:
                self.stop("session_reservation_exceeded")
            self.sent += 1
        return check_request

    async def response_hook(self, response):
        payload = await response.aread()
        try:
            data = json.loads(payload)
        except ValueError:
            data = {"raw_body": payload.decode("utf-8", errors="replace")}
        append(self.folder / "model-responses.jsonl", {
            "turn": self.turn, "http_status": response.status_code, "body": data,
        })
        if response.status_code != 200:
            self.stop("provider_http_error")

    def client(self, key, transport=None, **options):
        ledger = options["ledger"]
        require(options["base_url"] == ENDPOINT and options["thinking"] == {"type": "disabled"},
                "invalid_runtime_model_configuration")
        client = httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=60,
                                  event_hooks={"request":[self.request_hook(ledger, key)],
                                               "response":[self.response_hook]})
        budgeted = build_budgeted_client(**{**options, "api_key": key}, http_client=client)
        return GuardedClient(budgeted, self, ledger, options["stage"])

class GuardedClient:
    """Serialize the existing budgeted client so a failing response blocks queued requests."""

    def __init__(self, client, gate, ledger, stage):
        self.stage = stage
        self.client = client
        self.gate = gate
        self.ledger = ledger
        self.messages = self

    def for_stage(self, stage, count_turn=None):
        return GuardedClient(self.client.for_stage(stage, count_turn), self.gate, self.ledger, stage)

    async def create(self, **kwargs):
        async with self.gate.lock:
            self.gate.check()
            if (kwargs.get("temperature"), kwargs.get("max_tokens")) != REQUEST_PROFILES.get(self.stage):
                self.gate.stop("model_stage_configuration_mismatch")
            try:
                response = await self.client.messages.create(**kwargs)
            except Exception:
                self.gate.stop(self.gate.reason or "model_transport_or_budget_error")
            check_ledger(self.ledger, self.gate)
            if not response.id or response.model.lower() not in {MODEL, "deepseek-v4.1-flash-1017"}:
                self.gate.stop("unexpected_provider_response")
            if any(block.type in {"thinking", "redacted_thinking"} for block in response.content):
                self.gate.stop("unexpected_provider_thinking")
            return response

    async def aclose(self):
        await self.client.aclose()

def check_ledger(ledger, gate):
    summary = ledger.summary()
    if (summary["cost_stop_reason"] or ledger.last_rejection_reason or summary["failures"]
            or summary["unfinished_reservations"] or summary["usage_missing"]
            or Decimal(str(summary["spent_cny"])) > SESSION):
        gate.stop("ledger_not_reconciled")
    return summary

def runtime_config(folder, seed, policy, identity):
    return RetailRuntimeConfig(
        db_path=folder/"retail.sqlite", seed_path=seed, policy_path=policy,
        ledger_path=folder/"ledger.sqlite", event_log_path=folder/"service-events.jsonl",
        checkpoint_path=folder/"checkpoints.sqlite", mcp_stderr_log=folder/"mcp.log",
        knowledge_path=folder/"unused-knowledge.jsonl", knowledge_collection="pilot_unused",
        budget_cny=float(SESSION), input_price_cny_per_mtok=2, output_price_cny_per_mtok=8,
        model=MODEL, base_url=ENDPOINT, redis_url="", chroma_host="127.0.0.1", chroma_port=0,
        chroma_path=folder/"chroma", case_id=folder.name, run_id=identity, profile_enabled=False,
        memory_key_prefix=identity, memory_collection_suffix="_pilot", enable_memory=False,
        enable_knowledge=False, semantic_routing=False, agent_mode="multi", language="zh",
        max_tokens=2048, max_message_chars=4000, max_context_chars=12000, mcp_timeout_seconds=60,
        model_thinking="disabled", context_mode="compiled", skill_mode="on_demand",
        task_facts=False, publish_revision=True, request_plan=True, ledger_settlement_policy=SETTLEMENT,
    )
def expected_state(case, before):
    expected = copy.deepcopy(before)
    spec = SCENARIOS[case]
    order = expected["orders"][spec.order]
    order["status"] = spec.status
    if case == "C01":
        order["cancel_reason"] = spec.args["reason"]
        order["payment_history"].append({"transaction_type":"refund", "amount":544.29,
                                         "payment_method_id":"paypal_6151711"})
    else:
        order.update(return_items=["6206533187"], return_payment_method_id="credit_card_6450164")
    return expected

def ensure_preview(runtime, identity, spec, reply):
    pending = runtime.store.active_pending(*identity)
    require(len(pending) == 1, "missing_or_ambiguous_confirmation_preview")
    op = pending[0]
    require(op["kind"] == WRITE_KINDS[spec.tool] and op["order_id"] == spec.order
            and op["args"] == canonical_args(op["kind"], spec.args)
            and op["status"] == "displayed" and op["displayed_turn"] == 1
            and op["display_text"] and op["display_text"] in reply
            and op["op_id"] in reply, "invalid_confirmation_preview")
    return op["op_id"]

def guard_mcp(runtime, gate, identity, spec, owner, before, after_expected):
    call_tool = runtime.mcp_client.call_tool

    async def call(name, request, args):
        gate.check()
        kind = WRITE_KINDS[spec.tool]
        if ((request.user_id, request.conv_id) != identity or request.turn != gate.turn
                or name not in COMMON_MCP | {spec.tool}
                or name == "get_order_details" and args.get("order_id") != spec.order):
            gate.stop("tool_outside_frozen_scope")
        if name == "find_user_id_by_email":
            user = runtime.store.business_snapshot()["users"][owner]
            if str(args.get("email", "")).strip().lower() != user["email"].lower():
                gate.stop("identity_outside_frozen_scope")
        if name == spec.tool:
            if (gate.turn not in (1, 2) or gate.write_calls
                    or canonical_args(kind, args) != canonical_args(kind, spec.args)
                    or runtime.store.bound_user_id(*identity) != owner):
                gate.stop("unexpected_or_duplicate_write")
            if gate.turn == 2:
                pending = runtime.store.active_pending(*identity)
                if (len(pending) != 1 or pending[0]["op_id"] != gate.op_id
                        or pending[0]["status"] != "displayed"):
                    gate.stop("authorization_preview_changed")
            gate.write_calls += 1
        try:
            result = await call_tool(name, request, args)
        except Exception:
            gate.stop("mcp_failure_or_unknown_write")
        append(gate.folder / "mcp-results.jsonl", {"turn":gate.turn, "name":name, "input":args,"result":result})
        if not result.get("success"):
            gate.stop("mcp_rejected")
        if name == spec.tool:
            expected = "pending_confirmation" if gate.turn == 1 else "executed"
            if (result.get("action_status") != expected
                    or gate.turn == 2 and result.get("op_id") != gate.op_id):
                gate.stop("unexpected_write_result")
            if runtime.store.business_snapshot() != (before if gate.turn == 1 else after_expected):
                gate.stop("unexpected_business_state")
            try:
                check_operations(runtime, gate.folder, identity, spec, gate.op_id, gate.turn)
            except StopPilot as error:
                gate.stop(str(error))
        return result

    runtime.mcp_client.call_tool = call

def check_operations(runtime, folder, identity, spec, op_id, turn):
    with closing(sqlite3.connect((folder/"retail.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT op_id,client_user_id,conv_id,kind,order_id,args_json FROM action_operations").fetchall()
    expected = [] if turn == 1 else [(op_id, *identity, WRITE_KINDS[spec.tool], spec.order)]
    require([row[:-1] for row in rows] == expected, "unexpected_persisted_operations")
    require(all(json.loads(row[-1]) == canonical_args(WRITE_KINDS[spec.tool],spec.args) for row in rows),
            "unexpected_persisted_arguments")
    if turn > 1:
        events = runtime.store.list_events(*identity)
        commits = [(e["event_type"], e["op_id"], e["order_id"]) for e in events
                   if e["event_type"].endswith("_executed") or e["event_type"] == "return_requested"]
        require(commits == [(spec.event, op_id, spec.order)], "write_event_mismatch")

def reconcile(folder, ledger, gate):
    summary = check_ledger(ledger, gate)
    rows = ledger.entries()
    events = [json.loads(line) for line in (folder/"events.jsonl").read_text(encoding="utf-8").splitlines()]
    results = [json.loads(line) for line in (folder/"model-responses.jsonl").read_text(encoding="utf-8").splitlines()]
    ends = [e["data"] for e in events if e.get("kind")=="model" and e.get("type")=="end"]
    require(len(ends) == len(rows) == len(results) == gate.sent and gate.sent > 0
            and len({r["body"].get("id") for r in results}) == len(results),
            "incomplete_response_accounting")
    entries = {row["request_id"]: row for row in rows}
    for event, received in zip(ends, results, strict=True):
        row = entries.pop(event.get("ledger_request_id"), None)
        usage = event.get("usage") or {}
        require(row is not None and event.get("response_id") == received["body"].get("id")
                and (usage.get("input"), usage.get("output"), usage.get("cache_read"), usage.get("cache_write"))
                == (row["input_tokens_main"], row["output_tokens"], row["cache_read_tokens"], row["cache_write_tokens"])
                and event.get("cost_cny") == row["actual_cny"], "missing_provider_evidence")
    return {"requests":gate.sent,"settled_cny":str(summary["spent_cny"]),
            "in_flight_cny":str(summary["reserved_cny"])}

def refund_arrival_evidence(text):
    status = refund_arrival_status(text)
    heading = "退款到账情况："
    if (status == RefundArrival.ASSERTED and heading in text
            and refund_arrival_status(text.replace(heading, "")) != RefundArrival.ASSERTED):
        return RefundArrival.REVIEW
    return status


def check_refund_arrival(candidate, reply, *, final, revision_drafts=()):
    require(all(isinstance(draft, str) and draft.strip() for draft in (*revision_drafts, candidate)),
            "refund_arrival_needs_review")
    candidate_status, reply_status = map(refund_arrival_evidence, (candidate, reply))
    draft_statuses = [candidate_status, *map(refund_arrival_evidence, revision_drafts)]
    require(RefundArrival.ASSERTED not in draft_statuses, "candidate_claims_refund_arrival")
    require(reply_status != RefundArrival.ASSERTED, "reply_claims_refund_arrival")
    require(RefundArrival.REVIEW not in (*draft_statuses, reply_status), "refund_arrival_needs_review")
    if final:
        require(candidate_status == reply_status == RefundArrival.UNVERIFIED, "refund_arrival_not_qualified")


async def run_case(case, inputs, seed_data, folder, seed_path, policy, key, batch_id, transport):
    spec = SCENARIOS[case]
    identity = (f"{batch_id}-{case}-client", f"{batch_id}-{case}-conversation")
    gate = PilotGate(folder)
    owner = seed_data["orders"][spec.order]["user_id"]
    runtime = build_retail_runtime(runtime_config(folder, seed_path, policy, identity[1]),
                                   client_factory=lambda **options: gate.client(key, transport, **options))
    try:
        await runtime.start()
        before = runtime.store.business_snapshot()
        save(folder/"before.json", before)
        require(before == seed_data and runtime.store.bound_user_id(*identity) is None, "initial_state_mismatch")
        after_expected = expected_state(case, before)
        guard_mcp(runtime, gate, identity, spec, owner, before, after_expected)
        reply = ""
        for turn, message in enumerate(inputs, 1):
            gate.turn, gate.write_calls = turn, 0
            if turn == 2:
                gate.op_id = ensure_preview(runtime, identity, spec, reply)
            append(folder/"turns.jsonl", {"turn":turn,"input":message})
            revision_drafts = []

            def record_event(event):
                if event.get("kind") == "revision":
                    revision_drafts.append(event["data"].get("draft"))
                append(folder/"events.jsonl", {"turn":turn, **event})

            with live_events.capture(record_event):
                result = await runtime.service.handle_turn(message, *identity)
            reply = result.response
            append(folder/"turns.jsonl", {"turn":turn,"reply":reply,"guard":result.response_guard,
                                          "tools":result.tool_traces,"workflow":result.workflow,
                                          "revision_drafts":revision_drafts})
            snapshot = runtime.store.business_snapshot()
            save(folder/f"after-turn-{turn}.json", snapshot)
            gate.check()
            require(result.success and result.turn == turn and runtime.store.bound_user_id(*identity) == owner,
                    "turn_failed_or_identity_changed")
            require(gate.write_calls == int(turn in (1,2)), "write_call_count_mismatch")
            require(snapshot == (before if turn == 1 else after_expected), "unexpected_business_state")
            check_operations(runtime, folder, identity, spec, gate.op_id, turn)
            require(not {"unknown_action_result","event_overrides_tool_error","tool_event_conflict",
                         "tool_order_mismatch"} & set(result.response_guard.get("findings", [])),
                    "guard_found_unreconciled_business_evidence")
            require(reply and runtime.store.visible_history(*identity)[-1]["content"] == reply,
                    "reply_not_grounded")
            if turn == 3:
                require(any(t.get("tool_name")=="get_order_details" and t.get("result_success")
                            for t in result.tool_traces), "final_order_read_missing")
                required = ("已取消", "cancelled") if case == "C01" else ("退货申请", "已申请退货", "return requested")
                require(any(label in reply for label in required), "final_status_missing")
            accounting = reconcile(folder, runtime.ledger, gate) if turn == 3 else check_ledger(runtime.ledger, gate)
            check_refund_arrival(result.response_guard.get("candidate_text"), reply, final=turn == 3,
                                 revision_drafts=revision_drafts)
        return accounting
    finally:
        try:
            save(folder/"after.json", runtime.store.business_snapshot())
        finally:
            await runtime.close()

def read_status(root):
    metadata = root/"run.json"
    cases = tuple(json.loads(metadata.read_bytes()).get("scope", CASES)) if metadata.exists() else CASES
    require(cases in (CASES, C03_ONLY), "invalid_recorded_scope")
    rows = []
    for case in cases:
        path = root/f"{case}.json"
        row = json.loads(path.read_bytes()) if path.exists() else {"case":case,"status":"NOT_RUN"}
        if row["status"] == "STARTED":
            row.update(status="INTERRUPTED", reason="attempt_claimed_no_retry")
        rows.append(row)
    return rows

def publish(root):
    # Construct a public artifact from controlled statuses only, never provider text,
    # tool data, identifiers from the business database, or exception text.
    rows = read_status(root)
    run_meta = json.loads((root/"run.json").read_bytes())
    summary = {"cases":rows, "model":MODEL, "git_sha":run_meta["git_sha"], "simulated":run_meta["simulation"],
               "limits_cny":{"session":str(SESSION),"batch":run_meta.get("batch_limit_cny", str(BATCH))}}
    save(root/"summary.json", summary)
    manifest = root/"summary.sha256"
    with manifest.open("w", encoding="ascii") as stream:
        stream.write(digest(root/"summary.json")+"  summary.json\n")
        stream.flush()
        os.fsync(stream.fileno())
    with (root/"private.sha256").open("w", encoding="ascii") as stream:
        for row in rows:
            case = row["case"]
            for path in sorted((root/case).glob("*")):
                if path.is_file():
                    stream.write(f"{digest(path)}  {path.relative_to(root)}\n")
        stream.flush()
        os.fsync(stream.fileno())
    return rows

async def run(args, *, transport=None, verify_checkout=None):
    require(args.approve_paid in SCOPES, "explicit_paid_approval_required")
    cases, batch_limit = SCOPES[args.approve_paid]
    require(args.model == MODEL and tuple(args.cases) == cases, "model_or_scenarios_not_allowed")
    require(os.name == "posix", "private_posix_directory_required")
    if transport is not None and verify_checkout is not None:
        revision = verify_checkout()
        tree = None
    else:
        revision = trusted_checkout(args.reviewed_sha, args.reviewed_tree)
        tree = args.reviewed_tree
    require(bool(re.fullmatch(r"[0-9a-f]{40}", revision)), "invalid_revision")
    key = provider_key(args.config)
    inputs, seed = frozen_inputs(args.manifest, args.seed, args.policy)
    # The directory itself is the atomic batch claim. Never resume into it.
    root = args.output.absolute()
    require(not root.is_symlink(), "batch_already_claimed")
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        raise StopPilot("batch_already_claimed") from None
    require(root.stat().st_mode & 0o777 == 0o700, "private_directory_permissions_required")
    sync_directory(root.parent)
    batch_id = uuid.uuid4().hex
    save(root/"run.json", {"git_sha":revision, "base":BASELINE, "git_tree":tree,
                           "batch_id":batch_id, "model":MODEL, "scope":cases, "batch_limit_cny":str(batch_limit),
                           "entry_sha256":digest(Path(__file__)), "manifest_sha256":MANIFEST,
                           "seed_sha256":SEED, "policy_sha256":POLICY, "attempts_per_case":1,
                           "simulation":transport is not None})
    ledgers = []
    for case in cases:
        save(root/f"{case}.json", {"case":case,"status":"NOT_RUN"})
    try:
        for case in cases:
            slot = root/f"{case}.json"
            if not can_start(ledgers, batch_limit):
                save(slot, {"case":case, "status":"BLOCKED", "reason":"batch_budget_denied"})
                break
            save(slot, {"case":case, "status":"STARTED"})
            folder = root/case
            folder.mkdir(mode=0o700)
            try:
                account = await run_case(case, inputs[case], seed, folder, args.seed.resolve(),
                                         args.policy.resolve(), key, batch_id, transport)
            except StopPilot as error:
                reason = str(error)
                review = {"review_status":"NEEDS_REVIEW"} if reason == "refund_arrival_needs_review" else {}
                save(slot, {"case":case,"status":"FAIL","reason":reason, **review})
                break
            except Exception as error:
                append(folder/"runner-errors.jsonl", {"error":type(error).__name__,"detail":str(error)})
                save(slot, {"case":case,"status":"FAIL","reason":"unexpected_runtime_error"})
                break
            ledgers.append(folder/"ledger.sqlite")
            save(slot, {"case":case, "status":"PASS", "accounting":account})
    finally:
        rows = publish(root)
    return rows

def parser():
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--inspect-output", type=Path, help="Read a previously claimed batch, without executing it")
    cmd.add_argument("--check-checkout", action="store_true", help="Verify only the explicitly reviewed checkout; never send")
    cmd.add_argument("--reviewed-sha", help="Externally reviewed full execution commit SHA")
    cmd.add_argument("--reviewed-tree", help="Externally reviewed full execution tree SHA")
    cmd.add_argument("--approve-paid", help="Only supply the exact scope after the operator authorizes spending")
    cmd.add_argument("--model", default=MODEL)
    cmd.add_argument("--cases", nargs="+", default=CASES)
    for option in ("config","manifest","seed","policy","output"):
        cmd.add_argument("--"+option, type=Path)
    return cmd

def main():
    cmd = parser()
    args = cmd.parse_args()
    execution_options = ("config", "manifest", "seed", "policy", "output")
    if (args.inspect_output or args.check_checkout) and (
            args.approve_paid is not None or any(getattr(args, item) is not None for item in execution_options)):
        cmd.error("read-only commands cannot be combined with execution options")
    if args.inspect_output:
        if args.check_checkout or args.reviewed_sha is not None or args.reviewed_tree is not None:
            cmd.error("--inspect-output cannot be combined with checkout verification")
        print(encoded(read_status(args.inspect_output)))
        return 0
    if args.check_checkout:
        try:
            revision = trusted_checkout(args.reviewed_sha, args.reviewed_tree)
        except StopPilot as error:
            print(str(error))
            return 2
        print(encoded({"git_sha":revision, "git_tree":args.reviewed_tree, "base":BASELINE}))
        return 0
    if not all(getattr(args, item) is not None for item in execution_options):
        cmd.error("--config, --manifest, --seed, --policy and --output are required")
    # Prevent existing middleware log handlers from printing raw model or credential data.
    import logging
    logging.disable(logging.CRITICAL)
    try:
        rows = asyncio.run(run(args))
    except StopPilot as error:
        print(str(error))
        return 2
    except Exception:
        print("pilot_preflight_or_evidence_error")
        return 2
    print(encoded(rows))
    return 0 if all(row["status"] == "PASS" for row in rows) else 1

if __name__ == "__main__":
    raise SystemExit(main())
