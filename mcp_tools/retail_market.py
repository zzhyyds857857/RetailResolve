"""Immutable market per server process. Requests cannot select a currency."""
import hashlib
import os
from pathlib import Path

DATASET = os.getenv("RETAIL_DATASET", "usd-v1")
if DATASET not in ("usd-v1", "cn-v1"):
    raise ValueError("Unsupported RETAIL_DATASET")
CN = DATASET == "cn-v1"
CURRENCY = "CNY" if CN else "USD"
SEED = "fe1692b0359f9df0966e427d31b7e454db689a271862d817f0ce5af4ea419475"
POLICY = "1e4f3c4a8eb8dd6c54c4f6cb51142e98742e27be0e05b2c04be9abff6baa5ed2"
POLICY_FILE = Path(__file__).resolve().parents[1] / "knowledge/cny/policy.md"
META = {"dataset_id": DATASET, "currency": CURRENCY, "locale": "zh-CN",
        "policy_version": "RR-CN-1", "policy_sha256": POLICY, "seed_sha256": SEED} if CN else {}
RECIPE = f"cn-v1:CNY:RR-CN-1:{SEED}:{POLICY}" if CN else "postgres-product-v1"


def verify(meta, seed, policy=POLICY_FILE):
    from mcp_tools.retail_store import EXPECTED_SEED_SHA256

    expected = SEED if CN else EXPECTED_SEED_SHA256
    if (meta.get("seed_sha256") != expected or hashlib.sha256(Path(seed).read_bytes()).hexdigest() != expected
            or any(meta.get(k) != v for k, v in META.items())
            or not CN and (meta.get("dataset_id", DATASET) != DATASET or meta.get("currency", CURRENCY) != CURRENCY)
            or CN and hashlib.sha256(Path(policy).read_bytes()).hexdigest() != POLICY):
        raise ValueError("PostgreSQL market, seed or policy mismatch")
