"""Deterministic citation provenance checks for Adaptive RAG."""
from __future__ import annotations

import re

from agents.retail_tools import retail_v2_evidence_applicable, retail_v2_pairing_question
from mcp_tools.adaptive_retrieval import adaptive_scope, frozen_evidence, pairing_scope, plan_query
from mcp_tools.retail_evidence import ground_policy, has_explicit_write_intent, policy_topic, risky_unverified_claim

_CITATION = re.compile(r"(?<![\w.])RRV2\.[a-z0-9_.-]*", re.I | re.ASCII)
_SOURCE = re.compile(r"(RRV2\.[A-Z0-9_.-]+)[ \t]*(?:[|,，][ \t]*)?(?:来源|source)[ \t]*[:：][ \t]*([a-z0-9_./-]+)", re.I)
_FIELDS = ("content", "source_refs", "policy_release", "policy_commit", "scope",
           "source_kind", "product_id", "issue", "step_id", "support_version")
_AUTH_READS = {"get_order_details", "get_product_details", "get_user_details",
               "list_all_product_types", "find_user_id_by_email", "find_user_id_by_name_zip"}
_MESSAGES = {
    "clarify": ("请补充商品名称或编号、遇到的现象，或想核实的具体问题。",
                "Please provide the product or describe the issue you want to verify."),
    "business_tool": ("这个实时事实需要通过授权业务工具核实。当前公开资料无法确认。",
                      "This live fact requires a verified business lookup. Public sources cannot confirm it."),
    "refuse_external": ("本地记录无法核实这个外部事件或发生时间。",
                        "Local records cannot verify that external event or its timing."),
    "out_of_scope": ("现有公开资料没有支持这一问题的结论或专用步骤。",
                     "The public material does not support a conclusion or procedure for this issue."),
    "default": ("本轮可用资料不足以核实这个结论。", "The available evidence does not verify this conclusion."),
}


def _knowledge(trace):
    return trace.get("tool_name") == "search_knowledge_base" and trace.get("success") is True


def _valid_result(trace):
    result = trace.get("result")
    return (trace.get("result_success") is True and isinstance(result, dict)
            and result.get("success") is True and not result.get("degraded")
            and isinstance(result.get("results"), list))


def _allowed(req, traces, role):
    packet = getattr(req, "retail_support", None) or {}
    frozen = frozen_evidence()
    allows_pairing = pairing_scope(packet)
    if not packet and not getattr(req, "retail_support_enabled", False):
        allows_pairing = retail_v2_pairing_question(req.message)
    plan = plan_query(req.message, packet, technical=role == "technical", allow_pairing=allows_pairing)
    products, pairing = plan.products, plan.pairing

    def scoped(row, technical):
        return (row is not None and retail_v2_evidence_applicable(row, pairing, technical)
                and adaptive_scope(row, products))

    verified = {}
    for trace in traces:
        if not _knowledge(trace) or not _valid_result(trace):
            continue
        source_role = str(trace.get("agent_type") or "").rsplit("_", 1)[-1]
        if role is not None and source_role != role:
            continue
        for item in trace["result"]["results"]:
            if not isinstance(item, dict):
                continue
            key = item.get("evidence_id")
            if not isinstance(key, str):
                continue
            row = frozen.get(key)
            if (scoped(row, source_role == "technical") and not (item.get("fallback") or item.get("degraded"))
                    and all((item.get(f) or "") == (row.get(f) or "") for f in _FIELDS)):
                verified[key] = row

    if pairing:
        work = packet.get("work_record") or {}
        for item in work.get("suggestions", ()):
            key = item.get("evidence_id")
            row = frozen.get(key) if isinstance(key, str) else None
            if (row and row["scope"] == "earbuds_pairing" and item.get("source") == "displayed_assistant_text"
                    and item.get("step_id") == row.get("step_id")
                    and type(item.get("turn")) is int and 0 < item["turn"] < req.turn
                    and scoped(row, role == "technical")):
                verified[key] = row
        for handoff in packet.get("role_handoffs", ()):
            if (handoff.get("source") != "actual_supporting_role_response"
                    or handoff.get("source_role") != "technical" or handoff.get("target_role") != "billing"
                    or role not in (None, "billing") or handoff.get("source_turn") != req.turn
                    or handoff.get("target_turn") != req.turn):
                continue
            for key in handoff.get("evidence_ids", ()):
                row = frozen.get(key) if isinstance(key, str) else None
                if row and row["scope"] == "earbuds_pairing" and scoped(row, False):
                    verified[key] = row
    return verified


async def collect_policy_evidence(req, tool, role):
    """Use the role's normal knowledge tool once and render verified policy facts."""
    import time

    from agents.retail_tools import RetailV2KnowledgeTool
    from monitor import live_events

    traces = []
    if isinstance(tool, RetailV2KnowledgeTool) and role != "technical":
        args = {"query": req.message, "top_k": 5}
        started = time.monotonic()
        result = await tool.handler(req, args)
        trace = {"agent_type": role, "tool_name": tool.name, "input": args, "success": True,
                 "result_success": result.get("success") is True, "result": result,
                 "latency_ms": round((time.monotonic() - started) * 1000, 1),
                 "source": "policy_evidence_gate"}
        traces.append(trace)
        live_events.emit("tool", tool.name, agent=role, input=args, result=result,
                         success=True, result_success=trace["result_success"],
                         latency_ms=trace["latency_ms"], source="policy_evidence_gate")
    packet = req.retail_support
    plan = plan_query(req.message, packet, allow_pairing=pairing_scope(packet))
    text = ground_policy(req.retail_policy_topic, _allowed(req, traces, role), pairing=plan.pairing)
    return text, traces


def protect_citations(text, req, traces, *, role=None, language="zh"):
    """Block unsupported drafts and leave authoritative transaction rendering to Response Guard."""
    role = str(role).rsplit("_", 1)[-1] if role is not None else None
    matches = [m.group().rstrip(".").upper() for m in _CITATION.finditer(text)]
    action = "default"
    reason = ""
    allowed = _allowed(req, traces, role) if matches else None
    if matches:
        if any(key not in allowed for key in matches):
            reason = "unverified_evidence_id"
        for key, claimed in _SOURCE.findall(text):
            row = allowed.get(key.upper().rstrip("."))
            if row and claimed not in {ref.get(field) for ref in row["source_refs"] for field in ("source_id", "path")}:
                reason = "evidence_source_mismatch"
    topic = policy_topic(req.message)
    if not reason and language != "en" and topic in {"return", "return_method", "cancel", "refund_estimate"}:
        has_v31_retrieval = any(
            _knowledge(t) and isinstance(t.get("result"), dict)
            and "required_groups" in (t["result"].get("retrieval") or {})
            for t in traces
        )
        if has_v31_retrieval or getattr(req, "retail_citation_guard", None):
            packet = getattr(req, "retail_support", None)
            plan = plan_query(req.message, packet, technical=role == "technical",
                              allow_pairing=pairing_scope(packet))
            grounded = ground_policy(topic, allowed if allowed is not None else _allowed(req, traces, role),
                                     pairing=plan.pairing)
            if grounded is not None:
                if grounded == text:
                    return grounded, ""
                return grounded, "policy_grounded" if " [RRV2." in grounded else "policy_evidence_missing"
    pure_external_refund = (
        topic == "external_refund"
        and not getattr(req, "retail_pending", None)
        and not getattr(req, "retail_plan", None)
        and not has_explicit_write_intent(req.message)
    )
    if not reason and (pure_external_refund or risky_unverified_claim(text)):
        action = "refuse_external" if pure_external_refund else "default"
        reason = "unverified_high_risk_claim"
    if not reason and not matches and not any(
            t.get("tool_name") in _AUTH_READS and t.get("result_success") is True for t in traces):
        outcomes = [(t.get("result") or {}).get("retrieval") for t in traces
                    if _knowledge(t) and isinstance(t.get("result"), dict)]
        outcomes = [outcome for outcome in outcomes if isinstance(outcome, dict)]
        if outcomes and all(o.get("evidence_status") in {"insufficient", "unknown"} for o in outcomes) and not any(
            _knowledge(t) and _valid_result(t) for t in traces
        ):
            action = outcomes[-1].get("action") or "default"
            reason = "insufficient_evidence"
        elif outcomes and any(_knowledge(t) and _valid_result(t) for t in traces):
            reason = "missing_evidence_citation"
    if not reason:
        return text, ""
    replaced = _MESSAGES.get(action, _MESSAGES["default"])[language == "en"]
    return replaced, reason
