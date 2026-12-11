"""PostgreSQL Web entry with one executor and independently readable sessions."""

from contextlib import AsyncExitStack, asynccontextmanager, closing
from dataclasses import dataclass, field, replace
import asyncio
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection, Error
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from starlette.staticfiles import StaticFiles

from agents.retail_runtime import start_product_runtime
from api.auth import build_auth_router
from api.postgres_storage import PostgresAuth, PostgresSessions
from api.web_console import (
    SessionManager, WebSession, WEB_DIST, build_router, filter_business, logger, web_runtime_config,
)
from api.web_security import project_business
from api.web_turn_evidence import EvidenceError
from core.retail_web_attempt import WebAttempt, fingerprint
from mcp_tools.postgres_connection import RetailPostgresConnection, pool_for
from mcp_tools.postgres_retail_store import PostgresRetailStore
from mcp_tools.web_publication import read_publications


@dataclass(frozen=True)
class ProductStorage:
    dsn: str = field(repr=False)
    business: object
    budget: object
    saver: AsyncPostgresSaver | None
    session_id: str = ""
    thread_id: str = ""


class ProductSession(WebSession):
    def read_snapshot(self):
        return read_snapshot(self.runtime.store, self.client_id, self.id, self.authorized_customer_ids)

    def log(self, event, *, diagnostic=False):
        # The registered turn and formal publication are persistent. Raw SSE is not history.
        return None


def read_snapshot(store, actor, session_id, grants):
    with closing(store._connect()) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        row = connection.execute("SELECT retail_user_id FROM sessions WHERE client_user_id=? AND conv_id=?",
                                 (actor, session_id)).fetchone()
        customer = row["retail_user_id"] if row else None
        if customer not in grants:
            customer = None
        business = {"users": {}, "orders": {}, "products": {}}
        operations = {}
        if customer:
            business["users"][customer] = {"user_id": customer}
            for item in connection.execute("SELECT order_id,status FROM orders WHERE user_id=? ORDER BY order_id",
                                           (customer,)):
                business["orders"][item["order_id"]] = project_business("orders", dict(item))
            rows = connection.execute(
                """SELECT op_id,kind,order_id,amount_cents,note,status,displayed_turn FROM pending_actions
                   WHERE client_user_id=? AND conv_id=? AND retail_user_id=? AND displayed_turn IS NOT NULL
                     AND (order_id IS NULL OR EXISTS (
                          SELECT 1 FROM orders o WHERE o.order_id=pending_actions.order_id AND o.user_id=?
                     ))""",
                (actor, session_id, customer, customer),
            )
            operations = {row["op_id"]: {
                "op_id": row["op_id"], "kind": row["kind"], "order_id": row["order_id"],
                "amount": None if row["amount_cents"] is None else row["amount_cents"] / 100,
                "status": "withdrawn" if row["note"] == "cancelled: user_withdrawal" else row["status"],
            } for row in rows}
        return {"bound_user": customer, "business": business, "state": {"pending_actions": operations}}


class PostgresSessionManager(SessionManager):
    storage: ProductStorage
    executor: AsyncConnection | None = None

    async def create(self, mode, language, *, profile, principal, registry):
        session_id = uuid4().hex
        # This value is only the registry's logical identity. There are no per-session files.
        registry.register(principal, session_id, UUID(hex=session_id), profile=profile, mode=mode,
                          language=language, fingerprint="postgres-product-v1", thread_id=uuid4().hex)
        return WebSession(session_id, mode, language, self.root, None, principal.business_actor, session_id,
                          snapshot={"bound_user": None, "business": {"users": {}, "orders": {}, "products": {}},
                                    "state": {"pending_actions": {}}})

    async def require_executor(self):
        if self.executor is None or self.executor.closed:
            raise HTTPException(503, "POSTGRES_EXECUTOR_UNAVAILABLE")
        try:
            await self.executor.execute("SELECT 1")
        except Error as exc:
            raise HTTPException(503, "POSTGRES_EXECUTOR_UNAVAILABLE") from exc

    async def open(self, principal, session_id, registry):
        if self.executor is None:
            registry.require(principal, session_id)
            raise HTTPException(409, "SESSION_RECOVERY_DISABLED")
        await self.require_executor()
        return await super().open(principal, session_id, registry)

    async def _verify_anchor(self, runtime, registration, actor, registry):
        if registration.access.recovery_state != "clean":
            raise EvidenceError("The previous attempt requires review")
        session_id = registration.access.session_id
        workflow = runtime.service.workflow
        snapshot = await workflow._graph.aget_state(workflow.config(actor, session_id))
        checkpoint = (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
        anchor = registration.anchor
        if (checkpoint != anchor.checkpoint_id
                or runtime.store.current_turn(actor, session_id) != (anchor.business_turn or 0)
                or runtime.ledger.summary()["unfinished_reservations"]
                or (checkpoint is not None and runtime.store.web_publication(actor, session_id, anchor.business_turn) is None)):
            raise EvidenceError("The persisted session does not match its last completed attempt")
        return snapshot

    async def _own_recovery(self, registry, opening, principal):
        registration = opening.registration
        access = registration.access
        session_id = access.session_id
        runtime = None
        session = None
        try:
            if registration.recipe_fingerprint != "postgres-product-v1":
                raise EvidenceError("Unknown PostgreSQL product session recipe")
            config = web_runtime_config(self.root, access.agent_mode, access.language, profile=access.runtime_profile,
                                        session_id=session_id)
            config = replace(config, postgres=replace(self.storage, session_id=session_id, thread_id=registration.thread_id),
                             memory_key_prefix=f"retail:pg:{principal.account_id}:{session_id}:",
                             memory_collection_suffix="_pg", mcp_stderr_log=None)
            runtime = await start_product_runtime(config, self.resources)
            snapshot = await self._verify_anchor(runtime, registration, principal.business_actor, registry)
            candidate = ProductSession(
                session_id, access.agent_mode, access.language, self.root, runtime,
                principal.business_actor, session_id, authorized_customer_ids=principal.authorized_customer_ids,
                storage_id=access.storage_id, turn=registration.anchor.business_turn or 0,
                owner=asyncio.current_task(), waiting_confirmation=snapshot.next == ("wait_user",),
            )
            candidate.snapshot = await asyncio.to_thread(candidate.read_snapshot)
            candidate.turn_snapshots[candidate.turn] = candidate.snapshot
            if opening.ready.done():
                return
            for waiter in opening.waiters.values():
                try:
                    if registry.recovery_registration(waiter, session_id) == registration:
                        break
                except HTTPException:
                    continue
            else:
                if opening.waiters:
                    opening.ready.set_exception(HTTPException(409, "SESSION_REVIEW_REQUIRED"))
                else:
                    opening.ready.cancel()
                return
            session = candidate
            self.sessions[session_id] = session
            self._opening.pop(session_id)
            opening.ready.set_result(session)
            await session.close_requested.wait()
        except asyncio.CancelledError:
            if not opening.ready.done():
                opening.ready.cancel()
            raise
        except Exception:
            if not opening.ready.done():
                if opening.waiters:
                    opening.ready.set_exception(HTTPException(409, "SESSION_REVIEW_REQUIRED"))
                else:
                    opening.ready.cancel()
            logger.exception("PostgreSQL session open failed for %s", session_id)
        finally:
            if self._opening.get(session_id) is opening:
                self._opening.pop(session_id)
                self._track_close(session_id, asyncio.current_task())
            await self._stop_session(session_id, session, runtime)

    async def admit_turn(self, session, principal, registry):
        await self.require_executor()
        registration = registry.recovery_registration(principal, session.id)
        try:
            before = await self._verify_anchor(session.runtime, registration, session.client_id, registry)
        except (EvidenceError, Error, ValueError) as exc:
            raise HTTPException(409, "SESSION_REVIEW_REQUIRED") from exc
        originals = tuple(session.runtime.store.active_pending(session.client_id, session.id))
        attempt = registry.admit(principal, registration)
        return WebAttempt(registry, principal, attempt, session.runtime.mcp_client.generation,
                          original_ops=originals), before

    @staticmethod
    async def finish_turn(session, web, before, message):
        binding = web.binding
        workflow = session.runtime.service.workflow
        config = workflow.config(binding.actor, binding.session_id)
        snapshot = await workflow._graph.aget_state(config)
        checkpoint = (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
        previous = (before.config or {}).get("configurable", {}).get("checkpoint_id")
        publication = session.runtime.store.web_publication(binding.actor, binding.session_id, binding.business_turn)
        if (web.graph_fail or web.mcp_uncertain or not checkpoint or checkpoint == previous or publication is None
                or snapshot.values.get("web_attempt") != binding.graph()
                or snapshot.next not in ((), ("wait_user",))
                or session.runtime.ledger.summary()["unfinished_reservations"]):
            raise EvidenceError("The PostgreSQL turn is incomplete and requires review")
        digest = fingerprint([binding.graph(), checkpoint, publication])
        if not web.registry.anchor(web.attempt, checkpoint_id=checkpoint, business_turn=binding.business_turn,
                                   digest=digest):
            raise EvidenceError("The admitted PostgreSQL attempt could not commit its terminal state")
        return snapshot

    def database_snapshot(self, principal, access, query):
        store = PostgresRetailStore(self.storage.business, None, language=access.language)
        snapshot = read_snapshot(store, principal.business_actor, access.session_id, principal.authorized_customer_ids)
        needle = query.strip().casefold()
        if not needle:
            return snapshot
        return filter_business(snapshot["business"], needle)

    def history(self, principal, access, cursor):
        with closing(RetailPostgresConnection(self.storage.business)) as connection:
            return read_publications(connection, principal.business_actor, access.session_id, after=cursor)


def create_app():
    # The existing manager provides bounded in-process runtime lifecycle only.
    manager = PostgresSessionManager()
    manager.recovery_enabled = True

    @asynccontextmanager
    async def lifespan(app):
        dsn = os.environ.get("RETAIL_POSTGRES_DSN", "").strip()
        if not dsn:
            raise RuntimeError("PostgreSQL product mode requires RETAIL_POSTGRES_DSN")
        mode = os.environ.get("RETAIL_POSTGRES_EXECUTOR", "0")
        if mode not in {"0", "1"}:
            raise RuntimeError("RETAIL_POSTGRES_EXECUTOR must be 0 or 1")
        async with AsyncExitStack() as stack:
            business = stack.enter_context(pool_for(dsn))
            budget = stack.enter_context(pool_for(dsn, ledger=True))
            app.state.auth = PostgresAuth(business)
            await asyncio.to_thread(app.state.auth.initialize)
            saver = None
            if mode == "1":
                manager.executor = await stack.enter_async_context(await AsyncConnection.connect(dsn, autocommit=True))
                lock = await manager.executor.execute("SELECT pg_try_advisory_lock(183320710, 4)")
                if not (await lock.fetchone())[0]:
                    raise RuntimeError("A PostgreSQL executor is already active")
                graph_pool = await stack.enter_async_context(AsyncConnectionPool(
                    dsn, kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0,
                                 "options": "-c search_path=public,pg_catalog"},
                    min_size=0, max_size=4, open=False,
                ))
                saver = AsyncPostgresSaver(graph_pool)
            manager.storage = ProductStorage(dsn, business, budget, saver)
            try:
                yield
            finally:
                await manager.close_all()
                manager.executor = None

    app = FastAPI(title="RetailResolve PostgreSQL", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(build_auth_router("/api/web/auth"))
    app.include_router(build_router(manager, postgres=True, registry_factory=PostgresSessions))
    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app


app = create_app()
