"""PostgreSQL persistence for the existing per-session budget accounting."""

from contextlib import closing, contextmanager

from evaluation.retail_ledger import LedgerError, RetailLedger
from mcp_tools.postgres_connection import RetailPostgresConnection


class PostgresLedger(RetailLedger):
    def __init__(self, pool, session_id, **kwargs):
        self.pool = pool
        self.session_id = session_id
        super().__init__(**kwargs, product_storage=True)

    def _connect(self):
        connection = RetailPostgresConnection(self.pool)
        try:
            connection.execute("SELECT set_config('retail.ledger_session', ?, true)", (self.session_id,))
            return connection
        except BaseException:
            connection.close()
            raise

    @contextmanager
    def _tx(self):
        with closing(self._connect()) as connection, connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 715))", (self.session_id,))
            yield connection

    def _initialize(self, budget, input_price, output_price, run_id, model):
        from evaluation.retail_ledger import INPUT_COUNT_BASIS, REQUEST_FORMAT_OVERHEAD_TOKENS, _now

        values = {
            "budget_cny": repr(budget), "input_cny_per_mtok": repr(input_price),
            "output_cny_per_mtok": repr(output_price), "run_id": run_id, "model": model,
            "input_count_basis": INPUT_COUNT_BASIS, "format_overhead_tokens": str(REQUEST_FORMAT_OVERHEAD_TOKENS),
            "settlement_policy": self.settlement_policy,
        }
        with self._tx() as connection:
            current = dict(connection.execute("SELECT key,value FROM meta"))
            if not current:
                connection.executemany("INSERT INTO meta(key,value) VALUES (?,?)",
                                       list(values.items()) + [("created_at", _now()), ("overrun_reason", "")])
            elif any(current.get(key) != value for key, value in values.items()):
                raise LedgerError("Session Ledger configuration changed")
        self._run_id = run_id
        self._pricing = {"budget_cny": budget, "input_cny_per_mtok": input_price,
                         "output_cny_per_mtok": output_price}

    def settle_unsent(self, reservation):
        self._settle(reservation, status="failed", actual_cny=0, input_tokens=None, output_tokens=None,
                     input_main=None, cache_read=0, cache_write=0, usage_present=False, latency_ms=0,
                     error="authorization_lost_before_transport", violation=None)
