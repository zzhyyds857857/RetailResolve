"""Existing-only Web SQLite open checks for a trusted Linux session volume."""
from __future__ import annotations

import os
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

import aiosqlite

from api.web_recordings import recording_directory

_DB_NAMES = frozenset({"retail.sqlite", "ledger.sqlite", "checkpoints.sqlite"})


class ExistingDatabaseError(ValueError):
    """The actual connection or its private database could not be verified."""


def _ident(st: os.stat_result) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def _file(fd: int, name: str) -> os.stat_result:
    result = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if (not stat.S_ISREG(result.st_mode) or result.st_nlink != 1 or result.st_uid != os.geteuid()
            or result.st_mode & 0o022 or result.st_dev != os.fstat(fd).st_dev):
        raise ExistingDatabaseError("Uncontrolled SQLite file")
    return result


def _database_and_sidecars(fd: int, name: str) -> os.stat_result:
    info = _file(fd, name)
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            _file(fd, name + suffix)
        except FileNotFoundError:
            continue
    return info


def _verify_filesystem(device: int) -> None:
    dev = f"{os.major(device)}:{os.minor(device)}"
    with Path("/proc/self/mountinfo").open(encoding="utf-8") as mounts:
        for line in mounts:
            mount, _, filesystem = line.partition(" - ")
            if mount.split()[2] == dev and filesystem.split()[0] == "ext4":
                return
    raise ExistingDatabaseError("Unverified Web database filesystem")


def _descriptors(identity: tuple[int, int]) -> dict[int, int]:
    matches = {}
    paths = Path("/proc/self/fd")
    for entry in paths.iterdir():
        try:
            if _ident(entry.stat()) != identity:
                continue
            report = (Path("/proc/self/fdinfo") / entry.name).read_text("ascii")
            line = next(line for line in report.splitlines() if line.startswith("flags:"))
            if _ident(entry.stat()) == identity:
                matches[int(entry.name)] = int(line.split()[1], 8) & os.O_ACCMODE
        except FileNotFoundError:
            continue
    return matches


@dataclass(frozen=True)
class ExistingDatabase:
    root: Path
    session_id: str
    storage_id: str
    name: str

    def __post_init__(self):
        if self.name not in _DB_NAMES:
            raise ExistingDatabaseError("Unknown Web database")

    @property
    def path(self) -> Path:
        return self.root / "v1" / self.storage_id / self.name

    def _start(self, fd: int, *, writable: bool):
        before = _database_and_sidecars(fd, self.name)
        identity = _ident(before)
        _verify_filesystem(before.st_dev)
        if writable and (not before.st_mode & stat.S_IWUSR
                         or not os.fstat(fd).st_mode & stat.S_IWUSR
                         or not os.access(self.path.parent, os.W_OK | os.X_OK, effective_ids=True)):
            raise ExistingDatabaseError("Web database lacks write permissions")
        if _ident(os.stat(self.path, follow_symlinks=False)) != identity:
            raise ExistingDatabaseError("SQLite pathname does not match the verified file")
        return identity, _descriptors(identity)

    def _verify_before_driver(self, fd: int, identity: tuple[int, int]) -> None:
        if (_ident(_database_and_sidecars(fd, self.name)) != identity
                or _ident(os.stat(self.path, follow_symlinks=False)) != identity):
            raise ExistingDatabaseError("The original database changed before the driver opened it")

    def _verify_open(self, fd: int, identity: tuple[int, int], before: dict[int, int], *, writable: bool):
        after = _descriptors(identity)
        expected = os.O_RDWR if writable else os.O_RDONLY
        added = after.keys() - before.keys()
        if (len(added) != 1 or after[next(iter(added))] != expected
                or any(after.get(key) != value for key, value in before.items())
                or _ident(_database_and_sidecars(fd, self.name)) != identity
                or _ident(os.stat(self.path, follow_symlinks=False)) != identity):
            raise ExistingDatabaseError("Unable to prove the actual SQLite connection identity and mode")

    def connect(self, *, writable: bool, validate, timeout: float = 5) -> sqlite3.Connection:
        """Validate the original Python connection, without DDL or DML."""
        connection = None
        try:
            with recording_directory(self.root, self.session_id, self.storage_id) as fd:
                identity, before = self._start(fd, writable=writable)
                mode = "rw" if writable else "ro"
                self._verify_before_driver(fd, identity)
                connection = sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True,
                                             timeout=timeout, isolation_level=None)
                connection.row_factory = sqlite3.Row
                self._verify_open(fd, identity, before, writable=writable)
                connection.execute("SELECT count(*) FROM sqlite_schema").fetchone()
                report = connection.execute("PRAGMA database_list").fetchone()
                if report is None or report[1] != "main" or Path(report[2]) != self.path:
                    raise ExistingDatabaseError("SQLite reported a different database")
                self._verify_open(fd, identity, before, writable=writable)
                validate(connection)
                if writable:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute("ROLLBACK")
                return connection
        except BaseException as exc:
            if connection is not None:
                connection.close()
            if isinstance(exc, (OSError, ValueError, sqlite3.Error, StopIteration)):
                raise ExistingDatabaseError("Web database cannot be opened safely") from exc
            raise

    async def connect_saver(self, *, writable: bool, validate) -> aiosqlite.Connection:
        connection = None
        try:
            with recording_directory(self.root, self.session_id, self.storage_id) as fd:
                identity, before = self._start(fd, writable=writable)
                mode = "rw" if writable else "ro"
                self._verify_before_driver(fd, identity)
                connection = await aiosqlite.connect(self.path.as_uri() + "?mode=" + mode, uri=True,
                                                     timeout=5, isolation_level=None)
                self._verify_open(fd, identity, before, writable=writable)
                async with connection.execute("SELECT count(*) FROM sqlite_schema") as cursor:
                    await cursor.fetchone()
                async with connection.execute("PRAGMA database_list") as cursor:
                    report = await cursor.fetchone()
                if report is None or report[1] != "main" or Path(report[2]) != self.path:
                    raise ExistingDatabaseError("SQLite reported a different database")
                self._verify_open(fd, identity, before, writable=writable)
                await validate(connection)
                if writable:
                    async with connection.execute("BEGIN IMMEDIATE"):
                        pass
                    async with connection.execute("ROLLBACK"):
                        pass
                return connection
        except BaseException:
            if connection is not None:
                await connection.close()
            raise


@dataclass(frozen=True)
class ExistingWebBundle:
    root: Path
    session_id: str
    storage_id: str
    thread_id: str

    @property
    def store(self) -> ExistingDatabase:
        return ExistingDatabase(self.root, self.session_id, self.storage_id, "retail.sqlite")

    @property
    def ledger(self) -> ExistingDatabase:
        return ExistingDatabase(self.root, self.session_id, self.storage_id, "ledger.sqlite")

    @property
    def checkpoint(self) -> ExistingDatabase:
        return ExistingDatabase(self.root, self.session_id, self.storage_id, "checkpoints.sqlite")
