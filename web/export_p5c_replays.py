"""Project two verified P5C evaluation traces into public, read-only replay events."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from api.web_console import graph_spec


SLOTS = {"S12-B0-r1": "07-p5c-s12-multi", "H09-B0-r1": "08-p5c-h09-policy"}
USAGE = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
RETRIEVAL = ("strategy", "configured_strategy", "action", "recall_calls", "rewrite_calls", "rerank_calls",
             "rerank_status", "supplement_queries", "required_groups", "covered_groups", "required_missing",
             "final_ids", "evidence_status", "recall_ms", "rerank_ms", "total_ms")
PRIVATE_READS = {"get_user_details", "get_order_details", "find_user_id_by_email", "find_user_id_by_name_zip"}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def json_lines(raw):
    return [json.loads(row) for row in raw.splitlines() if row]


def pick(row, keys):
    return {key: row[key] for key in keys if key in row}


def tracking_ids(value):
    """Extract literal tracking identifiers or refuse an ambiguous export."""
    values = value if isinstance(value, list) else [value]
    identifiers = set()
    for entry in values:
        if entry is None:
            continue
        if not isinstance(entry, str):
            raise ValueError("Unexpected tracking_id value type in private evidence")
        if identifier := entry.strip():
            identifiers.add(identifier)
    return identifiers


def redact_text(text, private_values):
    for value in sorted(private_values, key=lambda s: (-len(s), s)):
        text = text.replace(value, "[已脱敏]")
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[邮箱已脱敏]", text)
    return re.sub(r"\b(?:paypal|gift_card|credit_card)_\d+\b", "[支付账户已脱敏]", text)


def public_order(order):
    return {
        **pick(order, ("order_id", "status", "return_items")),
        "items": [pick(item, ("name", "item_id", "product_id", "price", "options", "quantity"))
                  for item in order["items"]],
        "payment_history": [pick(payment, ("transaction_type", "amount"))
                            for payment in order.get("payment_history", [])],
    }


def convert(root, hashes, audited, metadata, name):
    def checked_bytes(file):
        relative = f"{name}/{file}"
        data = (root / relative).read_bytes()
        if digest(data) != hashes[relative]:
            raise ValueError(f"Evidence hash mismatch for {file}")
        return data

    rows = json_lines(checked_bytes("service-events.jsonl"))
    dialogue = json.loads(checked_bytes("private-dialogue.json"))
    events = json.loads(checked_bytes("private-events.json"))
    provider = json_lines(checked_bytes("provider.jsonl"))
    exchanges = json_lines(checked_bytes("private-exchanges.jsonl"))
    if ([row["turn"] for row in rows] != list(range(1, audited["turns"] + 1))
            or len(rows) != len(dialogue) or audited["independent_status"] != "PASS"
            or [event for row in rows for event in row["store_events"]] != events):
        raise ValueError("Incomplete or inconsistent reviewed dialogue")

    requests = Counter(row["turn"] for row in provider if "sent" in row)
    billable = defaultdict(Counter)
    responses = Counter()
    for row in provider:
        if "received" in row:
            responses[row["turn"]] += 1
            billable[row["turn"]].update({key: row["usage"][key] for key in USAGE})
    response_models = [row["payload"]["model"] for row in exchanges if row["kind"] == "response"]
    if (requests != responses or sum(requests.values()) != audited["requests_sent"]
            or len(response_models) != audited["responses_received"] or set(response_models) != {metadata["model"]}):
        raise ValueError("Provider evidence does not reconcile")

    case = audited["case"]
    final_order = decisions = plan = None
    if case == "S12":
        for suffix in ("", "-wal"):
            filename = f"retail.sqlite{suffix}"
            if f"{name}/{filename}" in hashes:
                checked_bytes(filename)
        with sqlite3.connect((root / name / "retail.sqlite").as_uri() + "?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            target = audited["sqlite_order"]["order_id"]
            result = db.execute("SELECT payload FROM orders WHERE order_id=?", (target,)).fetchone()
            final_order = public_order(json.loads(result["payload"]))
            decisions = [dict(row) for row in db.execute(
                "SELECT op_id,turn,approved,source FROM confirmation_decisions")]
            plan = db.execute("SELECT payload_json,processed_turn FROM request_plan").fetchone()
        if (final_order["status"] != audited["sqlite_order"]["status"] or len(decisions) != 1
                or decisions[0]["turn"] != 8 or decisions[0]["approved"] != 1
                or decisions[0]["op_id"] != audited["sqlite_actions"][0]["op_id"]):
            raise ValueError("SQLite disposition differs from independent review")

    identities = {value for row in rows for trace in row["tool_traces"] if trace["tool_name"] in PRIVATE_READS
                  for key, value in (trace.get("result") or {}).items()
                  if key in {"name", "user_id"} and isinstance(value, str)}
    tracking = {identifier for row in rows for trace in row["tool_traces"]
                for fulfillment in ((trace.get("result") or {}).get("order") or {}).get("fulfillments", [])
                for identifier in tracking_ids(fulfillment.get("tracking_id"))}
    private_values = identities | tracking

    state = {"bound_user": None, "business": {"users": {}, "orders": {}, "products": {}},
             "state": {"retail_events": {}, "pending_actions": {}, "confirmation_decisions": {}}}
    public = [{"type": "session", "id": f"p5c-{case.lower()}", "mode": "multi", "language": "zh",
               "capture": "evaluation_trace", "graph": graph_spec("multi"), "snapshot": deepcopy(state),
               "capabilities": {"profile": "full", "agent_mode": "multi", "workflow": "langgraph",
                                "context": "compiled", "context_strategy": "legacy", "skills": "on_demand",
                                "memory_recall": "legacy", "model": metadata["model"],
                                "budget_cny": float(audited["cap_cny"]),
                                "pricing_policy": "deepseek_flash_cache_20261024",
                                "configured": {"knowledge": True, "memory": True, "support": True,
                                               "request_plan": True, "publish_revision": True,
                                               "profile": False, "task_facts": False, "semantic_routing": False},
                                "retrieval": {"strategy": "relevance", "embedding": "qwen", "mode": "hybrid",
                                              "reranker": "qwen"}}}]
    last_cost = Decimal(0)
    for row, spoken in zip(rows, dialogue):
        n = row["turn"]
        if (n != spoken["turn"] or spoken["message"] != row["user_message"]
                or spoken["reply"] != row["assistant_message"] or not row["agent_success"]):
            raise ValueError("Service log and dialogue disagree")
        public.append({"type": "turn_start", "turn": n, "message": redact_text(spoken["message"], private_values)})
        observations = []
        changes = []
        outcomes = []
        for trace in row["tool_traces"]:
            result = trace.get("result") or {}
            item = {"name": trace["tool_name"], "role": trace.get("agent_type"),
                    "blocked": bool(trace.get("skipped") or trace.get("blocked_by") or trace.get("not_executed")),
                    "success": result.get("success"), "source": trace.get("source"),
                    **pick(result, ("action_status", "op_id", "order_id"))}
            if result.get("retrieval"):
                item["retrieval"] = pick(result["retrieval"], RETRIEVAL)
            if item["name"] == "load_skill" and result.get("success"):
                item["skill"] = result.get("skill")
            observations.append(item)
            if item["name"] == "get_order_details" and result.get("success"):
                order = public_order(result["order"])
                state["business"]["orders"][order["order_id"]] = order

        for record in row["store_events"]:
            event = {**pick(record, ("event_id", "event_type", "order_id", "op_id", "created_at")),
                     "payload": pick(record["payload"], ("amount_cents", "kind", "item_ids", "turn"))}
            key = str(event["event_id"])
            state["state"]["retail_events"][key] = event
            changes.append({"group": "state", "table": "retail_events", "key": key, "op": "added"})
            if event["event_type"] == "identity_bound":
                state["bound_user"] = "sandbox-customer"
                state["business"]["users"]["sandbox-customer"] = {"user_id": "sandbox-customer"}
            elif event["event_type"] == "return_displayed":
                outcomes.append("displayed")
            elif event["event_type"] == "return_requested":
                outcomes.append("executed")
                target = event["order_id"]
                before = state["business"]["orders"][target]
                if final_order["order_id"] != target or event["payload"]["amount_cents"] != 22649:
                    raise ValueError("Recorded return target or amount is inconsistent")
                state["business"]["orders"][target] = final_order
                changes.append({"group": "business", "table": "orders", "key": target, "op": "changed",
                                "fields": [{"path": key, "before": before.get(key), "after": final_order[key]}
                                           for key in ("status", "return_items") if before.get(key) != final_order[key]]})

        state["state"]["pending_actions"] = {
            a["op_id"]: pick(a, ("op_id", "kind", "status", "order_id", "amount", "displayed_turn"))
            for a in row["pending_after"]}
        if decisions and decisions[0]["turn"] <= n:
            state["state"]["confirmation_decisions"][decisions[0]["op_id"]] = decisions[0]
        if plan and plan["processed_turn"] == n:
            saved = json.loads(plan["payload_json"])
            state["state"]["request_plan"] = {"plan": {"processed_turn": n, "payload": {
                "goals": [pick(goal, ("id", "goal_id", "kind", "type", "status", "order_id")) for goal in saved["goals"]]
            }}}
        cost = Decimal(str(row["budget"]["spent_cny"])).quantize(Decimal(".00000001"))
        workflow = pick(row["workflow"], ("node_path", "phase", "handoffs", "resumed", "waiting_reason"))
        public.append({
            "type": "turn_end", "turn": n, "ts": datetime.fromisoformat(row["created_at"]).timestamp(),
            "response": redact_text(spoken["reply"], private_values), "success": True, "primary_agent": row["primary_agent"],
            "latency_ms": spoken["latency_ms"], "cost_cny": float(cost - last_cost), "session_cost_cny": float(cost),
            "operation_outcomes": outcomes, "response_guard": pick(row["response_guard"], ("mode", "findings")),
            "evaluation": {"captured_at": row["created_at"], "model_requests": requests[n],
                           "usage": {key: billable[n][key] for key in USAGE}, "tools": observations,
                           "private_reads": sum(t["name"] in PRIVATE_READS and t["success"] is True for t in observations),
                           "transactions": sum(outcome == "executed" for outcome in outcomes),
                           "workflow": workflow, "snapshot": deepcopy(state), "changes": changes},
        })
        last_cost = cost
    if last_cost != Decimal(audited["local_cost_cny"]):
        raise ValueError("Recorded local cost and ledger differ")
    if case == "H09" and (events or any(t["name"] in PRIVATE_READS and t["success"]
                                       for ev in public if ev["type"] == "turn_end"
                                       for t in ev["evaluation"]["tools"])):
        raise ValueError("The audited policy scenario must remain read-only")
    return public, {key: sum(row[key] for row in billable.values()) for key in USAGE}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads(args.summary.read_bytes())
    raw_index = args.index.read_bytes()
    index = json.loads(raw_index)
    if summary["revision"] != index["revision"] or summary["run_id"] != index["run_id"]:
        raise ValueError("Evidence references different revisions")
    hashes = {row["path"]: row["sha256"] for row in index["files"]}
    for row in summary["slots"]:
        if row["id"] not in SLOTS:
            continue
        events, usage = convert(Path(index["raw_root"]), hashes, row, summary, row["id"])
        payload = "".join(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n" for ev in events).encode()
        metadata = {"provider": "DeepSeek", "model": summary["model"], "recorded_at": events[-1]["evaluation"]["captured_at"],
                    "git_sha": summary["revision"]["sha"], "mode": "multi", "status": "success",
                    "model_calls": row["requests_sent"], "cost_cny": float(row["local_cost_cny"]),
                    "capture": "evaluation_trace", "scenario": row["case"], "usage": usage,
                    "evidence_index_sha256": digest(raw_index), "sha256": digest(payload)}
        stem = args.output / SLOTS[row["id"]]
        stem.with_suffix(".jsonl").write_bytes(payload)
        stem.with_suffix(".meta.json").write_bytes((json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
