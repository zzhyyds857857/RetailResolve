"""Read customer recordings from the originally opened file on a private POSIX volume."""
from __future__ import annotations

import json
import math
import os
import re
import stat
import threading
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from api.web_security import LIVE_NODES, LIVE_ROLES, LIVE_STAGES

MAX_RECORDING_BYTES = 16 * 1024 * 1024
MAX_RECORD_LINE = 256 * 1024
_FILE = "customer-events.jsonl"
_LEGACY_ID = re.compile(r"[a-zA-Z0-9-]{1,80}\Z")
_OUTCOMES = frozenset({"displayed", "executed", "withdrawn", "unknown"})
_LOCKS = tuple(threading.Lock() for _ in range(32))
_CAPTURE_SLOTS = threading.BoundedSemaphore(2)
_PATH_TEXT = re.compile(r"(?i)(?:[a-z]:[\\/]|\\\\)[^\s<>\"'`]+|(?<![\w:/])/(?:[\w.-]+/)+[^\s<>\"'`]*")


class RecordingUnavailable(ValueError):
    """The recorded customer projection cannot be trusted or safely returned."""


def clean_customer_text(value: str) -> str:
    return _PATH_TEXT.sub("[path]", value)


def recording_lock(session_id: str):
    return _LOCKS[hash(session_id) % len(_LOCKS)]


def _file_identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _check_directory(info: os.stat_result, *, private: bool) -> None:
    if not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, os.geteuid()}:
        raise RecordingUnavailable("Untrusted recording directory")
    if private and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise RecordingUnavailable("Recording directory is not private")
    if info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
        raise RecordingUnavailable("Recording directory can be replaced")


@contextmanager
def recording_directory(root: Path, session_id: str, storage_id: str | None):
    if os.name != "posix" or not root.is_absolute() or ".." in root.parts:
        raise RecordingUnavailable("Recording platform unavailable")
    if storage_id is None:
        if not _LEGACY_ID.fullmatch(session_id):
            raise RecordingUnavailable("Invalid recording identity")
        components = (session_id,)
    else:
        if str(uuid.UUID(storage_id)) != storage_id:
            raise RecordingUnavailable("Invalid storage identity")
        components = ("v1", storage_id)

    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root.anchor, flags)
        stack.callback(os.close, fd)
        for component in root.parts[1:]:
            parent = fd
            fd = os.open(component, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            _check_directory(os.fstat(fd), private=False)
        root_info = os.fstat(fd)
        _check_directory(root_info, private=True)
        for component in components:
            parent = fd
            info = os.stat(component, dir_fd=parent, follow_symlinks=False)
            fd = os.open(component, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            opened = os.fstat(fd)
            _check_directory(opened, private=False)
            if opened.st_dev != root_info.st_dev or _file_identity(info) != _file_identity(opened):
                raise RecordingUnavailable("Recording directory changed")
        yield fd


def _capture(fd: int) -> tuple[bytes, float]:
    before = os.stat(_FILE, dir_fd=fd, follow_symlinks=False)
    handle = os.open(_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(handle, "rb") as source:
        opened = os.fstat(source.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or opened.st_uid != os.geteuid()
                or opened.st_mode & 0o022 or opened.st_dev != os.fstat(fd).st_dev
                or _file_identity(before) != _file_identity(opened)
                or not 0 < opened.st_size <= MAX_RECORDING_BYTES):
            raise RecordingUnavailable("Untrusted recording file")
        data = source.read(opened.st_size + 1)
        after = os.fstat(source.fileno())
        still_at_path = os.stat(_FILE, dir_fd=fd, follow_symlinks=False)
        if (len(data) != opened.st_size or _file_identity(after) != _file_identity(still_at_path)
                or (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns)
                != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or not data.endswith(b"\n")):
            raise RecordingUnavailable("Recording changed during capture")
        return data, opened.st_mtime


def _text(value, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise RecordingUnavailable("Invalid customer text")
    return clean_customer_text(value)


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _project(record: dict) -> dict | None:
    kind = record.get("type")
    if kind not in ("turn_start", "turn_end", "turn_error", "start", "end", "stage"):
        return None
    turn, seq, ts = (record.get(key) for key in ("turn", "seq", "ts"))
    if type(turn) is not int or turn < 1 or type(seq) is not int or seq < 1 or not _number(ts):
        raise RecordingUnavailable("Invalid recording event")
    safe = {"type": kind, "turn": turn, "seq": seq, "ts": ts}
    if kind == "stage":
        if record.get("stage") not in LIVE_STAGES:
            return None
        safe["stage"] = record["stage"]
    elif kind in ("start", "end"):
        if record.get("kind") != "node" or record.get("name") not in LIVE_NODES:
            return None
        ident = _text(record.get("id"), 128)
        safe.update(kind="node", name=record["name"], id=ident)
        if kind == "end":
            safe["status"] = record.get("status") if record.get("status") in ("ok", "waiting", "error") else "ok"
    elif kind == "turn_error":
        safe["error"] = "turn_failed"
    elif kind == "turn_end":
        outcomes = record.get("operation_outcomes", ())
        if (not isinstance(outcomes, (tuple, list)) or any(
            not isinstance(item, str) or item not in _OUTCOMES for item in outcomes
        )):
            raise RecordingUnavailable("Invalid customer operation outcomes")
        if type(record.get("success")) is not bool:
            raise RecordingUnavailable("Invalid recording result")
        safe.update(response=_text(record.get("response"), 64 * 1024), success=record["success"],
                    operation_outcomes=list(outcomes), snapshot={"bound_user": None, "business": {}, "state": {}})
        if record.get("primary_agent") in LIVE_ROLES:
            safe["primary_agent"] = record["primary_agent"]
    return safe


@dataclass(frozen=True)
class Recording:
    mode: str
    language: str
    modified: float
    turns: int
    payload: bytes

    def summary(self, session_id: str) -> dict:
        return {"source": "recorded", "name": session_id, "mode": self.mode,
                "modified": self.modified, "turns": self.turns}


def read_recording(root: Path, session_id: str, storage_id: str | None) -> Recording:
    if not _CAPTURE_SLOTS.acquire(blocking=False):
        raise RecordingUnavailable("Customer recording limit reached")
    try:
        with recording_lock(session_id), recording_directory(root, session_id, storage_id) as fd:
            content, modified = _capture(fd)
        records = iter(content.splitlines())
        header = json.loads(next(records))
        if (not isinstance(header, dict) or header.get("type") != "session" or header.get("id") != session_id
                or header.get("mode") not in ("single", "multi") or header.get("language") not in ("en", "zh")
                or (storage_id is None and header.get("storage_id") is not None)
                or (storage_id is not None and (header.get("storage_id") != storage_id
                                               or header.get("recording_version") != 1))):
            raise RecordingUnavailable("Recording identity mismatch")
        mode, language = header["mode"], header["language"]
        projected = bytearray()
        def append(value: dict) -> None:
            encoded = (json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode()
            if len(projected) + len(encoded) > MAX_RECORDING_BYTES:
                raise RecordingUnavailable("Customer projection limit exceeded")
            projected.extend(encoded)
        append({"type": "session", "id": session_id, "mode": mode, "language": language,
                "greeting": _text(header.get("greeting", ""), 2048)})
        turns = set()
        for line in records:
            if len(line) > MAX_RECORD_LINE:
                raise RecordingUnavailable("Recording line limit exceeded")
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("type") == "session":
                raise RecordingUnavailable("Invalid recording format")
            safe = _project(event)
            if safe is None:
                continue
            if safe["type"] == "turn_start":
                turns.add(safe["turn"])
            append(safe)
        return Recording(mode, language, modified, len(turns), bytes(projected))
    except (OSError, UnicodeError, ValueError, OverflowError, RecursionError, StopIteration, TypeError) as exc:
        raise RecordingUnavailable("Customer recording unavailable") from exc
    finally:
        _CAPTURE_SLOTS.release()
