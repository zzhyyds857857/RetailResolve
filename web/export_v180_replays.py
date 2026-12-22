"""Project verified v1.8.0 CN-Retail-20 (C16 + C18) traces into public, read-only replays."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from typing import Any

from api.web_console import graph_spec
from web.export_p5c_replays import PRIVATE_READS, USAGE, public_order, redact_text

TZ_SHANGHAI = timezone(timedelta(hours=8))
QUANT = Decimal("0.00000001")
C16_OUTPUT = "11-v180-c16-homepod-return"
C18_OUTPUT = "12-v180-c18-ax55-hybrid-rag"
DEFAULT_GIT_SHA = "7a60fc32da2c6f29b65ceaff4b49fc0daf73b20a"


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def verify_sha256sums(evidence_dir: Path) -> tuple[bytes, dict[str, str]]:
    """Verify every sealed evidence file against SHA256SUMS before reading."""
    raw = (evidence_dir / "SHA256SUMS").read_bytes()
    hashes: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        expected, name = line.split(None, 1)
        name = name.strip()
        file_bytes = (evidence_dir / name).read_bytes()
        if digest(file_bytes) != expected:
            raise ValueError(f"SHA-256 mismatch for sealed evidence file: {name}")
        hashes[name] = expected
    return raw, hashes


def _iso_from_ns(ts_ns: int) -> tuple[float, str]:
    dt = datetime.fromtimestamp(ts_ns / 1e9, tz=TZ_SHANGHAI)
    return round(dt.timestamp(), 3), dt.isoformat(timespec="seconds")


def _sum_usage(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {key: sum(int((row.get("usage") or {}).get(key, 0)) for row in rows) for key in USAGE}


def _sum_cost(rows: list[dict[str, Any]]) -> Decimal:
    return sum((Decimal(str(row["paid_cny"])) for row in rows), Decimal(0)).quantize(QUANT)


def _slice_case_settles(
    evidence_dir: Path,
    summary: dict[str, Any],
    settles: list[dict[str, Any]],
    target_case: str,
) -> list[dict[str, Any]]:
    prev = 0
    for cid in sorted((summary.get("cases") or {}).keys()):
        rep = json.loads((evidence_dir / f"{cid.lower()}_report.json").read_text(encoding="utf-8"))
        cur = int(rep["budget_snapshot"]["requests_total"])
        if cid == target_case:
            return settles[prev:cur]
        prev = cur
    raise ValueError(f"Case {target_case} not found in batch_summary.json")


def _partition_case_turns(case_settles: list[dict[str, Any]], expected_turns: int) -> list[list[dict[str, Any]]]:
    turns: list[list[dict[str, Any]]] = []
    for idx, row in enumerate(case_settles):
        stage = row.get("stage")
        starts_turn = (
            stage == "confirm"
            or (stage == "plan" and (idx == 0 or case_settles[idx - 1].get("stage") != "confirm"))
        )
        if starts_turn or not turns:
            turns.append([row])
        else:
            turns[-1].append(row)
    if len(turns) != expected_turns:
        raise ValueError(f"Expected {expected_turns} turn groups, got {len(turns)}")
    return turns


def _base_capabilities(model: str, budget_cap_cny: float) -> dict[str, Any]:
    return {
        "profile": "full",
        "agent_mode": "multi",
        "workflow": "langgraph",
        "context": "compiled",
        "context_strategy": "legacy",
        "skills": "on_demand",
        "memory_recall": "legacy",
        "model": model,
        "budget_cny": budget_cap_cny,
        "pricing_policy": "deepseek_flash_peak_cny_20261215",
        "configured": {
            "knowledge": True,
            "memory": True,
            "support": True,
            "request_plan": True,
            "publish_revision": True,
            "profile": False,
            "task_facts": False,
            "semantic_routing": False,
        },
        "retrieval": {
            "strategy": "relevance",
            "embedding": "qwen",
            "mode": "hybrid",
            "reranker": "qwen",
        },
    }


def _workflow_for_turn(role: str, *, displayed: bool = False, executed: bool = False) -> dict[str, Any]:
    role_node = role if role in {"general", "technical", "billing", "escalation"} else "general"
    if displayed:
        return {
            "node_path": [
                "prepare_state", "route_agent", "select_role", role_node,
                "handoff_role", "compose_roles", "update_result", "wait_user",
            ],
            "phase": "awaiting_confirmation",
            "handoffs": [],
            "resumed": False,
            "waiting_reason": "awaiting_confirmation",
        }
    if executed:
        return {
            "node_path": [
                "resume_input", "prepare_state", "route_agent", "select_role", role_node,
                "handoff_role", "compose_roles", "update_result",
            ],
            "phase": "complete",
            "handoffs": [],
            "resumed": True,
            "waiting_reason": "",
        }
    return {
        "node_path": [
            "prepare_state", "route_agent", "select_role", role_node,
            "handoff_role", "compose_roles", "update_result",
        ],
        "phase": "complete",
        "handoffs": [],
        "resumed": False,
        "waiting_reason": "",
    }


def _collect_private_values(traces: list[dict[str, Any]], db_after: dict[str, Any]) -> set[str]:
    values: set[str] = set()
    user_payload = (db_after.get("before_user") or {}).get("payload") or {}
    uid = user_payload.get("user_id")
    if isinstance(uid, str) and uid.strip():
        values.add(uid.strip())
    email = user_payload.get("email")
    if isinstance(email, str) and email.strip():
        values.add(email.strip())
    for turn in traces:
        guard = turn.get("guard") or {}
        owner = guard.get("refund_focus_owner")
        if isinstance(owner, str) and owner.strip():
            values.add(owner.strip())
        for tool in turn.get("tools") or []:
            res = tool.get("result") or {}
            order = res.get("order") if isinstance(res, dict) else None
            if isinstance(order, dict):
                ouid = order.get("user_id")
                if isinstance(ouid, str) and ouid.strip():
                    values.add(ouid.strip())
    return values


def _tool_observations(
    turn_trace: dict[str, Any],
    *,
    rag_telemetry: dict[str, Any] | None = None,
    rag_report: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    observations: list[dict[str, Any]] = []
    for trace in turn_trace.get("tools") or []:
        result = trace.get("result") if isinstance(trace.get("result"), dict) else {}
        item: dict[str, Any] = {
            "name": trace["tool_name"],
            "role": trace.get("agent_type") or turn_trace.get("route"),
            "blocked": bool(trace.get("skipped") or trace.get("blocked_by") or trace.get("not_executed")),
            "success": result.get("success"),
            "source": trace.get("source"),
        }
        for key in ("action_status", "op_id", "order_id"):
            if key in result and result[key] is not None:
                item[key] = result[key]
        if item["name"] == "load_skill" and result.get("success"):
            item["skill"] = result.get("skill")
        if item["name"] == "search_knowledge_base" and result.get("success") and rag_telemetry and rag_report:
            item["retrieval"] = {
                "strategy": "relevance",
                "configured_strategy": "relevance",
                "action": "hybrid_rerank",
                "recall_calls": len(rag_telemetry.get("bm25_calls") or []),
                "rewrite_calls": 1,
                "rerank_calls": len(rag_telemetry.get("reranker_calls") or []),
                "rerank_status": "reranked" if result.get("reranked") else "skipped",
                "final_ids": list(rag_report.get("returned_ids") or []),
                "evidence_status": "grounded",
            }
        observations.append(item)
    return observations


def build_c16_replay(
    summary: dict[str, Any],
    report: dict[str, Any],
    traces: list[dict[str, Any]],
    turn_settles: list[list[dict[str, Any]]],
    db_after: dict[str, Any],
    rag_telemetry: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int], Decimal]:
    if report.get("status") != "PASS" or len(traces) != 4 or len(turn_settles) != 4:
        raise ValueError("C16 report or trace counts are inconsistent")

    private_values = _collect_private_values(traces, db_after)
    state: dict[str, Any] = {
        "bound_user": "sandbox-customer",
        "business": {"users": {"sandbox-customer": {"user_id": "sandbox-customer"}}, "orders": {}, "products": {}},
        "state": {"retail_events": {}, "pending_actions": {}, "confirmation_decisions": {}},
    }
    model = (turn_settles[0][0].get("provider_meta") or {}).get("model") or "deepseek-flash"
    events: list[dict[str, Any]] = [
        {
            "type": "session",
            "id": "v180-c16",
            "mode": "multi",
            "language": "zh",
            "capture": "evaluation_trace",
            "graph": graph_spec("multi"),
            "snapshot": deepcopy(state),
            "capabilities": _base_capabilities(model, float(summary["budget"]["budget_cap_cny"])),
        }
    ]

    cumulative_cost = Decimal(0)
    op = (db_after.get("action_operations") or [{}])[0]
    op_id = op["op_id"]
    order_id = op["order_id"]
    item_ids = list((op.get("args") or {}).get("item_ids") or ["9800000202"])

    for idx, (turn_trace, settles) in enumerate(zip(traces, turn_settles), start=1):
        events.append({
            "type": "turn_start",
            "turn": idx,
            "message": redact_text(turn_trace["message"], private_values),
        })
        observations = _tool_observations(
            turn_trace,
            rag_telemetry=rag_telemetry if idx == 1 else None,
            rag_report=report.get("rag") if idx == 1 else None,
        )
        changes: list[dict[str, Any]] = []
        outcomes: list[str] = []

        for tool in turn_trace.get("tools") or []:
            result = tool.get("result") if isinstance(tool.get("result"), dict) else {}
            if tool.get("tool_name") == "get_order_details" and result.get("success") and isinstance(result.get("order"), dict):
                order = public_order(result["order"])
                state["business"]["orders"][order["order_id"]] = order

        if idx == 3:
            outcomes.append("displayed")
            for ev_idx, ev_type in ((1, "return_prepared"), (2, "return_displayed")):
                state["state"]["retail_events"][str(ev_idx)] = {
                    "event_id": ev_idx,
                    "event_type": ev_type,
                    "order_id": order_id,
                    "op_id": op_id,
                    "payload": {"turn": 3} if ev_type == "return_displayed" else {},
                }
                changes.append({"group": "state", "table": "retail_events", "key": str(ev_idx), "op": "added"})
            state["state"]["pending_actions"] = {
                op_id: {
                    "op_id": op_id,
                    "kind": "return",
                    "status": "displayed",
                    "order_id": order_id,
                    "amount": "1099.00",
                    "displayed_turn": 3,
                }
            }
        elif idx == 4:
            outcomes.append("executed")
            state["state"]["retail_events"]["3"] = {
                "event_id": 3,
                "event_type": "return_requested",
                "order_id": order_id,
                "op_id": op_id,
                "payload": {"amount_cents": 109900, "kind": "return", "item_ids": item_ids},
            }
            changes.append({"group": "state", "table": "retail_events", "key": "3", "op": "added"})
            state["state"]["pending_actions"] = {}
            state["state"]["confirmation_decisions"][op_id] = {
                "op_id": op_id,
                "turn": 4,
                "approved": 1,
                "source": "classifier",
            }
            if order_id in state["business"]["orders"]:
                before = deepcopy(state["business"]["orders"][order_id])
                state["business"]["orders"][order_id]["status"] = "return requested"
                state["business"]["orders"][order_id]["return_items"] = item_ids
                changes.append({
                    "group": "business",
                    "table": "orders",
                    "key": order_id,
                    "op": "changed",
                    "fields": [
                        {"path": "status", "before": before.get("status"), "after": "return requested"},
                        {"path": "return_items", "before": before.get("return_items"), "after": item_ids},
                    ],
                })

        turn_cost = _sum_cost(settles)
        cumulative_cost = (cumulative_cost + turn_cost).quantize(QUANT)
        ts, captured_at = _iso_from_ns(settles[-1]["ts_ns"])
        guard = turn_trace.get("guard") or {}
        events.append({
            "type": "turn_end",
            "turn": idx,
            "ts": ts,
            "response": redact_text(turn_trace["reply"], private_values),
            "success": True,
            "primary_agent": turn_trace["route"],
            "latency_ms": float(turn_trace["elapsed_ms"]),
            "cost_cny": float(turn_cost),
            "session_cost_cny": float(cumulative_cost),
            "operation_outcomes": outcomes,
            "response_guard": {"mode": guard.get("mode", "checked"), "findings": list(guard.get("findings") or [])},
            "evaluation": {
                "captured_at": captured_at,
                "model_requests": len(settles),
                "usage": _sum_usage(settles),
                "tools": observations,
                "private_reads": sum(t["name"] in PRIVATE_READS and t["success"] is True for t in observations),
                "transactions": sum(o == "executed" for o in outcomes),
                "workflow": _workflow_for_turn(turn_trace["route"], displayed=(idx == 3), executed=(idx == 4)),
                "snapshot": deepcopy(state),
                "changes": changes,
            },
        })

    all_settles = [s for group in turn_settles for s in group]
    return events, _sum_usage(all_settles), cumulative_cost


def build_c18_replay(
    summary: dict[str, Any],
    report: dict[str, Any],
    traces: list[dict[str, Any]],
    turn_settles: list[list[dict[str, Any]]],
    db_after: dict[str, Any],
    rag_telemetry: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, int], Decimal]:
    if report.get("status") != "PASS" or len(traces) != 1 or len(turn_settles) != 1:
        raise ValueError("C18 report or trace counts are inconsistent")

    turn_trace = traces[0]
    settles = turn_settles[0]
    private_values = _collect_private_values(traces, db_after)
    state: dict[str, Any] = {
        "bound_user": None,
        "business": {"users": {}, "orders": {}, "products": {}},
        "state": {"retail_events": {}, "pending_actions": {}, "confirmation_decisions": {}},
    }
    model = (settles[0].get("provider_meta") or {}).get("model") or "deepseek-flash"
    observations = _tool_observations(turn_trace, rag_telemetry=rag_telemetry, rag_report=report.get("rag"))
    turn_cost = _sum_cost(settles)
    ts, captured_at = _iso_from_ns(settles[-1]["ts_ns"])
    guard = turn_trace.get("guard") or {}

    events: list[dict[str, Any]] = [
        {
            "type": "session",
            "id": "v180-c18",
            "mode": "multi",
            "language": "zh",
            "capture": "evaluation_trace",
            "graph": graph_spec("multi"),
            "snapshot": deepcopy(state),
            "capabilities": _base_capabilities(model, float(summary["budget"]["budget_cap_cny"])),
        },
        {
            "type": "turn_start",
            "turn": 1,
            "message": redact_text(turn_trace["message"], private_values),
        },
        {
            "type": "turn_end",
            "turn": 1,
            "ts": ts,
            "response": redact_text(turn_trace["reply"], private_values),
            "success": True,
            "primary_agent": turn_trace["route"],
            "latency_ms": float(turn_trace["elapsed_ms"]),
            "cost_cny": float(turn_cost),
            "session_cost_cny": float(turn_cost),
            "operation_outcomes": [],
            "response_guard": {"mode": guard.get("mode", "checked"), "findings": list(guard.get("findings") or [])},
            "evaluation": {
                "captured_at": captured_at,
                "model_requests": len(settles),
                "usage": _sum_usage(settles),
                "tools": observations,
                "private_reads": 0,
                "transactions": 0,
                "workflow": _workflow_for_turn(turn_trace["route"]),
                "snapshot": deepcopy(state),
                "changes": [],
            },
        },
    ]
    return events, _sum_usage(settles), turn_cost


def export_v180(evidence_dir: Path, output_dir: Path, *, git_sha: str = DEFAULT_GIT_SHA) -> None:
    raw_sums, _ = verify_sha256sums(evidence_dir)
    summary = json.loads((evidence_dir / "batch_summary.json").read_text(encoding="utf-8"))
    journal = [
        json.loads(line)
        for line in (evidence_dir / "batch_journal.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    settles = [row for row in journal if row.get("event") == "SETTLE"]

    c16_report = json.loads((evidence_dir / "c16_report.json").read_text(encoding="utf-8"))
    c16_traces = json.loads((evidence_dir / "c16_traces.json").read_text(encoding="utf-8"))
    c16_db = json.loads((evidence_dir / "c16_db_after.json").read_text(encoding="utf-8"))
    c16_rag = json.loads((evidence_dir / "c16_rag_telemetry.json").read_text(encoding="utf-8"))
    c16_turns = _partition_case_turns(_slice_case_settles(evidence_dir, summary, settles, "C16"), 4)

    c18_report = json.loads((evidence_dir / "c18_report.json").read_text(encoding="utf-8"))
    c18_traces = json.loads((evidence_dir / "c18_traces.json").read_text(encoding="utf-8"))
    c18_db = json.loads((evidence_dir / "c18_db_after.json").read_text(encoding="utf-8"))
    c18_rag = json.loads((evidence_dir / "c18_rag_telemetry.json").read_text(encoding="utf-8"))
    c18_turns = _partition_case_turns(_slice_case_settles(evidence_dir, summary, settles, "C18"), 1)

    c16_events, c16_usage, c16_cost = build_c16_replay(summary, c16_report, c16_traces, c16_turns, c16_db, c16_rag)
    c18_events, c18_usage, c18_cost = build_c18_replay(summary, c18_report, c18_traces, c18_turns, c18_db, c18_rag)

    index_sha = digest(raw_sums)
    output_dir.mkdir(parents=True, exist_ok=True)
    for stem_name, scenario, events, usage, cost, req_count in (
        (C16_OUTPUT, "C16", c16_events, c16_usage, c16_cost, sum(len(g) for g in c16_turns)),
        (C18_OUTPUT, "C18", c18_events, c18_usage, c18_cost, sum(len(g) for g in c18_turns)),
    ):
        payload = "".join(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n" for ev in events).encode("utf-8")
        metadata = {
            "provider": "DeepSeek",
            "model": events[0]["capabilities"]["model"],
            "recorded_at": events[-1]["evaluation"]["captured_at"],
            "git_sha": git_sha,
            "mode": "multi",
            "status": "success",
            "model_calls": req_count,
            "cost_cny": float(cost),
            "capture": "evaluation_trace",
            "scenario": scenario,
            "usage": usage,
            "evidence_index_sha256": index_sha,
            "sha256": digest(payload),
        }
        stem = output_dir / stem_name
        stem.with_suffix(".jsonl").write_bytes(payload)
        stem.with_suffix(".meta.json").write_bytes((json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        print(f"[EXPORT] Wrote {stem_name} (scenario={scenario}, calls={req_count}, cost_cny={float(cost)})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True, help="Read-only cn-retail-20-v180-multi-b2 evidence directory")
    parser.add_argument("--output", type=Path, default=Path("web/replays"))
    parser.add_argument("--git-sha", default=DEFAULT_GIT_SHA)
    args = parser.parse_args()
    export_v180(args.evidence, args.output, git_sha=args.git_sha)


if __name__ == "__main__":
    main()
