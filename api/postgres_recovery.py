"""Validate the PostgreSQL checkpoint against its durable turn and publication."""

from mcp_tools import retail_market as market
from contextlib import closing
import json

from api.web_recordings import clean_customer_text
from api.web_turn_evidence import EvidenceError
from core.retail_web_attempt import Binding, fingerprint
from mcp_tools.web_publication import read_publications


def _publication(connection, actor, session_id, turn):
    rows = read_publications(connection, actor, session_id, after=turn - 1, limit=1)
    if not rows or rows[0]["business_turn"] != turn or "unknown" in rows[0]["operation_states"]:
        raise EvidenceError("Missing or unresolved formal publication")
    return rows[0]


def _terminal_snapshot(snapshot, pending):
    result = snapshot.values.get("result", {})
    if not isinstance(result, dict) or result.get("unknown"):
        raise EvidenceError("Execution result is unknown")
    refs = {item["op_id"] for item in pending}
    stored_refs = snapshot.values.get("pending_refs", [])
    if not isinstance(stored_refs, list) or refs != set(stored_refs):
        raise EvidenceError("Checkpoint and pending actions differ")
    waiting = any(item["status"] == "displayed" for item in pending)
    if not waiting and not snapshot.next and not snapshot.tasks:
        return
    if waiting and snapshot.next == ("wait_user",) and len(snapshot.tasks) == 1:
        interrupts = snapshot.tasks[0].interrupts
        if len(interrupts) == 1 and isinstance(interrupts[0].value, dict):
            interrupted_refs = interrupts[0].value.get("pending_refs")
            if isinstance(interrupted_refs, list) and refs == set(interrupted_refs):
                return
    raise EvidenceError("Unstable PostgreSQL checkpoint")


def _verify_pending(connection, store, actor, session_id, pending):
    for item in pending:
        event = connection.execute(
            """SELECT payload_json FROM retail_events WHERE client_user_id=? AND conv_id=?
               AND op_id=? AND event_type=? AND retail_user_id=?
               AND order_id IS NOT DISTINCT FROM ?""",
            (actor, session_id, item["op_id"], store._EVENT_PREFIX.get(item["kind"], "") + "_prepared",
             item["retail_user_id"], item["order_id"] or None),
        ).fetchall()
        if len(event) != 1 or json.loads(event[0][0]).get("args") != item["args"]:
            raise EvidenceError("Pending action no longer matches its preparation event")
        if item["status"] == "displayed":
            if not item["displayed_turn"]:
                raise EvidenceError("Displayed action lacks its publication turn")
            origin = _publication(connection, actor, session_id, item["displayed_turn"])
            expected = {
                "op_id": item["op_id"], "kind": item["kind"], "order_id": item["order_id"] or None,
                "amount_cents": item["amount_cents"], "currency": market.CURRENCY,
                "display_text": clean_customer_text(item["display_text"]),
            }
            if expected not in origin["previews"] or expected["display_text"] not in origin["reply"]:
                raise EvidenceError("Pending action no longer matches its displayed preview")


def terminal_digest(runtime, snapshot, binding, checkpoint):
    """Reconstruct the existing version-one anchor and check its supporting rows."""
    actor, session_id, turn = binding.actor, binding.session_id, binding.business_turn
    if (snapshot.values.get("web_attempt") != binding.graph()
            or runtime.store.current_turn(actor, session_id) != turn
            or runtime.ledger.summary()["unfinished_reservations"]):
        raise EvidenceError("Checkpoint, business turn or Ledger requires review")
    pending = runtime.store.active_pending(actor, session_id)
    _terminal_snapshot(snapshot, pending)
    with closing(runtime.store._connect()) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        row = connection.execute(
            """SELECT attempt_id,attempt_seq,thread_id,request_id,prior_event_id
               FROM web_business_turns WHERE actor=? AND session_id=? AND business_turn=?""",
            (actor, session_id, turn),
        ).fetchone()
        if row is None or tuple(row)[:4] != (
            binding.attempt_id, binding.attempt_seq, binding.thread_id, binding.request_id,
        ):
            raise EvidenceError("Missing or mismatched business turn binding")
        publication = _publication(connection, actor, session_id, turn)
        manifest = connection.execute(
            "SELECT manifest FROM web_published_turns WHERE actor=? AND session_id=? AND business_turn=?",
            (actor, session_id, turn),
        ).fetchone()
        events = connection.execute(
            """SELECT event_id,event_type,op_id,payload_json FROM retail_events
               WHERE client_user_id=? AND conv_id=? AND event_id>? ORDER BY event_id""",
            (actor, session_id, row["prior_event_id"]),
        ).fetchall()
        expected = {"attempt_id": binding.attempt_id, "events": [list(event[:3]) for event in events]}
        if (json.loads(manifest[0]) != expected
                or any(json.loads(event[3]).get("web_attempt_id") != binding.attempt_id for event in events)):
            raise EvidenceError("Formal publication and business events differ")
        if connection.execute(
            "SELECT 1 FROM web_dispatches WHERE session_id=? AND status IN ('pending','unknown') LIMIT 1",
            (session_id,),
        ).fetchone():
            raise EvidenceError("A PostgreSQL dispatch outcome requires review")
        _verify_pending(connection, runtime.store, actor, session_id, pending)
    return fingerprint([binding.graph(), checkpoint, publication])


def verify_checkpoint(runtime, snapshot, registration, actor):
    anchor = registration.anchor
    session_id = registration.access.session_id
    config = (snapshot.config or {}).get("configurable", {})
    checkpoint = config.get("checkpoint_id")
    if checkpoint != anchor.checkpoint_id or config.get("thread_id") != registration.thread_id:
        raise EvidenceError("Unexpected PostgreSQL checkpoint")
    if checkpoint is None:
        _terminal_snapshot(snapshot, runtime.store.active_pending(actor, session_id))
        ledger = runtime.ledger.summary()
        if (registration.attempt_seq or any(value is not None for value in vars(anchor).values()) or snapshot.values
                or runtime.store.current_turn(actor, session_id) or ledger["requests"] or ledger["unfinished_reservations"]):
            raise EvidenceError("The PostgreSQL session is not pristine")
        return
    attempt = snapshot.values.get("web_attempt")
    if (not isinstance(attempt, dict) or not attempt.get("request_id") or not anchor.attempt_id
            or anchor.attempt_seq != registration.attempt_seq or not anchor.business_turn or anchor.business_turn < 1
            or anchor.evidence_version != 1 or not anchor.evidence_digest):
        raise EvidenceError("Incomplete PostgreSQL checkpoint anchor")
    binding = Binding(anchor.attempt_id, anchor.attempt_seq, actor, session_id, registration.thread_id,
                      attempt["request_id"], anchor.business_turn)
    if terminal_digest(runtime, snapshot, binding, checkpoint) != anchor.evidence_digest:
        raise EvidenceError("Formal publication does not match the saved PostgreSQL anchor")
