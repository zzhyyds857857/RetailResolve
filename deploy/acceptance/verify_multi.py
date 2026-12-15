"""Reproducible zero-cost Stage 3 dual-instance Lite acceptance verifier (Scenarios A-H).

Requires the isolated acceptance stack launched with compose.multi.yml +
deploy/acceptance/compose.multi.fixture.yml (dedicated acceptance project,
dedicated PostgreSQL/runtime volumes, internal-only backend network, and
offline HTTP model fixture — never real provider keys or formal volumes).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse
import uuid

import httpx

REPO = Path(__file__).resolve().parents[2]
UPSTREAM_RE = re.compile(r"upstream=([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+:8000)")

DEFAULT_COMPOSE_FILES = (
    "compose.multi.yml",
    "deploy/acceptance/compose.multi.fixture.yml",
)
DEFAULT_PROJECT = "retailresolve-product-multi-acceptance"
DEFAULT_DB = "retailresolve_cn_multi_acceptance"
EXPECTED_BACKEND_IMAGE = "retailresolve-backend:lite"
EXPECTED_FIXTURE_BASE_URL = "http://llm-fixture:9000"
EXPECTED_TEST_API_KEY = "offline-fixture-not-a-real-key"
EXPECTED_DATASET = "cn-v1"
EXPECTED_SEED_SHA256 = "fe1692b0359f9df0966e427d31b7e454db689a271862d817f0ce5af4ea419475"

FORBIDDEN_PROJECTS = frozenset(
    {
        "retailresolve-product-lite",
        "retailresolve-product-full",
        "retailresolve-product-multi",
    }
)
FORBIDDEN_DBS = frozenset(
    {
        "retailresolve",
        "retailresolve_cn",
        "retailresolve_cn_full",
        "retailresolve_cn_multi",
    }
)
FORBIDDEN_VOLUME_PREFIXES = (
    "retailresolve-product-lite-",
    "retailresolve-product-full-",
    "retailresolve-product-multi-",
    "orderweave-",
)


class AdmissionGuardError(RuntimeError):
    """Raised when the target environment fails preflight safety checks."""


def _parse_env_list(env_list: list[str] | None) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for item in env_list or []:
        if "=" in item:
            k, v = item.split("=", 1)
            parsed[k] = v
    return parsed


def _safe_url(raw: str) -> str:
    """Format only scheme://host[:port]; never exposes userinfo credentials, paths, or query tokens."""
    if not raw:
        return "<unset>"
    try:
        parsed = urlparse(raw)
    except ValueError:
        return "<invalid-url>"
    if not parsed.scheme or not parsed.hostname:
        return "<invalid-url>"
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    try:
        port = parsed.port
    except ValueError:
        return f"{parsed.scheme}://{host}"
    return f"{parsed.scheme}://{host}:{port}" if port is not None else f"{parsed.scheme}://{host}"


def _parse_dsn_identity(dsn: str) -> tuple[str, int, str]:
    """Extract only (host, port, dbname) from a Postgres DSN; never exposes credentials."""
    parsed = urlparse(dsn)
    host = parsed.hostname or ""
    port = parsed.port or 5432
    dbname = parsed.path.lstrip("/")
    return host, port, dbname


def _extract_published_loopback(container: dict[str, Any], container_port: str) -> tuple[str, int] | None:
    ports = (container.get("NetworkSettings") or {}).get("Ports") or {}
    bindings = ports.get(container_port) or []
    for binding in bindings:
        host_ip = str(binding.get("HostIp") or "")
        host_port = binding.get("HostPort")
        if host_port:
            try:
                return host_ip, int(host_port)
            except ValueError:
                continue
    return None


def validate_container_specs(
    *,
    containers: dict[str, dict[str, Any]],
    network_internal: dict[str, bool],
    base_url: str,
    fixture_url: str,
    expected_project: str = DEFAULT_PROJECT,
    expected_db: str = DEFAULT_DB,
) -> dict[str, Any]:
    """Pure fail-closed validation of inspected Docker container & network metadata.

    Never includes secret values (API keys, DB passwords, full DSNs) in errors or return data.
    """
    if expected_project in FORBIDDEN_PROJECTS or "acceptance" not in expected_project:
        raise AdmissionGuardError(
            f"Compose project '{expected_project}' is not a dedicated acceptance project"
        )
    if expected_db in FORBIDDEN_DBS or "acceptance" not in expected_db:
        raise AdmissionGuardError(
            f"Target database '{expected_db}' is not a dedicated acceptance database"
        )

    required_services = ("postgres", "backend-a", "backend-b", "frontend", "llm-fixture")
    for svc in required_services:
        info = containers.get(svc)
        if not info:
            raise AdmissionGuardError(f"Required acceptance service '{svc}' is missing or not running")
        state = info.get("State") or {}
        if not state.get("Running"):
            raise AdmissionGuardError(f"Acceptance service '{svc}' is not running")
        labels = (info.get("Config") or {}).get("Labels") or {}
        proj = str(labels.get("com.docker.compose.project") or "")
        if proj in FORBIDDEN_PROJECTS:
            raise AdmissionGuardError(
                f"Refusing to run against formal deployment project '{proj}' (service '{svc}')"
            )
        if proj != expected_project:
            raise AdmissionGuardError(
                f"Service '{svc}' belongs to Compose project '{proj}', expected '{expected_project}'"
            )

    pg_env = _parse_env_list((containers["postgres"].get("Config") or {}).get("Env"))
    pg_db = pg_env.get("POSTGRES_DB", "")
    if pg_db in FORBIDDEN_DBS or pg_db != expected_db:
        raise AdmissionGuardError(
            f"Postgres database '{pg_db}' does not match isolated acceptance database '{expected_db}'"
        )

    backend_dsn_targets: dict[str, tuple[str, int, str]] = {}
    backend_runtime_volumes: dict[str, str] = {}
    for svc in ("backend-a", "backend-b"):
        cfg = containers[svc].get("Config") or {}
        image = str(cfg.get("Image") or "")
        if image != EXPECTED_BACKEND_IMAGE:
            raise AdmissionGuardError(
                f"Service '{svc}' uses image '{image}', expected '{EXPECTED_BACKEND_IMAGE}'"
            )
        env = _parse_env_list(cfg.get("Env"))
        if env.get("RETAIL_DATASET") != EXPECTED_DATASET:
            raise AdmissionGuardError(
                f"Service '{svc}' has RETAIL_DATASET='{env.get('RETAIL_DATASET')}', expected '{EXPECTED_DATASET}'"
            )
        if env.get("RETAIL_RUNTIME_PROFILE") != "lite":
            raise AdmissionGuardError(
                f"Service '{svc}' has RETAIL_RUNTIME_PROFILE='{env.get('RETAIL_RUNTIME_PROFILE')}', expected 'lite'"
            )
        if env.get("RETAIL_POSTGRES_EXECUTOR") != "1":
            raise AdmissionGuardError(f"Service '{svc}' does not have RETAIL_POSTGRES_EXECUTOR=1")

        actual_base_url = env.get("ANTHROPIC_BASE_URL", "")
        if actual_base_url != EXPECTED_FIXTURE_BASE_URL:
            safe_target = _safe_url(actual_base_url)
            raise AdmissionGuardError(
                f"Service '{svc}' ANTHROPIC_BASE_URL ({safe_target}) does not point to offline fixture "
                f"'{EXPECTED_FIXTURE_BASE_URL}'"
            )
        if env.get("ANTHROPIC_API_KEY") != EXPECTED_TEST_API_KEY:
            raise AdmissionGuardError(
                f"Service '{svc}' ANTHROPIC_API_KEY does not match the fixed invalid offline test key "
                "(refusing to proceed with potential real credentials)"
            )
        if env.get("LANGSMITH_TRACING", "").lower() != "false" or env.get("LANGCHAIN_TRACING_V2", "").lower() != "false":
            raise AdmissionGuardError(f"Service '{svc}' must disable external LangSmith/LangChain tracing")

        dsn_host, dsn_port, dsn_db = _parse_dsn_identity(env.get("RETAIL_POSTGRES_DSN", ""))
        if dsn_db in FORBIDDEN_DBS or dsn_db != expected_db:
            raise AdmissionGuardError(
                f"Service '{svc}' connects to database '{dsn_db}', expected '{expected_db}'"
            )
        backend_dsn_targets[svc] = (dsn_host, dsn_port, dsn_db)

        nets = list(((containers[svc].get("NetworkSettings") or {}).get("Networks") or {}).keys())
        if not nets:
            raise AdmissionGuardError(f"Service '{svc}' is not attached to any Docker network")
        non_internal = [n for n in nets if not network_internal.get(n, False)]
        if non_internal:
            raise AdmissionGuardError(
                f"Service '{svc}' is attached to non-internal network(s) {non_internal}; "
                "acceptance backends must stay strictly on internal-only networks"
            )

        for mount in containers[svc].get("Mounts") or []:
            if mount.get("Type") == "volume":
                vol_name = str(mount.get("Name") or "")
                if any(vol_name.startswith(prefix) for prefix in FORBIDDEN_VOLUME_PREFIXES):
                    raise AdmissionGuardError(
                        f"Service '{svc}' mounts forbidden formal/protected volume '{vol_name}'"
                    )
                if mount.get("Destination") == "/app/runtime":
                    backend_runtime_volumes[svc] = vol_name

    if backend_dsn_targets["backend-a"] != backend_dsn_targets["backend-b"]:
        raise AdmissionGuardError(
            f"backend-a {backend_dsn_targets['backend-a']} and backend-b {backend_dsn_targets['backend-b']} "
            "do not connect to the same isolated acceptance database"
        )
    if (
        "backend-a" not in backend_runtime_volumes
        or "backend-b" not in backend_runtime_volumes
        or backend_runtime_volumes["backend-a"] == backend_runtime_volumes["backend-b"]
    ):
        raise AdmissionGuardError(
            f"backend-a and backend-b must use distinct isolated runtime volumes: {backend_runtime_volumes}"
        )

    pg_vol = ""
    for mount in containers["postgres"].get("Mounts") or []:
        if mount.get("Type") == "volume":
            vol_name = str(mount.get("Name") or "")
            if any(vol_name.startswith(prefix) for prefix in FORBIDDEN_VOLUME_PREFIXES):
                raise AdmissionGuardError(
                    f"Service 'postgres' mounts forbidden formal/protected volume '{vol_name}'"
                )
            if mount.get("Destination") == "/var/lib/postgresql/data":
                pg_vol = vol_name
    if not pg_vol:
        raise AdmissionGuardError("Service 'postgres' does not mount a named acceptance volume at /var/lib/postgresql/data")

    parsed_base = urlparse(base_url)
    published_web = _extract_published_loopback(containers["frontend"], "8080/tcp")
    if not published_web:
        raise AdmissionGuardError("Acceptance frontend does not publish loopback port 8080/tcp")
    if parsed_base.hostname not in {"127.0.0.1", "localhost"} or (parsed_base.port or 80) != published_web[1]:
        raise AdmissionGuardError(
            f"HTTP base_url '{_safe_url(base_url)}' does not match acceptance frontend published port "
            f"{published_web[0]}:{published_web[1]}"
        )

    parsed_fix = urlparse(fixture_url)
    published_fix = _extract_published_loopback(containers["llm-fixture"], "9000/tcp")
    if not published_fix:
        raise AdmissionGuardError("Acceptance llm-fixture does not publish loopback port 9000/tcp")
    if parsed_fix.hostname not in {"127.0.0.1", "localhost"} or (parsed_fix.port or 80) != published_fix[1]:
        raise AdmissionGuardError(
            f"Fixture URL '{_safe_url(fixture_url)}' does not match acceptance llm-fixture published port "
            f"{published_fix[0]}:{published_fix[1]}"
        )

    return {
        "project": expected_project,
        "db": expected_db,
        "pg_volume": pg_vol,
        "runtime_volumes": backend_runtime_volumes,
        "web_port": published_web[1],
        "fixture_port": published_fix[1],
    }


class MultiAcceptance:
    def __init__(
        self,
        env_file: str,
        base_url: str,
        fixture_url: str,
        compose_files: tuple[str, ...] = DEFAULT_COMPOSE_FILES,
        expected_project: str = DEFAULT_PROJECT,
        expected_db: str = DEFAULT_DB,
    ) -> None:
        self.env_file = env_file
        self.base_url = base_url.rstrip("/")
        self.fixture_url = fixture_url.rstrip("/")
        self.compose_files = compose_files
        self.expected_project = expected_project
        self.expected_db = expected_db
        self.pg_user = "retailresolve"
        self.fixture = httpx.Client(base_url=self.fixture_url, timeout=30.0, trust_env=False)

    def _compose_base_cmd(self) -> list[str]:
        cmd = ["docker", "compose", "--env-file", self.env_file]
        for cf in self.compose_files:
            cmd.extend(["-f", cf])
        return cmd

    def dc(self, *args: str) -> str:
        cmd = [*self._compose_base_cmd(), *args]
        res = subprocess.run(cmd, cwd=REPO, check=True, capture_output=True, text=True)
        return res.stdout.strip()

    def _inspect_service(self, service: str) -> dict[str, Any] | None:
        cmd = [*self._compose_base_cmd(), "ps", "-q", service]
        res = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
        if res.returncode != 0:
            return None
        cid = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
        if not cid:
            return None
        insp = subprocess.run(["docker", "inspect", cid], check=True, capture_output=True, text=True)
        data = json.loads(insp.stdout)
        return data[0] if data else None

    def _inspect_network_internal(self, net_name: str) -> bool:
        insp = subprocess.run(
            ["docker", "network", "inspect", "-f", "{{.Internal}}", net_name],
            check=True,
            capture_output=True,
            text=True,
        )
        return insp.stdout.strip().lower() == "true"

    def psql(self, query: str) -> str:
        return self.dc(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            self.pg_user,
            "-d",
            self.expected_db,
            "-tAc",
            query,
        )

    def preflight_guard(self) -> dict[str, Any]:
        """Verify target is an isolated, clean acceptance environment before any writes or kills."""
        containers: dict[str, dict[str, Any]] = {}
        net_names: set[str] = set()
        for svc in ("postgres", "backend-a", "backend-b", "frontend", "llm-fixture"):
            info = self._inspect_service(svc)
            if info:
                containers[svc] = info
                if svc in ("backend-a", "backend-b"):
                    net_names.update(((info.get("NetworkSettings") or {}).get("Networks") or {}).keys())

        network_internal = {n: self._inspect_network_internal(n) for n in net_names}
        summary = validate_container_specs(
            containers=containers,
            network_internal=network_internal,
            base_url=self.base_url,
            fixture_url=self.fixture_url,
            expected_project=self.expected_project,
            expected_db=self.expected_db,
        )

        pg_env = _parse_env_list((containers["postgres"].get("Config") or {}).get("Env"))
        self.pg_user = pg_env.get("POSTGRES_USER") or "retailresolve"

        # Verify local offline fixture health endpoint is reachable
        try:
            fh = self.fixture.get("/health")
            if fh.status_code != 200 or fh.json().get("status") != "ok":
                raise AdmissionGuardError(f"Offline llm-fixture health check failed: HTTP {fh.status_code}")
        except AdmissionGuardError:
            raise
        except Exception as exc:
            raise AdmissionGuardError(
                f"Cannot reach offline llm-fixture at {_safe_url(self.fixture_url)} ({type(exc).__name__})"
            ) from None

        # Verify cn-v1 metadata & pinned seed SHA-256
        meta_rows = self.psql(
            "SELECT key || '=' || value FROM retail.meta WHERE key IN ('dataset_id','currency','seed_sha256')"
        )
        meta_map = dict(line.split("=", 1) for line in meta_rows.splitlines() if "=" in line)
        if (
            meta_map.get("dataset_id") != EXPECTED_DATASET
            or meta_map.get("currency") != "CNY"
            or meta_map.get("seed_sha256") != EXPECTED_SEED_SHA256
        ):
            raise AdmissionGuardError(
                f"Unexpected retail.meta state {meta_map}; expected cn-v1/CNY with pinned seed SHA-256"
            )

        # Verify target test orders are in clean initial states (never auto-wipe or auto-reset!)
        for order_id in ("#W8770097", "#W1013897"):
            state = self.psql(f"SELECT status || '|' || version FROM retail.orders WHERE order_id='{order_id}'")
            if state != "pending|1":
                raise AdmissionGuardError(
                    f"Order {order_id} is not in clean initial state (found '{state}', expected 'pending|1'); "
                    "refusing to auto-reset database — provision a fresh isolated acceptance volume"
                )
            for table in ("retail.action_operations", "retail.pending_actions", "retail.retail_events"):
                cnt = int(self.psql(f"SELECT count(*) FROM {table} WHERE order_id='{order_id}'") or "0")
                if cnt != 0:
                    raise AdmissionGuardError(
                        f"Order {order_id} already has {cnt} row(s) in {table}; "
                        "refusing to mutate non-initial acceptance state"
                    )

        for order_id in ("#W9800000", "#W1080318", "#W1090976"):
            exists = self.psql(f"SELECT version FROM retail.orders WHERE order_id='{order_id}'")
            if exists != "1":
                raise AdmissionGuardError(
                    f"Reference order {order_id} is not in initial version=1 state (found '{exists}')"
                )

        dirty_or_active = int(
            self.psql("SELECT count(*) FROM retail.web_runs WHERE status IN ('running', 'review_required')") or "0"
        )
        if dirty_or_active != 0:
            raise AdmissionGuardError(
                f"Acceptance database already has {dirty_or_active} running/review_required run(s); "
                "refusing to proceed on non-clean environment"
            )

        return summary

    def container_ip(self, service: str) -> str:
        cid = self.dc("ps", "-q", service)
        assert cid, f"no container id for {service}"
        res = subprocess.run(
            ["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", cid],
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    def nginx_upstreams(self, tail: int = 80) -> list[str]:
        logs = self.dc("logs", f"--tail={tail}", "frontend")
        return UPSTREAM_RE.findall(logs)

    def ensure_account(self, username: str, password: str, customer: str) -> None:
        exists = self.psql(f"SELECT 1 FROM retail.auth_accounts WHERE username='{username}'")
        if exists == "1":
            return
        cmd = [
            *self._compose_base_cmd(),
            "exec",
            "-T",
            "backend-a",
            "python",
            "-m",
            "api.postgres_init",
            "/data/cn-v1/cn.json",
            "--account",
            username,
            "--customer",
            customer,
        ]
        subprocess.run(cmd, cwd=REPO, input=f"{password}\n{password}\n", text=True, check=True, capture_output=True)

    def login(self, username: str, password: str) -> tuple[httpx.Client, str, str]:
        client = httpx.Client(base_url=self.base_url, timeout=90.0, trust_env=False)
        r = client.post(
            "/api/web/auth/login",
            json={"username": username, "password": password},
            headers={"Origin": self.base_url},
        )
        assert r.status_code == 200, f"login failed for {username}: {r.status_code} {r.text}"
        csrf = r.json()["csrf_token"]
        me = client.get("/api/web/auth/me").json()
        return client, csrf, me["account_id"]

    def create_session(self, client: httpx.Client, csrf: str) -> str:
        r = client.post(
            "/api/web/sessions",
            json={"mode": "multi", "language": "zh", "profile": "lite"},
            headers={"Origin": self.base_url, "X-CSRF-Token": csrf},
        )
        assert r.status_code == 200, f"create_session failed: {r.status_code} {r.text}"
        return r.json()["id"]

    def steer_next_to_other_backend(self, avoid_ip: str) -> None:
        """Advance round-robin by one health probe if the next request would hit avoid_ip."""
        recent = self.nginx_upstreams(tail=10)
        if recent and recent[-1] != f"{avoid_ip}:8000":
            with httpx.Client(base_url=self.base_url, timeout=10.0, trust_env=False) as anon:
                anon.get("/api/web/health")

    def post_turn(
        self,
        client: httpx.Client,
        csrf: str,
        sid: str,
        message: str,
        idem_key: str | None = None,
        abort_after_first_delta: bool = False,
    ) -> tuple[int, str | None, str, Any, str]:
        key = idem_key or uuid.uuid4().hex
        headers = {"Origin": self.base_url, "X-CSRF-Token": csrf, "Idempotency-Key": key}
        events: list[tuple[float, dict]] = []
        with client.stream("POST", f"/api/web/sessions/{sid}/turns", json={"message": message}, headers=headers) as resp:
            status = resp.status_code
            run_id = resp.headers.get("x-run-id")
            ctype = resp.headers.get("content-type", "")
            if status != 200 or "application/json" in ctype:
                raw = resp.read().decode("utf-8", "replace")
                try:
                    return status, run_id, "json", json.loads(raw), key
                except Exception:
                    return status, run_id, "raw", raw, key
            buf = ""
            for chunk in resp.iter_text():
                now = time.monotonic()
                buf += chunk
                while "\n\n" in buf:
                    frame, buf = buf.split("\n\n", 1)
                    for line in frame.splitlines():
                        if line.startswith("data: "):
                            ev = json.loads(line[6:])
                            events.append((now, ev))
                            if abort_after_first_delta and ev.get("type") == "text_delta":
                                return status, run_id, "sse-aborted", events, key
            return status, run_id, "sse", events, key

    def wait_fixture_held(self, target: int, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        stats: dict[str, Any] = {}
        while time.monotonic() < deadline:
            stats = self.fixture.get("/control/stats").json()
            if stats["held"] >= target:
                return stats
            time.sleep(0.1)
        raise AssertionError(f"timed out waiting for fixture held>={target}, last={stats}")

    def executor_ip_map(self) -> dict[int, str]:
        rows = self.psql(
            "SELECT l.objid, host(a.client_addr) "
            "FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            "WHERE l.locktype='advisory' AND l.classid=183320711 AND l.granted"
        )
        mapping: dict[int, str] = {}
        for line in rows.splitlines():
            if "|" in line:
                eid, ip = line.split("|", 1)
                mapping[int(eid)] = ip.strip()
        return mapping

    def docker_stats(self) -> str:
        cids = [self.dc("ps", "-q", svc) for svc in ("backend-a", "backend-b", "postgres", "frontend")]
        cids = [c for c in cids if c]
        res = subprocess.run(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}",
                *cids,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    def run_all(self) -> None:
        print("=== 0. Admission Preflight Guard ===")
        guard = self.preflight_guard()
        print(
            f"   PASS: project={guard['project']}, db={guard['db']}, "
            f"pg_vol={guard['pg_volume']}, runtime_vols={guard['runtime_volumes']}, "
            f"web=127.0.0.1:{guard['web_port']}, fixture=127.0.0.1:{guard['fixture_port']}, "
            f"internal_network_only=True, cn-v1 initial state verified"
        )

        self.fixture.post("/control/reset")

        print("=== Provision isolated test accounts ===")
        accounts = [
            ("demo-cancel", "multi-cancel-pass-2026", "junjie_liu_6635"),
            ("demo-cn", "multi-cn-pass-2026", "xue_li_9219"),
            ("demo-race", "multi-race-pass-2026", "jun_chen_9528"),
            ("demo-c1", "multi-c1-pass-2026", "tao_zhu_9321"),
            ("demo-c2", "multi-c2-pass-2026", "yuxuan_hu_9535"),
            ("demo-c3", "multi-c3-pass-2026", "peng_lin_3528"),
            ("demo-fault", "multi-fault-pass-2026", "xue_he_8513"),
        ]
        for u, p, c in accounts:
            self.ensure_account(u, p, c)

        print("=== A. Dual-Instance & Nginx Round-Robin Load Balancing ===")
        ip_a = self.container_ip("backend-a")
        ip_b = self.container_ip("backend-b")
        assert ip_a and ip_b and ip_a != ip_b, (ip_a, ip_b)
        exec_map = self.executor_ip_map()
        assert len(exec_map) == 2 and set(exec_map.values()) == {ip_a, ip_b}, f"expected 2 live executors: {exec_map}"

        cancel_c, cancel_csrf, _ = self.login("demo-cancel", "multi-cancel-pass-2026")
        cn_c, cn_csrf, _ = self.login("demo-cn", "multi-cn-pass-2026")
        for _ in range(6):
            r = cancel_c.get("/api/web/auth/me")
            assert r.status_code == 200
            r2 = cancel_c.get("/api/web/profiles")
            assert r2.status_code == 200 and r2.json()["profile"] == "lite"
        seen_upstreams = set(self.nginx_upstreams(tail=30))
        assert f"{ip_a}:8000" in seen_upstreams and f"{ip_b}:8000" in seen_upstreams, seen_upstreams
        print(f"   PASS: backend-a={ip_a}, backend-b={ip_b}, live executors={exec_map}, Nginx routed to both={sorted(seen_upstreams)}")

        print("=== B. Cross-Instance Session Continuity (#W8770097 preview on A -> confirm on B) ===")
        s_cancel = self.create_session(cancel_c, cancel_csrf)
        st1, run1, k1, ev1, _ = self.post_turn(
            cancel_c, cancel_csrf, s_cancel, "下错单了，请取消订单 #W8770097，先给我看详情。"
        )
        assert st1 == 200 and k1 == "sse" and run1
        end1 = next(ev for _, ev in ev1 if ev.get("type") == "turn_end")
        prev1 = end1["published_turn"]["previews"]
        assert len(prev1) == 1 and prev1[0]["order_id"] == "#W8770097" and prev1[0]["amount_cents"] == 381003
        op1 = prev1[0]["op_id"]
        exec1 = int(self.psql(f"SELECT executor_id FROM retail.web_runs WHERE run_id='{run1}'"))
        thread1 = self.psql(f"SELECT thread_id FROM retail.web_session_recovery WHERE session_id='{s_cancel}'")
        ip1 = exec_map[exec1]
        assert self.psql("SELECT status, version FROM retail.orders WHERE order_id='#W8770097'") == "pending|1"

        self.steer_next_to_other_backend(ip1)
        st2, run2, k2, ev2, _ = self.post_turn(cancel_c, cancel_csrf, s_cancel, "确认取消订单 #W8770097。")
        assert st2 == 200 and k2 == "sse" and run2
        exec2 = int(self.psql(f"SELECT executor_id FROM retail.web_runs WHERE run_id='{run2}'"))
        thread2 = self.psql(f"SELECT thread_id FROM retail.web_session_recovery WHERE session_id='{s_cancel}'")
        assert exec2 != exec1, f"expected cross-instance confirm, both ran on executor {exec1}"
        assert thread2 == thread1
        assert self.psql("SELECT status, version FROM retail.orders WHERE order_id='#W8770097'") == "cancelled|2"
        assert self.psql("SELECT op_id FROM retail.action_operations WHERE order_id='#W8770097'") == op1
        assert self.psql("SELECT count(*) FROM retail.retail_events WHERE order_id='#W8770097' AND event_type='cancel_executed'") == "1"

        st3, run3, k3, ev3, _ = self.post_turn(
            cancel_c, cancel_csrf, s_cancel, "请查询订单 #W8770097 的最终状态，退款已经到账了吗？"
        )
        assert st3 == 200 and k3 == "sse"
        reply3 = next(ev for _, ev in ev3 if ev.get("type") == "turn_end")["response"]
        assert "3810.03 CNY" in reply3 and "PayPal" in reply3 and "无法确认" in reply3, reply3

        for _ in range(2):
            h = cancel_c.get(f"/api/web/sessions/{s_cancel}/history")
            assert h.status_code == 200 and len(h.json()["items"]) == 3
            rr = cancel_c.get(f"/api/web/sessions/{s_cancel}/runs/{run2}")
            assert rr.status_code == 200 and rr.json()["status"] == "completed"
        print(
            f"   PASS: Preview on executor={exec1} ({exec_map[exec1]}), confirm on executor={exec2} ({exec_map[exec2]}), "
            f"thread_id preserved, op_id={op1}, #W8770097=cancelled|2, refund inquiry verified"
        )

        print("=== C. Cross-Instance HTTP Idempotency ===")
        s_idem = self.create_session(cn_c, cn_csrf)
        idem_key = f"idem-{uuid.uuid4().hex[:12]}"
        idem_msg = "请查询我的订单 #W9800000 状态"
        self.fixture.post("/control/reset")
        self.fixture.post("/control/hold", json={"enabled": True, "match": "#W9800000"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(self.post_turn, cn_c, cn_csrf, s_idem, idem_msg, idem_key)
            self.wait_fixture_held(1)
            dup_running = self.post_turn(cn_c, cn_csrf, s_idem, idem_msg, idem_key)
            busy_diff = self.post_turn(cn_c, cn_csrf, s_idem, "请查询我的订单 #W9800001 状态")
            self.fixture.post("/control/release")
            first_res = f1.result()

        assert first_res[0] == 200 and first_res[2] == "sse" and first_res[1]
        idem_run_id = first_res[1]
        assert dup_running[0] == 200 and dup_running[2] == "json" and dup_running[1] == idem_run_id
        assert dup_running[3]["status"] in {"running", "completed"}, dup_running[3]
        assert busy_diff[0] == 409, f"expected 409 on busy session, got {busy_diff}"
        assert self.psql(f"SELECT count(*) FROM retail.web_runs WHERE session_id='{s_idem}'") == "1"

        conflict = self.post_turn(cn_c, cn_csrf, s_idem, "请查询我的订单 #W9800002 状态", idem_key)
        assert conflict[0] == 409, f"expected 409 on key mismatch, got {conflict}"

        calls_before = self.fixture.get("/control/stats").json()["total_requests"]
        replay_after = self.post_turn(cn_c, cn_csrf, s_idem, idem_msg, idem_key)
        assert replay_after[0] == 200 and replay_after[2] == "json" and replay_after[3]["status"] == "completed"
        for _ in range(2):
            rr = cn_c.get(f"/api/web/sessions/{s_idem}/runs/{idem_run_id}")
            assert rr.status_code == 200 and rr.json()["status"] == "completed"
        calls_after = self.fixture.get("/control/stats").json()["total_requests"]
        assert calls_after == calls_before, f"duplicate replay invoked model! {calls_before} -> {calls_after}"
        print(
            f"   PASS: 1 logical run ({idem_run_id}), concurrent dup returned JSON ({dup_running[3]['status']}), "
            f"busy diff key=409, same key diff msg=409, replay added 0 model calls"
        )

        print("=== D. Cross-Instance Business Race (#W1013897 on backend-a vs backend-b) ===")
        race_c, race_csrf, _ = self.login("demo-race", "multi-race-pass-2026")
        race_s1 = self.create_session(race_c, race_csrf)
        race_s2 = self.create_session(race_c, race_csrf)
        r_prev1 = self.post_turn(race_c, race_csrf, race_s1, "下错单了，请取消订单 #W1013897，先给我看详情。")
        r_prev2 = self.post_turn(race_c, race_csrf, race_s2, "下错单了，请取消订单 #W1013897，先给我看详情。")
        op_r1 = next(ev for _, ev in r_prev1[3] if ev.get("type") == "turn_end")["published_turn"]["previews"][0]["op_id"]
        op_r2 = next(ev for _, ev in r_prev2[3] if ev.get("type") == "turn_end")["published_turn"]["previews"][0]["op_id"]
        assert op_r1 != op_r2
        assert self.psql("SELECT status, version FROM retail.orders WHERE order_id='#W1013897'") == "pending|1"

        self.fixture.post("/control/hold", json={"enabled": True, "match": "EXEC:#W1013897"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            rc1 = pool.submit(self.post_turn, race_c, race_csrf, race_s1, "确认取消订单 #W1013897。")
            time.sleep(0.3)
            rc2 = pool.submit(self.post_turn, race_c, race_csrf, race_s2, "确认取消订单 #W1013897。")
            self.wait_fixture_held(2)
            distinct_race_execs = int(
                self.psql(
                    f"SELECT count(DISTINCT executor_id) FROM retail.web_runs "
                    f"WHERE status='running' AND session_id IN ('{race_s1}','{race_s2}')"
                )
            )
            self.fixture.post("/control/release")
            res_rc1, res_rc2 = rc1.result(), rc2.result()

        assert res_rc1[0] == 200 and res_rc2[0] == 200
        assert distinct_race_execs == 2, f"expected race across 2 executors, got {distinct_race_execs}"
        assert self.psql("SELECT status, version FROM retail.orders WHERE order_id='#W1013897'") == "cancelled|2"
        winner_op = self.psql("SELECT op_id FROM retail.action_operations WHERE order_id='#W1013897'")
        assert winner_op in {op_r1, op_r2}, winner_op
        loser_op = op_r2 if winner_op == op_r1 else op_r1
        assert self.psql("SELECT count(*) FROM retail.retail_events WHERE order_id='#W1013897' AND event_type='cancel_executed'") == "1"
        loser_status = self.psql(f"SELECT status FROM retail.pending_actions WHERE op_id='{loser_op}'")
        assert loser_status != "consumed", f"loser op {loser_op} should not be consumed!"
        print(
            f"   PASS: Concurrent confirms across 2 executors => 1 winner ({winner_op}), "
            f"loser ({loser_op}) status={loser_status}, #W1013897=cancelled|2, ops=1"
        )

        print("=== E. Global (4) & Per-Account (2) Concurrency Limits ===")
        c1, csrf1, _ = self.login("demo-c1", "multi-c1-pass-2026")
        c2, csrf2, _ = self.login("demo-c2", "multi-c2-pass-2026")
        c3, csrf3, _ = self.login("demo-c3", "multi-c3-pass-2026")
        s1a, s1b, s1c = self.create_session(c1, csrf1), self.create_session(c1, csrf1), self.create_session(c1, csrf1)
        s2a, s2b = self.create_session(c2, csrf2), self.create_session(c2, csrf2)
        s3a = self.create_session(c3, csrf3)

        self.fixture.post("/control/hold", json={"enabled": True, "match": "CONC_HOLD"})
        with ThreadPoolExecutor(max_workers=4) as pool:
            t1 = pool.submit(self.post_turn, c1, csrf1, s1a, "CONC_HOLD 请查询订单状态")
            time.sleep(0.25)
            t2 = pool.submit(self.post_turn, c1, csrf1, s1b, "CONC_HOLD 请查询订单状态")
            self.wait_fixture_held(2)
            assert int(self.psql("SELECT count(*) FROM retail.web_runs WHERE status='running'")) == 2

            rej_acct = self.post_turn(c1, csrf1, s1c, "CONC_HOLD 请查询订单状态")
            assert rej_acct[0] == 429, f"expected 429 for 3rd account run, got {rej_acct}"

            rej_sess = self.post_turn(c1, csrf1, s1a, "CONC_HOLD 再次发送")
            assert rej_sess[0] == 409, f"expected 409 for busy session, got {rej_sess}"

            t3 = pool.submit(self.post_turn, c2, csrf2, s2a, "CONC_HOLD 请查询订单状态")
            time.sleep(0.25)
            t4 = pool.submit(self.post_turn, c2, csrf2, s2b, "CONC_HOLD 请查询订单状态")
            self.wait_fixture_held(4)
            active_total = int(self.psql("SELECT count(*) FROM retail.web_runs WHERE status='running'"))
            active_execs = int(self.psql("SELECT count(DISTINCT executor_id) FROM retail.web_runs WHERE status='running'"))
            assert active_total == 4 and active_execs == 2, (active_total, active_execs)

            budget_before = int(self.psql("SELECT count(*) FROM retail_budget.requests"))
            rej_global = self.post_turn(c3, csrf3, s3a, "CONC_HOLD 请查询订单状态")
            assert rej_global[0] == 429, f"expected 429 for 5th global run, got {rej_global}"
            budget_after = int(self.psql("SELECT count(*) FROM retail_budget.requests"))
            assert budget_after == budget_before, f"rejected request reserved budget! {budget_before} -> {budget_after}"

            self.fixture.post("/control/release")
            for fut in (t1, t2, t3, t4):
                assert fut.result()[0] == 200

        assert int(self.psql("SELECT count(*) FROM retail.web_runs WHERE status='running'")) == 0
        after_release = self.post_turn(c3, csrf3, s3a, "请查询我的订单 #W1080318 状态")
        assert after_release[0] == 200
        print(
            "   PASS: 4 active runs distributed across 2 executors; 3rd account run=429, "
            "busy session=409, 5th global run=429 with 0 budget reservations; quota released cleanly"
        )

        print("=== G. SSE Streaming through Nginx + Mid-Stream Disconnect Recovery ===")
        s_sse1 = self.create_session(cn_c, cn_csrf)
        st_s1, run_s1, k_s1, ev_s1, _ = self.post_turn(cn_c, cn_csrf, s_sse1, "Wireless Earbuds 蓝牙连接失败怎么办？")
        assert st_s1 == 200 and k_s1 == "sse" and run_s1
        deltas = [(ts, ev) for ts, ev in ev_s1 if ev.get("type") == "text_delta"]
        end_s1_ts = next(ts for ts, ev in ev_s1 if ev.get("type") == "turn_end")
        span = deltas[-1][0] - deltas[0][0]
        lead = end_s1_ts - deltas[0][0]
        assert len(deltas) == 6 and span >= 0.35 and lead >= 0.35, (len(deltas), span, lead)
        assert all(ev.get("session_id") == s_sse1 and ev.get("run_id") == run_s1 for _, ev in deltas)
        sse_exec1 = int(self.psql(f"SELECT executor_id FROM retail.web_runs WHERE run_id='{run_s1}'"))

        s_sse2 = self.create_session(cn_c, cn_csrf)
        disc_key = f"sse-disc-{uuid.uuid4().hex[:12]}"
        st_d, run_d, k_d, ev_d, _ = self.post_turn(
            cn_c, cn_csrf, s_sse2, "Wireless Earbuds 蓝牙连接失败怎么办？", idem_key=disc_key, abort_after_first_delta=True
        )
        assert st_d == 200 and k_d == "sse-aborted" and run_d and len(ev_d) >= 1
        deadline = time.monotonic() + 15.0
        recovered_run = None
        while time.monotonic() < deadline:
            r_poll = cn_c.get(f"/api/web/sessions/{s_sse2}/runs/{run_d}")
            assert r_poll.status_code == 200
            if r_poll.json()["status"] == "completed":
                recovered_run = r_poll.json()
                break
            time.sleep(0.25)
        assert recovered_run is not None and "蓝牙" in recovered_run["published_turn"]["reply"]
        st_rec, run_rec, k_rec, body_rec, _ = self.post_turn(
            cn_c, cn_csrf, s_sse2, "Wireless Earbuds 蓝牙连接失败怎么办？", idem_key=disc_key
        )
        assert st_rec == 200 and k_rec == "json" and run_rec == run_d and body_rec["status"] == "completed"
        print(
            f"   PASS: 6 incremental text_delta over {span:.2f}s before turn_end ({lead:.2f}s) on executor={sse_exec1}; "
            f"mid-stream disconnect recovered cleanly via GET /runs/{run_d} and Idempotency-Key replay"
        )

        print("=== H. Cross-Instance User Isolation ===")
        for method, path in (
            ("GET", f"/api/web/sessions/{s_cancel}/db"),
            ("GET", f"/api/web/sessions/{s_cancel}/history"),
            ("GET", f"/api/web/sessions/{s_cancel}/runs/{run2}"),
            ("POST", f"/api/web/sessions/{s_cancel}/open"),
            ("POST", f"/api/web/sessions/{s_cancel}/turns"),
        ):
            headers = {"Origin": self.base_url, "X-CSRF-Token": cn_csrf, "Idempotency-Key": uuid.uuid4().hex}
            kwargs: dict[str, Any] = {"headers": headers}
            if path.endswith("/turns"):
                kwargs["json"] = {"message": "查询状态"}
            for _ in range(2):
                resp = cn_c.request(method, path, **kwargs)
                assert resp.status_code == 404, f"expected 404 for cross-user {method} {path}, got {resp.status_code}"
        unauth = self.post_turn(cn_c, cn_csrf, s_idem, "请查询我的订单 #W8770097 状态")
        unauth_reply = next(ev for _, ev in unauth[3] if ev.get("type") == "turn_end")["response"]
        assert "3810" not in unauth_reply and "办公椅" not in unauth_reply, unauth_reply
        print("   PASS: Cross-user session/db/history/runs/open/turns returned 404 on both instances; 0 data disclosure")

        print("=== F1. Clean Instance Stop -> Sibling Read -> Recreate + Dynamic DNS Update ===")
        old_ip_a = self.container_ip("backend-a")
        self.dc("stop", "backend-a")
        time.sleep(1.0)
        for _ in range(3):
            r_hist = cancel_c.get(f"/api/web/sessions/{s_cancel}/history")
            assert r_hist.status_code == 200 and len(r_hist.json()["items"]) == 3
            r_run = cancel_c.get(f"/api/web/sessions/{s_cancel}/runs/{run2}")
            assert r_run.status_code == 200 and r_run.json()["status"] == "completed"
            r_db = cancel_c.get(f"/api/web/sessions/{s_cancel}/db")
            assert r_db.status_code == 200 and r_db.json()["business"]["orders"]["#W8770097"]["status"] == "cancelled"

        self.dc("up", "-d", "--no-deps", "--force-recreate", "--wait", "backend-a")
        new_ip_a = self.container_ip("backend-a")
        time.sleep(6.0)
        for _ in range(6):
            assert cancel_c.get("/api/web/health").status_code == 200
        post_recreate_upstreams = set(self.nginx_upstreams(tail=12))
        assert f"{new_ip_a}:8000" in post_recreate_upstreams and f"{ip_b}:8000" in post_recreate_upstreams, post_recreate_upstreams
        print(
            f"   PASS: Stopped backend-a ({old_ip_a}), reads served by backend-b ({ip_b}); "
            f"recreated backend-a ({new_ip_a}), Nginx dynamically resolved & routed to both without restart"
        )

        print("=== F2. Hard Kill During In-Flight Model Request (UNKNOWN / Dirty Protection) ===")
        fault_c, fault_csrf, _ = self.login("demo-fault", "multi-fault-pass-2026")
        s_fault = self.create_session(fault_c, fault_csrf)
        exec_map = self.executor_ip_map()
        ip_a_now = self.container_ip("backend-a")
        ip_b_now = self.container_ip("backend-b")

        self.fixture.post("/control/hold", json={"enabled": True, "match": "FAULT_KILL"})
        fault_key = f"fault-{uuid.uuid4().hex[:12]}"
        with ThreadPoolExecutor(max_workers=1) as pool:
            f_turn = pool.submit(self.post_turn, fault_c, fault_csrf, s_fault, "FAULT_KILL 请查询我的订单 #W1090976 状态", fault_key)
            self.wait_fixture_held(1)
            row = self.psql(f"SELECT run_id, executor_id FROM retail.web_runs WHERE session_id='{s_fault}' AND status='running'")
            fault_run_id, fault_exec_str = row.split("|")
            fault_exec_id = int(fault_exec_str)
            fault_ip = exec_map[fault_exec_id]
            victim_service = "backend-a" if fault_ip == ip_a_now else "backend-b"
            reserved_before = int(self.psql(f"SELECT count(*) FROM retail_budget.requests WHERE session_id='{s_fault}' AND status='reserved'"))
            assert reserved_before >= 1, "expected in-flight budget reservation before kill"

            self.dc("kill", victim_service)
            self.fixture.post("/control/release")
            try:
                f_turn.result(timeout=15)
            except Exception:
                pass

        time.sleep(1.5)
        # Issue two read queries so Nginx passively marks the killed peer failed via read failover
        # before sending mutating POST /open and /turns (which intentionally set proxy_next_upstream off).
        for _ in range(2):
            r_fault_run = fault_c.get(f"/api/web/sessions/{s_fault}/runs/{fault_run_id}")
            assert r_fault_run.status_code == 200 and r_fault_run.json()["status"] == "review_required", r_fault_run.text
        assert int(self.psql("SELECT count(*) FROM retail.web_runs WHERE status='running'")) == 0
        rec_state = self.psql(f"SELECT recovery_state FROM retail.web_session_recovery WHERE session_id='{s_fault}'")
        assert rec_state == "dirty", f"expected dirty recovery_state, got {rec_state}"
        reserved_after = int(self.psql(f"SELECT count(*) FROM retail_budget.requests WHERE session_id='{s_fault}' AND status='reserved'"))
        assert reserved_after == reserved_before, "unsettled reservation must be preserved!"

        r_open_dirty = fault_c.post(
            f"/api/web/sessions/{s_fault}/open",
            headers={"Origin": self.base_url, "X-CSRF-Token": fault_csrf},
        )
        assert r_open_dirty.status_code == 409 and r_open_dirty.json()["detail"] == "SESSION_REVIEW_REQUIRED", r_open_dirty.text
        st_dirty_turn, _, _, body_dirty_turn, _ = self.post_turn(fault_c, fault_csrf, s_fault, "重试一次")
        assert st_dirty_turn == 409 and body_dirty_turn["detail"] == "SESSION_REVIEW_REQUIRED", (st_dirty_turn, body_dirty_turn)

        self.dc("up", "-d", "--no-deps", "--wait", victim_service)
        time.sleep(6.0)
        for _ in range(6):
            assert fault_c.get("/api/web/health").status_code == 200
        print(
            f"   PASS: Hard-killed {victim_service} (executor={fault_exec_id}) mid-request => "
            f"run={fault_run_id} reaped to review_required, quota freed (running=0), "
            f"session=dirty, unsettled reservation preserved ({reserved_after}), "
            f"open/turns blocked with 409 SESSION_REVIEW_REQUIRED, {victim_service} restored cleanly"
        )

        print("=== Container Memory Stats (Isolated Acceptance Dual-Instance Lite Stack) ===")
        print(self.docker_stats())

        for cli in (cancel_c, cn_c, race_c, c1, c2, c3, fault_c, self.fixture):
            cli.close()
        print("\nALL STAGE 3 DUAL-INSTANCE ACCEPTANCE CHECKS (A-H) PASSED!")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True, help="Path to private env file for isolated acceptance stack")
    parser.add_argument("--base-url", default="http://127.0.0.1:8083")
    parser.add_argument("--fixture-url", default="http://127.0.0.1:19091")
    parser.add_argument("--expected-project", default=DEFAULT_PROJECT)
    parser.add_argument("--expected-db", default=DEFAULT_DB)
    parser.add_argument(
        "--compose-files",
        default=",".join(DEFAULT_COMPOSE_FILES),
        help="Comma-separated compose file list (defaults to compose.multi.yml + acceptance fixture override)",
    )
    args = parser.parse_args()
    compose_files = tuple(p.strip() for p in args.compose_files.split(",") if p.strip())
    runner = MultiAcceptance(
        env_file=args.env_file,
        base_url=args.base_url,
        fixture_url=args.fixture_url,
        compose_files=compose_files,
        expected_project=args.expected_project,
        expected_db=args.expected_db,
    )
    try:
        runner.run_all()
    except AdmissionGuardError as exc:
        print(f"[ADMISSION GUARD BLOCKED] {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
