"""PostgreSQL account and session storage for the Web product entry."""

from contextlib import closing, contextmanager
import time
import hashlib
import os
import re
from uuid import uuid4

from fastapi import HTTPException
from psycopg import IntegrityError

from api.auth import AuthService, configured_origin
from api.web_session_registry import WebSessionRegistry, _registration
from mcp_tools.web_publication import read_publications
from mcp_tools.postgres_connection import RetailPostgresConnection, transaction


class PostgresAuth(AuthService):
    def __init__(self, pool):
        origin, production = configured_origin()
        if production and not origin.startswith("https://"):
            raise RuntimeError("Production requires HTTPS RETAIL_AUTH_ORIGIN")
        self.pool = pool
        self.origin = origin
        self.secure = origin.startswith("https://")

    def _connect(self):
        return RetailPostgresConnection(self.pool)

    def _begin_login_write(self, connection):
        connection.execute("SELECT pg_advisory_xact_lock(183320710, 1)")

    def _begin_auth_read(self, connection):
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")

    def initialize(self):
        with closing(self._connect()) as connection, connection:
            if (connection.execute("SELECT version FROM retail.schema_migrations WHERE version=2").fetchone() is None
                    or connection.execute("SELECT 1 FROM public.checkpoint_migrations LIMIT 1").fetchone() is None):
                raise RuntimeError("Run the PostgreSQL initializer before starting Web")

    def create_account(self, username, password, role, customer_ids):
        try:
            return super().create_account(username, password, role, customer_ids)
        except IntegrityError as exc:
            raise ValueError("Account already exists or a customer grant is invalid") from exc


class PostgresSessions(WebSessionRegistry):
    @contextmanager
    def _transaction(self, *, write=False):
        # Registry writes are short. Business writes lock their own authorization rows.
        with transaction(self.auth.pool) as connection:
            if write:
                connection.execute("SELECT pg_advisory_xact_lock(183320710, 2)")
            else:
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            yield connection

    def register(self, principal, session_id, storage_id, *, profile, mode, language, fingerprint, thread_id):
        now = time.time_ns() // 1_000_000
        with self._transaction(write=True) as connection:
            epoch = self._authorize(connection, principal)
            connection.execute(
                "INSERT INTO product_sessions (id,account_id,entry,grant_hash) VALUES (?,?,'web',?)",
                (session_id, principal.account_id, self.auth._grant_hash(principal)),
            )
            connection.execute(
                """INSERT INTO web_session_recovery
                    (session_id,storage_id,runtime_profile,agent_mode,language,recipe_version,
                     recipe_fingerprint,init_state,recovery_state,registered_grant_epoch,thread_id,created_at,updated_at)
                    VALUES (?,?,?,?,?,1,?,'ready','clean',?,?,?,?)""",
                (session_id, str(storage_id), profile, mode, language, fingerprint, epoch, thread_id, now, now),
            )
            if len(principal.authorized_customer_ids) == 1:
                from mcp_tools.retail_store import _now

                stamp = _now()
                connection.execute(
                    """INSERT INTO sessions(client_user_id,conv_id,retail_user_id,created_at,updated_at)
                       VALUES (?,?,?,?,?)""",
                    (principal.business_actor, session_id, next(iter(principal.authorized_customer_ids)), stamp, stamp),
                )

    def archive(self, principal, session_id, *, busy):
        with self._transaction(write=True) as connection:
            row = self._owned(connection, principal, session_id, archived=True)
            if row["closed"]:
                return
            if busy or row["recovery_state"] == "dirty":
                raise HTTPException(409, "SESSION_BUSY" if busy else "SESSION_REVIEW_REQUIRED")
            connection.execute("UPDATE product_sessions SET closed=1 WHERE id=?", (session_id,))

    # Each HTTP request gets its own registry. Only the winner receives this binding.
    admitted = None

    def reap(self):
        with self._transaction(write=True) as conn:
            # The previous dirty attempt remains a barrier even after its quota is freed.
            conn.execute("""UPDATE web_runs SET status='review_required', updated_at=clock_timestamp()
                            WHERE status='running' AND NOT executor_live(executor_id)""")

    def before_transport(self, principal, attempt):
        with self._transaction() as conn:
            self.check_active(conn, principal, attempt)

    def result(self, principal, sid, run_id):
        self.reap()
        with self._transaction() as conn:
            self._owned(conn, principal, sid, archived=True)
            row = conn.execute(
                """SELECT r.status, t.business_turn FROM web_runs r LEFT JOIN web_business_turns t
                   ON t.attempt_id=r.attempt_id AND t.session_id=r.session_id
                   WHERE r.session_id=? AND r.run_id=? AND r.account_id=?""",
                (sid, run_id, principal.account_id)).fetchone()
            if not row:
                raise HTTPException(404, "RUN_NOT_FOUND")
            result = {"run_id": run_id, "status": row[0]}
            if row[1] and row[0] != "running":
                items = read_publications(conn, principal.business_actor, sid, after=row[1]-1, limit=1)
                if items and items[0]["business_turn"] == row[1]:
                    result["published_turn"] = items[0]
            return result

    def submit(self, principal, sid, key, message, executor, capacity):
        self.reap()
        with self._transaction(write=True) as conn:
            row = self._owned(conn, principal, sid)
            if not key or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
                raise HTTPException(400, "INVALID_IDEMPOTENCY_KEY")
            digest = hashlib.sha256(message.encode()).hexdigest()
            account = principal.account_id
            original = conn.execute(
                """SELECT run_id, request_hash FROM web_runs
                   WHERE account_id=? AND session_id=? AND entry='web.turns' AND idempotency_key=?""",
                (account, sid, key)).fetchone()
            if original:
                if original[1] != digest:
                    raise HTTPException(409, "IDEMPOTENCY_CONFLICT")
                return original[0]
            if not executor or not conn.execute("SELECT executor_live(?)", (executor,)).fetchone()[0]:
                raise HTTPException(503, "POSTGRES_EXECUTOR_UNAVAILABLE")
            total, owned, busy = conn.execute(
                """SELECT count(*), count(*) FILTER (WHERE account_id=?), bool_or(session_id=?)
                   FROM web_runs WHERE status='running'""", (account, sid)).fetchone()
            if busy:
                raise HTTPException(409, "SESSION_BUSY")
            if row["recovery_state"] != "clean":
                raise HTTPException(409, "SESSION_REVIEW_REQUIRED")
            if (not capacity or total >= int(os.getenv("RETAIL_MAX_RUNS", "4"))
                    or owned >= int(os.getenv("RETAIL_ACCOUNT_RUNS", "2"))):
                raise HTTPException(429, "RUN_CAPACITY")
            registration = _registration(row)
            attempt = self._admit(conn, principal, registration)
            run_id = uuid4().hex
            conn.execute("""INSERT INTO web_runs
                (run_id,account_id,session_id,idempotency_key,request_hash,attempt_id,executor_id,status)
                VALUES (?,?,?,?,?,?,?,'running')""",
                (run_id, account, sid, key, digest, attempt.attempt_id, executor))
            self.principal = principal
            self.admitted = registration, attempt, executor
            return run_id

    def check_active(self, conn, principal, attempt):
        row = self._owned(conn, principal, attempt.session_id)
        if (not self.admitted or attempt != self.admitted[1] or row["attempt_id"] != attempt.attempt_id
                or row["recovery_state"] != "dirty" or not conn.execute(
                    """SELECT 1 FROM web_runs WHERE attempt_id=? AND executor_id=?
                       AND status='running' AND executor_live(executor_id) FOR SHARE""",
                    (attempt.attempt_id, self.admitted[2])).fetchone()):
            raise HTTPException(409, "SESSION_REVIEW_REQUIRED")

    def recovery_registration(self, principal, session_id):
        if not self.admitted:
            return super().recovery_registration(principal, session_id)
        registration, attempt, _ = self.admitted
        with self._transaction() as conn:
            self.check_active(conn, principal, attempt)
        return registration

    def anchor(self, attempt, **kwargs):
        with self._transaction(write=True) as conn:
            self.check_active(conn, self.principal, attempt)
            if not self._anchor(conn, attempt, **kwargs):
                return False
            conn.execute("""UPDATE web_runs SET status='completed', updated_at=clock_timestamp()
                            WHERE attempt_id=?""", (attempt.attempt_id,))
            return True

    def close_incomplete(self, *, unstarted=False):
        registration, attempt, executor = self.admitted
        with self._transaction(write=True) as conn:
            changed = conn.execute("""UPDATE web_runs SET status='review_required', updated_at=clock_timestamp()
                WHERE attempt_id=? AND executor_id=? AND status='running'""", (attempt.attempt_id, executor))
            if changed.rowcount and unstarted:
                # Verification failed before handing control to run_turn. No dispatch was possible.
                conn.execute("""UPDATE web_session_recovery SET recovery_state='clean',
                        attempt_seq=?,attempt_id=? WHERE attempt_id=? AND recovery_state='dirty'""",
                        (registration.attempt_seq, registration.anchor.attempt_id, attempt.attempt_id))
