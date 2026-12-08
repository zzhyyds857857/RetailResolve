"""Evaluate private, explicitly paired SDK request objects and Usage offline.

The input JSONL stays outside Git. Only aggregate results are written to stdout.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from core.token_estimator import ADAPTER, MODEL, CharacterEstimator, ModelTokenizerEstimator, input_characters, input_usage
from evaluation.retail_budget import request_input_upper_tokens


def pct(values, p):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * p) - 1)]


def split(task):
    return "test" if hashlib.sha256(task.encode()).digest()[0] % 4 == 0 else "calibration"


def usable_rows(path):
    duplicates, missing, invalid = set(), 0, 0
    rows = []
    with path.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            key = (row.get("batch"), row.get("session"), row.get("seq"))
            if (not isinstance(row.get("body"), dict) or row["body"].get("model") != MODEL
                    or not isinstance(row["body"].get("messages"), list)
                    or input_usage(row.get("usage")) is None or any(item is None for item in key)):
                invalid += 1
                continue
            if not row.get("task") or type(row.get("turn")) is not int:
                missing += 1
                continue
            if key in duplicates:
                raise ValueError("duplicate explicit request identity in private dataset")
            duplicates.add(key)
            rows.append(row)
    return rows, {"invalid": invalid, "missing_group_or_turn": missing}


def predictions(rows, tokenizer):
    sessions = defaultdict(list)
    for row in rows:
        sessions[row["batch"], row["session"]].append(row)
    for members in sessions.values():
        members.sort(key=lambda row: row["seq"])
        ratio, turn, seen_chars, seen_usage = None, None, 0, 0
        for row in members:
            if row["turn"] != turn:
                if seen_usage:
                    observed = seen_chars / seen_usage
                    ratio = observed if ratio is None else round((ratio + observed) / 2, 4)
                turn, seen_chars, seen_usage = row["turn"], 0, 0
            body = row["body"]
            actual = input_usage(row["usage"])
            first = CharacterEstimator().estimate(body)
            dynamic = CharacterEstimator(ratio or 3.0).estimate(body)
            start = perf_counter()
            bound = request_input_upper_tokens(body)
            bound_time = (perf_counter() - start) * 1000
            raw = tokenizer.estimate(body)
            if raw.fallback:
                raise ValueError("tokenizer fallback is invalid in the estimation benchmark")
            row["actual"] = actual
            row["prediction"] = [first.tokens, dynamic.tokens, bound, raw.tokens]
            row["ms"] = [first.elapsed_ms, dynamic.elapsed_ms, bound_time, raw.elapsed_ms]
            if row["stage"] in {"agent", "roles", "role"}:
                seen_chars += input_characters(body)
                seen_usage += actual


def metrics(rows, index, budget):
    actual = [row["actual"] for row in rows]
    est = [row["prediction"][index] for row in rows]
    errors = [pred - truth for pred, truth in zip(est, actual)]
    rel = [abs(err) / truth for err, truth in zip(errors, actual)]
    elapsed = [row["ms"][index] for row in rows]
    near = [(truth, pred) for truth, pred in zip(actual, est) if .8 * budget <= truth <= 1.2 * budget]
    return {
        "n": len(rows), "max_actual_input": max(actual),
        "max_raw_tokenizer": max(row["prediction"][3] for row in rows), "mae": round(mean(map(abs, errors)), 2),
        "median_absolute_error": median(map(abs, errors)),
        "mape_pct": round(100 * mean(rel), 3), "p95_absolute_relative_pct": round(100 * pct(rel, .95), 3),
        "underestimate_pct": round(100 * mean(err < 0 for err in errors), 3),
        "max_underestimate": max(0, -min(errors)),
        "overestimate_pct": round(100 * mean(err > 0 for err in errors), 3),
        "input_ratio": round(sum(est) / sum(actual), 4),
        "p50_ms": round(pct(elapsed, .5), 3), "p95_ms": round(pct(elapsed, .95), 3),
        "near_budget": {"n": len(near),
                        "unnecessary_pressure": sum(truth <= budget < pred for truth, pred in near),
                        "missed_pressure": sum(pred <= budget < truth for truth, pred in near)},
    }


def run(path, tokenizer_path, budget=32000):
    rows, exclusions = usable_rows(path)
    training = [row for row in rows if split(row["task"]) == "calibration"]
    test = [row for row in rows if split(row["task"]) == "test"]
    if not training or not test:
        raise ValueError("both disjoint groups require validated requests")
    predictions(rows, ModelTokenizerEstimator(tokenizer_path))
    ratios = [row["actual"] / row["prediction"][3] for row in training]
    factor, upper = median(ratios), pct(ratios, .99)
    for row in test:
        row["prediction"].append(math.ceil(factor * row["prediction"][3]))
        row["ms"].append(row["ms"][3])
    coverage = 100 * mean(math.ceil(upper * row["prediction"][3]) >= row["actual"] for row in test)
    results = {f"T{idx}": metrics(test, idx, budget) for idx in range(5)}
    t4 = results["T4"]
    t4["margin_coverage_pct"] = round(coverage, 3)
    passed = (t4["mape_pct"] <= 10 and t4["p95_absolute_relative_pct"] <= 20
              and coverage >= 99 and t4["mape_pct"] < results["T1"]["mape_pct"])

    dims = {
        "batch": lambda row: row["batch"],
        "stage": lambda row: row["stage"],
        "length": lambda row: "long" if row["actual"] >= budget else "shorter",
        "language": lambda row: row.get("language") or "unknown",
        "role": lambda row: row.get("role") or "unknown",
    }
    grouped = {}
    for dimension, label in dims.items():
        groups = defaultdict(list)
        for row in test:
            groups[label(row)].append(row)
        grouped[dimension] = {key: metrics(group, 4, budget) for key, group in sorted(groups.items())}
    return {
        "model": MODEL, "adapter": ADAPTER, "split": "task-sha256-byte0-mod4",
        "budget": budget, "training": len(training), "test": len(test),
        "training_tasks": len({r["task"] for r in training}), "test_tasks": len({r["task"] for r in test}),
        "excluded": exclusions, "factor": factor, "upper_factor": upper,
        "met_aggregate_error_targets": passed, "metrics": results, "groups": grouped,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("paired_jsonl", type=Path)
    cli.add_argument("tokenizer_json", type=Path)
    cli.add_argument("--budget", type=int, default=32000)
    args = cli.parse_args()
    print(json.dumps(run(args.paired_jsonl, args.tokenizer_json, args.budget), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
