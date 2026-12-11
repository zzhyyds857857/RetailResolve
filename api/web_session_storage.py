"""New-session identity initialization and read-only publication access."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import fields
from pathlib import Path
from urllib.parse import urlsplit

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agents.web_checkpoint_evidence import AttemptTrackingSaver
from api.web_existing_sqlite import ExistingDatabase
from api.web_recordings import RecordingUnavailable
from mcp_tools.web_publication import read_publications

_CONFIG_PATHS = {
    "db_path", "checkpoint_path", "ledger_path", "event_log_path", "mcp_stderr_log", "existing_web_bundle",
    "chroma_path", "qwen_python", "qwen_model_dir", "tokenizer_path", "semantic_model_path",
    "seed_path", "policy_path", "knowledge_path", "support_knowledge_path", "support_manifest_path",
}
_ASSETS = ("seed_path", "policy_path", "knowledge_path", "support_knowledge_path", "support_manifest_path")


def _asset_sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _service_target(url: str) -> tuple[str, str | None, int | None, str]:
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port, parsed.path


def recipe_fingerprint(config) -> str:
    params = {field.name: getattr(config, field.name) for field in fields(config)
              if field.name not in _CONFIG_PATHS and field.name not in {"base_url", "redis_url"}}
    params["model_target"] = _service_target(config.base_url)
    params["memory_target"] = _service_target(config.redis_url)
    params["assets"] = {name: _asset_sha(getattr(config, name)) for name in _ASSETS}
    params["resource_paths"] = {name: str(getattr(config, name)) for name in (
        "chroma_path", "qwen_python", "qwen_model_dir", "tokenizer_path", "semantic_model_path",
    )}
    params["format"] = "retail-workflow:1/langgraph:1.2.16/sqlite-saver:3.1.2"
    return hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def initialize_checkpoint(path: Path, storage_id: str, thread_id: str) -> None:
    async with aiosqlite.connect(path) as conn:
        await AsyncSqliteSaver(conn).setup()
        await conn.execute("""CREATE TABLE web_checkpoint_bundle (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL,
            storage_id TEXT NOT NULL, thread_id TEXT NOT NULL
        )""")
        await conn.execute("INSERT INTO web_checkpoint_bundle VALUES (1,1,?,?)", (storage_id, thread_id))
        await conn.commit()


class ExistingSessionSaver(AttemptTrackingSaver):
    """Use the original Saver writes with read-only setup validation."""

    def __init__(self, conn, storage_id: str, thread_id: str):
        super().__init__(conn)
        self.storage_id = storage_id
        self.thread_id = thread_id
        self._verified = False

    async def setup(self) -> None:
        async with self.lock:
            if self._verified:
                return
            async with self.conn.execute(
                "SELECT version,storage_id,thread_id FROM web_checkpoint_bundle WHERE singleton=1",
            ) as cursor:
                if await cursor.fetchone() != (1, self.storage_id, self.thread_id):
                    raise ValueError("Unexpected checkpoint bundle identity")
            for table, keys, fields_expected in (
                ("checkpoints", ("thread_id", "checkpoint_ns", "checkpoint_id"),
                 {"parent_checkpoint_id", "type", "checkpoint", "metadata"}),
                ("writes", ("thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"),
                 {"task_path", "channel", "type", "value"}),
            ):
                async with self.conn.execute(f"PRAGMA table_info({table})") as cursor:
                    fields = await cursor.fetchall()
                pk = tuple(row[1] for row in sorted((r for r in fields if r[5]), key=lambda r: r[5]))
                if pk != keys or not fields_expected <= {row[1] for row in fields}:
                    raise ValueError("Unexpected checkpoint schema")
            async with self.conn.execute("PRAGMA journal_mode") as cursor:
                info = await cursor.fetchone()
                if info != ("wal",):
                    raise ValueError("The original checkpoint is not using WAL")
            self._verified = True


def initialize_ledger(path: Path, run_id: str) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        row = conn.execute("SELECT value FROM meta WHERE key='run_id'").fetchone()
        if row is None or row[0] != run_id:
            raise RuntimeError("Unexpected Web Ledger identity")
        conn.execute("""CREATE TABLE web_model_reservations (
            request_id TEXT PRIMARY KEY REFERENCES entries(request_id),
            attempt_id TEXT NOT NULL, dispatch_seq INTEGER NOT NULL,
            UNIQUE(attempt_id, dispatch_seq)
        )""")


def open_business_readonly(database: ExistingDatabase) -> sqlite3.Connection:
    def validate(conn):
        meta = dict(conn.execute("SELECT key,value FROM meta WHERE key IN ('web_storage_id','web_recovery_version')"))
        if meta != {"web_storage_id": database.storage_id, "web_recovery_version": "1"}:
            raise RecordingUnavailable("Business store identity mismatch")

    return database.connect(writable=False, validate=validate)


def read_formal_history(root: Path, session_id: str, storage_id: str, actor: str, *,
                        after: int = 0, limit: int = 51) -> list[dict]:
    database = ExistingDatabase(root, session_id, storage_id, "retail.sqlite")
    with closing(open_business_readonly(database)) as conn:
        conn.execute("BEGIN")
        return read_publications(conn, actor, session_id, after=after, limit=limit)
