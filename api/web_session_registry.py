"""The Web extension of Auth SQLite. Session ownership stays in product_sessions."""
from __future__ import annotations

import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass

from fastapi import HTTPException

from api.auth import AuthPrincipal, AuthService

_RECOVERY_SCHEMA = {
    "web_grant_epochs": """CREATE TABLE web_grant_epochs (
        account_id TEXT PRIMARY KEY REFERENCES auth_accounts(id),
        epoch INTEGER NOT NULL DEFAULT 0 CHECK (epoch >= 0)
    )""",
    "web_session_recovery": """CREATE TABLE web_session_recovery (
        session_id TEXT PRIMARY KEY REFERENCES product_sessions(id),
        storage_id TEXT NOT NULL UNIQUE,
        runtime_profile TEXT NOT NULL,
        agent_mode TEXT NOT NULL,
        language TEXT NOT NULL,
        recipe_version INTEGER NOT NULL,
        recipe_fingerprint TEXT NOT NULL,
        init_state TEXT NOT NULL CHECK (init_state IN ('provisioning','ready')),
        recovery_state TEXT NOT NULL CHECK (recovery_state IN ('clean','dirty','review_required')),
        registered_grant_epoch INTEGER NOT NULL CHECK (registered_grant_epoch >= 0),
        attempt_seq INTEGER NOT NULL DEFAULT 0 CHECK (attempt_seq >= 0),
        attempt_id TEXT UNIQUE,
        thread_id TEXT NOT NULL UNIQUE,
        safe_attempt_id TEXT,
        safe_attempt_seq INTEGER,
        safe_checkpoint_id TEXT,
        safe_previous_checkpoint_id TEXT,
        safe_business_turn INTEGER,
        safe_evidence_version INTEGER,
        safe_evidence_digest TEXT,
        block_reason TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "web_dispatches": """CREATE TABLE web_dispatches (
        dispatch_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES web_session_recovery(session_id),
        attempt_id TEXT NOT NULL,
        dispatch_seq INTEGER NOT NULL CHECK (dispatch_seq > 0),
        account_id TEXT NOT NULL REFERENCES auth_accounts(id),
        credential_id TEXT NOT NULL,
        grant_hash TEXT NOT NULL,
        grant_epoch INTEGER NOT NULL,
        generation TEXT NOT NULL,
        action TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        op_id TEXT,
        status TEXT NOT NULL CHECK (status IN ('pending','executed','not_executed','unknown')),
        authorized_at INTEGER NOT NULL,
        UNIQUE(attempt_id, dispatch_seq)
    )""",
}

_PROFILE_LIST_SQL = """
    FROM product_sessions p
    LEFT JOIN web_session_recovery r ON p.id=r.session_id
    LEFT JOIN web_grant_epochs e ON p.account_id=e.account_id
"""


@dataclass(frozen=True)
class SessionAccess:
    session_id: str
    storage_id: str | None
    archived: bool
    grant_epoch: int | None
    runtime_profile: str | None
    agent_mode: str | None
    language: str | None
    init_state: str | None
    recovery_state: str | None
    created_at: int | None
    updated_at: int | None


@dataclass(frozen=True)
class SafeAnchor:
    attempt_id: str | None
    attempt_seq: int | None
    checkpoint_id: str | None
    previous_checkpoint_id: str | None
    business_turn: int | None
    evidence_version: int | None
    evidence_digest: str | None


@dataclass(frozen=True)
class RecoveryRegistration:
    access: SessionAccess
    attempt_seq: int
    thread_id: str
    recipe_version: int
    recipe_fingerprint: str
    anchor: SafeAnchor


@dataclass(frozen=True)
class Attempt:
    session_id: str
    attempt_id: str
    attempt_seq: int
    thread_id: str
    anchor: SafeAnchor


def _anchor(row: sqlite3.Row) -> SafeAnchor:
    return SafeAnchor(row["safe_attempt_id"], row["safe_attempt_seq"], row["safe_checkpoint_id"],
                      row["safe_previous_checkpoint_id"], row["safe_business_turn"],
                      row["safe_evidence_version"], row["safe_evidence_digest"])


def _registration(row: sqlite3.Row) -> RecoveryRegistration:
    return RecoveryRegistration(_access(row), row["attempt_seq"], row["thread_id"], row["recipe_version"],
                                row["recipe_fingerprint"], _anchor(row))


def _access(row: sqlite3.Row) -> SessionAccess:
    return SessionAccess(
        row["session_id"], row["storage_id"], bool(row["closed"]),
        row["registered_grant_epoch"], row["runtime_profile"], row["agent_mode"], row["language"],
        row["init_state"], row["recovery_state"], row["created_at"], row["updated_at"],
    )


class WebSessionRegistry:
    def __init__(self, auth: AuthService):
        self.auth = auth

    @contextmanager
    def _transaction(self, *, write: bool = False):
        with closing(self.auth._connect()) as conn, conn:
            try:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode is not None and exc.sqlite_errorcode & 255 in (
                    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
                ):
                    raise HTTPException(503, "SESSION_REGISTRY_BUSY") from exc
                raise

    def migrate(self) -> None:
        """Upgrade the existing Auth database in one transaction."""
        with self._transaction(write=True) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            app_id = conn.execute("PRAGMA application_id").fetchone()[0]
            parents = {r["name"] for r in conn.execute("PRAGMA table_info(product_sessions)")}
            if app_id != 1381122376 or not {"id", "account_id", "entry", "grant_hash", "closed"} <= parents:
                raise RuntimeError("Web migration requires an initialized RetailResolve Auth database")
            if version not in (0, 1):
                raise RuntimeError("Unsupported Web Auth schema version")
            existing = {
                row["name"]: row["sql"]
                for row in conn.execute(
                    "SELECT name, sql FROM sqlite_schema WHERE name IN (?,?,?)", tuple(_RECOVERY_SCHEMA),
                )
            }
            if version == 0:
                if existing:
                    raise RuntimeError("Unexpected Web Auth schema before migration")
                for sql in _RECOVERY_SCHEMA.values():
                    conn.execute(sql)
                self._verify_schema(conn)
                conn.execute("PRAGMA user_version=1")
            else:
                self._verify_schema(conn)

    @staticmethod
    def _verify_schema(conn: sqlite3.Connection) -> None:
        for name, statement in _RECOVERY_SCHEMA.items():
            row = conn.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone()
            if row is None or " ".join(row[0].split()) != " ".join(statement.split()):
                raise RuntimeError("Invalid Web Auth schema")

    def _authorize(self, conn: sqlite3.Connection, principal: AuthPrincipal) -> int:
        row = conn.execute(
            """SELECT a.role, COALESCE(e.epoch,0) AS epoch
               FROM auth_sessions s JOIN auth_accounts a ON a.id=s.account_id
               LEFT JOIN web_grant_epochs e ON e.account_id=a.id
               WHERE s.id=? AND a.id=? AND s.revoked=0 AND a.disabled=0 AND s.expires_at>?""",
            (principal.auth_session_id, principal.account_id, int(time.time())),
        ).fetchone()
        if row is None:
            raise HTTPException(401, "Authentication required")
        grants = frozenset(r[0] for r in conn.execute(
            "SELECT customer_id FROM auth_customer_grants WHERE account_id=?", (principal.account_id,),
        ))
        if row["role"] != principal.role or grants != principal.authorized_customer_ids:
            raise HTTPException(404, "session not found")
        return row["epoch"]

    def _owned(self, conn: sqlite3.Connection, principal: AuthPrincipal, session_id: str,
               *, archived: bool = False) -> sqlite3.Row:
        epoch = self._authorize(conn, principal)
        row = conn.execute(
            "SELECT p.id AS session_id, p.closed, r.* " + _PROFILE_LIST_SQL +
            "WHERE p.id=? AND p.account_id=? AND p.entry='web' AND p.grant_hash=?",
            (session_id, principal.account_id, self.auth._grant_hash(principal)),
        ).fetchone()
        if row is None or (row["closed"] and not archived):
            raise HTTPException(404, "session not found")
        if row["storage_id"] is not None and row["registered_grant_epoch"] != epoch:
            raise HTTPException(404, "session not found")
        return row

    def require(self, principal: AuthPrincipal, session_id: str, *, archived: bool = False) -> SessionAccess:
        with self._transaction() as conn:
            return _access(self._owned(conn, principal, session_id, archived=archived))

    def list(self, principal: AuthPrincipal, *, include_archived: bool = False,
             before: tuple[int, str] | None = None, limit: int = 50) -> list[SessionAccess]:
        cutoff = before or (2**63 - 1, "")
        with self._transaction() as conn:
            self._authorize(conn, principal)
            rows = conn.execute(
                "SELECT p.id AS session_id, p.closed, r.* " + _PROFILE_LIST_SQL +
                """WHERE p.account_id=? AND p.entry='web' AND p.grant_hash=?
                    AND (p.closed=0 OR ?)
                    AND (r.session_id IS NULL OR r.registered_grant_epoch=COALESCE(e.epoch,0))
                    AND (r.session_id IS NULL OR r.init_state='ready')
                    AND (COALESCE(r.updated_at,0), p.id) < (?,?)
                    ORDER BY COALESCE(r.updated_at,0) DESC, p.id DESC LIMIT ?""",
                (principal.account_id, self.auth._grant_hash(principal), include_archived, *cutoff, limit),
            ).fetchall()
            return [_access(row) for row in rows]

    def register(self, principal: AuthPrincipal, session_id: str, storage_id: uuid.UUID, *,
                 profile: str, mode: str, language: str, fingerprint: str, thread_id: str) -> None:
        with self._transaction(write=True) as conn:
            epoch = self._authorize(conn, principal)
            conn.execute(
                "INSERT INTO product_sessions (id,account_id,entry,grant_hash) VALUES (?,?,'web',?)",
                (session_id, principal.account_id, self.auth._grant_hash(principal)),
            )
            now = time.time_ns() // 1_000_000
            conn.execute(
                """INSERT INTO web_session_recovery
                    (session_id,storage_id,runtime_profile,agent_mode,language,recipe_version,
                     recipe_fingerprint,init_state,recovery_state,registered_grant_epoch,thread_id,created_at,updated_at)
                    VALUES (?,?,?,?,?,1,?,'provisioning','clean',?,?,?,?)""",
                (session_id, str(storage_id), profile, mode, language, fingerprint, epoch, thread_id, now, now),
            )

    def mark_ready(self, principal: AuthPrincipal, session_id: str) -> None:
        with self._transaction(write=True) as conn:
            self._owned(conn, principal, session_id)
            changed = conn.execute(
                """UPDATE web_session_recovery SET init_state='ready', updated_at=?
                   WHERE session_id=? AND init_state='provisioning'""",
                (time.time_ns() // 1_000_000, session_id),
            )
            if changed.rowcount != 1:
                raise RuntimeError("Unexpected Web session initialization state")

    def recovery_registration(self, principal: AuthPrincipal, session_id: str) -> RecoveryRegistration:
        with self._transaction() as conn:
            row = self._owned(conn, principal, session_id)
            if row["storage_id"] is None or row["init_state"] != "ready":
                raise HTTPException(409, "SESSION_RECOVERY_UNAVAILABLE")
            return _registration(row)

    def admit(self, principal: AuthPrincipal, verified: RecoveryRegistration) -> Attempt:
        with self._transaction(write=True) as conn:
            return self._admit(conn, principal, verified)

    def _admit(self, conn, principal, verified):
        session_id = verified.access.session_id
        row = self._owned(conn, principal, session_id)
        if row["recovery_state"] != "clean" or _registration(row) != verified:
            raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
        attempt_id = str(uuid.uuid4())
        seq = row["attempt_seq"] + 1
        result = conn.execute(
            """UPDATE web_session_recovery SET recovery_state='dirty', attempt_id=?, attempt_seq=?, updated_at=?
               WHERE session_id=? AND recovery_state='clean' AND attempt_seq=?""",
            (attempt_id, seq, time.time_ns() // 1_000_000, session_id, row["attempt_seq"]),
        )
        if result.rowcount != 1:
            raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
        return Attempt(session_id, attempt_id, seq, row["thread_id"], verified.anchor)

    def check_active(self, conn, principal, attempt):
        pass  # SQLite relies on the dirty attempt check below.

    def issue_dispatch(self, principal: AuthPrincipal, attempt: Attempt, generation: str, seq: int,
                       action: str, fingerprint: str, op_id: str | None = None) -> str:
        dispatch_id = str(uuid.uuid4())
        with self._transaction(write=True) as conn:
            self.check_active(conn, principal, attempt)
            row = self._owned(conn, principal, attempt.session_id)
            if (row["recovery_state"], row["attempt_id"], row["attempt_seq"]) != (
                "dirty", attempt.attempt_id, attempt.attempt_seq,
            ):
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
            conn.execute(
                """INSERT INTO web_dispatches VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)""",
                (dispatch_id, attempt.session_id, attempt.attempt_id, seq, principal.account_id,
                 principal.auth_session_id, self.auth._grant_hash(principal), row["registered_grant_epoch"],
                 generation, action, fingerprint, op_id, time.time_ns() // 1_000_000),
            )
        return dispatch_id

    def complete_dispatch(self, attempt: Attempt, dispatch_id: str, status: str) -> None:
        if status not in {"executed", "not_executed", "unknown"}:
            raise ValueError("Invalid dispatch outcome")
        with self._transaction(write=True) as conn:
            current = conn.execute(
                "SELECT attempt_id,attempt_seq,recovery_state FROM web_session_recovery WHERE session_id=?",
                (attempt.session_id,),
            ).fetchone()
            if current is None or tuple(current) != (attempt.attempt_id, attempt.attempt_seq, "dirty"):
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
            changed = conn.execute(
                """UPDATE web_dispatches SET status=? WHERE dispatch_id=? AND session_id=?
                   AND attempt_id=? AND status='pending'""",
                (status, dispatch_id, attempt.session_id, attempt.attempt_id),
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED")

    def dispatch_evidence(self, session_id: str, attempt_id: str) -> list[tuple]:
        with self._transaction() as conn:
            return [tuple(row) for row in conn.execute(
                """SELECT dispatch_id,dispatch_seq,generation,action,fingerprint,op_id,status
                   FROM web_dispatches WHERE session_id=? AND attempt_id=? ORDER BY dispatch_seq""",
                (session_id, attempt_id),
            )]

    def anchor(self, attempt: Attempt, *, checkpoint_id: str, business_turn: int, digest: str) -> bool:
        with self._transaction(write=True) as conn:
            return self._anchor(conn, attempt, checkpoint_id, business_turn, digest)

    def _anchor(self, conn, attempt, checkpoint_id, business_turn, digest):
        row = conn.execute("SELECT * FROM web_session_recovery WHERE session_id=?", (attempt.session_id,)).fetchone()
        if (row is None or row["recovery_state"] != "dirty" or row["attempt_id"] != attempt.attempt_id
                or row["attempt_seq"] != attempt.attempt_seq or _anchor(row) != attempt.anchor):
            return False
        unresolved = conn.execute(
            """SELECT 1 FROM web_dispatches WHERE session_id=? AND attempt_id=?
               AND status IN ('pending','unknown') LIMIT 1""", (attempt.session_id, attempt.attempt_id),
        ).fetchone()
        if unresolved:
            return False
        changed = conn.execute(
            """UPDATE web_session_recovery SET recovery_state='clean',safe_attempt_id=?,safe_attempt_seq=?,
               safe_checkpoint_id=?,safe_previous_checkpoint_id=?, safe_business_turn=?,
               safe_evidence_version=1,safe_evidence_digest=?,updated_at=?
               WHERE session_id=? AND recovery_state='dirty' AND attempt_id=? AND attempt_seq=?""",
            (attempt.attempt_id, attempt.attempt_seq, checkpoint_id, attempt.anchor.checkpoint_id,
             business_turn, digest, time.time_ns() // 1_000_000,
             attempt.session_id, attempt.attempt_id, attempt.attempt_seq),
        )
        return changed.rowcount == 1

    def archive(self, principal: AuthPrincipal, session_id: str, *, busy: bool) -> None:
        with self._transaction(write=True) as conn:
            row = self._owned(conn, principal, session_id, archived=True)
            if row["closed"]:
                return
            if busy:
                raise HTTPException(409, "SESSION_BUSY")
            conn.execute("UPDATE product_sessions SET closed=1 WHERE id=? AND closed=0", (session_id,))
            conn.execute("UPDATE web_session_recovery SET updated_at=? WHERE session_id=?",
                         (time.time_ns() // 1_000_000, session_id))

    def update_account_access(self, account_id: str, *, role: str, disabled: bool, grants: frozenset[str]) -> None:
        """Management entry point. Grant changes and their epoch commit together."""
        if role not in {"customer", "admin"} or any(not g or "\0" in g or len(g) > 128 for g in grants):
            raise ValueError("Invalid role or customer grant")
        with self._transaction(write=True) as conn:
            row = conn.execute("SELECT role, disabled FROM auth_accounts WHERE id=?", (account_id,)).fetchone()
            if row is None:
                raise ValueError("Unknown account")
            current = frozenset(r[0] for r in conn.execute(
                "SELECT customer_id FROM auth_customer_grants WHERE account_id=?", (account_id,),
            ))
            if (row["role"], bool(row["disabled"]), current) == (role, disabled, grants):
                return
            conn.execute("UPDATE auth_accounts SET role=?, disabled=? WHERE id=?", (role, disabled, account_id))
            conn.executemany("DELETE FROM auth_customer_grants WHERE account_id=? AND customer_id=?",
                             ((account_id, g) for g in current - grants))
            conn.executemany("INSERT INTO auth_customer_grants (account_id,customer_id) VALUES (?,?)",
                             ((account_id, g) for g in grants - current))
            conn.execute(
                """INSERT INTO web_grant_epochs (account_id,epoch) VALUES (?,1)
                   ON CONFLICT(account_id) DO UPDATE SET epoch=web_grant_epochs.epoch+1""",
                (account_id,),
            )
