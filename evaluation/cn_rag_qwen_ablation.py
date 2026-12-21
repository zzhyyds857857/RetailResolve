"""Zero-API-cost 4-way controlled RAG/Reranker ablation over RR-CN-K2 (192 rows).

Compares four retrieval pipelines on the frozen 72-query Chinese benchmark
(`evaluation/cn_rag_eval/queries.jsonl`) using REAL local
`Qwen3-Embedding-0.6B` and `Qwen3-Reranker-0.6B` models (zero LLM API cost):

  1. bm25_only:          Model coarse scope (32 candidates) + BM25 lexical ranking.
  2. dense_only:         Model coarse scope (32 candidates) + Qwen3-Embedding-0.6B cosine ranking.
  3. hybrid_rrf:         Model coarse scope (32 candidates) + BM25 + Qwen3-Embedding RRF fusion.
  4. hybrid_reranker:    Model coarse scope (32 candidates) + Hybrid RRF (top-16) +
                         Qwen3-Reranker-0.6B cross-encoder reranking (with optional
                         calibrated relevance threshold for known-model OOS rejection).

Reports Recall@1/@3/@5, MRR@5, NDCG@5 (both primary gold_id and acceptable_ids),
bucket breakdowns (colloquial_paraphrase / exact_term / sibling_distractor),
negative rejection rates (unlisted/ambiguous model scope & known-model OOS),
cross-model leakage rate, and per-query latency (ms).
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any

from mcp_tools.hybrid_retrieval import BM25Index, CANDIDATE_K, reciprocal_rank_fusion, tokenize
from mcp_tools.model_knowledge import CORPUS_ID, MODELS, ROWS, applicable_rows, detect_single_model

BENCHMARK_DIR = Path(__file__).resolve().parent / "cn_rag_eval"
QUERIES_PATH = BENCHMARK_DIR / "queries.jsonl"
MANIFEST_PATH = BENCHMARK_DIR / "manifest.json"
ZERO_OVERLAP_QUERIES_PATH = BENCHMARK_DIR / "queries_zero_overlap.jsonl"
ZERO_OVERLAP_MANIFEST_PATH = BENCHMARK_DIR / "manifest_zero_overlap.json"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_cn_rag_benchmark(
    queries_path: Path = QUERIES_PATH,
    manifest_path: Path = MANIFEST_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_queries = queries_path.read_bytes()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    file_entry = manifest["files"].get(queries_path.name) or next(iter(manifest["files"].values()))
    expected_sha = file_entry["sha256"]
    actual_sha = _sha256_bytes(raw_queries)
    if actual_sha != expected_sha:
        raise ValueError(f"CN-RAG benchmark hash mismatch: {actual_sha} != {expected_sha}")
    queries = [json.loads(line) for line in raw_queries.decode("utf-8").splitlines() if line.strip()]
    if len(queries) != manifest["query_count"]:
        raise ValueError(f"CN-RAG query count mismatch: {len(queries)} != {manifest['query_count']}")
    return queries, manifest


def compute_lexical_overlap_summary(
    queries: list[dict[str, Any]],
    rows: list[dict[str, Any]] = ROWS,
) -> dict[str, Any]:
    """Measure non-model Chinese bigram/token overlap between positive queries and gold docs."""
    row_by_id = {r["evidence_id"]: r for r in rows}
    positives = [q for q in queries if q.get("gold_ids")]
    ts_rates: list[float] = []
    full_rates: list[float] = []
    zero_ts_count = 0
    zero_full_count = 0
    for q in positives:
        gold = row_by_id[q["gold_ids"][0]]
        model_toks = set(tokenize(q["model"]))
        q_toks = set(tokenize(q["query"])) - model_toks
        m = re.search(r"【口语症状】([^【]+)", gold["content"])
        sym = m.group(1) if m else ""
        ts_toks = (set(tokenize(gold["title"])) | set(tokenize(sym))) - model_toks
        full_toks = (set(tokenize(gold["title"])) | set(tokenize(gold["content"]))) - model_toks
        ts_rate = len(q_toks & ts_toks) / max(len(q_toks), 1)
        full_rate = len(q_toks & full_toks) / max(len(q_toks), 1)
        ts_rates.append(ts_rate)
        full_rates.append(full_rate)
        if ts_rate == 0.0:
            zero_ts_count += 1
        if full_rate == 0.0:
            zero_full_count += 1
    n = max(len(positives), 1)
    return {
        "positive_count": len(positives),
        "avg_title_symptom_bigram_overlap": round(sum(ts_rates) / n, 4),
        "max_title_symptom_bigram_overlap": round(max(ts_rates), 4) if ts_rates else 0.0,
        "zero_title_symptom_overlap_count": zero_ts_count,
        "avg_full_doc_bigram_overlap": round(sum(full_rates) / n, 4),
        "max_full_doc_bigram_overlap": round(max(full_rates), 4) if full_rates else 0.0,
        "zero_full_doc_overlap_count": zero_full_count,
    }


def _ndcg_at_k(ranked_ids: list[str], gold: set[str], acceptable: set[str], k: int) -> float:
    """Graded NDCG@k: primary gold_id gets gain=2, other acceptable_ids get gain=1."""
    gains = []
    for eid in ranked_ids[:k]:
        if eid in gold:
            gains.append(2.0)
        elif eid in acceptable:
            gains.append(1.0)
        else:
            gains.append(0.0)
    dcg = sum((2.0**g - 1.0) / math.log2(rank + 1) for rank, g in enumerate(gains, start=1))
    ideal_gains = sorted(
        [2.0] * len(gold) + [1.0] * len(acceptable - gold),
        reverse=True,
    )[:k]
    idcg = sum((2.0**g - 1.0) / math.log2(rank + 1) for rank, g in enumerate(ideal_gains, start=1))
    return dcg / idcg if idcg > 0 else 0.0


def _score_predictions(
    queries: list[dict[str, Any]],
    predictions: dict[str, list[dict[str, Any]]],
    latencies_ms: dict[str, float],
    *,
    rerank_threshold: float | None = None,
) -> dict[str, Any]:
    positives = [q for q in queries if q["gold_ids"]]
    neg_scope = [q for q in queries if q["bucket"] == "negative_model_scope"]
    neg_oos = [q for q in queries if q["bucket"] == "negative_known_model_oos"]

    def _apply_threshold(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if rerank_threshold is None:
            return rows
        return [r for r in rows if float(r.get("rerank_score", 1.0)) >= rerank_threshold]

    def _agg(subset: list[dict[str, Any]]) -> dict[str, float]:
        if not subset:
            return {}
        r1 = r3 = r5 = r1_acc = r3_acc = mrr5 = mrr5_acc = ndcg5 = 0.0
        leaks = 0
        for q in subset:
            rows = _apply_threshold(predictions[q["id"]])
            ids = [r["evidence_id"] for r in rows]
            gold = set(q["gold_ids"])
            acc = set(q["acceptable_ids"])
            r1 += float(bool(gold & set(ids[:1])))
            r3 += float(bool(gold & set(ids[:3])))
            r5 += float(bool(gold & set(ids[:5])))
            r1_acc += float(bool(acc & set(ids[:1])))
            r3_acc += float(bool(acc & set(ids[:3])))
            rr = next((1.0 / i for i, eid in enumerate(ids[:5], start=1) if eid in gold), 0.0)
            rr_acc = next((1.0 / i for i, eid in enumerate(ids[:5], start=1) if eid in acc), 0.0)
            mrr5 += rr
            mrr5_acc += rr_acc
            ndcg5 += _ndcg_at_k(ids, gold, acc, 5)
            if any(r["model"] != q["model"] for r in rows[:5]):
                leaks += 1
        n = len(subset)
        return {
            "count": n,
            "recall_at_1": round(r1 / n, 4),
            "recall_at_3": round(r3 / n, 4),
            "recall_at_5": round(r5 / n, 4),
            "acceptable_recall_at_1": round(r1_acc / n, 4),
            "acceptable_recall_at_3": round(r3_acc / n, 4),
            "mrr_at_5": round(mrr5 / n, 4),
            "acceptable_mrr_at_5": round(mrr5_acc / n, 4),
            "ndcg_at_5": round(ndcg5 / n, 4),
            "cross_model_leakage_rate": round(leaks / n, 4),
        }

    by_bucket: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for q in positives:
        by_bucket[q["bucket"]].append(q)

    scope_rejected = sum(1 for q in neg_scope if not _apply_threshold(predictions[q["id"]]))
    oos_rejected = sum(1 for q in neg_oos if not _apply_threshold(predictions[q["id"]]))
    total_neg = len(neg_scope) + len(neg_oos)
    all_lat = [latencies_ms[q["id"]] for q in positives]

    return {
        "overall_positive": _agg(positives),
        "by_bucket": {bucket: _agg(rows) for bucket, rows in sorted(by_bucket.items())},
        "negatives": {
            "model_scope_total": len(neg_scope),
            "model_scope_rejected": scope_rejected,
            "model_scope_rejection_rate": round(scope_rejected / max(len(neg_scope), 1), 4),
            "known_model_oos_total": len(neg_oos),
            "known_model_oos_rejected": oos_rejected,
            "known_model_oos_rejection_rate": round(oos_rejected / max(len(neg_oos), 1), 4),
            "combined_rejection_rate": round((scope_rejected + oos_rejected) / max(total_neg, 1), 4),
        },
        "latency_ms": {
            "avg_positive": round(sum(all_lat) / max(len(all_lat), 1), 2),
            "p50_positive": round(sorted(all_lat)[len(all_lat) // 2], 2) if all_lat else 0.0,
            "max_positive": round(max(all_lat), 2) if all_lat else 0.0,
        },
    }


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def run_qwen_ablation(
    *,
    qwen_python: Path,
    model_dir: Path,
    rerank_top_n: int = 16,
    rerank_threshold: float | None = None,
    top_k: int = 5,
    mode_filter: str | None = None,
    queries_path: Path = QUERIES_PATH,
    manifest_path: Path = MANIFEST_PATH,
) -> dict[str, Any]:
    """Run all 4 retrieval modes using real local Qwen3-Embedding-0.6B & Qwen3-Reranker-0.6B."""
    from mcp_tools.qwen_embedding import QwenEmbeddingFunction
    from mcp_tools.qwen_reranker import QwenReranker

    queries, manifest = load_cn_rag_benchmark(queries_path, manifest_path)
    overlap_summary = compute_lexical_overlap_summary(queries, ROWS)
    bm25 = BM25Index(ROWS)
    row_by_id = {r["evidence_id"]: r for r in ROWS}

    embed_path = model_dir / "qwen3-embedding-0.6b"
    rerank_path = model_dir / "qwen3-reranker-0.6b"

    encoder = QwenEmbeddingFunction(python=qwen_python, model_path=embed_path, timeout=300)
    reranker = QwenReranker(python=qwen_python, model_path=rerank_path, timeout=300)

    try:
        # 1. Pre-encode all 192 corpus passages once (just as Chroma indexes documents upfront)
        t_idx = time.perf_counter()
        passages = [f"{r['title']}\n{r['content']}" for r in ROWS]
        doc_vectors_raw = encoder._encode(passages, is_query=False)
        doc_vectors = {r["evidence_id"]: vec for r, vec in zip(ROWS, doc_vectors_raw)}
        index_ms = round((time.perf_counter() - t_idx) * 1000, 1)

        # Warm up reranker so startup overhead does not skew per-query latency
        reranker.score("模型预热", [{"title": "预热", "content": "预热文档"}])

        # 2. Pre-encode each query once and measure real per-query dense encode latency
        query_vectors: dict[str, list[float]] = {}
        query_embed_ms: dict[str, float] = {}
        for q in queries:
            t0 = time.perf_counter()
            query_vectors[q["id"]] = encoder.encode_query(q["query"])[0]
            query_embed_ms[q["id"]] = (time.perf_counter() - t0) * 1000

        modes = ["bm25_only", "dense_only", "hybrid_rrf", "hybrid_reranker"]
        if mode_filter:
            modes = [m for m in modes if m == mode_filter]

        preds: dict[str, dict[str, list[dict[str, Any]]]] = {m: {} for m in modes}
        lats: dict[str, dict[str, float]] = {m: {} for m in modes}
        rerank_score_log: dict[str, dict[str, Any]] = {}

        for q in queries:
            qid = q["id"]
            text = q["query"]
            scoped = applicable_rows(text)
            allowed = {r["evidence_id"] for r in scoped}

            if not allowed:
                for m in modes:
                    preds[m][qid] = []
                    lats[m][qid] = 0.05
                continue

            # BM25 channel
            t_b = time.perf_counter()
            bm25_hits = bm25.search(text, top_k=max(CANDIDATE_K, len(allowed)), allowed=allowed)
            bm25_ms = (time.perf_counter() - t_b) * 1000

            # Dense channel (cosine similarity on L2-normalized Qwen3-Embedding-0.6B vectors)
            t_d = time.perf_counter()
            qvec = query_vectors[qid]
            dense_scored = sorted(
                ((eid, _dot(qvec, doc_vectors[eid])) for eid in sorted(allowed)),
                key=lambda pair: (-pair[1], pair[0]),
            )
            dense_hits = [
                {**row_by_id[eid], "score": round(score, 6), "dense_score": round(score, 6), "retrieval_mode": "dense"}
                for eid, score in dense_scored
            ]
            dense_ms = query_embed_ms[qid] + (time.perf_counter() - t_d) * 1000

            # Hybrid RRF channel
            t_h = time.perf_counter()
            hybrid_hits = reciprocal_rank_fusion(dense_hits, bm25_hits, top_k=len(allowed))
            hybrid_ms = bm25_ms + dense_ms + (time.perf_counter() - t_h) * 1000

            if "bm25_only" in preds:
                preds["bm25_only"][qid] = bm25_hits[:top_k]
                lats["bm25_only"][qid] = bm25_ms
            if "dense_only" in preds:
                preds["dense_only"][qid] = dense_hits[:top_k]
                lats["dense_only"][qid] = dense_ms
            if "hybrid_rrf" in preds:
                preds["hybrid_rrf"][qid] = hybrid_hits[:top_k]
                lats["hybrid_rrf"][qid] = hybrid_ms

            if "hybrid_reranker" in preds:
                pool = hybrid_hits[: min(rerank_top_n, len(hybrid_hits))]
                t_r = time.perf_counter()
                scores = reranker.score(text, pool)
                rerank_ms = (time.perf_counter() - t_r) * 1000
                order = sorted(range(len(pool)), key=lambda i: (-scores[i], i))
                reranked = [dict(pool[i], rerank_score=round(scores[i], 6)) for i in order[:top_k]]
                preds["hybrid_reranker"][qid] = reranked
                lats["hybrid_reranker"][qid] = hybrid_ms + rerank_ms
                rerank_score_log[qid] = {
                    "bucket": q["bucket"],
                    "gold_ids": q["gold_ids"],
                    "top1_id": reranked[0]["evidence_id"] if reranked else None,
                    "top1_score": reranked[0]["rerank_score"] if reranked else None,
                    "top3_scores": [r["rerank_score"] for r in reranked[:3]],
                    "gold_hit_top1": bool(reranked and reranked[0]["evidence_id"] in set(q["gold_ids"])),
                }

        results = {
            mode: _score_predictions(queries, preds[mode], lats[mode])
            for mode in modes
        }

        # Honest threshold sweep on Hybrid + Reranker to inspect known-model OOS rejection vs positive recall
        threshold_sweep = {}
        if "hybrid_reranker" in preds:
            sweep_values = [0.10, 0.20, 0.30, 0.40, 0.50]
            if rerank_threshold is not None and rerank_threshold not in sweep_values:
                sweep_values.append(rerank_threshold)
            for thr in sorted(sweep_values):
                scored = _score_predictions(
                    queries, preds["hybrid_reranker"], lats["hybrid_reranker"], rerank_threshold=thr
                )
                threshold_sweep[f"{thr:.2f}"] = {
                    "positive_recall_at_1": scored["overall_positive"]["recall_at_1"],
                    "positive_recall_at_3": scored["overall_positive"]["recall_at_3"],
                    "positive_mrr_at_5": scored["overall_positive"]["mrr_at_5"],
                    "known_model_oos_rejection_rate": scored["negatives"]["known_model_oos_rejection_rate"],
                    "combined_rejection_rate": scored["negatives"]["combined_rejection_rate"],
                }

        # Error analysis snippets (where hybrid_reranker beats single-channel or fails)
        deltas = []
        if set(modes) == {"bm25_only", "dense_only", "hybrid_rrf", "hybrid_reranker"}:
            for q in queries:
                if not q["gold_ids"]:
                    continue
                qid = q["id"]
                gold = set(q["gold_ids"])
                top1s = {m: (preds[m][qid][0]["evidence_id"] if preds[m][qid] else None) for m in modes}
                hits = {m: (top1s[m] in gold) for m in modes}
                if len(set(hits.values())) > 1 or not hits["hybrid_reranker"]:
                    deltas.append({
                        "id": qid,
                        "bucket": q["bucket"],
                        "query": q["query"],
                        "gold": q["gold_ids"],
                        "top1": top1s,
                        "top1_hit": hits,
                    })

        file_entry = manifest["files"].get(queries_path.name) or next(iter(manifest["files"].values()))
        return {
            "benchmark_id": manifest["benchmark_id"],
            "benchmark_sha256": file_entry["sha256"],
            "corpus_id": CORPUS_ID,
            "corpus_rows": len(ROWS),
            "models": list(MODELS),
            "candidates_per_model": len(ROWS) // len(MODELS),
            "rerank_top_n": rerank_top_n,
            "index_encode_ms": index_ms,
            "embedding_model": "Qwen/Qwen3-Embedding-0.6B",
            "reranker_model": "Qwen/Qwen3-Reranker-0.6B",
            "api_cost_cny": 0.0,
            "lexical_overlap_summary": overlap_summary,
            "results_raw_ranking": results,
            "reranker_threshold_sweep": threshold_sweep,
            "rerank_score_distribution": rerank_score_log,
            "per_query_deltas": deltas,
        }
    finally:
        encoder.close()
        reranker.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 0-cost 4-way local Qwen RAG ablation over RR-CN-K2.")
    parser.add_argument("--qwen-python", default=os.getenv("RETAIL_QWEN_PYTHON", "/opt/qwen-env/bin/python"))
    parser.add_argument("--model-dir", default=os.getenv("RETAIL_QWEN_MODEL_DIR", "/models/qwen"))
    parser.add_argument("--rerank-top-n", type=int, default=16)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--queries", default=str(QUERIES_PATH))
    parser.add_argument("--manifest", default=str(MANIFEST_PATH))
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    report = run_qwen_ablation(
        qwen_python=Path(args.qwen_python),
        model_dir=Path(args.model_dir),
        rerank_top_n=args.rerank_top_n,
        top_k=args.top_k,
        queries_path=Path(args.queries),
        manifest_path=Path(args.manifest),
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
