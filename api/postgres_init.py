"""Apply product migrations and seed an empty database explicitly before Web startup."""

from mcp_tools import retail_market as market
import argparse
import asyncio
from getpass import getpass
import os
from pathlib import Path

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import connect
from psycopg.conninfo import make_conninfo

from api.postgres_storage import PostgresAuth
from mcp_tools.postgres_connection import pool_for, transaction
from mcp_tools.postgres_retail_store import PostgresRetailStore
from mcp_tools.retail_store import EXPECTED_SEED_SHA256, SCHEMA_VERSION, _sha256_file


async def initialize(dsn, seed_path):
    seed_path = Path(seed_path)
    seed_hash = _sha256_file(seed_path)
    if seed_hash != (market.SEED if market.CN else EXPECTED_SEED_SHA256):
        raise ValueError("PostgreSQL initialization requires the pinned synthetic retail seed")
    market.verify({**market.META, "seed_sha256": seed_hash}, seed_path)
    migrations = Path(__file__).resolve().parents[1] / "mcp_tools" / "postgres_migrations"
    # A dedicated connection serializes migrations, the seed and the official Saver setup.
    with connect(dsn, autocommit=True) as lock:
        lock.execute("SELECT pg_advisory_lock(183320710, 3)")
        try:
            with lock.transaction():
                applied = set()
                if lock.execute("SELECT to_regclass('retail.schema_migrations')").fetchone()[0]:
                    applied = {row[0] for row in lock.execute("SELECT version FROM retail.schema_migrations")}
                paths = sorted(migrations.glob("*.sql"))
                versions = {int(path.name.split("_", 1)[0]) for path in paths}
                if not applied <= versions:
                    raise RuntimeError("PostgreSQL schema is newer than this application")
                for path in paths:
                    version = int(path.name.split("_", 1)[0])
                    if version not in applied:
                        lock.execute(path.read_text(encoding="utf-8"))
                        lock.execute("INSERT INTO retail.schema_migrations VALUES (%s)", (version,))
            with pool_for(dsn) as pool, transaction(pool) as connection:
                current = dict(connection.execute("SELECT key,value FROM meta"))
                if current:
                    market.verify(current, seed_path)
                if not current:
                    if connection.execute(
                        "SELECT EXISTS(SELECT 1 FROM users UNION ALL SELECT 1 FROM orders UNION ALL SELECT 1 FROM products)"
                    ).fetchone()[0]:
                        raise RuntimeError("Refusing to seed an existing unregistered PostgreSQL dataset")
                    PostgresRetailStore(pool, seed_path)._import_seed(connection, seed_hash, manage_transaction=False)
                elif current.get("seed_sha256") != seed_hash or current.get("schema_version") != SCHEMA_VERSION:
                    raise RuntimeError("PostgreSQL seed identity mismatch")
            saver_dsn = make_conninfo(dsn, options="-c search_path=public,pg_catalog")
            async with AsyncPostgresSaver.from_conn_string(saver_dsn) as saver:
                await saver.setup()
        finally:
            lock.execute("SELECT pg_advisory_unlock(183320710, 3)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=Path)
    parser.add_argument("--account")
    parser.add_argument("--customer", action="append", default=[])
    args = parser.parse_args()
    dsn = os.environ["RETAIL_POSTGRES_DSN"]
    asyncio.run(initialize(dsn, args.seed))
    if args.account:
        password = getpass("Password: ")
        if password != getpass("Confirm password: "):
            parser.error("Passwords did not match")
        with pool_for(dsn) as pool:
            print(PostgresAuth(pool).create_account(args.account, password, "customer", args.customer))


if __name__ == "__main__":
    main()
