"""Fast deterministic offline RAG ablation over RR-CN-K2 (192 rows, 72 frozen queries).

Runs without PyTorch/GPU inside the standard CI venv using BM25 + a deterministic
character-ngram dense proxy over the 192-row RR-CN-K2 corpus and the frozen
`CN-RAG-72` query benchmark (`evaluation/cn_rag_eval/queries.jsonl`).

Note: The dense channel here is a deterministic offline character-ngram proxy,
NOT Qwen3-Embedding-0.6B or Qwen3-Reranker-0.6B. Real 4-way local Qwen ablation
lives in `evaluation/cn_rag_qwen_ablation.py` with full empirical results in
`evaluation/CN_RAG_ABLATION_RESULTS.md`.
"""
from __future__ import annotations

from collections import Counter
import json
import math
import re
import unicodedata
from typing import Any

from evaluation.cn_rag_qwen_ablation import load_cn_rag_benchmark
from mcp_tools.hybrid_retrieval import BM25Index, CANDIDATE_K, reciprocal_rank_fusion
from mcp_tools.model_knowledge import CORPUS_ID, MODELS, ROWS, applicable_rows


def _ngram_vector(text: str) -> Counter[str]:
    norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()
    grams: Counter[str] = Counter()
    compact = norm.replace(" ", "")
    for n in (2, 3):
        for i in range(max(0, len(compact) - n + 1)):
            grams[compact[i : i + n]] += 1
    for token in re.findall(r"[a-z0-9]+", norm):
        grams[f"w:{token}"] += 2
    return grams


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(val * b[key] for key, val in a.items() if key in b)
    if dot <= 0:
        return 0.0
    na = math.sqrt(sum(val * val for val in a.values()))
    nb = math.sqrt(sum(val * val for val in b.values()))
    return dot / (na * nb) if na and nb else 0.0


class OfflineDenseProxyIndex:
    """Deterministic character-ngram cosine index used strictly for fast CI offline ablation."""

    def __init__(self, items: list[dict[str, Any]]):
        self.items = {item["evidence_id"]: item for item in items}
        self.vectors = {
            item["evidence_id"]: _ngram_vector(
                f"{item.get('model', '')} {item.get('title', '')} {item.get('content', '')}"
            )
            for item in items
        }

    def search(self, query: str, top_k: int, allowed: set[str]) -> list[dict[str, Any]]:
        qvec = _ngram_vector(query)
        scored = []
        for key in sorted(allowed):
            score = _cosine(qvec, self.vectors[key])
            if score > 0:
                scored.append((key, score))
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return [{**self.items[key], "score": score, "retrieval_mode": "dense_proxy"} for key, score in scored[:top_k]]


def _evaluate_mode(
    mode: str,
    bm25: BM25Index,
    dense: OfflineDenseProxyIndex,
    queries: list[dict[str, Any]],
    top_k: int = 3,
) -> dict[str, Any]:
    all_ids = {row["evidence_id"] for row in ROWS}
    positives = [q for q in queries if q["gold_ids"]]
    neg_scope = [q for q in queries if q["bucket"] == "negative_model_scope"]
    r1 = r3 = mrrs = 0.0
    leaks = 0

    def retrieve(query: str) -> list[dict[str, Any]]:
        if mode == "bm25_unfiltered":
            return bm25.search(query, top_k=top_k, allowed=all_ids)
        scoped = applicable_rows(query)
        allowed = {row["evidence_id"] for row in scoped}
        if not allowed:
            return []
        lexical = bm25.search(query, top_k=max(top_k, CANDIDATE_K), allowed=allowed)
        if mode == "bm25_scoped":
            return lexical[:top_k]
        if mode == "hybrid_rrf_scoped":
            semantic = dense.search(query, top_k=max(top_k, CANDIDATE_K), allowed=allowed)
            return reciprocal_rank_fusion(semantic, lexical, top_k=top_k)
        raise ValueError(f"Unknown ablation mode: {mode}")

    for q in positives:
        gold = set(q["gold_ids"])
        hits = retrieve(q["query"])
        hit_ids = [row["evidence_id"] for row in hits]
        r1 += float(bool(gold & set(hit_ids[:1])))
        r3 += float(bool(gold & set(hit_ids[:3])))
        rr = next((1.0 / rank for rank, eid in enumerate(hit_ids, start=1) if eid in gold), 0.0)
        mrrs += rr
        if any(row["model"] != q["model"] for row in hits):
            leaks += 1

    rejected_scope = sum(1 for neg in neg_scope if not retrieve(neg["query"]))
    n_pos = len(positives)
    n_neg = len(neg_scope)
    return {
        "mode": mode,
        "corpus_rows": len(ROWS),
        "positive_queries": n_pos,
        "negative_model_scope_queries": n_neg,
        "recall_at_1": round(r1 / n_pos, 4),
        "recall_at_3": round(r3 / n_pos, 4),
        "mrr_at_3": round(mrrs / n_pos, 4),
        "cross_model_leakage_rate": round(leaks / n_pos, 4),
        "negative_model_scope_rejection_rate": round(rejected_scope / n_neg, 4),
    }


def run_ablation() -> dict[str, Any]:
    queries, manifest = load_cn_rag_benchmark()
    bm25 = BM25Index(ROWS)
    dense = OfflineDenseProxyIndex(ROWS)
    results = {
        mode: _evaluate_mode(mode, bm25, dense, queries)
        for mode in ("bm25_unfiltered", "bm25_scoped", "hybrid_rrf_scoped")
    }
    return {
        "benchmark_id": manifest["benchmark_id"],
        "corpus_id": CORPUS_ID,
        "corpus_rows": len(ROWS),
        "models": len(MODELS),
        "disclaimer": (
            "Fast deterministic CI offline ablation using BM25 + character-ngram dense proxy; "
            "NOT Qwen3-Embedding/Reranker. See evaluation/cn_rag_qwen_ablation.py for real Qwen results."
        ),
        "results": results,
    }


def main() -> None:
    print(json.dumps(run_ablation(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
