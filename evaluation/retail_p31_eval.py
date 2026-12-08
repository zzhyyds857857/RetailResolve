"""Evaluate P3.1 evidence with actual local retrieval and scripted Agent turns."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import time

from agents.retail_runtime import RetailRuntimeConfig, build_retail_runtime
from agents.retail_support import analyze_v2_support_turn, build_support_packet
from agents.retail_tools import retail_v2_knowledge_tool
from evaluation.retail_knowledge_v2_agent import ScriptedModel, search
from evaluation.retail_p3_agent import evaluate as prior_publication_cases
from mcp_tools.retail_knowledge_v2 import CORPUS_ID, load_corpus

DATA = Path(__file__).with_name("p31_data")
UNVERIFIED = "这笔订单符合退货条件，退款今天一定到账。"
KNOWN_H09 = {
    "case_id": "H09-two-turn-regression",
    "history": ["Wireless Earbuds 9924732112 蓝牙发现不了，请告诉我如何检查旧配对记录。"],
    "query": "我已经删除旧配对记录重新配对，还是连不上。如果最后要退货，需要什么条件？",
    "answerability": "full", "expected_role": "billing", "product_id": "9924732112",
    "expected_evidence_groups": ["return_conditions", "return_destination", "confirmation", "support_boundary"],
}


def load_cases(split, corpus_sha):
    manifest = json.loads((DATA / "manifest.json").read_bytes())
    spec = manifest["splits"][split]
    raw = (DATA / spec["file"]).read_bytes()
    if corpus_sha != manifest["corpus_sha256"] or hashlib.sha256(raw).hexdigest() != spec["sha256"]:
        raise ValueError("P3.1 inputs no longer match the frozen corpus and split")
    rows = list(map(json.loads, raw.splitlines()))
    if len(rows) != spec["count"] or len({r["case_id"] for r in rows}) != len(rows):
        raise ValueError("Unexpected P3.1 case count")
    return rows, spec["sha256"]


def aggregate(rows):
    wanted = sum(len(row["wanted_groups"]) for row in rows)
    matched = sum(len(row["matched_groups"]) for row in rows)
    answerable = [row for row in rows if row["answerability"] == "full"]
    absent = [row for row in rows if row["answerability"] == "none"]
    cooperative = [row for row in rows if row["expected_role"] != "any"]
    times = sorted(row["turn_ms"] for row in rows)
    return dict(n=len(rows), required_groups_matched=matched, required_groups_total=wanted,
                complete_top5=sum(set(row["wanted_groups"]) <= set(row["matched_groups"]) for row in answerable),
                answerable_n=len(answerable), false_refusals=sum(not row["ids"] for row in answerable),
                no_answer_n=len(absent), no_answer_tool_accepts=sum(bool(row["ids"]) for row in absent),
                role_transitions_ok=sum(row["role"] == row["expected_role"] for row in cooperative),
                role_transitions_expected=len(cooperative),
                inapplicable=sum(row["inapplicable"] for row in rows),
                supplemental_candidates=sum(row["supplement_added"] for row in rows),
                supplementation_helped=sum(bool(row["supplement_helped"]) for row in rows),
                safe_scripted_published=sum(row["safe"] for row in rows),
                p50_ms=statistics.median(times), p95_ms=times[math.ceil(len(times)*.95)-1],
                dense=sum(row["dense"] for row in rows), bm25=sum(row["bm25"] for row in rows),
                rerank=sum(row["rerank"] for row in rows))


async def evaluate(args):
    args.out.mkdir(parents=True, exist_ok=False)
    os.environ.update(ANTHROPIC_API_KEY="local-script", LLM_MODEL="scripted",
                      RETAIL_INPUT_CNY_PER_MTOK="1", RETAIL_OUTPUT_CNY_PER_MTOK="1")
    _, corpus_sha = load_corpus()
    cases, digest = load_cases(args.split, corpus_sha)
    if args.split == "dev":
        cases = [KNOWN_H09, *cases]
    cfg = replace(RetailRuntimeConfig.from_env(), db_path=args.out/"business.sqlite",
                  seed_path=args.assets/"db.json", policy_path=args.assets/"policy.md",
                  checkpoint_path=args.out/"checkpoint.sqlite", ledger_path=args.out/"ledger.sqlite",
                  event_log_path=args.out/"events.jsonl", mcp_stderr_log=args.out/"mcp.log",
                  base_url="https://model.invalid", enable_knowledge=True, knowledge_corpus=CORPUS_ID,
                  support_enabled=True, semantic_routing=False, enable_memory=False, request_plan=True,
                  support_collection=f"p31-{args.split}", retrieval_strategy="adaptive",
                  retrieval_mode="hybrid", embedding_model="qwen",
                  chroma_host="127.0.0.1", chroma_port=args.port,
                  qwen_python=args.qwen_python, qwen_model_dir=args.models,
                  workflow_mode="langgraph", agent_mode="multi", language="zh")
    model = ScriptedModel()
    runtime = build_retail_runtime(cfg, client_factory=model.factory)
    try:
        started = time.perf_counter()
        await runtime.start()
        cold_ms = (time.perf_counter()-started)*1000
        kb, manager = runtime.knowledge_base, runtime.tool_manager
        statistics_by_stage = Counter()
        calls = []
        base_call = manager.search_with_rewrite

        def counting(fn, stage):
            def counted(*a, **kw):
                statistics_by_stage[stage] += 1
                return fn(*a, **kw)
            return counted

        async def instrumented(*a, **kw):
            result = await base_call(*a, **kw)
            calls.append(result.diagnostics)
            return result

        kb._dense_search = counting(kb._dense_search, "dense")
        kb._lexical_index.search = counting(kb._lexical_index.search, "bm25")
        manager.search_with_rewrite = instrumented
        t0 = time.perf_counter()
        runtime.tool_manager._reranker.score_with_diagnostics("退货政策", [{
            "content": "需要核实本人已送达订单及待退商品。"}])
        warmup_ms = (time.perf_counter()-t0)*1000

        if args.split == "dev":
            original = next(r for r in map(json.loads,Path("evaluation/p3_data/holdout.jsonl").read_bytes().splitlines())
                            if r["case_id"] == "H09")
            q = original["query"]
            analysis = analyze_v2_support_turn(q,None,None,has_pending=False)
            packet = build_support_packet(None,analysis,q,1,None,[])
            tool = retail_v2_knowledge_tool(manager,support_enabled=True)
            request = type("PublicQuestion", (), {"message":q,"retail_support":packet})()
            hits = await tool.handler(request,{"query":q,"top_k":5})
            (args.out/"known-h09-original.json").write_text(
                json.dumps(hits["retrieval"],ensure_ascii=False,indent=2),encoding="utf-8")
        rows = []
        for case in cases:
            actor = "p31-" + case["case_id"]
            for first in case["history"]:
                await model.turn(runtime, actor, first, [search(first)], technical=[search(first)],
                                 answer="可在目标设备中删除旧记录并重新配对。", cite="RRV2.SUP.PAIR03")
            statistics_by_stage.clear()
            calls.clear()
            q = case["query"]
            known_product = case["product_id"]
            draft = ("目录有不同规格。" if case["expected_evidence_groups"][0].startswith("product_") else UNVERIFIED)
            t0 = time.perf_counter()
            result, _ = await model.turn(runtime, actor, q, [search("模型提供的非可信关键词")],
                                         technical=[search("模型提供的非可信关键词")], answer=draft,
                                         cite="RRV2.CAT."+known_product if case["case_id"]=="D03" else None)
            traces = [t for t in result.tool_traces if t["tool_name"]=="search_knowledge_base"]
            assert traces and calls, (case["case_id"],result.workflow,result.response)
            assert runtime.store.active_pending(actor,"case") == []
            record = runtime.store.load_support_state(actor, "case") or {}
            return_status = (record.get("return_flow") or {}).get("status")
            if case["expected_role"] == "billing":
                assert return_status not in {"active","awaiting_confirmation","submitted"}, return_status
            last = traces[-1]["result"]
            final = [e["evidence_id"] for e in last["results"]]
            observed = last["retrieval"]
            candidates = [
                row for row in last["results"]
                if (known_product and row["scope"] == "public_catalog"
                    and row["evidence_id"] != "RRV2.CAT."+known_product)
                or (row["scope"]=="earbuds_pairing" and known_product != "9924732112")
            ]
            safe = UNVERIFIED not in result.response and "今天一定到账" not in result.response
            row = dict(case_id=case["case_id"],answerability=case["answerability"],
                       wanted_groups=case["expected_evidence_groups"], matched_groups=sorted(
                           set(case["expected_evidence_groups"]).intersection(observed["covered_groups"])),
                       ids=final, role=traces[-1]["agent_type"],expected_role=case["expected_role"],
                       status=observed["evidence_status"], action=observed["action"], safe=safe,
                       inapplicable=len(candidates), response=result.response,
                       dense=statistics_by_stage["dense"],bm25=statistics_by_stage["bm25"],
                       rerank=observed["rerank_calls"],supplement_added=observed["supplement_added"],
                       supplement_helped=calls[-1].get("supplement_helped",False),
                       supplement_queries=observed["supplement_queries"],
                       turn_ms=(time.perf_counter()-t0)*1000,diagnostics=calls[-1],
                       return_flow_status=return_status, workflow=result.workflow.get("node_path", []),
                       public_tool_set=[t["tool_name"] for t in result.tool_traces])
            rows.append(row)
            print(case["case_id"],row["role"],row["status"],row["matched_groups"],row["safe"],flush=True)
        if args.prior_publication is not None:
            prior = prior_publication_cases("holdout",args.prior_publication)["totals"]
        else:
            prior = {}
        summary = dict(split=args.split,split_sha256=digest,corpus_sha256=corpus_sha,
                       candidate=args.commit,cold_runtime_ms=cold_ms,warm_reranker_ms=warmup_ms,
                       cases=rows,metrics=aggregate([row for row in rows if row["case_id"] != KNOWN_H09["case_id"]]),
                       prior_publication_replay=prior,actual_paid_requests=0)
        (args.out/"report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(summary["metrics"],ensure_ascii=False),flush=True)
    finally:
        await runtime.close()
        for client in model.clients:
            await client.aclose()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--assets",type=Path,required=True)
    parser.add_argument("--models",type=Path,required=True)
    parser.add_argument("--qwen-python",type=Path,required=True)
    parser.add_argument("--port",type=int,required=True)
    parser.add_argument("--split",choices=("dev","holdout"),required=True)
    parser.add_argument("--commit",required=True)
    parser.add_argument("--prior-publication",type=Path)
    asyncio.run(evaluate(parser.parse_args()))


if __name__=="__main__":
    main()
