import asyncio
from decimal import Decimal
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from evaluation.harness import zh_pilot as pilot
from evaluation.retail_ledger import RetailLedger

TEST_KEY = "do-not-publish-test-key"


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
    def __init__(self, *, fault=None):
        self.requests = []
        self.fault = fault
        self.actions = {}
        self.role_counts = {}
        self.turn = 0
        self.case = 0
        self.confirmations = 0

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
            block = self.text({"add":[],"drop":[],"link":[]})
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
            case = pilot.CASES[self.case-1]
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
                block = self.text(f"订单 {scenario.order} {label}。退款到账尚未核实。" if self.turn==3 else "请查看已核实的办理记录。")
        usage = {"input_tokens":32,"output_tokens":4,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}
        if self.fault=="usage":
            usage["output_tokens"] = 99999
        return httpx.Response(200,json={"id":f"fake-{seq}","type":"message","role":"assistant",
            "model":pilot.MODEL,"content":[block],"stop_reason":"tool_use" if block["type"]=="tool_use" else "end_turn",
            "stop_sequence":None,"usage":usage})


def invoke(args, fake):
    return asyncio.run(pilot.run(args, transport=httpx.MockTransport(fake),
                                  verify_checkout=lambda:pilot.BASELINE))


@pytest.mark.parametrize(("change","reason"), [
    ({"approve_paid":None},"explicit_paid_approval_required"),
    ({"model":"deepseek-v4-pro"},"model_or_scenarios_not_allowed"),
    ({"cases":("C03",)},"model_or_scenarios_not_allowed"),
    ({"cases":("C01","C01")},"model_or_scenarios_not_allowed"),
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
    ledger.reserve("held",{"model":pilot.MODEL,"max_tokens":200})
    used, reserved = pilot.ledger_totals([ledger.path])
    assert used > 0 and reserved > 0
    other = RetailLedger(tmp_path/"second.sqlite",0.5,2,8)
    other.reserve("held",{"max_tokens":1250})
    assert not pilot.can_start([ledger.path,other.path])
