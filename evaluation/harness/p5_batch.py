"""Serial session allocations bound to a single approved P5 batch."""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3


class BatchStop(RuntimeError):
    pass


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def fingerprint(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def cents(amount) -> int:
    number = Decimal(str(amount)) * 100
    if not number.is_finite() or number != number.to_integral_value() or number <= 0:
        raise ValueError("Caps must be positive whole cents")
    return int(number)


class Batch:
    """Charge each started slot its full ceiling, even when it finishes below it."""

    def __init__(self, path: Path, binding: dict):
        self.path = path
        self.limit = cents(binding["batch_cap_cny"])
        self.slots = {row["id"]: cents(row["cap_cny"]) for row in binding["slots"]}
        if len(self.slots) != len(binding["slots"]):
            raise ValueError("Duplicate slots")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS binding (id INTEGER PRIMARY KEY CHECK(id=1), value BLOB NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS session (
                id TEXT PRIMARY KEY, allocation INT NOT NULL, state TEXT NOT NULL, outcome BLOB
            )""")
            db.execute("INSERT OR IGNORE INTO binding VALUES (1, ?)", (canonical(binding),))
            if db.execute("SELECT value FROM binding WHERE id=1").fetchone()[0] != canonical(binding):
                raise BatchStop("run_binding_changed")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def outcomes(self) -> dict:
        with closing(self._connect()) as db:
            return {key: {"allocation_cents": amount, "state": state,
                          "outcome": json.loads(payload) if payload is not None else None}
                    for key, amount, state, payload in
                    db.execute("SELECT id, allocation, state, outcome FROM session ORDER BY rowid")}

    def claim(self, slot: str) -> bool:
        allocation = self.slots[slot]
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM session WHERE state='blocked'").fetchone():
                raise BatchStop("batch_safety_stop")
            if db.execute("SELECT 1 FROM session WHERE state IN ('running','uncertain')").fetchone():
                raise BatchStop("inflight_or_unknown_session_requires_reconciliation")
            if db.execute("SELECT 1 FROM session WHERE id=?", (slot,)).fetchone():
                return False
            spent = db.execute("SELECT COALESCE(SUM(allocation),0) FROM session").fetchone()[0]
            if allocation > self.limit - spent:
                raise BatchStop("batch_allocation_exhausted")
            db.execute("INSERT INTO session VALUES (?, ?, 'running', NULL)", (slot, allocation))
            return True

    def finish(self, slot: str, outcome: dict, *, accounting_complete: bool, halt: bool = False) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute("UPDATE session SET state=?, outcome=? WHERE id=? AND state='running'",
                                ("uncertain" if not accounting_complete else "blocked" if halt else "closed", canonical(outcome), slot))
            if cursor.rowcount != 1:
                raise BatchStop("slot_was_not_claimed")
