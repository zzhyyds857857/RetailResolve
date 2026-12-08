"""Compare P3 retrieval groups on a pinned split using local Qwen and HTTP Chroma."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import time
from types import SimpleNamespace

import httpx

from agents.retail_runtime import _register_knowledge_tool
from agents.retail_support import analyze_v2_support_turn, build_support_packet
from agents.retail_tools import retail_v2_knowledge_tool
from evaluation.retail_ledger import RetailLedger, build_budgeted_client
from mcp_tools.adaptive_retrieval import DEFAULT_RERANK, Options, catalog_product_id, normalize_query
from mcp_tools.knowledge_base import KnowledgeBase
from mcp_tools.qwen_embedding import QwenEmbeddingFunction
from mcp_tools.qwen_reranker import QwenReranker
from mcp_tools.retail_knowledge_v2 import load_corpus
from mcp_tools.tool_manager import MCPToolManager

ROOT = Path(__file__).with_name("p3_data")
GROUPS = {
    "P3-R0": None,
    "P3-R1": Options(expand=False, rerank_limit=0, coverage=False),
    "P3-R2": Options(expand=True, rerank_limit=0, coverage=False),
    "P3-R3": Options(expand=True, rerank_limit=DEFAULT_RERANK, coverage=False),
    "P3-R4": Options(),
}


def load_split(name, corpus_sha):
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    spec = manifest["splits"][name]
    body = (ROOT / spec["file"]).read_bytes()
    if manifest["corpus_sha256"] != corpus_sha or hashlib.sha256(body).hexdigest() != spec["sha256"]:
        raise ValueError("P3 evaluation inputs no longer match the manifest")
    cases = [json.loads(line) for line in body.splitlines()]
    if len(cases) != spec["queries"] or len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("Unexpected P3 case count")
    return cases, spec["sha256"]


def requirements(case, ids):
    observed = set(ids)
    return [any(observed.issuperset(alternative) for alternative in group["any_of"])
            for group in case["required_evidence"]]


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def aggregate(rows, cases):
    indexed = {c["case_id"]: c for c in cases}
    known = [r for r in rows if indexed[r["case_id"]]["relevant_evidence_ids"]]
    unknown = [r for r in rows if indexed[r["case_id"]]["answerability"] == "none"]
    scoped_negative = [r for r in rows if indexed[r["case_id"]]["expected_action"] in
                       {"refuse", "clarify", "business_tool"}]
    multi = [r for r in known if indexed[r["case_id"]]["required_evidence"]
             and not any(all(requirements(indexed[r["case_id"]], [key]))
                         for key in indexed[r["case_id"]]["relevant_evidence_ids"])]
    covers = [r for r in known if all(requirements(indexed[r["case_id"]], r["final"]))]
    relevance = [set(indexed[r["case_id"]]["relevant_evidence_ids"]) for r in known]
    times = [r["elapsed_ms"] for r in rows]
    rank_times = [r["rerank_ms"] for r in rows if r["rerank_calls"]]

    def metric(values):
        return statistics.mean(values) if values else None

    return {
        "n": len(rows), "positive_count": len(known), "negative_count": len(unknown), "multi_count": len(multi),
        "recall_at_5": metric([len(set(r["final"][:5]) & rel) / len(rel) for r, rel in zip(known, relevance)]),
        "recall_at_20": metric([len(set(r["ranking"][:20]) & rel) / len(rel) for r, rel in zip(known, relevance)]),
        "precision_at_5": metric([len(set(r["final"][:5]) & rel) / 5 for r, rel in zip(known, relevance)]),
        "mrr_at_20": metric([next((1 / i for i, key in enumerate(r["ranking"][:20], 1) if key in rel), 0.0)
                             for r, rel in zip(known, relevance)]),
        "all_evidence_at_5": len(covers), "multi_evidence_at_5": sum(r in covers for r in multi),
        "negative_recall_candidate_returns": sum(bool(r["ranking"]) for r in unknown),
        "negative_evidence_accepts": sum(bool(r["final"]) for r in unknown),
        "route_negative_count": len(scoped_negative),
        "route_false_accepts": sum(bool(r["final"]) for r in scoped_negative),
        "positive_false_refusals": sum(not r["final"] for r in known),
        "inapplicable_evidence": sum(r["inapplicable"] for r in rows),
        "supplement_coverage_proxy_gains": sum(r["supplement_gained"] for r in rows),
        "query_rewrite_requests": sum(r["rewrite_calls"] for r in rows),
        "dense_calls": sum(r["dense_calls"] for r in rows),
        "bm25_calls": sum(r["bm25_calls"] for r in rows),
        "rerank_calls": sum(r["rerank_calls"] for r in rows),
        "rerank_succeeded": sum(r["rerank_status"] == "applied" for r in rows),
        "rerank_candidates": sum(r["rerank_candidates"] for r in rows),
        "supplement_queries": sum(r["supplement_queries"] for r in rows),
        "recall_p50_ms": statistics.median(r["recall_ms"] for r in rows),
        "recall_p95_ms": p95([r["recall_ms"] for r in rows]),
        "rerank_p50_ms": statistics.median(rank_times) if rank_times else None,
        "rerank_p95_ms": p95(rank_times) if rank_times else None,
        "p50_ms": statistics.median(times), "p95_ms": p95(times),
    }


def scripted_rewrites(query):
    normalized = normalize_query(query)
    clauses = [s.strip() for s in re.split(r"[。！？；?;]", normalized) if s.strip() and s.strip() != query]
    return list(dict.fromkeys([*clauses, *(normalized + " " + postfix
                       for postfix in ("公开零售规则", "商品目录与适用条件", "业务记录和支持范围"))]))[:3]


async def run(args):
    corpus, corpus_sha = load_corpus()
    cases, split_sha = load_split(args.split, corpus_sha)
    known = {r["evidence_id"]: r for r in corpus}
    assert all(set(c["relevant_evidence_ids"]) <= known.keys() for c in cases)
    args.out.mkdir(exist_ok=True, parents=True)
    models = dict(python=args.qwen_python)
    encoder = QwenEmbeddingFunction(**models, model_path=args.models / "qwen3-embedding-0.6b")
    reranker = QwenReranker(**models, model_path=args.models / "qwen3-reranker-0.6b")
    index = None
    current_query = ""
    counts = Counter()
    worker_stats = []
    receive = reranker._receive

    def receive_observed():
        reply = receive()
        if isinstance(reply.get("stats"), dict):
            worker_stats.append(reply["stats"])
        return reply

    reranker._receive = receive_observed

    async def transport(request):
        payload = json.loads(request.content)
        if request.url.host != "model.invalid" or payload["max_tokens"] != 1024:
            raise AssertionError("Evaluation attempted an unexpected generation call")
        counts["rewrite"] += 1
        return httpx.Response(200, json={
            "id": "msg_scripted_rewrite", "type": "message", "role": "assistant",
            "model": "scripted", "content": [{"type": "text", "text": json.dumps(
                scripted_rewrites(current_query), ensure_ascii=False)}],
            "stop_reason": "end_turn", "usage": {"input_tokens": 23, "output_tokens": 7},
        })

    def counting(fn, key):
        def call(*a, **kw):
            counts[key] += 1
            return fn(*a, **kw)
        return call

    try:
        t0 = time.perf_counter()
        index = KnowledgeBase(chroma_host="127.0.0.1", chroma_port=args.port,
                              collection_name="p3-eval-" + args.split, load_demo_documents=False,
                              embedding_function=encoder, v2_corpus_sha=corpus_sha, require_server=True)
        index.upsert_evidence(corpus)
        index.configure_retrieval(corpus, "hybrid")
        cold_index_ms = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        encoder.encode_query("售后规则")
        embedding_warmup_ms = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        reranker.score("售后规则", [corpus[0]])
        cold_reranker_ms = (time.perf_counter() - t0) * 1000
        index._dense_search = counting(index._dense_search, "dense")
        index._lexical_index.search = counting(index._lexical_index.search, "bm25")
        configurations = GROUPS
        if args.caps_only:
            configurations = {f"cap-{k}": replace(Options(), rerank_limit=k, force_rerank=True)
                              for k in (0, 5, 10, 20)}
        ledger = RetailLedger(args.out / "mock-usage.sqlite", 10, 1, 1)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport), trust_env=False) as http:
            client = build_budgeted_client("offline-fixture", "https://model.invalid", ledger, "retrieval",
                                           http_client=http)
            results = {}
            with (args.out / "measurements.jsonl").open("x", encoding="utf-8") as handle:
                for group, options in configurations.items():
                    manager = MCPToolManager("offline-fixture", model="scripted", client=client, reranker=reranker,
                                             retrieval_strategy="relevance" if options is None else "adaptive",
                                             adaptive_options=options)
                    _register_knowledge_tool(manager, index)
                    search = manager.search_with_rewrite
                    observed = {}

                    async def audited(*a, **kw):
                        result = await search(*a, **kw)
                        observed.update(result.diagnostics)
                        return result

                    manager.search_with_rewrite = audited
                    spec = retail_v2_knowledge_tool(manager, support_enabled=True)
                    rows = []
                    for case in cases:
                        counts.clear()
                        observed.clear()
                        current_query = case["query"]
                        technical = case["context"]["role"] == "technical"
                        analysis = analyze_v2_support_turn(current_query, None, None, has_pending=False)
                        packet = build_support_packet(None, analysis, current_query, 1, None, [])
                        req = SimpleNamespace(message=current_query, retail_support=packet)
                        before = len(worker_stats)
                        t0 = time.perf_counter()
                        handler = spec.public_product_handler if technical else spec.handler
                        result = await handler(req, {"query": current_query, "top_k": 5})
                        elapsed = (time.perf_counter() - t0) * 1000
                        evidence = result.get("results", [])
                        final = [item["evidence_id"] for item in evidence]
                        for item in evidence:
                            canonical = known[item["evidence_id"]]
                            if any(item.get(field) != canonical.get(field) for field in ("content", "source_refs")):
                                raise ValueError("Returned evidence differs from the frozen corpus")
                        if options is None:
                            initial = observed.get("pre_rerank_ids", [])
                            order = observed.get("rerank_order") or list(range(len(initial)))
                            ranking = [initial[i] for i in order]
                        else:
                            ranking = observed.get("ranking_ids", [])
                        products = case["product_scope"]["product_ids"]
                        inapplicable = sum((key.startswith("RRV2.SUP.") and not
                                            case["product_scope"]["pairing_allowed"]) or
                                           (key.startswith("RRV2.CAT.") and products and
                                            catalog_product_id(known[key]) not in products) or
                                           (technical and known[key]["scope"] == "retail_policy")
                                           for key in final)
                        # This proxy records reduced lexical gaps, separate from the gold metrics above.
                        initial_missing = observed.get("initial_missing") or []
                        final_missing = observed.get("selected_missing") or []
                        row = dict(case_id=case["case_id"], final=final, ranking=ranking, evidence=evidence,
                                   elapsed_ms=elapsed, inapplicable=inapplicable,
                                   rewrite_calls=counts["rewrite"], dense_calls=counts["dense"],
                                   bm25_calls=counts["bm25"], rerank_status=observed.get("rerank_status"),
                                   rerank_calls=observed.get("rerank_calls", int(bool(observed.get("rerank_ms")))),
                                   rerank_candidates=observed.get("rerank_candidates",
                                                                  observed.get("rerank_candidate_count", 0)),
                                   supplement_queries=observed.get("supplement_queries", 0),
                                   supplement_gained=bool(observed.get("supplement_added")) and
                                   len(final_missing) < len(initial_missing),
                                   recall_ms=observed.get("recall_ms", 0), rerank_ms=observed.get("rerank_ms", 0),
                                   status=observed.get("evidence_status"), action=observed.get("action"),
                                   fallback=observed.get("fallback", []), workers=worker_stats[before:])
                        rows.append(row)
                        handle.write(json.dumps(dict(row, group=group), ensure_ascii=False) + "\n")
                        handle.flush()
                    results[group] = aggregate(rows, cases)
                    print(group, json.dumps(results[group], ensure_ascii=False), flush=True)
        report = dict(split=args.split, corpus_sha256=corpus_sha, split_sha256=split_sha,
                      evaluated_commit=args.commit, encoder=encoder.identity, reranker=reranker.identity,
                      chroma_collection_metadata=index._collection.metadata, cold_index_ms=cold_index_ms,
                      cold_reranker_ms=cold_reranker_ms, embedding_warmup_ms=embedding_warmup_ms,
                      rewrite_transport="SDK MockTransport scripted variants",
                      paid_generation_calls=0, groups=results)
        (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8")
    finally:
        reranker.close()
        if index is None:
            encoder.close()
        else:
            index.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "holdout"), required=True)
    parser.add_argument("--caps-only", action="store_true")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--qwen-python", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    if args.caps_only and args.split != "dev":
        parser.error("Select candidate caps on dev only")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
