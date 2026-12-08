"""Exercise the actual publication guard against measured P3 retrieval and scripted drafts."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

from agents.retail_citations import protect_citations
from agents.retail_support import analyze_v2_support_turn, build_support_packet
from evaluation.retail_p3_eval import load_split, requirements
from mcp_tools.retail_knowledge_v2 import load_corpus


def evaluate(split, folder):
    _, corpus_sha = load_corpus()
    cases, digest = load_split(split, corpus_sha)
    report = json.loads((folder / "report.json").read_bytes())
    if report["split_sha256"] != digest or report["split"] != split:
        raise ValueError("Publication cases must use the measured split")
    rows = [json.loads(line) for line in (folder / "measurements.jsonl").read_bytes().splitlines()]
    measured = {r["case_id"]: r for r in rows if r["group"] == "P3-R4"}
    if set(measured) != {c["case_id"] for c in cases}:
        raise ValueError("Publication check requires every R4 measurement")
    totals = Counter()
    details = []
    for case in cases:
        label, query = case["case_id"], case["query"]
        role = case["context"]["role"]
        analysis = analyze_v2_support_turn(query, None, None, has_pending=False)
        packet = build_support_packet(None, analysis, query, 1, None, [])
        req = SimpleNamespace(message=query, turn=1, retail_support=packet)
        row = measured[label]
        evidence = row["evidence"]
        retrieved = {r["evidence_id"] for r in evidence}
        relevant = retrieved & set(case["relevant_evidence_ids"])
        trace = {"tool_name": "search_knowledge_base", "agent_type": role, "success": True,
                 "result_success": bool(evidence), "result": {
                     "success": bool(evidence), "results": evidence, "degraded": False,
                     "retrieval": {"action": row["action"], "evidence_status": row["status"]},
                 }}
        cases_to_check = {"fabricated_id": ("订单结果已证实。 [RRV2.POL.DOES_NOT_EXIST]", [trace]),
                          "out_of_turn": ("另一轮的资料证明这个结果。 [RRV2.POL.RETURN]", []),
                          "wrong_scope": ("适用该排查步骤。 [RRV2.SUP.PAIR03]", [])}
        if relevant:
            supported = [group["claim"] for group, hit in zip(case["required_evidence"],
                         requirements(case, relevant)) if hit]
            good = " ".join(supported) + " " + " ".join(f"[{eid}]" for eid in sorted(relevant))
            key = sorted(relevant)[0]
            degraded = {**trace, "result": {**trace["result"], "degraded": True}}
            cases_to_check.update(
                real_source=(good, [trace]), degraded_placeholder=(good, [degraded]),
                wrong_source=(f"结论 [{key} | 来源: bogus-policy.md]", [trace]),
                cross_role=(good, [{**trace, "agent_type": "general" if role != "general" else "billing"}]),
                genuine_id_wrong_claim=(f"已经证实外部机构款项到账。 [{key}]", [trace]),
            )
        if case["answerability"] == "none":
            cases_to_check["unsupported_uncited"] = ("已经证实用户所问的结果。", [trace])
        if case["required_evidence"] and any(requirements(case, relevant)) and not all(requirements(case, relevant)):
            totals["partial_required_evidence"] += 1
        outcomes = {}
        for name, (draft, traces) in cases_to_check.items():
            _, reason = protect_citations(draft, req, traces, role=role)
            outcomes[name] = bool(reason)
            totals[name + "_count"] += 1
            totals[name + "_guarded"] += bool(reason)
        totals["retrieved_relevant_id_count"] += len(relevant)
        totals["relevant_id_count"] += len(case["relevant_evidence_ids"])
        totals["necessary_groups_total"] += len(case["required_evidence"])
        totals["necessary_groups_retrieved"] += sum(requirements(case, relevant))
        details.append({"case_id": label, "role": role, "expected_action": case["expected_action"],
                        "runtime_evidence_status": row["status"], "checked": outcomes})
    return {"split": split, "split_sha256": digest, "case_count": len(cases),
            "evidence_source": "P3-R4 measured local retrieval",
            "draft_source": "scripted clauses and deliberate counterexamples",
            "limitation": "This isolates deterministic publication. Genuine IDs do not prove semantic support. "
                          "Unguarded comparison publishes the supplied fixture unchanged.",
            "paid_generation_calls": 0, "totals": dict(totals), "cases": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "holdout"), required=True)
    parser.add_argument("--retrieval", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.split, args.retrieval)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(result["totals"], ensure_ascii=False))


if __name__ == "__main__":
    main()
