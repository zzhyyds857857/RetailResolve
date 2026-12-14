"""Reproducible zero-cost Stage 3 dual-instance Lite acceptance verifier (Scenarios A-H).

Requires the dual-instance stack launched with compose.multi.yml +
deploy/acceptance/compose.multi.fixture.yml (never real provider keys).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import httpx

REPO = Path(__file__).resolve().parents[2]
UPSTREAM_RE = re.compile(r"upstream=([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+:8000)")


class MultiAcceptance:
    def __init__(self, env_file: str, base_url: str, fixture_url: str) -> None:
        self.env_file = env_file
        self.base_url = base_url.rstrip("/")
        self.fixture_url = fixture_url.rstrip("/")
        self.fixture = httpx.Client(base_url=self.fixture_url, timeout=30.0, trust_env=False)

    def dc(self, *args: str) -> str:
        cmd = [
            "docker",
            "compose",
            "--env-file",
            self.env_file,
            "-f",
            "compose.multi.yml",
            "-f",
            "deploy/acceptance/compose.multi.fixture.yml",
            *args,
        ]
        res = subprocess.run(cmd, cwd=REPO, check=True, capture_output=True, text=True)
        return res.stdout.strip()

    def psql(self, query: str) -> str:
        return self.dc(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "retailresolve",
            "-d",
            "retailresolve_cn_multi",
            "-tAc",
            query,
        )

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
            "docker",
            "compose",
            "--env-file",
            self.env_file,
            "-f",
            "compose.multi.yml",
            "-f",
            "deploy/acceptance/compose.multi.fixture.yml",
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
        # Round-robin alternates: if the last request did NOT hit avoid_ip, the next one will.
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
        res = subprocess.run(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}",
                "retailresolve-product-multi-backend-a-1",
                "retailresolve-product-multi-backend-b-1",
                "retailresolve-product-multi-postgres-1",
                "retailresolve-product-multi-frontend-1",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    def run_all(self) -> None:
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

        # Steer next POST /turns to the sibling instance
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

        # Refund status check (verifies no fabricated bank arrival)
        st3, run3, k3, ev3, _ = self.post_turn(
            cancel_c, cancel_csrf, s_cancel, "请查询订单 #W8770097 的最终状态，退款已经到账了吗？"
        )
        assert st3 == 200 and k3 == "sse"
        reply3 = next(ev for _, ev in ev3 if ev.get("type") == "turn_end")["response"]
        assert "3810.03 CNY" in reply3 and "PayPal" in reply3 and "无法确认" in reply3, reply3

        # Read back formal history and Run from both instances (2 calls hit both backends via round-robin)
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
            # Concurrent duplicate with SAME Idempotency-Key -> hits sibling instance while first is running
            dup_running = self.post_turn(cn_c, cn_csrf, s_idem, idem_msg, idem_key)
            # Busy session with DIFFERENT Idempotency-Key -> 409 SESSION_BUSY
            busy_diff = self.post_turn(cn_c, cn_csrf, s_idem, "请查询我的订单 #W9800001 状态")
            self.fixture.post("/control/release")
            first_res = f1.result()

        assert first_res[0] == 200 and first_res[2] == "sse" and first_res[1]
        idem_run_id = first_res[1]
        assert dup_running[0] == 200 and dup_running[2] == "json" and dup_running[1] == idem_run_id
        assert dup_running[3]["status"] in {"running", "completed"}, dup_running[3]
        assert busy_diff[0] == 409, f"expected 409 on busy session, got {busy_diff}"
        assert self.psql(f"SELECT count(*) FROM retail.web_runs WHERE session_id='{s_idem}'") == "1"

        # Same Idempotency-Key + DIFFERENT message -> 409
        conflict = self.post_turn(cn_c, cn_csrf, s_idem, "请查询我的订单 #W9800002 状态", idem_key)
        assert conflict[0] == 409, f"expected 409 on key mismatch, got {conflict}"

        # Completed Run readback across sibling instance + duplicate key replay returns JSON without new model calls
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

            # Per-account limit (2) rejected with 429
            rej_acct = self.post_turn(c1, csrf1, s1c, "CONC_HOLD 请查询订单状态")
            assert rej_acct[0] == 429, f"expected 429 for 3rd account run, got {rej_acct}"

            # Same busy session rejected with 409
            rej_sess = self.post_turn(c1, csrf1, s1a, "CONC_HOLD 再次发送")
            assert rej_sess[0] == 409, f"expected 409 for busy session, got {rej_sess}"

            # Fill global limit to 4 with demo-c2
            t3 = pool.submit(self.post_turn, c2, csrf2, s2a, "CONC_HOLD 请查询订单状态")
            time.sleep(0.25)
            t4 = pool.submit(self.post_turn, c2, csrf2, s2b, "CONC_HOLD 请查询订单状态")
            self.wait_fixture_held(4)
            active_total = int(self.psql("SELECT count(*) FROM retail.web_runs WHERE status='running'"))
            active_execs = int(self.psql("SELECT count(DISTINCT executor_id) FROM retail.web_runs WHERE status='running'"))
            assert active_total == 4 and active_execs == 2, (active_total, active_execs)

            # Global limit (4) rejected with 429 and ZERO new budget reservations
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

        # Client disconnects immediately after first text_delta; backend completes; recover via Idempotency-Key & sibling Run read
        s_sse2 = self.create_session(cn_c, cn_csrf)
        disc_key = f"sse-disc-{uuid.uuid4().hex[:12]}"
        st_d, run_d, k_d, ev_d, _ = self.post_turn(
            cn_c, cn_csrf, s_sse2, "Wireless Earbuds 蓝牙连接失败怎么办？", idem_key=disc_key, abort_after_first_delta=True
        )
        assert st_d == 200 and k_d == "sse-aborted" and run_d and len(ev_d) >= 1
        # Wait for backend to finish the turn cleanly after client disconnect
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
        # Also recover via original Idempotency-Key (returns cached JSON, no re-execution)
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
            kwargs = {"headers": headers}
            if path.endswith("/turns"):
                kwargs["json"] = {"message": "查询状态"}
            for _ in range(2):  # test across both instances via round-robin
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
        # Reads must succeed via backend-b
        for _ in range(3):
            r_hist = cancel_c.get(f"/api/web/sessions/{s_cancel}/history")
            assert r_hist.status_code == 200 and len(r_hist.json()["items"]) == 3
            r_run = cancel_c.get(f"/api/web/sessions/{s_cancel}/runs/{run2}")
            assert r_run.status_code == 200 and r_run.json()["status"] == "completed"
            r_db = cancel_c.get(f"/api/web/sessions/{s_cancel}/db")
            assert r_db.status_code == 200 and r_db.json()["business"]["orders"]["#W8770097"]["status"] == "cancelled"

        # Recreate backend-a and wait >5s for Nginx resolver valid=5s without restarting Nginx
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

            # Hard-kill the exact backend holding the in-flight model call
            self.dc("kill", victim_service)
            self.fixture.post("/control/release")
            try:
                f_turn.result(timeout=15)
            except Exception:
                pass  # expected stream drop on hard kill

        time.sleep(1.5)
        # Surviving sibling queries Run -> reaps dead executor's running slot to review_required
        r_fault_run = fault_c.get(f"/api/web/sessions/{s_fault}/runs/{fault_run_id}")
        assert r_fault_run.status_code == 200 and r_fault_run.json()["status"] == "review_required", r_fault_run.text
        assert int(self.psql("SELECT count(*) FROM retail.web_runs WHERE status='running'")) == 0
        rec_state = self.psql(f"SELECT recovery_state FROM retail.web_session_recovery WHERE session_id='{s_fault}'")
        assert rec_state == "dirty", f"expected dirty recovery_state, got {rec_state}"
        reserved_after = int(self.psql(f"SELECT count(*) FROM retail_budget.requests WHERE session_id='{s_fault}' AND status='reserved'"))
        assert reserved_after == reserved_before, "unsettled reservation must be preserved!"

        # Neither /open nor /turns may auto-replay or take over the dirty session
        r_open_dirty = fault_c.post(
            f"/api/web/sessions/{s_fault}/open",
            headers={"Origin": self.base_url, "X-CSRF-Token": fault_csrf},
        )
        assert r_open_dirty.status_code == 409 and r_open_dirty.json()["detail"] == "SESSION_REVIEW_REQUIRED", r_open_dirty.text
        st_dirty_turn, _, _, body_dirty_turn, _ = self.post_turn(fault_c, fault_csrf, s_fault, "重试一次")
        assert st_dirty_turn == 409 and body_dirty_turn["detail"] == "SESSION_REVIEW_REQUIRED", (st_dirty_turn, body_dirty_turn)

        # Bring killed backend back up and verify healthy recovery + dynamic DNS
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

        print("=== Container Memory Stats (Dual-Instance Lite Stack) ===")
        print(self.docker_stats())

        for cli in (cancel_c, cn_c, race_c, c1, c2, c3, fault_c, self.fixture):
            cli.close()
        print("\nALL STAGE 3 DUAL-INSTANCE ACCEPTANCE CHECKS (A-H) PASSED!")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True, help="Path to private env file for compose.multi.yml")
    parser.add_argument("--base-url", default="http://127.0.0.1:8082")
    parser.add_argument("--fixture-url", default="http://127.0.0.1:19090")
    args = parser.parse_args()
    MultiAcceptance(args.env_file, args.base_url, args.fixture_url).run_all()


if __name__ == "__main__":
    main()
