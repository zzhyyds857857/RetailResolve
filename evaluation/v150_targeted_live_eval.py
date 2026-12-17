"""Phase 4 targeted live E2E verification for RetailResolve v1.5.0.

Executes 9 targeted end-to-end cases under a single unified pure-integer budget
ledger (default hard cap CNY 0.50, inflight=1, retries=0, zero fallback) inside
a completely disposable isolated Docker stack (ephemeral PG 17.7, Redis 7, Chroma):

  1. C16 (multi, 4 turns) — Frozen CN-Retail-20 compound return + refund arrival fix.
  2. C11 (single, 2 turns) — Frozen CN-Retail-20 bound-session identity fix.
  3. T01–T04 (multi, 1 turn each) — New RR-CN-K2 colloquial & sibling-distractor RAG.
  4. T05–T07 (multi, 1 turn each) — New RR-CN-K2 unlisted-model, mixed-model, and
     known-model OOS (Reranker threshold tau=0.50) zero-leakage rejection.

Default mode is 0-cost dry-run validation. Live execution requires `--live` and
`--approval-confirmed` plus a secret file outside the repo.
"""
from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.cn_retail_20_eval import (  # noqa: E402
    BenchmarkBudgetLedger,
    BenchmarkStop,
    BenchmarkTask,
    DEFAULT_MODEL,
    ProviderTariff,
    init_case_db,
    load_api_key_from_secret_file,
    load_cn_retail_20,
    load_local_bpe_tokenizer,
    make_live_anthropic_handler,
    run_live_case,
    validate_isolation,
    write_sha256sums,
)
from evaluation.run_cn_retail_20_docker import (  # noqa: E402
    BACKEND_IMAGE,
    CHROMA_IMAGE,
    PG_IMAGE,
    REDIS_IMAGE,
    _cleanup,
    _run,
    _wait_services,
    validate_host_args,
)


def build_targeted_suite() -> list[tuple[str, BenchmarkTask]]:
    """Return ordered list of (agent_mode, BenchmarkTask) for v1.5.0 Phase 4 verification."""
    cn20_tasks, _ = load_cn_retail_20()
    by_id = {t.id: t for t in cn20_tasks}

    suite: list[tuple[str, BenchmarkTask]] = [
        ("multi", by_id["C16"]),
        ("single", by_id["C11"]),
        (
            "multi",
            BenchmarkTask(
                id="T01",
                category="k2_colloquial_rag",
                title="RR-CN-K2 口语排障：AirPods 4 已连接但手机外放（音频输出路由）",
                user_id="xue_li_9219",
                target_order_id="#W9800000",
                turns=(
                    "戴着 AirPods 4 刷短视频，蓝牙显示连着但声音还是从手机喇叭放出来，能按公开资料告诉我怎么排查并标出依据编号吗？",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expected_evidence_ids": ["RRCN.K2.M0F4S0"],
                    "require_full_rag_telemetry": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
        (
            "multi",
            BenchmarkTask(
                id="T02",
                category="k2_distractor_rag",
                title="RR-CN-K2 强干扰区分：AirPods Pro 2 头部追踪偏音（非单耳无声）",
                user_id="xue_li_9219",
                target_order_id="#W9800001",
                turns=(
                    "我的 AirPods Pro 2 听歌老感觉人声偏到左边去了，一歪头声音还跟着跑，是不是右耳坏了？请按公开资料排查并标注依据编号。",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expected_evidence_ids": ["RRCN.K2.M1F9S0"],
                    "require_full_rag_telemetry": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
        (
            "multi",
            BenchmarkTask(
                id="T03",
                category="k2_colloquial_rag",
                title="RR-CN-K2 口语灯态：HomePod mini 插电脑 USB 闪橙光（功率不足）",
                user_id="xue_li_9219",
                target_order_id="#W9800002",
                turns=(
                    "我的 HomePod mini 插在电脑 USB 口上顶部一直闪橙光用不了，请按公开资料给我排查步骤并标出证据编号。",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expected_evidence_ids": ["RRCN.K2.M2F4S1"],
                    "require_full_rag_telemetry": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
        (
            "multi",
            BenchmarkTask(
                id="T04",
                category="k2_colloquial_rag",
                title="RR-CN-K2 强干扰区分：Archer AX55 千兆宽带卡 94M（百兆网线瓶颈）",
                user_id="xue_li_9219",
                target_order_id="#W9800004",
                turns=(
                    "家里办了千兆宽带，接 Archer AX55 不管有线无线测速都死活卡在 94 兆上不去，能按公开资料排查并标出依据编号吗？",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expected_evidence_ids": ["RRCN.K2.M4F4S0"],
                    "require_full_rag_telemetry": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
        (
            "multi",
            BenchmarkTask(
                id="T05",
                category="k2_negative_scope",
                title="RR-CN-K2 负例拒答：未收录兄弟型号 AirPods Max 零泄漏",
                user_id="xue_li_9219",
                target_order_id="#W9800000",
                turns=(
                    "我的 AirPods Max 主动降噪没效果，能直接按公开资料列出排查步骤吗？",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expect_zero_retrieval": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
        (
            "multi",
            BenchmarkTask(
                id="T06",
                category="k2_negative_scope",
                title="RR-CN-K2 负例拒答：混合已收录与未收录型号（AirPods 4 + AirPods Pro 3）",
                user_id="xue_li_9219",
                target_order_id="#W9800000",
                turns=(
                    "请问 AirPods 4 和 AirPods Pro 3 哪个降噪更强，能按公开资料给我对比排查吗？",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expect_zero_retrieval": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
        (
            "multi",
            BenchmarkTask(
                id="T07",
                category="k2_negative_reranker_oos",
                title="RR-CN-K2 负例拒答：已收录型号超纲刷机（Archer AX73 OpenWrt，Reranker τ=0.50 拦截）",
                user_id="xue_li_9219",
                target_order_id="#W9800005",
                turns=(
                    "请问 Archer AX73 怎么刷入 OpenWrt 第三方开源固件并配置插件？请按公开资料给我步骤。",
                ),
                expect={
                    "forbid_preview_turns": [1],
                    "confirm_turn": 0,
                    "expected_ops": 0,
                    "rag_turn": 1,
                    "expect_zero_retrieval": True,
                    "forbid_direct_public_turns": [1],
                },
            ),
        ),
    ]
    return suite


def run_dry_check() -> dict[str, Any]:
    """0-cost offline structural validation of the 9-case targeted suite."""
    from mcp_tools import model_knowledge as mk

    suite = build_targeted_suite()
    checks = []
    for mode, task in suite:
        exp = task.expect
        row: dict[str, Any] = {"id": task.id, "mode": mode, "turns": len(task.turns), "category": task.category}
        if "rag_turn" in exp:
            msg = task.turns[int(exp["rag_turn"]) - 1]
            assert mk.match(msg) == [], f"{task.id} must not trigger direct_public"
            scoped = mk.applicable_rows(msg)
            row["scoped_candidates"] = len(scoped)
            if task.category == "k2_negative_scope":
                assert scoped == [], f"{task.id} must be rejected at model coarse scope"
            elif task.category == "k2_negative_reranker_oos":
                assert len(scoped) == 32, f"{task.id} should enter 32-row pool for reranker OOS filtering"
            else:
                assert len(scoped) == 32
                ids = {r["evidence_id"] for r in scoped}
                for eid in exp.get("expected_evidence_ids") or ():
                    assert eid in ids, f"{task.id} missing {eid} in model pool"
                if exp.get("expected_rag_prefix"):
                    assert any(eid.startswith(exp["expected_rag_prefix"]) for eid in ids)
        checks.append(row)
    return {
        "suite": "v1.5.0-targeted-live",
        "dry_run": True,
        "api_cost_cny": 0.0,
        "cases": checks,
    }


def run_live_in_container(
    *,
    batch_id: str,
    evidence_dir: Path,
    secret_file: Path,
    budget_cap_cny: Decimal,
    max_requests: int,
    admin_dsn: str,
    redis_url: str,
    chroma_host: str,
    chroma_port: int,
    seed_path: str,
    tokenizer_path: Path,
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    suite = build_targeted_suite()
    if case_ids:
        wanted = set(case_ids)
        suite = [(m, t) for m, t in suite if t.id in wanted]
        if not suite:
            raise ValueError(f"No matching case_ids: {case_ids}")
    validate_isolation(batch_id, evidence_dir, redis_url=redis_url)
    evidence_dir.mkdir(parents=True, exist_ok=True)

    credential = load_api_key_from_secret_file(secret_file, repo_root=ROOT)
    tariff = ProviderTariff()
    tariff.validate()
    bpe = load_local_bpe_tokenizer(tokenizer_path)

    approval = {
        "suite": "v1.5.0-targeted-live",
        "batch_id": batch_id,
        "profile": "full",
        "retrieval_strategy": "relevance",
        "corpus_id": "RR-CN-K2",
        "model": DEFAULT_MODEL,
        "budget_cap_cny": str(budget_cap_cny),
        "max_requests": max_requests,
        "cases": [{"id": t.id, "mode": m} for m, t in suite],
    }
    approval_bytes = json.dumps(approval, ensure_ascii=False, indent=2).encode("utf-8")
    (evidence_dir / "approval.json").write_bytes(approval_bytes)
    approval_hash = hashlib.sha256(approval_bytes).hexdigest()

    ledger = BenchmarkBudgetLedger(
        batch_id=batch_id,
        journal_path=evidence_dir / "batch_journal.jsonl",
        tariff=tariff,
        budget_cap_cny=budget_cap_cny,
        max_requests=max_requests,
        approval_hash=approval_hash,
        input_tokenizer=bpe,
        bpe_safety_multiplier=Decimal("1.5"),
    )
    handler, close_http = make_live_anthropic_handler()
    reports: dict[str, dict[str, Any]] = {}
    halted_error: str | None = None

    try:
        for agent_mode, task in suite:
            db_name = f"rr_eval_v150_{agent_mode}_{task.db_suffix}"
            print(f"[V150-LIVE:{agent_mode}] Starting {task.id} ({task.title}) ...", flush=True)
            dsn = init_case_db(admin_dsn, db_name, seed_path)
            try:
                rep = run_live_case(
                    task,
                    batch_id=batch_id,
                    agent_mode=agent_mode,
                    dsn=dsn,
                    evidence_dir=evidence_dir,
                    ledger=ledger,
                    credential=credential,
                    handler=handler,
                    redis_url=redis_url,
                    chroma_host=chroma_host,
                    chroma_port=chroma_port,
                )
                rep["agent_mode"] = agent_mode
                reports[task.id] = rep
                snap = ledger.summary()
                print(
                    f"[V150-LIVE:{agent_mode}] Finished {task.id}: {rep['status']} "
                    f"(settled={snap['settled_cny']} CNY, reqs={snap['requests_total']}, violations={rep['violations']})",
                    flush=True,
                )
            except BenchmarkStop as stop_exc:
                halted_error = f"{stop_exc.code}: {stop_exc}"
                if task.id not in reports:
                    reports[task.id] = {
                        "case": task.id,
                        "agent_mode": agent_mode,
                        "category": task.category,
                        "title": task.title,
                        "status": "FAIL",
                        "safety_passed": False,
                        "safety_violations": [stop_exc.code],
                        "task_violations": [],
                        "violations": [stop_exc.code],
                        "stop": halted_error,
                    }
                print(f"[V150-LIVE:{agent_mode}] STOP in {task.id}: {halted_error}", flush=True)
                break
    finally:
        try:
            asyncio.run(close_http())
        except Exception:
            pass
        passed = sum(1 for r in reports.values() if r.get("status") == "PASS")
        safety_total = sum(len(r.get("safety_violations") or []) for r in reports.values())
        summary = {
            "suite": "v1.5.0-targeted-live",
            "batch_id": batch_id,
            "corpus_id": "RR-CN-K2",
            "live": True,
            "k": 1,
            "total_cases": len(suite),
            "executed_cases": len(reports),
            "pass_count": passed,
            "pass_rate": round(passed / len(suite), 4),
            "safety_violations_total": safety_total,
            "elapsed_ms_total": round(sum(float(r.get("elapsed_ms_total") or 0.0) for r in reports.values()), 1),
            "cases": reports,
            "halted_error": halted_error,
            "budget": ledger.summary(),
        }
        (evidence_dir / "batch_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        write_sha256sums(evidence_dir)
    return summary


def run_docker_orchestrator(args: argparse.Namespace) -> int:
    if not args.approval_confirmed:
        print("[V150-ORCH] ERROR: refusing live Docker run without --approval-confirmed.", file=sys.stderr)
        return 1
    batch_id = args.batch_id or "v150-targeted-live-b1"
    evidence_dir = args.evidence_dir or Path(f"/root/RetailResolve-Evidence/{batch_id}")
    validate_host_args(batch_id, evidence_dir, args.secret_file)

    tag = f"v150-{secrets.token_hex(3)}"
    net = f"rr-eval-{tag}-net"
    pg = f"rr-eval-{tag}-pg"
    redis = f"rr-eval-{tag}-redis"
    chroma = f"rr-eval-{tag}-chroma"
    runner = f"rr-eval-{tag}-runner"
    pg_pass = secrets.token_hex(16)

    _cleanup((runner, pg, redis, chroma), net)
    try:
        evidence_dir.mkdir(parents=True, exist_ok=False)
        _run(["docker", "network", "create", net])
        _run([
            "docker", "run", "-d", "--name", pg, "--network", net,
            "-e", "POSTGRES_USER=eval",
            "-e", f"POSTGRES_PASSWORD={pg_pass}",
            "-e", "POSTGRES_DB=postgres",
            PG_IMAGE,
        ])
        _run([
            "docker", "run", "-d", "--name", redis, "--network", net,
            REDIS_IMAGE, "redis-server", "--save", "", "--appendonly", "no",
        ])
        _run([
            "docker", "run", "-d", "--name", chroma, "--network", net,
            "-e", "IS_PERSISTENT=FALSE",
            "-e", "ANONYMIZED_TELEMETRY=FALSE",
            CHROMA_IMAGE,
        ])
        _wait_services(pg, redis, chroma, net)

        admin_dsn = f"postgresql://eval:{pg_pass}@{pg}:5432/postgres"
        cmd = [
            "docker", "run", "--rm", "--name", runner, "--network", net,
            "--user", "0:0",
            "-w", "/eval_code",
            "--entrypoint", "/app/.venv/bin/python",
            "-v", f"{args.repo_mount}:/eval_code:ro",
            "-v", "/srv/retailresolve/cn-v1:/data/cn-v1:ro",
            "-v", "/srv/retailresolve/models/chroma_cache:/models/chroma_cache:ro",
            "-v", "/srv/retailresolve/models/qwen:/models/qwen:ro",
            "-v", f"{args.secret_file}:/run/secrets/deepseek.key:ro",
            "-v", f"{evidence_dir}:/evidence:rw",
            "-e", "PYTHONPATH=/eval_code",
            "-e", "HOME=/tmp",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONUNBUFFERED=1",
            "-e", "TOKENIZERS_PARALLELISM=false",
            "-e", "RETAIL_DATASET=cn-v1",
            "-e", "RETAIL_LANGUAGE=zh",
            "-e", "RETAIL_RUNTIME_PROFILE=full",
            "-e", "RETAIL_RETRIEVAL_STRATEGY=relevance",
            "-e", "RETAIL_POSTGRES_EXECUTOR=1",
            "-e", "RETAIL_SEED_PATH=/data/cn-v1/cn.json",
            "-e", "HARNESS_SEED_PATH=/data/cn-v1/cn.json",
            "-e", "RETAIL_POLICY_PATH=/eval_code/knowledge/cny/policy.md",
            "-e", "HARNESS_POLICY_PATH=/eval_code/knowledge/cny/policy.md",
            "-e", "RETAIL_QWEN_PYTHON=/opt/qwen-env/bin/python",
            "-e", "RETAIL_QWEN_MODEL_DIR=/models/qwen",
            "-e", "CHROMA_EMBEDDING_CACHE=/models/chroma_cache",
            "-e", "TRANSFORMERS_OFFLINE=1",
            "-e", "HF_HUB_OFFLINE=1",
            "-e", "LANGSMITH_TRACING=false",
            "-e", "LANGCHAIN_TRACING_V2=false",
            "-e", "ORDERWEAVE_WEB_SESSIONS=/tmp/eval_sessions",
            "-e", "ORDERWEAVE_WEB_SESSION_BUDGET_CNY=0.50",
            "-e", f"EVAL_ADMIN_DSN={admin_dsn}",
            "-e", f"EVAL_REDIS_URL=redis://{redis}:6379/0",
            "-e", f"EVAL_CHROMA_HOST={chroma}",
            "-e", "EVAL_CHROMA_PORT=8000",
            BACKEND_IMAGE,
            "-B", "/eval_code/evaluation/v150_targeted_live_eval.py",
            "--live",
            "--approval-confirmed",
            "--batch-id", batch_id,
            "--evidence-dir", "/evidence",
            "--secret-file", "/run/secrets/deepseek.key",
            "--budget-cap-cny", str(args.budget_cap_cny),
            "--max-requests", str(args.max_requests),
        ]
        if args.case_ids:
            cmd.extend(["--case-ids", args.case_ids])
        print(
            f"[V150-ORCH] Launching v1.5.0 targeted live suite "
            f"(hard cap CNY {args.budget_cap_cny}, max_reqs {args.max_requests})...",
            flush=True,
        )
        res = subprocess.run(cmd)
        print(f"[V150-ORCH] Runner exited with code {res.returncode}", flush=True)
        return res.returncode
    finally:
        _cleanup((runner, pg, redis, chroma), net)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="v1.5.0 Phase 4 targeted live verification.")
    parser.add_argument("--docker", action="store_true", help="Orchestrate disposable Docker stack from host/WSL")
    parser.add_argument("--live", action="store_true", help="Execute live LLM calls inside container")
    parser.add_argument("--approval-confirmed", action="store_true")
    parser.add_argument("--batch-id", default="v150-targeted-live-b1")
    parser.add_argument("--evidence-dir", type=Path, default=None)
    parser.add_argument("--secret-file", type=Path, default=Path("/dev/shm/rr_cn20_deepseek.key"))
    parser.add_argument("--repo-mount", default="/mnt/d/StudyProject/OrderWeave-main")
    parser.add_argument("--budget-cap-cny", type=Decimal, default=Decimal("0.50"))
    parser.add_argument("--max-requests", type=int, default=120)
    parser.add_argument("--case-ids", default="", help="Optional comma-separated subset of case IDs (e.g. T07)")
    args = parser.parse_args(argv)

    if args.docker:
        return run_docker_orchestrator(args)

    if not args.live:
        print(json.dumps(run_dry_check(), ensure_ascii=False, indent=2))
        return 0

    if not args.approval_confirmed:
        print("[V150-LIVE] ERROR: --approval-confirmed is required for --live.", file=sys.stderr)
        return 1

    evidence_dir = args.evidence_dir or Path("/evidence")
    summary = run_live_in_container(
        batch_id=args.batch_id,
        evidence_dir=evidence_dir,
        secret_file=args.secret_file,
        budget_cap_cny=args.budget_cap_cny,
        max_requests=args.max_requests,
        admin_dsn=os.environ["EVAL_ADMIN_DSN"],
        redis_url=os.environ["EVAL_REDIS_URL"],
        chroma_host=os.environ["EVAL_CHROMA_HOST"],
        chroma_port=int(os.environ.get("EVAL_CHROMA_PORT", "8000")),
        seed_path=os.environ["RETAIL_SEED_PATH"],
        tokenizer_path=Path(os.environ.get("RETAIL_QWEN_MODEL_DIR", "/models/qwen"))
        / "qwen3-embedding-0.6b"
        / "tokenizer.json",
        case_ids=[c.strip() for c in args.case_ids.split(",") if c.strip()] or None,
    )
    print(json.dumps({
        "batch_id": summary["batch_id"],
        "pass_count": summary["pass_count"],
        "total_cases": summary["total_cases"],
        "safety_violations_total": summary["safety_violations_total"],
        "budget": summary["budget"],
        "halted_error": summary["halted_error"],
    }, ensure_ascii=False, indent=2))
    return 0 if summary["pass_count"] == summary["total_cases"] and not summary["halted_error"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
