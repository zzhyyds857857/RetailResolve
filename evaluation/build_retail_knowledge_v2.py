"""Build the public RetailResolve V2 corpus from pinned upstream assets."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from evaluation.prepare_assets import ASSETS, REVISION
from mcp_tools.retail_knowledge_v2 import (
    ASSET_DIR, CORPUS_ID, EARBUDS_ID, FORMAT, PAIRING_ISSUE, VERSION, sha256, validate_rows,
)


def json_bytes(value: object, *, pretty: bool = False) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2 if pretty else None) + "\n").encode("utf-8")


def upstream_ref(name: str, locator: str) -> dict:
    path, digest = ASSETS[name]
    return {"source_id": "tau2-retail", "path": path, "locator": locator,
            "commit": REVISION, "sha256": digest, "license": "MIT"}


def project_ref(path: str, locator: str) -> dict:
    return {"source_id": "retailresolve", "path": path, "locator": locator, "license": "MIT"}


def common(key: str, title: str, content: str, scope: str, source_kind: str, refs: list[dict]) -> dict:
    return {
        "evidence_id": f"RRV2.{key}", "doc_id": f"{CORPUS_ID}:{key}",
        "title": title, "content": content, "language": "zh", "scope": scope,
        "category": scope, "source_kind": source_kind, "source_refs": refs,
        "policy_commit": REVISION, "policy_release": VERSION,
    }


def build(upstream: Path, entries_data: bytes) -> dict[str, bytes]:
    assets = {}
    for name in ("policy.md", "db.json", "LICENSE"):
        data = (upstream / name).read_bytes()
        if sha256(data) != ASSETS[name][1]:
            raise ValueError(f"τ² 固定资产哈希不一致: {name}")
        assets[name] = data
    policy = assets["policy.md"].decode("utf-8").splitlines()
    headings = {line.lstrip("# "): index for index, line in enumerate(policy, 1) if line.startswith("#")}
    products = json.loads(assets["db.json"])["products"]
    entries = json.loads(entries_data)
    rows = []
    for key, title, content, heading, implementation in entries["rules"]:
        index = headings[heading]
        refs = [upstream_ref("policy.md", f"{heading} (L{index})")]
        refs.extend(project_ref(path, key) for path in implementation)
        rows.append(common(key, title, content, "retail_policy",
                           "upstream_paraphrase" if key.startswith("POL.") else "project_authored_faq", refs))
    for product_id, title in entries["products"]:
        product = products[product_id]
        if product["product_id"] != product_id:
            raise ValueError(f"商品目录 ID 不一致: {product_id}")
        # Only static catalog schema fields. No order, user, payment, stock, prices, or variant records.
        name = product["name"]
        option_keys = sorted({key for variant in product["variants"].values() for key in variant["options"]})
        fields = "、".join(option_keys)
        refs = [upstream_ref("db.json", f"$.products[{product_id}] (name, product_id, variant option names)"),
                upstream_ref("policy.md", f"Product (L{headings['Product']})")]
        text = f"{title}的沙箱商品名称为 {name}，商品 ID 为 {product_id}。"
        if fields:
            text += f"目录的规格维度包括 {fields}。"
        text += "具体条目选项、价格和可用性由商品 MCP 工具查询。"
        rows.append(common(f"CAT.{product_id}", f"{title} / {name}", text, "public_catalog",
                           "upstream_catalog_projection", refs))
    for key, title, content, step in entries["support"]:
        refs = [project_ref("knowledge/retail_v2/entries.json", key),
                project_ref("agents/retail_support.py", "SUPPORT_PRODUCT_ID, SUPPORT_ISSUE, SUPPORT_STEP_IDS"),
                upstream_ref("db.json", f"$.products[{EARBUDS_ID}] (name, product_id)")]
        row = common(key, title, content, "earbuds_pairing", "project_authored_sandbox", refs)
        row.update(product_id=EARBUDS_ID, issue=PAIRING_ISSUE, support_version=VERSION, step_id=step)
        rows.append(row)
    validate_rows(rows)
    corpus = b"".join(json_bytes(row) for row in rows)
    outputs = {"knowledge.jsonl": corpus, "TAU2-LICENSE.txt": assets["LICENSE"]}
    manifest = {
        "format": FORMAT, "corpus_id": CORPUS_ID, "version": VERSION,
        "segment_count": len(rows), "evidence_ids": [row["evidence_id"] for row in rows],
        "scope_counts": dict(Counter(row["scope"] for row in rows)),
        "files": {name: sha256(data) for name, data in {**outputs, "entries.json": entries_data}.items()},
        "sources": {"tau2-retail": {
            "repository": "https://github.com/sierra-research/tau2-bench", "commit": REVISION,
            "license": "MIT", "license_notice_path": "TAU2-LICENSE.txt",
            "assets": {name: upstream_ref(name, "whole file") for name in assets},
        }, "retailresolve": {"license": "MIT", "entries": "entries.json", "provenance": "README.md"}},
    }
    return {**outputs, "manifest.json": json_bytes(manifest, pretty=True)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="Compare committed bytes without rewriting files")
    args = parser.parse_args()
    outputs = build(args.assets, (ASSET_DIR / "entries.json").read_bytes())
    for name, data in outputs.items():
        target = ASSET_DIR / name
        if args.check:
            if target.read_bytes() != data:
                raise SystemExit(f"Rebuild differs: {name}")
        else:
            target.write_bytes(data)
        print(f"{sha256(data)}  {name}")


if __name__ == "__main__":
    main()
