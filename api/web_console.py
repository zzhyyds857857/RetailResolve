"""RetailResolve 本地 SQLite 与无密钥离线回放控制台入口。

正式多用户 PostgreSQL 产品请使用 `api.postgres_web:app`。
启动：uv run python -m api.web_console（默认 http://127.0.0.1:8010）。
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from agents.runtime_resources import PublicRetailResources
from api.auth import AuthService, build_auth_router
from api.web_core import *  # noqa: F401, F403
from api.web_core import (
    ROOT,
    WEB_DIST,
    SessionManager,
    WebSessionRegistry,
    build_router,
    _search_business,
)


def create_app(manager: Optional[SessionManager] = None) -> FastAPI:
    manager = manager or SessionManager()

    @asynccontextmanager
    async def lifespan(_app):
        from agents.runtime_profiles import load_product_env

        load_product_env(ROOT / ".env")
        if os.getenv("RETAIL_POSTGRES_DSN"):
            raise RuntimeError("PostgreSQL product mode is served only by api.postgres_web:app")
        _app.state.auth = AuthService.from_env()
        await asyncio.to_thread(_app.state.auth.initialize)
        manager.resources = PublicRetailResources()
        manager.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        await asyncio.to_thread(WebSessionRegistry(_app.state.auth).migrate)
        try:
            yield
        finally:
            await manager.close_all()

    app = FastAPI(title="RetailResolve Web Console", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sessions = manager
    app.include_router(build_auth_router("/api/web/auth"))
    app.include_router(build_router(manager))
    if WEB_DIST.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    uvicorn.run(app, host=os.getenv("ORDERWEAVE_WEB_HOST", "127.0.0.1"),
                port=int(os.getenv("ORDERWEAVE_WEB_PORT", "8010")))
