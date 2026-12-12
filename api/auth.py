"""Shared login, principal and product session ownership for both HTTP apps."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from getpass import getpass
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parents[1]
COOKIE = "retailresolve_session"
SESSION_SECONDS = 8 * 60 * 60
ATTEMPT_WINDOW = 300
PASSWORD_ROUNDS = 600_000
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
Role = Literal["customer", "admin"]
Transport = Literal["cookie", "bearer"]


@dataclass(frozen=True)
class AuthPrincipal:
    account_id: str
    role: Role
    authorized_customer_ids: frozenset[str]
    auth_session_id: str

    @property
    def business_actor(self) -> str:
        return f"account:{self.account_id}"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _password_hash(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ROUNDS).hex()


def configured_origin():
    origin = os.getenv("RETAIL_AUTH_ORIGIN", "").strip().rstrip("/")
    parsed = urlsplit(origin)
    production = os.getenv("APP_ENV", "").strip().lower() in {"production", "prod"}
    if origin and (parsed.scheme not in {"http", "https"} or not parsed.hostname
                   or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise RuntimeError("RETAIL_AUTH_ORIGIN must be an HTTP(S) origin")
    return origin, production


class AuthService:
    def __init__(self, path: Path, *, origin: str = "", secure: bool = False):
        self.path = path.resolve()
        self.origin = origin
        self.secure = secure

    @classmethod
    def from_env(cls) -> AuthService:
        configured = os.getenv("RETAIL_AUTH_DB", "").strip()
        origin, production = configured_origin()
        parsed = urlsplit(origin)
        if production and (not configured or not Path(configured).is_absolute() or parsed.scheme != "https"):
            raise RuntimeError("Production requires an explicit absolute RETAIL_AUTH_DB and HTTPS RETAIL_AUTH_ORIGIN")
        return cls(Path(configured or ROOT / "data" / "auth.sqlite"), origin=origin,
                   secure=parsed.scheme == "https")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Avoid placing authentication tables in an existing unrelated SQLite database.
        with closing(self._connect()) as conn:
            app_id = conn.execute("PRAGMA application_id").fetchone()[0]
            if app_id != 1381122376 and (app_id != 0 or conn.execute(
                "SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone()):
                raise RuntimeError("RETAIL_AUTH_DB points to an unrelated database")
            conn.executescript("""
                PRAGMA application_id=1381122376;
                CREATE TABLE IF NOT EXISTS auth_accounts (
                    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, role TEXT NOT NULL,
                    salt TEXT NOT NULL, password_hash TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS auth_customer_grants (
                    account_id TEXT NOT NULL REFERENCES auth_accounts(id), customer_id TEXT NOT NULL,
                    PRIMARY KEY(account_id, customer_id)
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL,
                    account_id TEXT NOT NULL REFERENCES auth_accounts(id),
                    transport TEXT NOT NULL, expires_at INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS auth_attempts (
                    bucket TEXT PRIMARY KEY, window_start INTEGER NOT NULL, count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS product_sessions (
                    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES auth_accounts(id),
                    entry TEXT NOT NULL, grant_hash TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0
                );
            """)

    def create_account(self, username: str, password: str, role: Role, customer_ids: list[str]) -> str:
        name = username.strip().lower()
        customers = set(customer_ids)
        if not re.fullmatch(r"[a-z0-9_.-]{1,64}", name) or not 12 <= len(password) <= 256:
            raise ValueError("Use a 1–64 character login name and a 12–256 character password")
        if role not in {"admin", "customer"} or any(not x or "\0" in x or len(x) > 128 for x in customers):
            raise ValueError("Invalid role or customer grant")
        account_id = uuid.uuid4().hex
        salt = secrets.token_bytes(16)
        hashed = _password_hash(password, salt)
        with closing(self._connect()) as conn, conn:
            conn.execute("INSERT INTO auth_accounts VALUES (?, ?, ?, ?, ?, 0)",
                         (account_id, name, role, salt.hex(), hashed))
            conn.executemany("INSERT INTO auth_customer_grants VALUES (?, ?)",
                             ((account_id, customer) for customer in customers))
        return account_id

    def _begin_login_write(self, connection):
        connection.execute("BEGIN IMMEDIATE")

    def _begin_auth_read(self, connection):
        connection.execute("BEGIN")

    def _admit_login(self, username: str, peer: str) -> None:
        now = int(time.time())
        with closing(self._connect()) as conn, conn:
            self._begin_login_write(conn)
            conn.execute("DELETE FROM auth_attempts WHERE window_start <= ?", (now - ATTEMPT_WINDOW,))
            for bucket, limit in ((f"name:{_digest(username)}", 8), (f"peer:{peer}", 30), ("global", 120)):
                row = conn.execute("SELECT count FROM auth_attempts WHERE bucket=?", (bucket,)).fetchone()
                if row is not None and row["count"] >= limit:
                    raise HTTPException(429, "Too many login attempts", headers={"Retry-After": str(ATTEMPT_WINDOW)})
                conn.execute(
                    "INSERT INTO auth_attempts VALUES (?, ?, 1) ON CONFLICT(bucket) DO UPDATE SET count=auth_attempts.count+1",
                    (bucket, now),
                )

    def login(self, username: str, password: str, peer: str, transport: Transport) -> str:
        name = username.strip().lower()
        self._admit_login(name, peer)
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM auth_accounts WHERE username=?", (name,)).fetchone()
        salt = bytes.fromhex(row["salt"]) if row else b"\0" * 16
        expected = row["password_hash"] if row else "0" * 64
        valid = secrets.compare_digest(_password_hash(password, salt), expected)
        if not valid or row is None or row["disabled"]:
            raise HTTPException(401, "Invalid credentials")
        token = secrets.token_urlsafe(32)
        with closing(self._connect()) as conn, conn:
            now = int(time.time())
            conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))
            conn.execute("INSERT INTO auth_sessions VALUES (?, ?, ?, ?, ?, 0)",
                         (uuid.uuid4().hex, _digest(token), row["id"], transport, now + SESSION_SECONDS))
        return token

    def authenticate(self, token: str, transport: Transport) -> AuthPrincipal:
        if not TOKEN_PATTERN.fullmatch(token):
            raise HTTPException(401, "Authentication required")
        with closing(self._connect()) as conn:
            self._begin_auth_read(conn)
            row = conn.execute(
                "SELECT s.id AS sid, a.id AS aid, a.role FROM auth_sessions s "
                "JOIN auth_accounts a ON s.account_id=a.id "
                "WHERE s.token_hash=? AND s.transport=? AND s.expires_at>? AND s.revoked=0 AND a.disabled=0",
                (_digest(token), transport, int(time.time())),
            ).fetchone()
            if row is None:
                raise HTTPException(401, "Authentication required")
            grants = conn.execute("SELECT customer_id FROM auth_customer_grants WHERE account_id=?",
                                  (row["aid"],)).fetchall()
        return AuthPrincipal(row["aid"], row["role"], frozenset(x[0] for x in grants), row["sid"])

    def stream_allowed(self, principal: AuthPrincipal) -> bool:
        with closing(self._connect()) as conn:
            self._begin_auth_read(conn)
            row = conn.execute(
                "SELECT a.role FROM auth_sessions s JOIN auth_accounts a ON a.id=s.account_id "
                "WHERE s.id=? AND a.id=? AND a.disabled=0 AND s.revoked=0 AND s.expires_at>?",
                (principal.auth_session_id, principal.account_id, int(time.time())),
            ).fetchone()
            if row is None or row["role"] != principal.role:
                return False
            current = conn.execute("SELECT customer_id FROM auth_customer_grants WHERE account_id=?",
                                   (principal.account_id,)).fetchall()
        return frozenset(grant[0] for grant in current) == principal.authorized_customer_ids

    def revoke(self, auth_session_id: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE auth_sessions SET revoked=1 WHERE id=?", (auth_session_id,))

    def revoke_account_sessions(self, username: str) -> int:
        with closing(self._connect()) as conn, conn:
            return conn.execute(
                "UPDATE auth_sessions SET revoked=1 WHERE revoked=0 AND account_id="
                "(SELECT id FROM auth_accounts WHERE username=?)", (username.strip().lower(),)
            ).rowcount

    @staticmethod
    def _grant_hash(principal: AuthPrincipal) -> str:
        return _digest("\0".join(sorted(principal.authorized_customer_ids)))

    def register_session(self, principal: AuthPrincipal, session_id: str, entry: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("INSERT INTO product_sessions (id, account_id, entry, grant_hash) VALUES (?, ?, ?, ?)",
                         (session_id, principal.account_id, entry, self._grant_hash(principal)))

    def require_owner(self, principal: AuthPrincipal, session_id: str, entry: str, *, archived: bool = False) -> None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT closed FROM product_sessions WHERE id=? AND account_id=? AND entry=? AND grant_hash=?",
                (session_id, principal.account_id, entry, self._grant_hash(principal)),
            ).fetchone()
        if row is None or (row["closed"] and not archived):
            raise HTTPException(404, "session not found")

    def recorded_sessions(self, principal: AuthPrincipal) -> list[str]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id FROM product_sessions WHERE account_id=? AND entry='web' AND grant_hash=?",
                (principal.account_id, self._grant_hash(principal)),
            ).fetchall()
        return [row[0] for row in rows]

    def close_session(self, principal: AuthPrincipal, session_id: str, entry: str) -> None:
        with closing(self._connect()) as conn, conn:
            updated = conn.execute("UPDATE product_sessions SET closed=1 WHERE id=? AND account_id=? AND entry=?",
                                   (session_id, principal.account_id, entry))
        if updated.rowcount != 1:
            raise HTTPException(404, "session not found")


def auth_service(request: Request) -> AuthService:
    service = getattr(request.app.state, "auth", None)
    if service is None:
        raise HTTPException(503, "Authentication unavailable")
    return service


def _credentials(request: Request) -> tuple[str, Transport]:
    header = request.headers.get("Authorization")
    if header is not None:
        kind, _, token = header.partition(" ")
        return (token if kind.lower() == "bearer" else ""), "bearer"
    return request.cookies.get(COOKIE, ""), "cookie"


def _require_origin(request: Request, service: AuthService) -> None:
    expected = service.origin or f"{request.url.scheme}://{request.url.netloc}"
    origin = request.headers.get("Origin")
    if (service.secure and request.url.scheme != "https") or (origin and origin != expected):
        raise HTTPException(403, "Untrusted request origin")


def _csrf(token: str) -> str:
    # The domain-separated digest is independent of the persisted token hash.
    return _digest(f"retailresolve:csrf:{token}")


async def require_principal(request: Request, response: Response,
                            service: Annotated[AuthService, Depends(auth_service)]) -> AuthPrincipal:
    token, transport = _credentials(request)
    if not token:
        raise HTTPException(401, "Authentication required")
    if service.secure and request.url.scheme != "https":
        raise HTTPException(403, "HTTPS required")
    principal = await run_in_threadpool(service.authenticate, token, transport)
    if transport == "cookie" and request.method not in {"GET", "HEAD", "OPTIONS"}:
        _require_origin(request, service)
        if not secrets.compare_digest(_digest(request.headers.get("X-CSRF-Token", "")), _digest(_csrf(token))):
            raise HTTPException(403, "Invalid CSRF token")
    response.headers["Cache-Control"] = "no-store"
    return principal


async def optional_principal(request: Request, service: Annotated[AuthService, Depends(auth_service)]) -> AuthPrincipal | None:
    token, transport = _credentials(request)
    if not token or (service.secure and request.url.scheme != "https"):
        return None
    try:
        return await run_in_threadpool(service.authenticate, token, transport)
    except HTTPException as exc:
        if exc.status_code == 401:
            return None
        raise


Principal = Annotated[AuthPrincipal, Depends(require_principal)]
OptionalPrincipal = Annotated[AuthPrincipal | None, Depends(optional_principal)]
Auth = Annotated[AuthService, Depends(auth_service)]


async def require_admin(principal: Principal) -> AuthPrincipal:
    if principal.role != "admin":
        raise HTTPException(403, "Administrator required")
    return principal


Admin = Annotated[AuthPrincipal, Depends(require_admin)]


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def build_auth_router(prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix)

    @router.post("/login")
    async def login(body: LoginInput, request: Request, response: Response, service: Auth):
        _require_origin(request, service)
        peer = request.client.host if request.client else "unknown"
        token = await run_in_threadpool(service.login, body.username, body.password, peer, "cookie")
        response.headers["Cache-Control"] = "no-store"
        response.set_cookie(COOKIE, token, httponly=True, secure=service.secure or request.url.scheme == "https",
                            samesite="strict", max_age=SESSION_SECONDS, path="/")
        return {"csrf_token": _csrf(token)}

    @router.post("/token")
    async def token(body: LoginInput, request: Request, response: Response, service: Auth):
        _require_origin(request, service)
        peer = request.client.host if request.client else "unknown"
        token = await run_in_threadpool(service.login, body.username, body.password, peer, "bearer")
        response.headers["Cache-Control"] = "no-store"
        return {"access_token": token, "token_type": "bearer", "expires_in": SESSION_SECONDS}

    @router.get("/me")
    async def me(request: Request, response: Response, principal: Principal):
        token, transport = _credentials(request)
        response.headers["Cache-Control"] = "no-store"
        return {"account_id": principal.account_id, "role": principal.role,
                "csrf_token": _csrf(token) if transport == "cookie" else None}

    @router.post("/logout", status_code=204)
    async def logout(request: Request, principal: Principal, service: Auth):
        await run_in_threadpool(service.revoke, principal.auth_session_id)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        if _credentials(request)[1] == "cookie":
            response.delete_cookie(COOKIE, path="/", secure=service.secure or request.url.scheme == "https",
                                   httponly=True, samesite="strict")
        return response

    return router


def main() -> None:
    from agents.runtime_profiles import load_product_env

    load_product_env(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Provision RetailResolve authentication accounts locally")
    parser.add_argument("username")
    parser.add_argument("--role", choices=("customer", "admin"), default="customer")
    parser.add_argument("--customer", action="append", default=[])
    parser.add_argument("--revoke-sessions", action="store_true")
    args = parser.parse_args()
    service = AuthService.from_env()
    service.initialize()
    if args.revoke_sessions:
        print(service.revoke_account_sessions(args.username))
        return
    password = getpass("Password: ")
    if password != getpass("Confirm password: "):
        parser.error("Passwords did not match")
    try:
        account_id = service.create_account(args.username, password, args.role, args.customer)
    except (ValueError, sqlite3.IntegrityError) as exc:
        parser.error(str(exc))
    print(account_id)


if __name__ == "__main__":
    main()
