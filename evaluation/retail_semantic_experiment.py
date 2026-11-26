"""Train, calibrate and independently evaluate the pinned six-class semantic head."""
from __future__ import annotations

import argparse
from collections import Counter
from importlib import metadata
from itertools import product
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import time

import numpy as np

from core.retail_semantic_router import MESSAGE_FORMAT_VERSION, QUICK_LABELS, RetailSemanticRouter, format_input
from evaluation.build_semantic_routing import ASSETS, LABELS, STATES, json_bytes, load_split, sha256
from mcp_tools.qwen_embedding import IDENTITY, REVISION, QwenEmbeddingFunction

VERSION = "retail-semantic-zh-linear@1.0.0"
SEED = 422026
RIDGE = 0.075
GRID = (
    (0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95),
    (0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.60),
    (0.82, 0.84, 0.86, 0.88, 0.90, 0.92, 0.94, 0.96),
)
MIN_CALIBRATION_ACCEPTED = 12
MIN_HOLDOUT_ACCEPTED = 12


def write(out, name, value):
    with (out / name).open("xb") as destination:
        destination.write(json_bytes(value, indent=2))


def make_encoder(args):
    return QwenEmbeddingFunction(python=args.qwen_python, model_path=args.model_dir, timeout=90)


def encode(encoder, rows, batch=12):
    texts = [format_input(row["text"], format_version=MESSAGE_FORMAT_VERSION) for row in rows]
    encoded = np.concatenate([encoder(texts[i:i + batch]) for i in range(0, len(texts), batch)]).astype(np.float64)
    if encoded.shape != (len(rows), 1024) or not np.isfinite(encoded).all():
        raise ValueError("Unexpected Qwen document vectors")
    if not np.allclose(np.linalg.norm(encoded, axis=1), 1, atol=1e-4):
        raise ValueError("Document vectors are not L2 normalized")
    return encoded


def fit(x, rows):
    # Deterministic dual ridge regression with an unregularized intercept.
    rng = np.random.default_rng(SEED)
    order = rng.permutation(len(rows))
    y = np.eye(len(LABELS))[[LABELS.index(row["label"]) for row in rows]]
    x_mean, y_mean = x.mean(axis=0), y.mean(axis=0)
    centered = (x - x_mean)[order]
    target = (y - y_mean)[order]
    gram = centered @ centered.T + RIDGE * np.eye(len(rows))
    weights = centered.T @ np.linalg.solve(gram, target)
    bias = y_mean - x_mean @ weights

    # One actual training vector per scenario, chosen as its cosine medoid.
    medoids = []
    for scenario in dict.fromkeys(row["scenario"] for row in rows):
        indices = [i for i, row in enumerate(rows) if row["scenario"] == scenario]
        scores = (x[indices] @ x[indices].T).mean(axis=1)
        medoids.append(indices[int(np.argmax(scores))])
    return weights.round(9), bias.round(9), medoids


def ranked(x, weights, bias, vectors, ref_labels, rows):
    logits = x @ weights + bias
    order = np.argsort(logits, axis=1)
    similarity = x @ vectors.T
    known = np.asarray(ref_labels)
    results = []
    for row, scores, indices, comparisons in zip(rows, logits, order, similarity, strict=True):
        top, runner = indices[-1], indices[-2]
        label = LABELS[top]
        results.append({**row, "predicted_intent": label, "score": float(scores[top]),
                        "margin": float(scores[top] - scores[runner]),
                        "similarity": float(np.max(comparisons[known == label]))})
    return results


def decide(rows):
    possibilities = []
    for score, margin, similarity in product(*GRID):
        accepted = [row for row in rows if row["predicted_intent"] in QUICK_LABELS and
                    row["score"] >= score and row["margin"] >= margin and row["similarity"] >= similarity]
        wrong = sum(row["predicted_intent"] != row["label"] for row in accepted)
        labels = sorted({row["predicted_intent"] for row in accepted})
        possibilities.append({
            "thresholds": [score, margin, similarity], "accepted": len(accepted), "errors": wrong,
            "labels": labels,
        })
    admitted = [row for row in possibilities if row["errors"] == 0 and
                row["accepted"] >= MIN_CALIBRATION_ACCEPTED and len(row["labels"]) >= 2]
    chosen = max(admitted, key=lambda row: (row["accepted"], row["thresholds"])) if admitted else {
        "thresholds": [2.0, 2.0, 1.0], "accepted": 0, "errors": 0, "labels": [],
    }
    return chosen, possibilities, bool(admitted)


def train(args):
    dataset, rows = load_split("train")
    _, cal = load_split("calibration")
    encoder = make_encoder(args)
    try:
        x = encode(encoder, rows)
        c = encode(encoder, cal)
    finally:
        encoder.close()
    weights, bias, medoids = fit(x, rows)
    refs = x[medoids].round(8)
    ref_labels = [rows[i]["label"] for i in medoids]
    predictions = ranked(c, weights, bias, refs, ref_labels, cal)
    chosen, grid, passed = decide(predictions)
    score_threshold, margin_threshold, similarity_threshold = chosen["thresholds"]
    model = {
        "version": VERSION, "format_version": MESSAGE_FORMAT_VERSION, "encoder_identity": IDENTITY,
        "labels": list(LABELS), "accepted_labels": sorted(QUICK_LABELS) if passed else [],
        "weights": weights.tolist(), "bias": bias.tolist(), "reference_vectors": refs.tolist(),
        "reference_labels": ref_labels, "score_threshold": score_threshold,
        "margin_threshold": margin_threshold, "similarity_threshold": similarity_threshold,
    }
    worker_versions = subprocess.check_output([
        str(args.qwen_python), "-B", "-c",
        "import json, sys; from importlib.metadata import version; "
        "print(json.dumps({'python':sys.version.split()[0], 'torch':version('torch'), "
        "'numpy':version('numpy'), 'transformers':version('transformers')}))",
    ], text=True)
    args.out.mkdir()
    content = json_bytes(model)
    with (args.out / "model.json").open("xb") as destination:
        destination.write(content)
    write(args.out, "manifest.json", {
        "artifact": VERSION, "model_file": "model.json", "model_sha256": sha256(content),
        "format_version": MESSAGE_FORMAT_VERSION, "encoder": "Qwen/Qwen3-Embedding-0.6B",
        "encoder_revision": REVISION, "encoder_identity": IDENTITY, "encoder_path": "document",
        "classifier": {"seed": SEED, "algorithm": "centered dual ridge, one-hot targets", "ridge": RIDGE,
                       "input_dimension": 1024, "outputs": len(LABELS), "dtype": "float64",
                       "float_decimals_weights_and_bias": 9, "float_decimals_references": 8},
        "classifier_numpy": metadata.version("numpy"), "classifier_python": platform.python_version(),
        "worker_versions": json.loads(worker_versions),
        "dataset_manifest_sha256": sha256((ASSETS / "data" / "manifest.json").read_bytes()),
        "dataset_splits": dataset["splits"],
        "reference_source": {"selection": "one cosine medoid per training scenario",
                             "train_ids": [rows[i]["id"] for i in medoids]},
        "calibration": {"chosen": chosen, "gate_passed": passed, "grid": GRID,
                        "min_accepted": MIN_CALIBRATION_ACCEPTED, "min_labels": 2, "max_errors": 0,
                        "accepted_labels": model["accepted_labels"]},
    })
    write(args.out, "calibration.json", {"predictions": predictions, "grid": grid, "chosen": chosen,
                                         "gate_passed": passed, "score_is_probability": False})
    print("calibration", chosen, "gate_passed", passed, "model_sha256", sha256(content), flush=True)


def quantiles(values):
    if not values:
        return None
    ordered = sorted(values)
    return {"count": len(ordered), "p50_ms": statistics.median(ordered),
            "p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1]}


def summarize(rows):
    confusion = {label: dict.fromkeys(LABELS, 0) for label in LABELS}
    for row in rows:
        confusion[row["label"]][row["predicted_intent"]] += 1
    accepted = [row for row in rows if row["path"] == "local"]
    correct = sum(row["predicted_intent"] == row["label"] for row in accepted)
    per_label = {}
    f1s = []
    for label in LABELS:
        population = sum(confusion[label].values())
        predicted = sum(confusion[actual][label] for actual in LABELS)
        f1s.append(2 * confusion[label][label] / (population + predicted) if population + predicted else 0)
        local = [row for row in accepted if row["label"] == label]
        per_label[label] = {"support": population, "accepted": len(local), "rejected": population - len(local),
                            "accepted_correct": sum(row["predicted_intent"] == label for row in local)}
    return {
        "n": len(rows), "confusion": confusion, "per_label": per_label,
        "accuracy": sum(confusion[label][label] for label in LABELS) / len(rows), "macro_f1": statistics.mean(f1s),
        "coverage": len(accepted) / len(rows), "accepted": len(accepted), "accepted_correct": correct,
        "accepted_accuracy": correct / len(accepted) if accepted else None,
        "selective_error_rate": 1 - correct / len(accepted) if accepted else None,
        "reasons": dict(Counter(row["reason"] for row in rows)),
        "accepted_errors": [row["id"] for row in accepted if row["label"] != row["predicted_intent"]],
        "classification_errors": [row["id"] for row in rows if row["label"] != row["predicted_intent"]],
    }


def process_memory(encoder):
    if encoder._process is None:
        return {}
    proc = Path("/proc") / str(encoder._process.pid)
    if not proc.is_dir():
        return {}
    return {key: int(line.split()[1]) / 1024 for name, keys in [
            ("status", ("VmHWM", "VmRSS")), ("smaps_rollup", ("Pss",))]
            for key in keys for line in (proc / name).read_text().splitlines() if line.startswith(key + ":")}


def test(args):
    manifest = json.loads((args.artifact / "manifest.json").read_bytes())
    model_path = args.artifact / manifest["model_file"]
    model_sha = sha256(model_path.read_bytes())
    if manifest["artifact"] != VERSION or model_sha != manifest["model_sha256"]:
        raise ValueError("Candidate artifact fingerprint mismatch")
    if sha256((ASSETS / "data" / "manifest.json").read_bytes()) != manifest["dataset_manifest_sha256"]:
        raise ValueError("Candidate dataset fingerprint mismatch")
    _, holdout = load_split("test")
    _, safety = load_split("safety")
    encoder = make_encoder(args)
    router = RetailSemanticRouter(model_path, encoder=encoder)
    try:
        now = time.perf_counter()
        cold = router.classify("启动后核对编码路径")
        startup_ms = (time.perf_counter() - now) * 1000
        if "predicted_intent" not in cold:
            raise RuntimeError(f"Real Qwen cold probe failed: {cold}")
        rows = [{**row, **router.classify(row["text"], state=STATES.get(row.get("state"), {}))}
                for row in holdout + safety]
        if any("predicted_intent" not in row for row in rows):
            raise RuntimeError("At least one real encoder call failed")
        timings = {key: quantiles([row[key] for row in rows]) for key in ("encoding_ms", "head_ms", "total_ms")}
        memory = process_memory(encoder)
    finally:
        router.close()
    main, boundaries = rows[:len(holdout)], rows[len(holdout):]
    metrics = summarize(main)
    safety_metrics = summarize(boundaries)
    violations = [row["id"] for row in boundaries if row["expected_path"] == "llm" and row["path"] == "local"]
    gate = (manifest["calibration"]["gate_passed"] and metrics["accepted"] >= MIN_HOLDOUT_ACCEPTED and
            not metrics["accepted_errors"] and not violations)
    args.out.mkdir()
    write(args.out, "independent.json", {
        "model_sha256": model_sha, "dataset_splits": manifest["dataset_splits"], "metrics": metrics,
        "safety_classifier_metrics": safety_metrics, "safety_nonrule_accepted_violations": violations,
        "safety_rule_cases_exercised_in_agent": [row["id"] for row in boundaries if row["expected_path"] == "rule"],
        "offline_fast_path_gate_passed": gate, "worker_memory_mib": memory,
        "cold_first_classification_ms": startup_ms, "cold_classification": cold,
        "warm_timings": timings, "holdout": main, "safety": boundaries,
    })
    print("holdout", metrics, "safety_violations", violations, "offline_gate", gate, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("train", "test"))
    parser.add_argument("--qwen-python", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True, help="Fixed embedding snapshot directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, help="Training output directory, required for test")
    args = parser.parse_args()
    if args.phase == "test" and args.artifact is None:
        parser.error("test requires --artifact")
    if args.out.exists():
        parser.error("--out must be a new directory")
    {"train": train, "test": test}[args.phase](args)


if __name__ == "__main__":
    main()
