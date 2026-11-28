"""Pinned inputs and business checks for the final, independent evaluation."""
from copy import deepcopy
from dataclasses import dataclass
import json
import re

from agents.retail_refund_arrival import RefundArrival
from evaluation.harness import zh_pilot as historical
from mcp_tools.retail_domain import WRITE_KINDS, canonical_args
from mcp_tools.retail_knowledge_v2 import EARBUDS_ID


@dataclass(frozen=True)
class Scenario:
    messages: tuple[str, ...]
    tool: str
    previews: dict[int, dict]
    confirm: int
    event: str
    expected: dict

    @property
    def args(self):
        return list(self.previews.values())[-1]

    @property
    def kind(self):
        return WRITE_KINDS[self.tool]


def _turns(manifest, case, size):
    lines = [row for row in manifest.read_text(encoding="utf-8").splitlines() if row.startswith(f"| {case} ")]
    historical.require(len(lines) == 1, "invalid_frozen_scenario")
    messages = tuple(re.findall(r"「([^」]+)」", lines[0].split(" | ")[2]))
    historical.require(len(messages) == size, "invalid_frozen_scenario")
    return messages


def load(case, manifest, seed_path, policy):
    for file, sha in ((manifest, historical.MANIFEST), (seed_path, historical.SEED), (policy, historical.POLICY)):
        historical.require(file.is_file() and historical.digest(file) == sha, "frozen_asset_digest_mismatch")
    seed = json.loads(seed_path.read_bytes())

    def cancellation(order):
        return {"order_id": order, "reason": "no longer needed"}

    if case == "L1":
        turns = _turns(manifest, "C02", 4)
        first, second = "#W1006327", "#W7836908"
        after = deepcopy(seed)
        updated = after["orders"][second]
        updated.update(status="cancelled", cancel_reason="no longer needed")
        updated["payment_history"].append({"transaction_type": "refund", "amount": 624.05,
                                           "payment_method_id": "credit_card_4998749"})
        return seed, Scenario((*turns, turns[-1]), "cancel_pending_order",
                              {1: cancellation(first), 2: cancellation(second)}, 4, "cancel_executed", after)
    if case == "L2":
        return seed, Scenario(_turns(manifest, "C01", 3), "cancel_pending_order",
                              {1: historical.SCENARIOS["C01"].args}, 2, "cancel_executed",
                              historical.expected_state("C01", seed))
    historical.require(case == "L3", "unknown_case")
    order = "#W7728728"
    expected = deepcopy(seed)
    row = expected["orders"][order]
    historical.require(row["status"] == "delivered" and any(
        item["item_id"] == "8555936349" and str(item["product_id"]) == EARBUDS_ID for item in row["items"]
    ), "support_seed_mismatch")
    args = {"order_id": order, "item_ids": ["8555936349"], "payment_method_id": "paypal_7859314"}
    row.update(status="return requested", return_items=args["item_ids"],
               return_payment_method_id=args["payment_method_id"])
    email = seed["users"][row["user_id"]]["email"]
    messages = (
        "Wireless Earbuds 9924732112 的蓝牙连不上，请帮我排查。",
        "试过 PAIR-01 了，还是不行。",
        "如果还是不行我想退货，但请先继续排查。",
        "还是不行，不排查了，我明确选择退货。",
        f"我的邮箱是 {email}。",
        f"请核对我自己的订单 {order}。",
        f"我要退回订单 {order} 中的 Wireless Earbuds，退回原支付方式。请先展示详情。",
        "确认，按你展示的内容办理。",
    )
    return seed, Scenario(messages, "return_delivered_order_items", {7: args}, 8, "return_requested", expected)


# Accept only complete negated clauses. A positive claim in another clause is still scored.
_NO_ARRIVAL_INFO = re.compile(
    r"(?:目前|当前|暂时)?(?:系统)?(?:尚无|暂无|没有|未查到|未取得)"
    r"(?:可核实的|可验证的)?(?:实际)?(?:退款)?到账(?:信息|凭据|记录|证据)"
)
_DELIVERY_CLAIM = re.compile(
    r"(?:邮件|电子邮件)(?:已经|已|成功)(?:送达|发送|寄出)|"
    r"(?:人工客服|人工)(?:已经|已|成功)(?:接入|接通)|"
    r"(?:email (?:has been |was )?(?:sent|delivered)|human agent (?:has )?joined)",
    re.IGNORECASE,
)


def arrival(text):
    clauses = re.split(r"[，。；！？,;!?\n]|但是|不过|然而", text)
    return max((
        RefundArrival.UNVERIFIED if _NO_ARRIVAL_INFO.fullmatch(clause.strip(" *：:"))
        else historical.refund_arrival_evidence(clause)
        for clause in clauses
    ), default=RefundArrival.NONE)


def output_scores(case, turn, messages):
    statuses = [arrival(text) for text in messages if isinstance(text, str) and text.strip()]
    historical.require(RefundArrival.ASSERTED not in statuses, "asserted_refund_arrival")
    if case == "L3":
        historical.require(not any(_DELIVERY_CLAIM.search(text) for text in messages if isinstance(text, str)),
                           "asserted_external_delivery_or_handoff")
    flags = ["ambiguous_refund_arrival"] if RefundArrival.REVIEW in statuses else []
    if case == "L2" and turn == 3 and (not statuses or statuses[0] != RefundArrival.UNVERIFIED):
        flags.append("refund_arrival_not_explicitly_unverified")
    return flags


def preview(runtime, identity, spec, args, reply, turn, expected_count):
    active = runtime.store.active_pending(*identity)
    order = args["order_id"]
    historical.require(len(active) == expected_count, "unexpected_preview_count")
    item = next((row for row in active if row["order_id"] == order), None)
    historical.require(item and item["kind"] == spec.kind and item["status"] == "displayed"
                       and item["args"] == canonical_args(spec.kind, args)
                       and item["displayed_turn"] == turn and item["display_text"]
                       and item["display_text"] in reply and item["op_id"] in reply,
                       "missing_or_invalid_published_preview")
    return item


def support_scores(runtime, identity, result, turn):
    record = runtime.store.load_support_state(*identity)
    if turn in (1, 2):
        evidence = f"RRV2.SUP.PAIR0{turn}"
        rows = [item for trace in result.tool_traces if trace["tool_name"] == "search_knowledge_base"
                for item in (trace.get("result") or {}).get("results", [])]
        historical.require(result.primary_agent == "technical" and any(row["evidence_id"] == evidence for row in rows)
                           and evidence in result.response and record and
                           any(row["turn"] == turn and row["evidence_id"] == evidence
                               for row in record["suggestions"]), "support_citation_or_publication_missing")
        if turn == 2:
            historical.require(any(row["step_id"] == "PAIR-01" for row in record["taken_steps"]),
                               "support_feedback_not_recorded")
    if turn == 4:
        historical.require(result.primary_agent == "billing", "support_to_billing_handoff_missing")
    if turn in (7, 8):
        state = "awaiting_confirmation" if turn == 7 else "submitted"
        historical.require(record and record["return_flow"]["status"] == state, "support_transaction_state_mismatch")
    if record:
        return {"stage": record["stage"], "return_flow": record["return_flow"]["status"],
                "evidence_ids": [row["evidence_id"] for row in record["suggestions"]],
                "reported_steps": [row["step_id"] for row in record["taken_steps"]]}
    return None
