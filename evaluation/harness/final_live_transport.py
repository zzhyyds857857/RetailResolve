"""Private, metadata-only diagnostics for the reviewed DeepSeek transport."""
from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass, field
import errno
import json
import re
import socket
import ssl
import time

import httpx


ENDPOINT = "https://api.deepseek.com/anthropic"
MODEL = "deepseek-flash"
RESPONSE_MODELS = {MODEL, "deepseek-v4.1-flash-1017"}
USAGE_FIELDS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
TIMEOUT = 60.0


def new_transport():
    return httpx.AsyncHTTPTransport(retries=0, verify=True, trust_env=False)


def new_http(transport):
    return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=TIMEOUT)


def exception_chain(exc):
    seen = set()
    while exc is not None and id(exc) not in seen and len(seen) < 12:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)


def types_only(exc):
    return [type(item).__name__ for item in exception_chain(exc)]


def transport_category(exc):
    chain = tuple(exception_chain(exc))
    for kind, name in (
        (socket.gaierror, "dns_resolution_failed"),
        (ssl.SSLCertVerificationError, "tls_certificate_failed"),
        (ssl.SSLError, "tls_handshake_failed"),
        (httpx.ConnectTimeout, "connect_timeout"),
        (httpx.ReadTimeout, "read_timeout"),
        (httpx.WriteTimeout, "write_timeout"),
        (httpx.PoolTimeout, "pool_timeout"),
    ):
        if any(isinstance(item, kind) for item in chain):
            return name
    tcp_errors = {errno.ECONNREFUSED, errno.EHOSTUNREACH, errno.ENETUNREACH}
    if isinstance(exc, httpx.ConnectError) and any(getattr(item, "errno", None) in tcp_errors for item in chain):
        return "tcp_connection_failed"
    if isinstance(exc, httpx.ConnectError):
        return "connect_failed_unknown_layer"
    return "unknown_transport_error"


def status_category(status):
    if status in {401, 403}:
        return "http_auth_or_permissions"
    if status == 429:
        return "http_rate_limited"
    if status >= 500:
        return "http_server_error"
    return "http_unexpected_status" if status != 200 else None


class ProviderFailure(RuntimeError):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


@dataclass
class Observation:
    started: float = field(default_factory=time.monotonic)
    transport_calls: int = 0
    stage: str = "sdk"
    failure: str | None = None
    causes: list = field(default_factory=list)
    http_status: int | None = None
    request_id: str | None = None
    body_read: bool = False
    usage: dict | None = None

    def audit(self, exc=None, *, accounting):
        return {
            "phase": self.stage, "category": self.failure, "exception_chain": self.causes,
            "sdk_outer_type": type(exc).__name__ if exc is not None else None,
            "sdk_exception_chain": types_only(exc), "transport_calls": self.transport_calls,
            "elapsed_ms": round((time.monotonic() - self.started) * 1000, 1),
            "http_status": self.http_status, "http_status_category": status_category(self.http_status)
            if self.http_status is not None else None,
            "provider_request_id": self.request_id, "headers_received": self.http_status is not None,
            "body_read": self.body_read, "usage_available": self.usage is not None,
            "supplier_receipt": "unknown", "supplier_charge": "unknown", "local_accounting": accounting,
        }

    async def read(self, delegate, request, key):
        self.stage = "transport"
        self.transport_calls += 1
        try:
            response = await delegate.handle_async_request(request)
        except Exception as exc:
            self.causes = types_only(exc)
            self.failure = transport_category(exc)
            raise ProviderFailure(self.failure) from exc
        try:
            self.stage = "response_headers"
            self.http_status = response.status_code
            rid = response.headers.get("request-id") or response.headers.get("x-request-id")
            if rid and re.fullmatch(r"(?:req[-_]|request[-_]|[a-f0-9]{8}-)[-._A-Za-z0-9]{5,116}", rid):
                if key not in rid and not rid.startswith("sk-"):
                    self.request_id = rid
            self.stage = "response_body"
            try:
                payload = await response.aread()
            except Exception as exc:
                self.causes = types_only(exc)
                self.failure = transport_category(exc) if isinstance(exc, httpx.TimeoutException) else "response_body_read_failed"
                raise ProviderFailure(self.failure) from exc
            self.body_read = True
            self.stage = "response_headers"
            self.failure = status_category(self.http_status)
            if self.failure:
                raise ProviderFailure(self.failure)
            self.stage = "response_json"
            try:
                parsed = json.loads(payload)
            except (ValueError, UnicodeError) as exc:
                self.causes = types_only(exc)
                self.failure = "response_json_invalid"
                raise ProviderFailure(self.failure) from exc
            self.stage = "response_structure"
            if not isinstance(parsed, dict):
                self.failure = "response_structure_invalid"
                raise ProviderFailure(self.failure)
            self.stage = "response_usage"
            usage = parsed.get("usage")
            if (not isinstance(usage, dict)
                    or any(type(usage.get(name)) is not int or usage[name] < 0 for name in USAGE_FIELDS)):
                self.failure = "usage_missing_or_invalid"
                raise ProviderFailure(self.failure)
            self.usage = {name: usage[name] for name in USAGE_FIELDS}
            if usage["cache_creation_input_tokens"] != 0:
                self.failure = "usage_cache_billing_changed"
                raise ProviderFailure(self.failure)
            self.stage = "response_structure"
            return response, payload, parsed
        except BaseException:
            with suppress(Exception):
                await response.aclose()
            raise
