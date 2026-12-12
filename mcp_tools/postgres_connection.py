"""Connection handling for RetailResolve's shared SQL statements."""

from contextlib import contextmanager

from psycopg_pool import ConnectionPool


def _row_factory(cursor):
    columns = {column.name: index for index, column in enumerate(cursor.description or ())}

    class Row(tuple):
        def __getitem__(self, key):
            return super().__getitem__(columns[key] if isinstance(key, str) else key)

        def keys(self):
            return columns.keys()

    return Row


class RetailPostgresConnection:
    """Use the existing positional parameters and row access in shared retail queries."""

    def __init__(self, pool):
        self.pool = pool
        self.raw = pool.getconn()

    def execute(self, query, params=()):
        return self.raw.execute(query.replace("?", "%s"), params) if params else self.raw.execute(query)

    def executemany(self, query, params):
        with self.raw.cursor() as cursor:
            cursor.executemany(query.replace("?", "%s"), params)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            self.raw.commit()
        else:
            self.raw.rollback()

    def close(self):
        connection, self.raw = self.raw, None
        if connection is not None:
            try:
                if not connection.closed:
                    connection.rollback()
            finally:
                self.pool.putconn(connection)


def pool_for(dsn, *, ledger=False, size=6):
    search_path = "retail_budget,retail,pg_catalog" if ledger else "retail,pg_catalog"
    return ConnectionPool(
        dsn, kwargs={"row_factory": _row_factory, "options": "-c search_path=" + search_path},
        min_size=0, max_size=size, timeout=8, open=True,
    )


@contextmanager
def transaction(pool):
    connection = RetailPostgresConnection(pool)
    try:
        with connection:
            yield connection
    finally:
        connection.close()
