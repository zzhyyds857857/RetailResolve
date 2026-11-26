"""Materialize and verify the fixed in-repository Chinese semantic-routing corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "semantic_routing"
DATASET = "retail-semantic-zh-v1"
LABELS = ("order_status", "query", "refund", "greeting", "human_handoff", "other")
SPLITS = ("train", "calibration", "test", "safety")
STATES = {
    "idle": {},
    "pending": {"pending": True},
    "active": {"flow_status": "active"},
    "troubleshooting": {"stage": "troubleshooting"},
}


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def json_bytes(value, *, indent=None):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent) + "\n").encode()


def frozen_splits():
    splits = {name: [] for name in SPLITS}
    scenarios = set()
    texts = set()

    def add(split, label, scenario, text, **details):
        if split not in splits or label not in LABELS or not text or text in texts:
            raise ValueError(f"Invalid or duplicate row in {scenario}: {text}")
        texts.add(text)
        splits[split].append({
            "id": f"{split}-{len(splits[split]) + 1:03d}",
            "scenario": scenario, "label": label, "text": text, **details,
        })

    group = None
    for line in (ASSETS / "scenarios.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            split, label, scenario = line.split("|")
            if split not in SPLITS[:3] or scenario in scenarios:
                raise ValueError(f"Repeated or invalid group: {line}")
            scenarios.add(scenario)
            group = (split, label, scenario)
        else:
            if group is None:
                raise ValueError("Missing scenario group")
            add(*group, line)
    for line in (ASSETS / "safety.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        scenario, label, state, expected, text = line.split("|", 4)
        if scenario in scenarios or state not in STATES or expected not in {"rule", "llm"}:
            raise ValueError(f"Invalid safety group: {line}")
        scenarios.add(scenario)
        add("safety", label, scenario, text, state=state, expected_path=expected)

    for split, per_class in zip(SPLITS[:3], (30, 10, 15), strict=True):
        if any(sum(row["label"] == label for row in splits[split]) != per_class for label in LABELS):
            raise ValueError(f"Unexpected class support: {split}")
    if len(splits["safety"]) != 30:
        raise ValueError("Unexpected safety size")
    return splits


def bundle():
    splits = frozen_splits()
    files = {f"{name}.jsonl": b"".join(json_bytes(row) for row in rows) for name, rows in splits.items()}
    manifest = {
        "dataset": DATASET,
        "version": "1.0.0",
        "source": "project-authored synthetic Chinese; retail contract and public business rules",
        "license": "repository LICENSE",
        "label_order": list(LABELS),
        "split_unit": "scenario",
        "sources": {name: sha256((ASSETS / name).read_bytes()) for name in ("scenarios.txt", "safety.txt")},
        "splits": {
            name: {"file": f"{name}.jsonl", "count": len(rows),
                   "scenarios": len({row["scenario"] for row in rows}),
                   "sha256": sha256(files[f"{name}.jsonl"])}
            for name, rows in splits.items()
        },
    }
    return {**files, "manifest.json": json_bytes(manifest, indent=2)}


def load_split(name):
    root = ASSETS / "data"
    manifest = json.loads((root / "manifest.json").read_bytes())
    record = manifest["splits"][name]
    content = (root / record["file"]).read_bytes()
    if manifest["dataset"] != DATASET or sha256(content) != record["sha256"]:
        raise ValueError(f"Frozen split mismatch: {name}")
    rows = list(map(json.loads, content.splitlines()))
    if len(rows) != record["count"]:
        raise ValueError(f"Frozen split count mismatch: {name}")
    return manifest, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify byte-for-byte against the repository")
    args = parser.parse_args()
    out = ASSETS / "data"
    if not args.check:
        out.mkdir(exist_ok=True)
    for name, content in bundle().items():
        path = out / name
        if args.check:
            if path.read_bytes() != content:
                raise ValueError(f"Rebuild differs: {path}")
        else:
            path.write_bytes(content)
        print(sha256(content), name)


if __name__ == "__main__":
    main()
