from contextlib import closing
from pathlib import Path
import asyncio
import json
import uuid

from fastapi import HTTPException
import pytest
from starlette.responses import Response, StreamingResponse

from api.auth import AuthService
from api.web_delivery import AuthorizedResponse
from api.web_recordings import RecordingUnavailable, read_recording
from api.web_session_registry import WebSessionRegistry


def _identity(tmp_path):
    auth = AuthService(tmp_path / "auth.sqlite")
    auth.initialize()
    aid = auth.create_account("customer", "session-test-password", "customer", ["customer-1"])
    token = auth.login("customer", "session-test-password", "peer", "bearer")
    principal = auth.authenticate(token, "bearer")
    return auth, aid, principal


def _register(registry, principal, session="session", storage_id=None):
    value = storage_id or uuid.uuid4()
    registry.register(principal, session, value, profile="lite", mode="single", language="zh",
                      fingerprint="test-recipe", thread_id=session + "-thread")
    return value


def _schema(auth):
    with closing(auth._connect()) as db:
        return (
            db.execute("PRAGMA user_version").fetchone()[0],
            db.execute("PRAGMA schema_version").fetchone()[0],
            [tuple(row) for row in db.execute("SELECT name, sql FROM sqlite_schema ORDER BY name")],
            [tuple(row) for row in db.execute("SELECT * FROM product_sessions")],
        )


def test_web_migration_rollback_idempotence_and_legacy_ownership(tmp_path, monkeypatch):
    auth, _, principal = _identity(tmp_path)
    auth.register_session(principal, "legacy", "web")
    registry = WebSessionRegistry(auth)
    before = _schema(auth)

    def fail(_):
        raise RuntimeError("injected before version update")

    with monkeypatch.context() as patch:
        patch.setattr(registry, "_verify_schema", fail)
        with pytest.raises(RuntimeError, match="injected"):
            registry.migrate()
    assert _schema(auth) == before
    registry.migrate()
    once = _schema(auth)
    registry.migrate()
    assert _schema(auth) == once
    assert once[0] == 1
    assert once[3] == before[3]
    assert registry.require(principal, "legacy").storage_id is None
    auth.require_owner(principal, "legacy", "web")


def test_provisioning_and_archive_preserve_parent_and_enforce_current_credentials(tmp_path):
    auth, _, principal = _identity(tmp_path)
    registry = WebSessionRegistry(auth)
    registry.migrate()
    storage_id = _register(registry, principal)
    assert registry.require(principal, "session").init_state == "provisioning"
    assert registry.list(principal) == []
    registry.mark_ready(principal, "session")
    assert registry.list(principal)[0].storage_id == str(storage_id)
    with pytest.raises(HTTPException) as busy:
        registry.archive(principal, "session", busy=True)
    assert busy.value.status_code == 409
    assert not registry.require(principal, "session").archived
    registry.archive(principal, "session", busy=False)
    before = registry.require(principal, "session", archived=True)
    registry.archive(principal, "session", busy=True)
    assert registry.require(principal, "session", archived=True) == before
    auth.revoke(principal.auth_session_id)
    with pytest.raises(HTTPException) as denied:
        registry.archive(principal, "session", busy=False)
    assert denied.value.status_code == 401


def test_grant_epoch_does_not_rebind_after_original_grants_return(tmp_path):
    auth, aid, principal = _identity(tmp_path)
    registry = WebSessionRegistry(auth)
    registry.migrate()
    _register(registry, principal)
    registry.mark_ready(principal, "session")
    registry.update_account_access(aid, role="customer", disabled=False, grants=frozenset({"another"}))
    registry.update_account_access(aid, role="customer", disabled=False, grants=principal.authorized_customer_ids)
    with pytest.raises(HTTPException) as stale:
        registry.require(principal, "session")
    assert stale.value.status_code == 404
    assert registry.list(principal) == []


def _record(folder: Path, *, session="legacy", storage=None):
    folder.mkdir(parents=True, mode=0o700)
    head = {"type": "session", "id": session, "mode": "multi", "language": "zh", "greeting": "hi"}
    if storage:
        head.update(storage_id=str(storage), recording_version=1)
    events = [head, {"type": "turn_start", "turn": 1, "seq": 1, "ts": 1},
              {"type": "turn_end", "turn": 1, "seq": 2, "ts": 2, "response": "Customer reply",
               "success": False, "operation_outcomes": [], "private_field": "private diagnostic"}]
    path = folder / "customer-events.jsonl"
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    return path


def test_legacy_recording_ignores_metadata_and_rejects_indirection(tmp_path):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    path = _record(root / "legacy")
    path.with_suffix(".meta.json").write_text("decoy", encoding="utf-8")
    data = read_recording(root, "legacy", None)
    assert data.turns == 1 and b"Customer reply" in data.payload
    assert b"private diagnostic" not in data.payload
    other = root / "related"
    other.hardlink_to(path)
    with pytest.raises(RecordingUnavailable):
        read_recording(root, "legacy", None)
    other.unlink()
    path.rename(other)
    path.symlink_to(other)
    with pytest.raises(RecordingUnavailable):
        read_recording(root, "legacy", None)


def test_new_recording_never_falls_back_to_legacy_or_returns_a_partial_tail(tmp_path):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    _record(root / "legacy")
    storage = uuid.uuid4()
    with pytest.raises(RecordingUnavailable):
        read_recording(root, "legacy", str(storage))
    path = _record(root / "v1" / str(storage), storage=storage)
    assert b"Customer reply" in read_recording(root, "legacy", str(storage)).payload
    with path.open("ab") as h:
        h.write(b'{"type": "turn_end"')
    with pytest.raises(RecordingUnavailable):
        read_recording(root, "legacy", str(storage))


def test_delivery_rechecks_after_headers_and_between_sse_events():
    async def run(stream):
        revoked = False
        observed = []

        def verify():
            if revoked:
                raise HTTPException(401, "revoked")

        async def send(event):
            nonlocal revoked
            observed.append(event)
            if event.get("body") == b"first" or (not stream and event["type"] == "http.response.start"):
                revoked = True

        async def receive():
            await asyncio.sleep(100)
            return {"type": "http.disconnect"}

        async def chunks():
            yield b"first"
            yield b"second"

        response = (StreamingResponse(chunks(), media_type="text/event-stream")
                    if stream else Response(b"private"))
        decorated = AuthorizedResponse(response, verify)
        if stream:
            await decorated({"type": "http"}, receive, send)
            assert [item.get("body") for item in observed] == [None, b"first", b""]
        else:
            with pytest.raises(HTTPException, match="revoked"):
                await decorated({"type": "http"}, receive, send)
            assert [item["type"] for item in observed] == ["http.response.start"]

    asyncio.run(run(False))
    asyncio.run(run(True))



def test_n04a_existing_open_rejects_missing_replaced_and_readonly_files(tmp_path):
    from contextlib import closing
    from api.web_existing_sqlite import ExistingDatabase, ExistingDatabaseError
    import sqlite3

    root = tmp_path / "sessions"
    root.mkdir(mode=0o700)
    storage = str(uuid.uuid4())
    folder = root / "v1" / storage
    folder.mkdir(parents=True, mode=0o700)
    target = ExistingDatabase(root, "session", storage, "retail.sqlite")

    def validate(_):
        return None

    with pytest.raises(ExistingDatabaseError):
        target.connect(writable=True, validate=validate)
    assert not target.path.exists()
    with closing(sqlite3.connect(target.path)) as conn:
        conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY)")
    stage = target.path.read_bytes()
    with closing(target.connect(writable=False, validate=validate)) as conn:
        assert conn.execute("SELECT count(*) FROM sample").fetchone()[0] == 0
    with closing(target.connect(writable=True, validate=validate)) as conn:
        assert not conn.in_transaction
    assert stage == target.path.read_bytes()
    target.path.chmod(0o400)
    with pytest.raises(ExistingDatabaseError):
        target.connect(writable=True, validate=validate)
    target.path.chmod(0o600)
    folder.chmod(0o500)
    with pytest.raises(ExistingDatabaseError):
        target.connect(writable=True, validate=validate)
    folder.chmod(0o700)
    foreign = root / "other.sqlite"
    target.path.rename(foreign)
    target.path.symlink_to(foreign)
    with pytest.raises(ExistingDatabaseError):
        target.connect(writable=False, validate=validate)
    assert foreign.read_bytes() == stage



def test_n04a_validation_only_saver_rejects_old_writes_schema(tmp_path):
    import sqlite3
    from contextlib import closing
    from api.web_existing_sqlite import ExistingDatabase
    from api.web_session_storage import ExistingSessionSaver, initialize_checkpoint

    root = tmp_path / "sessions"
    root.mkdir(mode=0o700)
    storage = str(uuid.uuid4())
    folder = root / "v1" / storage
    folder.mkdir(parents=True, mode=0o700)
    target = ExistingDatabase(root, "session", storage, "checkpoints.sqlite")

    async def scenario():
        await initialize_checkpoint(target.path, storage, "thread")
        with closing(sqlite3.connect(target.path)) as conn, conn:
            conn.execute("ALTER TABLE writes DROP COLUMN task_path")
            expected = [tuple(row) for row in conn.execute("PRAGMA table_info(writes)")]

        async def setup(conn):
            await ExistingSessionSaver(conn, storage, "thread").setup()

        with pytest.raises(ValueError, match="Unexpected checkpoint schema"):
            await target.connect_saver(writable=True, validate=setup)
        with closing(sqlite3.connect(target.path)) as conn:
            assert [tuple(row) for row in conn.execute("PRAGMA table_info(writes)")] == expected

    asyncio.run(scenario())



@pytest.mark.parametrize("sidecar", ["-wal", "-shm", "-journal"])
def test_n04a_existing_open_rejects_untrusted_sidecars(tmp_path, sidecar):
    import sqlite3
    from api.web_existing_sqlite import ExistingDatabase, ExistingDatabaseError

    root = tmp_path / "sessions"
    root.mkdir(mode=0o700)
    storage = str(uuid.uuid4())
    folder = root / "v1" / storage
    folder.mkdir(parents=True, mode=0o700)
    target = ExistingDatabase(root, "session", storage, "retail.sqlite")
    with closing(sqlite3.connect(target.path)) as conn:
        conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY)")
    original = target.path.read_bytes()
    decoy = tmp_path / "foreign-sidecar"
    decoy.write_bytes(b"foreign")
    (folder / (target.name + sidecar)).symlink_to(decoy)
    with pytest.raises(ExistingDatabaseError):
        target.connect(writable=True, validate=lambda conn: None)
    assert target.path.read_bytes() == original
    assert decoy.read_bytes() == b"foreign"


@pytest.mark.parametrize("fault", ["removed", "replacement", "outside_link", "driver_readonly"])
def test_n04a_rechecks_original_file_at_driver_boundary(tmp_path, monkeypatch, fault):
    import sqlite3
    from api.web_existing_sqlite import ExistingDatabase, ExistingDatabaseError

    root = tmp_path / "sessions"
    root.mkdir(mode=0o700)
    storage = str(uuid.uuid4())
    folder = root / "v1" / storage
    folder.mkdir(parents=True, mode=0o700)
    target = ExistingDatabase(root, "session", storage, "retail.sqlite")
    outside = tmp_path / "outside.sqlite"
    for path in (target.path, outside):
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE test_marker(value TEXT)")
    original = target.path.read_bytes()
    outside_bytes = outside.read_bytes()
    start, connect = target._start, sqlite3.connect
    calls = []

    def inject(self, fd, *, writable):
        proof = start(fd, writable=writable)
        if fault != "driver_readonly":
            target.path.rename(folder / "original.sqlite")
            if fault == "replacement":
                target.path.write_bytes(original)
            elif fault == "outside_link":
                target.path.symlink_to(outside)
        return proof

    def observe(database, *args, **kwargs):
        calls.append(database)
        return connect(database.replace("mode=rw", "mode=ro"), *args, **kwargs)

    monkeypatch.setattr(ExistingDatabase, "_start", inject)
    monkeypatch.setattr(sqlite3, "connect", observe)
    with pytest.raises(ExistingDatabaseError):
        target.connect(writable=True, validate=lambda _: pytest.fail("read from an unverified connection"))
    assert len(calls) == (1 if fault == "driver_readonly" else 0)
    assert outside.read_bytes() == outside_bytes
    if fault == "removed":
        assert not target.path.exists()
    if fault != "driver_readonly":
        assert (folder / "original.sqlite").read_bytes() == original


@pytest.mark.parametrize("fault", ["wrong_identity", "missing_table"])
def test_n04a_independent_formal_history_rejects_invalid_bundle(tmp_path, fault):
    import sqlite3
    from api.web_existing_sqlite import ExistingDatabase, ExistingDatabaseError
    from api.web_session_storage import read_formal_history
    from mcp_tools.web_publication import initialize_publication

    root = tmp_path / "sessions"
    root.mkdir(mode=0o700)
    storage = str(uuid.uuid4())
    folder = root / "v1" / storage
    folder.mkdir(parents=True, mode=0o700)
    target = ExistingDatabase(root, "session", storage, "retail.sqlite")
    with closing(sqlite3.connect(target.path)) as conn, conn:
        conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT)")
        initialize_publication(conn, storage if fault == "missing_table" else str(uuid.uuid4()))
        if fault == "missing_table":
            conn.execute("DROP TABLE web_published_turns")
    before = target.path.read_bytes()
    with pytest.raises((ExistingDatabaseError, sqlite3.OperationalError)):
        read_formal_history(root, "session", storage, "actor")
    assert target.path.read_bytes() == before
