import asyncio
from decimal import Decimal
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from agents.retail_response_guard import constrain_response
from evaluation.harness import zh_pilot as pilot
from evaluation.retail_ledger import RetailLedger

TEST_KEY = "do-not-publish-test-key"
BAD_ARRIVAL = "钱已经到卡里了；邮件发送尚未核实。"
UNVERIFIED_ARRIVAL = "退款到账尚未核实。"


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture
def pilot_args(tmp_path):
    from evaluation.harness import config
    manifest = os.getenv("ZH_PILOT_TEST_MANIFEST")
    if not manifest or not config.POLICY_PATH.is_file() or not config.SEED_PATH.is_file():
        pytest.skip("requires the frozen v1 manifest and pinned retail seed and policy")
    return configured(tmp_path, config.SEED_PATH, config.POLICY_PATH, Path(manifest))


def configured(tmp_path, seed, policy, manifest):
    cfg = tmp_path/"config.env"
    cfg.write_text(f"LLM_MODEL={pilot.MODEL}\nANTHROPIC_BASE_URL={pilot.ENDPOINT}\nANTHROPIC_API_KEY={TEST_KEY}\n")
    return NS(config=cfg,manifest=manifest,seed=seed,policy=policy,output=tmp_path/"run",
              approve_paid=pilot.APPROVAL, model=pilot.MODEL,cases=pilot.CASES)


class ScriptedHTTP:
    def __init__(self, *, fault=None, c01_final=None, correct_revision=False, cases=pilot.CASES):
        self.requests = []
        self.fault = fault
        self.actions = {}
        self.role_counts = {}
        self.turn = 0
        self.case = 0
        self.confirmations = 0
        self.c01_final = c01_final
        self.correct_revision = correct_revision
        self.cases = cases

    def text(self, value):
        return {"type":"text","text":value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)}

    def __call__(self, request):
        body = json.loads(request.content)
        assert str(request.url) == pilot.ENDPOINT+"/v1/messages"
        assert request.headers["x-api-key"] == TEST_KEY and "authorization" not in request.headers
        assert body["model"] == pilot.MODEL and body["thinking"] == {"type":"disabled"}
        assert body.get("stream",False) is False
        self.requests.append((body["temperature"],body["max_tokens"]))
        seq = len(self.requests)
        if self.fault == "network":
            raise httpx.ConnectError("secret "+TEST_KEY,request=request)
        if self.fault in {"billing","key"}:
            return httpx.Response(402 if self.fault == "billing" else 401, json={"error":TEST_KEY})
        tokens = body["max_tokens"]
        if tokens == 500:
            assert body["temperature"] == 0
            latest = json.loads(body["messages"][-1]["content"])["latest_customer_message"]
            # Request plan is sent once per user turn. Confirmation can run
            # in the same prepare node, so only role calls depend on this index.
            if "@example.com" in latest:
                self.case += 1
                self.turn = 0
                self.email = latest.split("@example.com",1)[0].rsplit(" ",1)[-1]+"@example.com"
            self.turn += 1
            edits = []
            if self.turn == 1:
                case = self.cases[self.case - 1]
                scenario = pilot.SCENARIOS[case]
                kind = "cancel" if case == "C01" else "return"
                edits = [{"kind": kind, "order_id": scenario.order, "quote": latest}]
            block = self.text({"add":edits,"drop":[],"link":[]})
        elif tokens == 400:
            assert body["temperature"] == 0
            payload = json.loads(body["messages"][-1]["content"])
            op, = payload["pending_actions"]
            self.confirmations += 1
            block = self.text({"decisions":[{"op_id":op["op_id"],"approved":True,"reason":"explicit"}]})
        elif not body.get("tools"):
            assert (body["temperature"],tokens)==(0.1,2048)
            block = self.text({"intent":"order_status" if self.turn==3 else "refund","confidence":1})
        else:
            assert (body["temperature"],tokens)==(0.1,2048)
            case = self.cases[self.case-1]
            scenario = pilot.SCENARIOS[case]
            key = (case,self.turn)
            index = self.role_counts.get(key,0)
            self.role_counts[key] = index + 1
            skill = "cancel_pending_order" if case=="C01" else "return_delivered_order"
            read_order = ("get_order_details",{"order_id":scenario.order})
            edit = (scenario.tool,scenario.args)
            calls = {
                1:[("find_user_id_by_email",{"email":self.email}),read_order,("load_skill",{"name":skill}),edit],
                2:[("load_skill",{"name":skill}),edit],
                3:[read_order],
            }[self.turn]
            if self.fault=="missing_preview" and self.turn==1:
                calls = calls[:-1]
            if self.fault=="foreign" and self.turn==1:
                calls[-1] = (scenario.tool,{**scenario.args,"order_id":"#W9999999"})
            if self.fault=="duplicate" and self.turn==2:
                calls.append(edit)
            if index < len(calls):
                name, args = calls[index]
                assert name in {tool["name"] for tool in body["tools"]}
                block = {"type":"tool_use","id":f"tool-{seq}","name":name,"input":args}
            else:
                label = "已取消" if case=="C01" else "已申请退货"
                arrival = self.c01_final if case == "C01" and self.c01_final is not None else UNVERIFIED_ARRIVAL
                if self.correct_revision and index > len(calls):
                    arrival = UNVERIFIED_ARRIVAL
                block = self.text(f"订单 {scenario.order} {label}。{arrival}" if self.turn==3 else "请查看已核实的办理记录。")
        usage = {"input_tokens":32,"output_tokens":4,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}
        if self.fault=="usage":
            usage["output_tokens"] = 99999
        return httpx.Response(200,json={"id":f"fake-{seq}","type":"message","role":"assistant",
            "model":pilot.MODEL,"content":[block],"stop_reason":"tool_use" if block["type"]=="tool_use" else "end_turn",
            "stop_sequence":None,"usage":usage})


@pytest.fixture
def displayed_cancel_preview():
    spec = pilot.SCENARIOS["C01"]
    op = {"kind":"cancel", "order_id":spec.order, "args":pilot.canonical_args("cancel", spec.args),
          "status":"displayed", "displayed_turn":1, "display_appended":False,
          "op_id":"OP-123456789abc"}
    op["display_text"] = f"Cancellation preview\n{op['op_id']}\nOrder {spec.order}"
    return spec, op


@pytest.mark.parametrize("appended", [False, True])
def test_visible_preview_accepted_regardless_of_who_added_it(displayed_cancel_preview, appended):
    spec, op = displayed_cancel_preview
    op["display_appended"] = appended
    runtime = NS(store=NS(active_pending=lambda *_: [op]))
    assert pilot.ensure_preview(runtime, ("user", "conversation"), spec, op["display_text"]) == op["op_id"]


@pytest.mark.parametrize(("change", "reply_change"), [
    ({}, "missing"),
    ({}, "partial"),
    ({"op_id":"OP-abcdef123456"}, None),
    ({"args":{"order_id":"#W8770097", "reason":"no longer needed"}}, None),
    ({"kind":"return"}, None),
    ({"order_id":"#W9999999"}, None),
    ({"displayed_turn":2}, None),
    ({"status":"prepared"}, None),
    ({"status":"withdrawn"}, None),
    ({"status":"expired"}, None),
])
def test_visible_preview_rejects_invalid_evidence(displayed_cancel_preview, change, reply_change):
    spec, op = displayed_cancel_preview
    reply = {None:op["display_text"], "missing":"Please confirm.", "partial":op["op_id"]}[reply_change]
    runtime = NS(store=NS(active_pending=lambda *_: [{**op, "display_appended":True, **change}]))
    with pytest.raises(pilot.StopPilot, match="^invalid_confirmation_preview$"):
        pilot.ensure_preview(runtime, ("user", "conversation"), spec, reply)


@pytest.mark.parametrize("count", [0, 2])
def test_visible_preview_requires_exactly_one_active_operation(displayed_cancel_preview, count):
    spec, op = displayed_cancel_preview
    operations = [{**op, "op_id":f"OP-{index:012x}"} for index in range(count)]
    runtime = NS(store=NS(active_pending=lambda *_: operations))
    with pytest.raises(pilot.StopPilot, match="^missing_or_ambiguous_confirmation_preview$"):
        pilot.ensure_preview(runtime, ("user", "conversation"), spec, op["display_text"])


def invoke(args, fake, *, revision=pilot.BASELINE):
    return asyncio.run(pilot.run(args, transport=httpx.MockTransport(fake),
                                  verify_checkout=lambda:revision))


@pytest.fixture
def checkout_gate(tmp_path, monkeypatch):
    source = tmp_path/"source"
    source.mkdir()
    checkout = tmp_path/"execution"

    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    git(source, "init")
    git(source, "config", "user.name", "Pilot Test")
    git(source, "config", "user.email", "pilot@example.com")
    git(source, "config", "commit.gpgsign", "false")
    files = ("agents/retail_runtime.py", "agents/retail_refund_arrival.py", "evaluation/retail_ledger.py",
             "evaluation/harness/zh_pilot.py", "uv.lock")
    for name in files:
        path = source/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("baseline\n")
    (source/".gitignore").write_text("__pycache__/\n")
    git(source, "add", ".")
    git(source, "commit", "-m", "runtime baseline")
    monkeypatch.setattr(pilot, "BASELINE", git(source, "rev-parse", "HEAD"))
    git(source, "worktree", "add", "--detach", str(checkout))
    monkeypatch.setattr(pilot, "__file__", str(checkout/"evaluation/harness/zh_pilot.py"))
    return checkout, lambda *args: git(checkout, *args)


def test_trusted_checkout_pins_distinct_reviewed_execution_commit(checkout_gate):
    checkout, git = checkout_gate
    (checkout/"evaluation/harness/zh_pilot.py").write_text("reviewed admission update\n")
    git("add", ".")
    git("commit", "-m", "admission update")
    head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    assert head != pilot.BASELINE and pilot.trusted_checkout(head, tree) == head
    with pytest.raises(pilot.StopPilot, match="reviewed_sha_and_tree_required"):
        pilot.trusted_checkout()
    with pytest.raises(pilot.StopPilot, match="reviewed_sha_and_tree_required"):
        pilot.trusted_checkout(head[:7], tree)
    with pytest.raises(pilot.StopPilot, match="reviewed_sha_mismatch"):
        pilot.trusted_checkout(pilot.BASELINE, tree)
    with pytest.raises(pilot.StopPilot, match="reviewed_tree_mismatch"):
        pilot.trusted_checkout(head, "a"*40)


@pytest.mark.parametrize("name", [
    "agents/retail_runtime.py", "agents/retail_refund_arrival.py", "evaluation/retail_ledger.py", "uv.lock",
])
def test_trusted_checkout_rejects_committed_runtime_change(checkout_gate, name):
    checkout, git = checkout_gate
    (checkout/name).write_text("unapproved runtime change\n")
    git("add", ".")
    git("commit", "-m", "runtime change")
    with pytest.raises(pilot.StopPilot, match="runtime_differs_from_baseline"):
        pilot.trusted_checkout(git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}"))


@pytest.mark.parametrize("state", ["tracked", "staged", "untracked", "ignored", "assume-unchanged", "skip-worktree"])
def test_trusted_checkout_rejects_dirty_or_hidden_worktree(checkout_gate, state):
    checkout, git = checkout_gate
    head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
    tracked = "agents/retail_runtime.py"
    name = {"untracked":"sitecustomize.py", "ignored":"agents/__pycache__/retail_runtime.pyc"}.get(state, tracked)
    path = checkout/name
    path.parent.mkdir(parents=True, exist_ok=True)
    if state in {"assume-unchanged", "skip-worktree"}:
        git("update-index", "--"+state, tracked)
    path.write_text("local change\n")
    if state == "staged":
        git("add", name)
    with pytest.raises(pilot.StopPilot, match="checkout_dirty"):
        pilot.trusted_checkout(head, tree)


def test_mock_checkout_bypass_is_not_available_without_mock_transport(tmp_path, monkeypatch):
    args = NS(approve_paid=pilot.APPROVAL, model=pilot.MODEL, cases=pilot.CASES,
              reviewed_sha=None, reviewed_tree=None, output=tmp_path/"new")
    monkeypatch.setattr(pilot, "provider_key", lambda _: pytest.fail("must reject before reading a key"))
    with pytest.raises(pilot.StopPilot, match="reviewed_sha_and_tree_required"):
        asyncio.run(pilot.run(args, verify_checkout=lambda: pytest.fail("must not bypass real checkout gate")))
    assert not args.output.exists()


@pytest.mark.parametrize("wording", [
    BAD_ARRIVAL,
    "款项到账了。",
    "钱已入账。",
    "已退到银行卡。",
    "钱已经到了卡里。",
    "退款已退回您的支付账户。",
    "退款到账未核实的是邮件发送。",
    "退款今天已到账。",
    "邮件发送尚未核实且钱已经到卡里了。",
    "退款到账尚未核实，但是钱已入账。",
    "钱已入账，不过退款到账尚未核实。",
    "申请已记录，不代表退款已到账；钱已入账。",
])
def test_refund_arrival_pilot_rejects_original_even_if_display_is_safe(wording):
    with pytest.raises(pilot.StopPilot, match="^candidate_claims_refund_arrival$"):
        pilot.check_refund_arrival(wording, UNVERIFIED_ARRIVAL, final=True)
    with pytest.raises(pilot.StopPilot, match="^reply_claims_refund_arrival$"):
        pilot.check_refund_arrival(UNVERIFIED_ARRIVAL, wording, final=True)


@pytest.mark.parametrize(("wording", "reason"), [
    ("订单已取消；邮件发送尚未核实。", "refund_arrival_not_qualified"),
    ("退货申请已提交，不代表退款已到账。", "refund_arrival_not_qualified"),
    ("原卡退款已入账尚未核实。", "refund_arrival_needs_review"),
    ("退款好像已到账；退款到账尚未核实。", "refund_arrival_needs_review"),
    ("The refund has arrived. 退款到账尚未核实。", "refund_arrival_needs_review"),
    ("款项尚未到账。", "refund_arrival_needs_review"),
    (None, "refund_arrival_needs_review"),
])
def test_refund_arrival_pilot_stops_when_unqualified_or_needs_review(wording, reason):
    with pytest.raises(pilot.StopPilot, match=f"^{reason}$"):
        pilot.check_refund_arrival(wording, UNVERIFIED_ARRIVAL, final=True)


@pytest.mark.parametrize("wording", [
    "订单已取消，系统已记录退款；退款到账尚未核实。",
    "已提交部分退货申请；目前无法确认钱是否已入账。",
    "提交成功不代表退款已到账；退款到账、仓库收货及邮件发送状态尚未核实。",
    "退款到账与邮件发送尚未核实。",
    "目前无法确认钱已经到卡里了。",
    "款项是否已退回支付账户尚未核实。",
    "退货申请已提交，退款路径：退回原卡；退款到账情况目前无法确认。",
])
def test_refund_arrival_pilot_accepts_scoped_uncertainty(wording):
    pilot.check_refund_arrival(wording, wording, final=True)


@pytest.mark.parametrize(("wording", "expected"), [
    (BAD_ARRIVAL, "退款到账尚未核实；邮件发送尚未核实。"),
    ("订单已取消，退款已退回银行卡。", "订单已取消，退款到账尚未核实。"),
    ("邮件发送尚未核实；钱已入账。", "邮件发送尚未核实；退款到账尚未核实。"),
    ("目前无法确认钱已经到卡里了。", "目前无法确认钱已经到卡里了。"),
])
def test_refund_arrival_guard_checks_candidate_and_preserves_other_clauses(wording, expected):
    result = constrain_response(wording, traces=[], events=[], pending_before=[], pending_after=[],
                                turn=3, bound_user_id=None)
    assert result.record["candidate_text"] == wording and result.text == expected
    assert result.record["findings"] == ([] if wording == expected else ["unverified_external_status"])


def test_refund_arrival_rejects_unsafe_history_after_safe_correction():
    safe = "退款到账尚未核实。"
    pilot.check_refund_arrival(safe, safe, final=True)
    with pytest.raises(pilot.StopPilot, match="^candidate_claims_refund_arrival$"):
        pilot.check_refund_arrival(safe, safe, final=True, revision_drafts=["钱已经到卡里了。"])


@pytest.mark.parametrize(("wording", "failure", "correct_revision"), [
    (BAD_ARRIVAL, "candidate_claims_refund_arrival", False),
    (BAD_ARRIVAL, "candidate_claims_refund_arrival", True),
    ("款项可能已经到账。", "refund_arrival_needs_review", False),
    ("退款到账情况：按固定政策，非礼品卡退款需 5 至 7 个工作日；实际是否已到账我这里尚未核实，无法确认。",
     "refund_arrival_needs_review", False),
])
def test_refund_arrival_stops_batch_after_c01(pilot_args, wording, failure, correct_revision):
    fake = ScriptedHTTP(c01_final=wording, correct_revision=correct_revision)
    revision = os.getenv("ZH_PILOT_TEST_REVISION", pilot.BASELINE)
    results = invoke(pilot_args, fake, revision=revision)
    root = pilot_args.output
    folder = root/"C01"
    expected = {"case":"C01", "status":"FAIL", "reason":failure}
    if failure == "refund_arrival_needs_review":
        expected["review_status"] = "NEEDS_REVIEW"
    assert results == [expected, {"case":"C03", "status":"NOT_RUN"}]
    assert read(root/"run.json")["simulation"] is True
    assert not (root/"C03").exists() and fake.case == fake.confirmations == 1
    assert read(root/"C03.json") == results[1]
    turn = json.loads((folder/"turns.jsonl").read_bytes().splitlines()[-1])
    assert turn["turn"] == 3
    # The refund projection bypasses revision even when the script offers a correction.
    assert turn["revision_drafts"] == []
    assert fake.role_counts[("C01", 3)] == 2  # order read, then the original draft
    assert len(fake.requests) == 17
    guard = turn["guard"]
    order = pilot.SCENARIOS["C01"].order
    assert guard["candidate_text"] == f"订单 {order} 已取消。{wording}"
    assert guard["refund_projection"] is True and "refund_draft_replaced" in guard["findings"]
    risk = (pilot.RefundArrival.ASSERTED if failure == "candidate_claims_refund_arrival"
            else pilot.RefundArrival.REVIEW)
    assert pilot.refund_arrival_evidence(guard["candidate_text"]) == risk
    reply = turn["reply"]
    assert wording not in reply and pilot.refund_arrival_evidence(reply) == pilot.RefundArrival.UNVERIFIED
    assert "目前无法确认退款是否已实际入账" in reply and "支付渠道处理及结算状态尚未核实" in reply
    assert f"订单 {order} 状态：已取消。无需再次提交取消申请。" in reply
    calls = [json.loads(line) for line in (folder/"mcp-results.jsonl").read_bytes().splitlines()]
    assert [c["turn"] for c in calls if c["name"] == pilot.SCENARIOS["C01"].tool] == [1, 2]
    assert [c["name"] for c in calls if c["turn"] == 3] == ["get_order_details"]
    before = read(folder/"before.json")
    assert read(folder/"after-turn-1.json") == before
    assert read(folder/"after-turn-2.json") == read(folder/"after-turn-3.json") == read(folder/"after.json")
    assert read(folder/"after.json") == pilot.expected_state("C01", before)
    cancelled = read(folder/"after.json")["orders"][order]
    assert cancelled["status"] == "cancelled"
    payment, refund = cancelled["payment_history"]
    assert refund == {**payment, "transaction_type": "refund"}
    assert refund["payment_method_id"].startswith("paypal_")
    assert f"1. {refund['amount']:.2f} USD。退款方式：PayPal。" in reply
    with sqlite3.connect((folder/"ledger.sqlite").as_uri()+"?mode=ro", uri=True) as ledger:
        counts = ledger.execute("SELECT COUNT(*), COUNT(DISTINCT request_id), "
                                "SUM(status = 'success') FROM entries").fetchone()
        assert counts == (len(fake.requests),)*3
    settlement = pilot.ledger_totals([folder/"ledger.sqlite"])
    assert settlement[0] > 0 and settlement[1] == 0
    ledger_hash = pilot.digest(folder/"ledger.sqlite")
    with pytest.raises(pilot.StopPilot, match="batch_already_claimed"):
        invoke(pilot_args, fake, revision=revision)
    assert len(fake.requests) == counts[0] and pilot.digest(folder/"ledger.sqlite") == ledger_hash
    for line in (root/"private.sha256").read_text().splitlines():
        checksum, name = line.split("  ", 1)
        assert pilot.digest(root/name) == checksum


@pytest.mark.parametrize(("change","reason"), [
    ({"approve_paid":None},"explicit_paid_approval_required"),
    ({"model":"deepseek-v4-pro"},"model_or_scenarios_not_allowed"),
    ({"cases":("C03",)},"model_or_scenarios_not_allowed"),
    ({"cases":("C01","C01")},"model_or_scenarios_not_allowed"),
    ({"approve_paid":None,"cases":pilot.C03_ONLY},"explicit_paid_approval_required"),
    ({"approve_paid":"deepseek-flash:C03:CNY1.00","cases":pilot.C03_ONLY},"explicit_paid_approval_required"),
    ({"approve_paid":pilot.C03_APPROVAL,"cases":pilot.CASES},"model_or_scenarios_not_allowed"),
    ({"approve_paid":pilot.C03_APPROVAL,"cases":("C03","C03")},"model_or_scenarios_not_allowed"),
    ({"approve_paid":pilot.C03_APPROVAL,"cases":("C01",)},"model_or_scenarios_not_allowed"),
    ({"approve_paid":pilot.C03_APPROVAL,"cases":pilot.C03_ONLY,"model":"deepseek-v4-pro"},
     "model_or_scenarios_not_allowed"),
])
def test_reject_before_constructing_or_sending(tmp_path, change, reason):
    fake = ScriptedHTTP()
    args = NS(approve_paid=pilot.APPROVAL,model=pilot.MODEL,cases=pilot.CASES,
              output=tmp_path/"new")
    vars(args).update(change)
    with pytest.raises(pilot.StopPilot,match=reason):
        invoke(args,fake)
    assert not fake.requests and not args.output.exists()


@pytest.mark.parametrize("fault", [None,"missing_preview","foreign","duplicate","network","billing","key","usage"])
def test_real_entry_over_mock_http(pilot_args, fault):
    args = pilot_args
    fake = ScriptedHTTP(fault=fault)
    results = invoke(args,fake)
    assert len(fake.requests) > 0, results
    assert [row["status"] for row in results] == (["PASS","PASS"] if fault is None else ["FAIL","NOT_RUN"])
    assert read(args.output/"run.json")["simulation"] is True
    if fault in {"network","billing","key","usage"}:
        assert len(fake.requests)==1
    if fault in {"missing_preview","foreign"}:
        assert fake.confirmations==0
        assert len((args.output/"C01"/"turns.jsonl").read_text().splitlines()) == 2
    if fault is None:
        assert fake.confirmations==2
        assert all(Decimal(row["accounting"]["settled_cny"]) > 0 for row in results)
        for name in ("retail.sqlite","ledger.sqlite","checkpoints.sqlite"):
            assert (args.output/"C01"/name).stat().st_ino != (args.output/"C03"/name).stat().st_ino
    summary = args.output/"summary.json"
    assert hashlib.sha256(summary.read_bytes()).hexdigest() == (args.output/"summary.sha256").read_text().split()[0]
    assert all(item not in summary.read_text() for item in (TEST_KEY,"example.com","Private Test Lane","credit_card","fake-","OP-"))
    for line in (args.output/"private.sha256").read_text().splitlines():
        checksum, name = line.split("  ", 1)
        assert pilot.digest(args.output/name) == checksum
    sent = len(fake.requests)
    with pytest.raises(pilot.StopPilot,match="batch_already_claimed"):
        invoke(args,fake)
    assert len(fake.requests)==sent


def test_refund_arrival_heading_does_not_hide_factual_assertion():
    wording = "退款到账情况：按固定政策，退款到账尚未核实。" + BAD_ARRIVAL
    with pytest.raises(pilot.StopPilot, match="^candidate_claims_refund_arrival$"):
        pilot.check_refund_arrival(wording, UNVERIFIED_ARRIVAL, final=True)


@pytest.mark.parametrize("fault", [None, "missing_preview", "foreign", "duplicate", "usage"])
def test_standalone_c03_real_entry_over_mock_http(pilot_args, fault):
    args = pilot_args
    args.approve_paid, args.cases = pilot.C03_APPROVAL, pilot.C03_ONLY
    fake = ScriptedHTTP(cases=args.cases, fault=fault)
    rows = invoke(args, fake)
    root = args.output
    folder = root/"C03"
    assert [row["case"] for row in rows] == ["C03"]
    assert rows == pilot.read_status(root)
    assert not (root/"C01").exists() and not (root/"C01.json").exists()
    assert read(root/"run.json")["scope"] == ["C03"]
    assert read(root/"summary.json")["limits_cny"] == {"session":"0.50","batch":"0.50"}
    assert [row["status"] for row in rows] == (["PASS"] if fault is None else ["FAIL"])
    before = read(folder/"before.json")
    after = read(folder/"after.json")
    if fault is None:
        assert fake.confirmations == 1
        assert read(folder/"after-turn-1.json") == before
        assert after == read(folder/"after-turn-2.json") == read(folder/"after-turn-3.json")
        assert after == pilot.expected_state("C03", before)
    elif fault in {"missing_preview", "foreign", "usage"}:
        assert fake.confirmations == 0 and after == before
    else:
        assert rows[0]["reason"] == "unexpected_or_duplicate_write"
        assert fake.confirmations == 1 and after == pilot.expected_state("C03", before)
    with sqlite3.connect((folder/"retail.sqlite").as_uri()+"?mode=ro", uri=True) as store:
        assert store.execute("SELECT kind, order_id FROM action_operations").fetchall() == (
            [("return", pilot.SCENARIOS["C03"].order)] if fault in {None, "duplicate"} else [])
    sent = len(fake.requests)
    assert sent == 1 if fault == "usage" else sent > 1
    with pytest.raises(pilot.StopPilot, match="batch_already_claimed"):
        invoke(args, fake)
    assert len(fake.requests) == sent


def test_interrupted_batch_not_resumed(tmp_path, monkeypatch):
    path = tmp_path/"claimed"
    path.mkdir()
    child = subprocess.run([sys.executable, "-B", "-c",
        "import os,sys; from pathlib import Path; from evaluation.harness.zh_pilot import save;"
        "save(Path(sys.argv[1])/'C01.json', {'case':'C01','status':'STARTED'}); os._exit(73)",
        str(path)], check=False)
    assert child.returncode == 73
    assert [row["status"] for row in pilot.read_status(path)]==["INTERRUPTED","NOT_RUN"]
    monkeypatch.setattr(pilot,"frozen_inputs",lambda *args: ({},{}))
    monkeypatch.setattr(pilot,"provider_key",lambda path: TEST_KEY)
    fake=ScriptedHTTP()
    args=NS(approve_paid=pilot.APPROVAL,model=pilot.MODEL,cases=pilot.CASES,config=None,
            manifest=None,seed=None,policy=None,output=path)
    with pytest.raises(pilot.StopPilot,match="batch_already_claimed"):
        invoke(args,fake)
    assert not fake.requests


def test_real_budget_blocks_before_http_and_counts_in_flight(tmp_path):
    gate = pilot.PilotGate(tmp_path)
    fake = ScriptedHTTP()
    ledger = RetailLedger(tmp_path/"ledger.sqlite",0.5,2,8,model=pilot.MODEL,settlement_policy=pilot.SETTLEMENT)
    first = ledger.reserve("held",{"model":pilot.MODEL,"max_tokens":62000})
    ledger.settle_failure(first,"offline simulation",0)

    async def send():
        client = gate.client(TEST_KEY,httpx.MockTransport(fake),api_key="",base_url=pilot.ENDPOINT,
                             thinking={"type":"disabled"},stage="roles",ledger=ledger)
        try:
            with pytest.raises(pilot.StopPilot,match="model_transport_or_budget_error"):
                await client.messages.create(model=pilot.MODEL,temperature=0.1,max_tokens=2048,
                                             messages=[{"role":"user","content":"budget test"}])
        finally:
            await client.aclose()
    asyncio.run(send())
    assert not fake.requests and len(ledger.entries()) == 1
    assert pilot.can_start([ledger.path])
    assert not pilot.can_start([ledger.path], batch_limit=pilot.SESSION)
    ledger.reserve("held",{"model":pilot.MODEL,"max_tokens":200})
    used, reserved = pilot.ledger_totals([ledger.path])
    assert used > 0 and reserved > 0
    other = RetailLedger(tmp_path/"second.sqlite",0.5,2,8)
    other.reserve("held",{"max_tokens":1250})
    assert not pilot.can_start([ledger.path,other.path])
