"""Evaluate the pinned V2 retrieval splits using MiniLM and real HTTP Chroma."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import resource
import statistics
import time

from agents.retail_tools import retail_v2_evidence_applicable, retail_v2_pairing_question
from mcp_tools.hybrid_retrieval import CANDIDATE_K
from mcp_tools.knowledge_base import KnowledgeBase
from mcp_tools.retail_knowledge_v2 import ASSET_DIR, load_corpus, sha256


MODES = ("dense", "bm25", "hybrid")


def compact(rows):
    fields = ("evidence_id", "score", "dense_score", "bm25_score", "rrf_score", "channel_ranks")
    return [{key: row[key] for key in fields if key in row} for row in rows]


def score(rows):
    answerable = [row for row in rows if row["gold"]]
    unknown = [row for row in rows if not row["gold"]]
    result = {}
    for mode in MODES:
        recalls, reciprocal, misses = [], [], []
        for row in answerable:
            expected = set(row["gold"])
            top5 = {hit["evidence_id"] for hit in row["top5"][mode]}
            recalls.append(len(top5 & expected) / len(expected))
            first = next((index for index, item in enumerate(row["candidates_at_20"][mode], 1)
                          if item["evidence_id"] in expected), None)
            reciprocal.append(1 / first if first else 0)
            if expected - top5:
                misses.append({"query_id": row["query_id"], "missing": sorted(expected - top5)})
        latencies = sorted(row["search_ms"][mode] for row in rows)
        result[mode] = {
            "recall_at_5": statistics.mean(recalls), "mrr_at_20": statistics.mean(reciprocal),
            "misses_at_5": misses, "no_answer_with_candidates": sum(bool(row["top5"][mode]) for row in unknown),
            "p50_ms": statistics.median(latencies), "p95_ms": latencies[math.ceil(.95 * len(latencies)) - 1],
        }
    return result


def evaluate(split, namespace, chroma_port, candidate):
    start = time.perf_counter()
    corpus, corpus_sha = load_corpus()
    root = ASSET_DIR / "eval"
    manifest = json.loads((root / "manifest.json").read_bytes())
    assert manifest["corpus_sha256"] == corpus_sha
    config = manifest["splits"][split]
    raw = (root / config["file"]).read_bytes()
    assert sha256(raw) == config["sha256"]
    cases = [json.loads(line) for line in raw.splitlines()]
    known = {row["evidence_id"] for row in corpus}
    assert len(cases) == len({row["query_id"] for row in cases}) == config["queries"]
    assert all(set(row["relevant_evidence_ids"]) <= known for row in cases)

    kb = KnowledgeBase(chroma_host="127.0.0.1", chroma_port=chroma_port, collection_name=namespace,
                       load_demo_documents=False, v2_corpus_sha=corpus_sha)
    try:
        if kb.backend != "server":
            raise RuntimeError("V2 官方检索评测要求连接 HTTP Chroma")
        if set(kb.list_ids()) - known:
            raise RuntimeError("评测集合混入未知证据")
        before_ingest = time.perf_counter()
        inserted = kb.upsert_evidence(corpus)
        ingest_ms = (time.perf_counter() - before_ingest) * 1000
        kb.configure_retrieval(corpus, "hybrid")
        ready_ms = (time.perf_counter() - start) * 1000
        before_first = time.perf_counter()
        kb.search("零售订单", top_k=5)
        first_ms = (time.perf_counter() - before_first) * 1000

        results = []
        for case in cases:
            query = case["query"]
            pairing = retail_v2_pairing_question(query)
            def applicable(item):
                return retail_v2_evidence_applicable(item, pairing)
            row = {"query_id": case["query_id"], "category": case["category"], "query": query,
                   "gold": case["relevant_evidence_ids"], "judgment": case["judgment"],
                   "search_ms": {}, "top5": {}, "candidates_at_20": {}, "candidate_evidence": {}}
            for mode in MODES:
                kb.retrieval_mode = mode
                query_start = time.perf_counter()
                top = kb.search(query, top_k=5, item_filter=applicable)
                row["search_ms"][mode] = (time.perf_counter() - query_start) * 1000
                row["top5"][mode] = compact(top)
                row["candidates_at_20"][mode] = compact(kb.search(query, top_k=CANDIDATE_K, item_filter=applicable))
                row["candidate_evidence"][mode] = sorted(set(row["gold"]) & {
                    item["evidence_id"] for item in top})
            results.append(row)
        return {
            "candidate": candidate, "evaluation_id": manifest["evaluation_id"], "corpus_sha256": corpus_sha,
            "query_sha256": config["sha256"], "split": split, "size": len(cases),
            "answerable": sum(bool(row["gold"]) for row in results),
            "no_answer": sum(not row["gold"] for row in results),
            "collection": kb.collection_name, "backend": kb.backend, "inserted": inserted,
            "cold_ready_ms": ready_ms, "cold_ingest_ms": ingest_ms, "first_query_ms": first_ms,
            "client_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "metrics": score(results), "queries": results,
        }
    finally:
        kb.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "holdout"), required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--chroma-port", type=int, default=8002)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    with args.out.open("x", encoding="utf-8") as output:
        result = evaluate(args.split, args.namespace, args.chroma_port, args.candidate)
        json.dump(result, output, indent=2, ensure_ascii=False)
        output.write("\n")
    print(json.dumps(result["metrics"], ensure_ascii=False))


if __name__ == "__main__":
    main()
