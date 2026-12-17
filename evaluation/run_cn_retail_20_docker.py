"""Disposable isolated Docker orchestrator for CN-Retail-20 live benchmark & ablation.

Strict isolation guarantees:
- Uses dedicated ephemeral network and disposable Postgres 17.7, Redis 7, Chroma 0.5.23
  containers (zero overlap with formal :8081 containers or named volumes).
- Mounts code repository and `/srv/retailresolve` strictly `:ro`.
- Refuses to reuse an existing evidence directory or any historical protected path.
- Requires explicit `--approval-confirmed` and an existing secret file outside the repo
  before starting containers for `--live`.
- Always tears down all ephemeral containers and the temporary network in `finally`.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.cn_retail_20_eval import (  # noqa: E402
    DEFAULT_MODE_BUDGETS,
    FORBIDDEN_EVIDENCE_TOKENS,
    compare_batches,
)

BACKEND_IMAGE = "retailresolve-backend:full"
PG_IMAGE = "postgres:17.7-alpine"
REDIS_IMAGE = "redis:7-alpine"
CHROMA_IMAGE = "chromadb/chroma:0.5.23"


def _run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, text=True)


def _cleanup(names: tuple[str, ...], net: str) -> None:
    print(f"[ORCH] Cleaning up ephemeral containers {names} and network {net}...", flush=True)
    for name in names:
        subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["docker", "network", "rm", net], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _wait_services(pg: str, redis: str, chroma: str, net: str) -> None:
    for _ in range(40):
        r = subprocess.run(
            ["docker", "exec", pg, "pg_isready", "-U", "eval", "-d", "postgres"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if r.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Disposable Postgres failed to become ready")

    for _ in range(30):
        r = subprocess.run(
            ["docker", "exec", redis, "redis-cli", "ping"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        if r.returncode == 0 and "PONG" in r.stdout:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Disposable Redis failed to become ready")

    for _ in range(40):
        r = subprocess.run(
            [
                "docker", "run", "--rm", "--network", net,
                "--entrypoint", "/app/.venv/bin/python",
                BACKEND_IMAGE, "-c",
                f"import httpx; r = httpx.get('http://{chroma}:8000/api/v1/heartbeat', timeout=3); assert r.status_code == 200",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if r.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Disposable Chroma failed to become ready")
    print("[ORCH] All 3 disposable backing services ready.", flush=True)


def build_runner_command(
    *,
    mode: str,
    batch_id: str,
    evidence_dir: Path,
    secret_path: Path,
    repo_mount: str,
    net: str,
    runner_name: str,
    admin_dsn: str,
    redis_name: str,
    chroma_name: str,
    budget_cap_cny: Decimal,
    max_requests: int,
) -> list[str]:
    return [
        "docker", "run", "--rm", "--name", runner_name, "--network", net,
        "--user", "0:0",
        "-w", "/eval_code",
        "--entrypoint", "/app/.venv/bin/python",
        "-v", f"{repo_mount}:/eval_code:ro",
        "-v", "/srv/retailresolve/cn-v1:/data/cn-v1:ro",
        "-v", "/srv/retailresolve/models/chroma_cache:/models/chroma_cache:ro",
        "-v", "/srv/retailresolve/models/qwen:/models/qwen:ro",
        "-v", f"{secret_path}:/run/secrets/deepseek.key:ro",
        "-v", f"{evidence_dir}:/evidence:rw",
        "-e", "PYTHONPATH=/eval_code",
        "-e", "HOME=/tmp",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-e", "PYTHONUNBUFFERED=1",
        "-e", "TOKENIZERS_PARALLELISM=false",
        "-e", "RETAIL_DATASET=cn-v1",
        "-e", "RETAIL_LANGUAGE=zh",
        "-e", f"RETAIL_AGENT_MODE={mode}",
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
        "-e", f"EVAL_REDIS_URL=redis://{redis_name}:6379/0",
        "-e", f"EVAL_CHROMA_HOST={chroma_name}",
        "-e", "EVAL_CHROMA_PORT=8000",
        BACKEND_IMAGE,
        "-B", "/eval_code/evaluation/cn_retail_20_eval.py",
        "--live",
        "--approval-confirmed",
        "--mode", mode,
        "--batch-id", batch_id,
        "--evidence-dir", "/evidence",
        "--secret-file", "/run/secrets/deepseek.key",
        "--budget-cap-cny", str(budget_cap_cny),
        "--max-requests", str(max_requests),
    ]


def validate_host_args(batch_id: str, evidence_dir: Path, secret_path: Path) -> None:
    if not re.fullmatch(r"[A-Za-z0-9._-]{4,64}", batch_id):
        raise SystemExit(f"[ORCH] ERROR: invalid batch_id={batch_id!r}")
    norm = str(evidence_dir).replace("\\", "/").lower()
    if any(tok in norm for tok in FORBIDDEN_EVIDENCE_TOKENS):
        raise SystemExit(f"[ORCH] ERROR: refusing protected historical evidence dir: {evidence_dir}")
    if evidence_dir.exists():
        raise SystemExit(f"[ORCH] ERROR: evidence directory already exists (refusing reuse): {evidence_dir}")
    if not secret_path.is_file():
        raise SystemExit(f"[ORCH] ERROR: secret file missing: {secret_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated ephemeral Docker orchestrator for CN-Retail-20.")
    parser.add_argument("--mode", choices=("multi", "single"), default="multi")
    parser.add_argument("--batch-id", default="")
    parser.add_argument("--evidence-dir", type=Path, default=None)
    parser.add_argument("--secret-file", type=Path, default=Path("/dev/shm/rr_cn20_deepseek.key"))
    parser.add_argument("--repo-mount", default="/mnt/d/StudyProject/OrderWeave-main")
    parser.add_argument("--budget-cap-cny", type=Decimal, default=None)
    parser.add_argument("--max-requests", type=int, default=None)
    parser.add_argument("--approval-confirmed", action="store_true", help="Required explicit user confirmation for paid run")
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE_SUMMARY", "ABLATION_SUMMARY"),
                        help="Compare two completed batch_summary.json files offline (0 containers, 0 API calls)")
    parser.add_argument("--compare-out", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.compare:
        b_path, a_path = Path(args.compare[0]), Path(args.compare[1])
        diff = compare_batches(
            json.loads(b_path.read_text(encoding="utf-8")),
            json.loads(a_path.read_text(encoding="utf-8")),
        )
        text = json.dumps(diff, ensure_ascii=False, indent=2)
        if args.compare_out:
            args.compare_out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0

    if not args.approval_confirmed:
        print("[ORCH] ERROR: refusing live Docker evaluation without --approval-confirmed.", file=sys.stderr)
        return 1

    batch_id = args.batch_id or f"cn-retail-20-{args.mode}-b1"
    evidence_dir = args.evidence_dir or Path(f"/root/RetailResolve-Evidence/{batch_id}")
    default_cap, default_reqs = DEFAULT_MODE_BUDGETS[args.mode]
    budget_cap = args.budget_cap_cny if args.budget_cap_cny is not None else default_cap
    max_reqs = args.max_requests if args.max_requests is not None else default_reqs

    validate_host_args(batch_id, evidence_dir, args.secret_file)

    tag = f"cn20-{args.mode}-{secrets.token_hex(3)}"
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
        cmd = build_runner_command(
            mode=args.mode,
            batch_id=batch_id,
            evidence_dir=evidence_dir,
            secret_path=args.secret_file,
            repo_mount=args.repo_mount,
            net=net,
            runner_name=runner,
            admin_dsn=admin_dsn,
            redis_name=redis,
            chroma_name=chroma,
            budget_cap_cny=budget_cap,
            max_requests=max_reqs,
        )
        print(f"[ORCH] Launching CN-Retail-20 ({args.mode}, hard cap CNY {budget_cap}, max_reqs {max_reqs})...", flush=True)
        res = subprocess.run(cmd)
        print(f"[ORCH] Runner exited with code {res.returncode}", flush=True)
        return res.returncode
    finally:
        _cleanup((runner, pg, redis, chroma), net)


if __name__ == "__main__":
    raise SystemExit(main())
