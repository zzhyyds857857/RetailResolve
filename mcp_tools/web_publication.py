"""Web publication records stored in the original RetailStore transaction."""
from __future__ import annotations

from mcp_tools import retail_market as market
import json
import sqlite3
import time
from dataclasses import dataclass

from mcp_tools.retail_domain import DomainError
from mcp_tools.retail_sql import event_json_text


UNKNOWN_REPLY = {
    "zh": "该操作结果尚待核对。请先查看已确认的业务记录。",
    "en": "The outcome still needs verification. Please check the confirmed business records first.",
}


@dataclass(frozen=True)
class Publication:
    business_turn: int
    committed_at: int
    user_text: str
    reply: str
    states: list[str]
    previews: list[dict]

    def customer(self) -> dict:
        return {
            "version": 1, "business_turn": self.business_turn, "committed_at": self.committed_at,
            "user_text": self.user_text, "reply": self.reply, "operation_states": self.states,
            "previews": self.previews,
        }


def initialize_publication(conn: sqlite3.Connection, storage_id: str) -> None:
    conn.execute("""CREATE TABLE web_published_turns (
        actor TEXT NOT NULL, session_id TEXT NOT NULL, business_turn INTEGER NOT NULL,
        payload TEXT NOT NULL, manifest TEXT NOT NULL,
        PRIMARY KEY(actor, session_id, business_turn)
    )""")
    conn.execute("""CREATE TABLE web_business_turns (
        actor TEXT NOT NULL, session_id TEXT NOT NULL, business_turn INTEGER NOT NULL,
        attempt_id TEXT NOT NULL UNIQUE, attempt_seq INTEGER NOT NULL,
        thread_id TEXT NOT NULL, request_id TEXT NOT NULL,
        prior_event_id INTEGER NOT NULL,
        PRIMARY KEY(actor,session_id,business_turn)
    )""")
    conn.executemany("INSERT INTO meta(key,value) VALUES (?,?)", (
        ("web_recovery_version", "1"), ("web_storage_id", storage_id),
    ))


_PUBLIC_FIELDS = {"version", "business_turn", "committed_at", "user_text", "reply", "operation_states", "previews"}
_PREVIEW_FIELDS = {"op_id", "kind", "order_id", "amount_cents", "currency", "display_text"}
_PUBLIC_STATES = {"displayed", "executed", "withdrawn", "not_executed", "unknown"}


def _publication_payload(row: sqlite3.Row) -> dict:
    payload = json.loads(row["payload"])
    if (not isinstance(payload, dict) or set(payload) != _PUBLIC_FIELDS or payload["version"] != 1
            or type(payload["business_turn"]) is not int or payload["business_turn"] != row["business_turn"]
            or type(payload["committed_at"]) is not int or payload["committed_at"] < 0
            or any(not isinstance(payload[key], str) or len(payload[key]) > 64 * 1024
                   for key in ("user_text", "reply"))
            or not isinstance(payload["operation_states"], list)
            or any(not isinstance(state, str) or state not in _PUBLIC_STATES for state in payload["operation_states"])
            or not isinstance(payload["previews"], list)):
        raise DomainError("Invalid customer publication")
    for preview in payload["previews"]:
        if (not isinstance(preview, dict) or set(preview) != _PREVIEW_FIELDS
                or any(not isinstance(preview[key], str) for key in ("op_id", "kind", "display_text"))
                or preview["currency"] != market.CURRENCY
                or (preview["order_id"] is not None and not isinstance(preview["order_id"], str))
                or (preview["amount_cents"] is not None and type(preview["amount_cents"]) is not int)):
            raise DomainError("Invalid customer preview")
    return payload


def read_publications(conn: sqlite3.Connection, actor: str, session_id: str, *,
                      after: int = 0, limit: int = 51) -> list[dict]:
    rows = conn.execute("""SELECT business_turn,payload FROM web_published_turns
        WHERE actor=? AND session_id=? AND business_turn>?
        ORDER BY business_turn LIMIT ?""", (actor, session_id, after, limit))
    return [_publication_payload(row) for row in rows]


def record_publication(conn: sqlite3.Connection, actor: str, session_id: str, turn: int, *,
                       message: str, reply: str, guard: dict, previews, failed, language: str) -> None:
    from api.web_recordings import clean_customer_text

    safe_message = clean_customer_text(message)
    safe_reply = clean_customer_text(reply)
    if len(safe_message) > 64 * 1024 or len(safe_reply) > 64 * 1024:
        raise DomainError("Customer publication exceeded its size limit")
    selected = []
    if failed:
        raise DomainError("The original preview did not enter the published state")
    for op_id in previews:
        row = conn.execute(
            """SELECT p.op_id,p.kind,p.order_id,p.display_text,p.amount_cents
               FROM pending_actions p JOIN sessions s ON s.client_user_id=p.client_user_id AND s.conv_id=p.conv_id
               WHERE p.client_user_id=? AND p.conv_id=? AND p.op_id=? AND p.status='displayed'
                 AND p.displayed_turn=? AND p.retail_user_id=s.retail_user_id
                 AND (p.order_id IS NULL OR EXISTS (
                   SELECT 1 FROM orders o WHERE o.order_id=p.order_id AND o.user_id=p.retail_user_id
                 ))""", (actor, session_id, op_id, turn),
        ).fetchone()
        if row is None or row["display_text"] not in reply:
            raise DomainError("The customer reply lacks its original displayed preview")
        selected.append({"op_id": row["op_id"], "kind": row["kind"], "order_id": row["order_id"],
                         "amount_cents": row["amount_cents"], "currency": market.CURRENCY,
                         "display_text": clean_customer_text(row["display_text"])})

    unknown = "unknown_action_result" in guard.get("findings", ())
    states = ["displayed"] if selected else []
    if unknown:
        if selected:
            raise DomainError("Cannot publish a confirmation preview alongside an unknown outcome")
        safe_reply = UNKNOWN_REPLY[language]
        states.append("unknown")
    binding = conn.execute(
        "SELECT attempt_id FROM web_business_turns WHERE actor=? AND session_id=? AND business_turn=?",
        (actor, session_id, turn),
    ).fetchone()
    manifest = None
    if binding is not None:
        events = conn.execute(
            "SELECT event_id,event_type,op_id FROM retail_events WHERE client_user_id=? AND conv_id=?"
            f" AND {event_json_text(conn, 'web_attempt_id')}=? ORDER BY event_id",
            (actor, session_id, binding[0]),
        ).fetchall()
        result_states = set()
        for _, kind, op in events:
            if op is None:
                continue
            if kind == "return_requested" or kind.endswith("_executed"):
                result_states.add("executed")
            elif kind.endswith("_cancelled"):
                result_states.add("withdrawn")
            elif kind.endswith("_rejected"):
                result_states.add("not_executed")
        states.extend(sorted(result_states))
        manifest = {"attempt_id": binding[0], "events": [list(event) for event in events]}
    encoded_manifest = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    item = Publication(turn, time.time_ns() // 1_000_000, safe_message, safe_reply, states, selected).customer()
    found = conn.execute(
        "SELECT business_turn,payload,manifest FROM web_published_turns WHERE actor=? AND session_id=? AND business_turn=?",
        (actor, session_id, turn),
    ).fetchone()
    if found:
        existing = _publication_payload(found)
        item["committed_at"] = existing["committed_at"]
        if item != existing or found["manifest"] != encoded_manifest:
            raise DomainError("Conflicting formal publication for the original business turn")
        return
    conn.execute("INSERT INTO web_published_turns VALUES (?,?,?,?,?)",
                 (actor, session_id, turn, json.dumps(item, ensure_ascii=False, sort_keys=True), encoded_manifest))
