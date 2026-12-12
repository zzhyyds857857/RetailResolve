"""PostgreSQL implementation of the existing retail business store."""

from contextlib import closing, contextmanager

from core.retail_web_attempt import current_attempt, current_dispatch
from mcp_tools.postgres_connection import RetailPostgresConnection, transaction
from mcp_tools.retail_store import RetailStore, RetailStoreError


class PostgresRetailStore(RetailStore):
    def __init__(self, pool, seed_path, *, language="zh"):
        self.pool = pool
        self.seed_path = seed_path
        self.language = language
        self._existing_database = None
        self._web_storage_id = True

    def _connect(self):
        return RetailPostgresConnection(self.pool)

    @contextmanager
    def _tx(self):
        with transaction(self.pool) as connection:
            web = current_attempt.get()
            permit = current_dispatch.get()
            if permit is not None:
                self._assert_dispatch(connection, permit["dispatch_id"], permit=permit)
            elif web is not None:
                self._assert_attempt(connection, web)
            else:
                raise RetailStoreError("A product business write requires a trusted Web attempt")
            yield connection

    @staticmethod
    def _assert_attempt(connection, web):
        row = connection.execute(
            """SELECT 1 FROM product_sessions p JOIN auth_accounts a ON a.id=p.account_id
               JOIN auth_sessions c ON c.account_id=a.id
               JOIN web_session_recovery r ON r.session_id=p.id
               LEFT JOIN web_grant_epochs g ON g.account_id=a.id
               WHERE p.id=? AND a.id=? AND c.id=? AND p.closed=0 AND a.disabled=0 AND c.revoked=0
                 AND c.expires_at > extract(epoch from clock_timestamp())
                 AND r.registered_grant_epoch=coalesce(g.epoch,0) AND r.recovery_state='dirty'
                 AND EXISTS (SELECT FROM web_runs w WHERE w.attempt_id=r.attempt_id
                     AND w.status='running' AND executor_live(w.executor_id) FOR SHARE)
                 AND r.attempt_id=? AND r.attempt_seq=? FOR SHARE OF p,a,c,r""",
            (web.attempt.session_id, web.principal.account_id, web.principal.auth_session_id,
             web.attempt.attempt_id, web.attempt.attempt_seq),
        ).fetchone()
        if row is None:
            raise RetailStoreError("The Web attempt is no longer authorized")

    @staticmethod
    def _assert_dispatch(connection, dispatch_id, *, permit, actor=None, session_id=None):
        row = connection.execute(
            """SELECT d.* FROM web_dispatches d JOIN product_sessions p ON p.id=d.session_id
               JOIN auth_accounts a ON a.id=p.account_id AND a.id=d.account_id
               JOIN auth_sessions c ON c.id=d.credential_id AND c.account_id=a.id
               JOIN web_session_recovery r ON r.session_id=p.id
               LEFT JOIN web_grant_epochs g ON g.account_id=a.id
               WHERE d.dispatch_id=? AND d.status='pending' AND p.closed=0 AND a.disabled=0 AND c.revoked=0
                 AND c.expires_at > extract(epoch from clock_timestamp())
                 AND p.grant_hash=d.grant_hash AND r.registered_grant_epoch=coalesce(g.epoch,0)
                 AND d.grant_epoch=r.registered_grant_epoch AND r.recovery_state='dirty'
                 AND EXISTS (SELECT FROM web_runs w WHERE w.attempt_id=r.attempt_id
                     AND w.status='running' AND executor_live(w.executor_id) FOR SHARE)
                 AND r.attempt_id=d.attempt_id AND r.attempt_seq=? FOR SHARE OF p,a,c,r,d""",
            (dispatch_id, permit["attempt_seq"]),
        ).fetchone()
        if (row is None or any(row[field] != permit[field] for field in (
                "dispatch_seq", "generation", "attempt_id", "fingerprint", "action", "op_id"))
                or (actor is not None and (actor, session_id) != ("account:" + row["account_id"], row["session_id"]))):
            raise RetailStoreError("The Web dispatch is no longer authorized")
        return row

    @contextmanager
    def authorize_tool(self, permit, actor, session_id):
        # Check before private reads. Write transactions repeat the credential check
        # under row locks so a revoke cannot interleave with the commit.
        with closing(self._connect()) as connection:
            self._assert_dispatch(connection, permit["dispatch_id"], permit=permit, actor=actor, session_id=session_id)
            yield

    @staticmethod
    def _customer_allowed(connection, actor, conv_id, customer_id):
        return connection.execute(
            """SELECT 1 FROM product_sessions p JOIN auth_accounts a ON a.id=p.account_id
               JOIN auth_customer_grants g ON g.account_id=a.id
               WHERE p.id=? AND 'account:' || a.id=? AND p.closed=0 AND a.disabled=0 AND g.customer_id=?""",
            (conv_id, actor, customer_id),
        ).fetchone() is not None

    def _check_commit_confirmation(self, connection, actor, session_id, turn, op_id, decision):
        permit = current_dispatch.get()
        if permit is None or permit.get("op_id") != op_id:
            raise RetailStoreError("The action does not match the original authorized operation")
        return super()._check_commit_confirmation(connection, actor, session_id, turn, op_id, decision)

    def _check_preview_order_version(self, pending, order_row):
        if order_row is not None and pending["base_order_version"] != order_row["version"]:
            raise RetailStoreError(self._t("订单版本已变化，请重新确认。", "The order version changed. Review a fresh preview."))

    def _action_target(self, connection, kind, args, user_id):
        # Lock in the same order for all mutations. The original fingerprint
        # and version CAS then see the newly committed state from another session.
        connection.execute("SELECT user_id FROM users WHERE user_id=? FOR UPDATE", (user_id,)).fetchone()
        if args.get("order_id"):
            connection.execute("SELECT order_id FROM orders WHERE order_id=? AND user_id=? FOR UPDATE",
                               (args["order_id"], user_id)).fetchone()
        return super()._action_target(connection, kind, args, user_id)
