"""Manifest and collection protocol for the public RetailResolve corpus."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any


CORPUS_ID = "retail-knowledge-v2"
VERSION = "2.0.0"
FORMAT = "retailresolve-knowledge-manifest-v1"
ASSET_DIR = Path(__file__).resolve().parents[1] / "knowledge" / "retail_v2"
EARBUDS_ID = "9924732112"
PAIRING_ISSUE = "bluetooth_pairing"
PAIR_STEPS = {"PAIR-01", "PAIR-02", "PAIR-03"}
EVIDENCE_PATTERN = re.compile(r"RRV2\.(?:POL|FAQ|CAT|SUP)\.[A-Z0-9_]+")
SCOPES = {"retail_policy", "public_catalog", "earbuds_pairing"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_rows(rows: list[dict[str, Any]]) -> None:
    ids = set()
    steps = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Knowledge V2 语料行必须为 JSON 对象")
        key = row.get("evidence_id")
        if not isinstance(key, str) or not EVIDENCE_PATTERN.fullmatch(key) or key in ids:
            raise ValueError(f"Knowledge V2 证据 ID 非法或重复: {key}")
        ids.add(key)
        for field in ("doc_id", "title", "content", "category", "source_kind"):
            value = row.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Knowledge V2 缺少 {field}: {key}")
        scope = row.get("scope")
        if (not isinstance(scope, str) or scope not in SCOPES or row.get("language") != "zh"
                or row.get("policy_release") != VERSION):
            raise ValueError(f"Knowledge V2 证据范围、语种或版本无效: {key}")
        sources = row.get("source_refs")
        if not isinstance(sources, list) or not sources or any(
            not isinstance(source, dict) or not all(
                isinstance(source.get(field), str) and source[field].strip()
                for field in ("source_id", "path", "locator")
            )
            for source in sources
        ):
            raise ValueError(f"Knowledge V2 证据缺少有效来源: {key}")
        if scope == "earbuds_pairing":
            step = row.get("step_id")
            if (row.get("product_id") != EARBUDS_ID or row.get("issue") != PAIRING_ISSUE
                    or row.get("source_kind") != "project_authored_sandbox"
                    or row.get("support_version") != VERSION
                    or (step and (step not in PAIR_STEPS or step in steps))):
                raise ValueError(f"Knowledge V2 耳机证据范围不符: {key}")
            if step:
                steps.add(step)
    if steps != PAIR_STEPS:
        raise ValueError("Knowledge V2 缺少固定耳机排查步骤")


def load_corpus(directory: Path = ASSET_DIR) -> tuple[list[dict[str, Any]], str]:
    """Validate the shipped corpus before any Chroma or model client is opened."""
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if (not isinstance(manifest, dict)
            or manifest.get("format") != FORMAT or manifest.get("corpus_id") != CORPUS_ID
            or manifest.get("version") != VERSION):
        raise ValueError("Knowledge V2 manifest 标识或版本不符")
    files = manifest.get("files", {})
    if not isinstance(files, dict):
        raise ValueError("Knowledge V2 manifest 缺少文件哈希")
    for name in ("knowledge.jsonl", "entries.json", "TAU2-LICENSE.txt"):
        data = (directory / name).read_bytes()
        if sha256(data) != files.get(name):
            raise ValueError(f"Knowledge V2 内容哈希不一致: {name}")
        if name == "knowledge.jsonl":
            rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    validate_rows(rows)
    ids = [row["evidence_id"] for row in rows]
    if (not ids or len(ids) != manifest.get("segment_count") or ids != manifest.get("evidence_ids")):
        raise ValueError("Knowledge V2 片段数量或 manifest 证据 ID 不符")
    return rows, files["knowledge.jsonl"]


def collection_name(namespace: str, corpus_sha: str, embedding_identity: str) -> str:
    """Separate releases, callers' namespaces, and encoders even with the same RETAIL_COLLECTION."""
    key = sha256(f"{CORPUS_ID}:{VERSION}:{corpus_sha}:{embedding_identity}:{namespace}".encode())
    return f"rr-knowledge-v2-{key[:28]}"
