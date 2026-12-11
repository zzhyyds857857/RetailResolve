"""PostgreSQL account and session storage for the Web product entry."""

from contextlib import closing, contextmanager
import time

from fastapi import HTTPException
from psycopg import IntegrityError

from api.auth import AuthService, configured_origin
from api.web_session_registry import WebSessionRegistry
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
            if (connection.execute("SELECT version FROM retail.schema_migrations WHERE version=1").fetchone() is None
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
