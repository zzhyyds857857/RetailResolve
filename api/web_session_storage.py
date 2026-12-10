"""New-session identity initialization and read-only publication access."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import fields
from pathlib import Path
from stat import S_ISREG
from urllib.parse import urlsplit

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from api.web_recordings import RecordingUnavailable, recording_directory
from mcp_tools.web_publication import read_publications

_CONFIG_PATHS = {
    "db_path", "checkpoint_path", "ledger_path", "event_log_path", "mcp_stderr_log",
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


def read_formal_history(root: Path, session_id: str, storage_id: str, actor: str, *,
                        after: int = 0, limit: int = 51) -> list[dict]:
    with recording_directory(root, session_id, storage_id) as fd:
        name = "retail.sqlite"
        file = root / "v1" / storage_id / name
        before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if (not S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_dev != os.fstat(fd).st_dev
                or before.st_uid != os.geteuid() or before.st_mode & 0o022):
            raise RecordingUnavailable("Untrusted business store")
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                side = os.stat(name + suffix, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if (not S_ISREG(side.st_mode) or side.st_nlink != 1 or side.st_dev != before.st_dev
                    or side.st_uid != before.st_uid or side.st_mode & 0o022):
                raise RecordingUnavailable("Untrusted database sidecar")

        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            now = os.stat(name, dir_fd=fd, follow_symlinks=False)
            path_now = os.stat(file, follow_symlinks=False)
            identities = {(item.st_dev, item.st_ino) for item in (before, now, path_now)}
            if len(identities) != 1:
                raise RecordingUnavailable("Business store changed")
            meta = dict(conn.execute("SELECT key,value FROM meta WHERE key IN ('web_storage_id','web_recovery_version')"))
            if meta != {"web_storage_id": storage_id, "web_recovery_version": "1"}:
                raise RecordingUnavailable("Business store identity mismatch")
            return read_publications(conn, actor, session_id, after=after, limit=limit)
