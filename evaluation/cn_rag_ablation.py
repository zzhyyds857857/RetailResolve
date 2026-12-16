"""Zero-cost offline RAG ablation benchmark for the expanded RR-CN-K1 corpus.

Compares three deterministic offline retrieval pipelines over the 66-row RR-CN-K1
corpus using 36 fixed Chinese queries (24 positives across 6 models x 4 issues +
12 negative/ambiguous distractors):

  1. bm25_unfiltered: BM25 over all 66 rows with no model/issue applicability filter.
  2. bm25_scoped: applicable_rows() scope filter + BM25 lexical ranking.
  3. hybrid_rrf_scoped: applicable_rows() scope filter + BM25 + deterministic
     character-trigram cosine dense proxy fused with reciprocal_rank_fusion.

Note: The dense channel here is a deterministic offline character-ngram proxy,
NOT Qwen3-Embedding-0.6B or Qwen3-Reranker-0.6B. Real local Qwen component
verification remains in `evaluation/cn_retrieval.py`.
"""
from __future__ import annotations

from collections import Counter
import json
import math
import re
import unicodedata
from typing import Any

from mcp_tools.hybrid_retrieval import BM25Index, reciprocal_rank_fusion
from mcp_tools.model_knowledge import MODELS, ROWS, applicable_rows


POSITIVE_QUERIES: tuple[tuple[str, int, int], ...] = (
    # AirPods 4 (M0): F0 配对, F1 单耳, F2 充电, F3 通话降噪
    ("我的 AirPods 4 蓝牙连不上，麻烦帮我看看怎么排查", 0, 0),
    ("AirPods4 只有一边响怎么办？", 0, 1),
    ("我的 AirPods 4 放进盒子充不进电，充电异常怎么处理", 0, 2),
    ("AirPods 4 通话对方听不见，收音不清怎么排查", 0, 3),
    # AirPods Pro 2 (M1)
    ("AirPods Pro 2 配对失败连接不上手机", 1, 0),
    ("AirPods Pro 2 左耳没声单耳无声怎么办", 1, 1),
    ("AirPods Pro 2 无法充电，充电盒没反应怎么检查", 1, 2),
    ("AirPods Pro 2 降噪没效果，通透模式异常怎么排查", 1, 3),
    # HomePod mini (M2): F0 离线, F1 无响应, F2 隔空播放, F3 语音唤醒
    ("HomePod mini 断网了连不上无线网怎么排查", 2, 0),
    ("请问 HomePod mini 没有反应不响应怎么办", 2, 1),
    ("HomePod mini 隔空播放失败，AirPlay连不上怎么办", 2, 2),
    ("HomePod mini 唤醒不了Siri，语音唤醒失败怎么检查", 2, 3),
    # HomePod 2 (M3)
    ("HomePod 第二代 离线了网络异常怎么处理", 3, 0),
    ("HomePod 2 没反应无响应能怎么重启", 3, 1),
    ("HomePod第二代 立体声配对失败放不出声音怎么排查", 3, 2),
    ("HomePod 2 嘿Siri不响应，Siri听不见怎么排查", 3, 3),
    # Archer AX55 (M4): F0 掉线, F1 干扰, F2 管理页, F3 网速慢
    ("Archer AX55 无线经常断开，能找出排查顺序并标出依据吗？", 4, 0),
    ("Archer AX55 无线干扰信号太弱怎么改善", 4, 1),
    ("Archer AX55 管理界面打不开，进不去后台怎么办", 4, 2),
    ("Archer AX55 无线测速慢，下载太慢跑不满宽带怎么查", 4, 3),
    # Archer AX73 (M5)
    ("Archer AX73 WiFi老断总是掉线怎么排查", 5, 0),
    ("Archer AX73 WiFi干扰无线信号弱如何处理", 5, 1),
    ("Archer AX73 登录不了路由器，后台进不去怎么办", 5, 2),
    ("Archer AX73 WiFi速度慢网速很慢怎么排查", 5, 3),
)

NEGATIVE_QUERIES: tuple[str, ...] = (
    # Unknown / wrong suffix models
    "AirPods Pro 3 蓝牙连不上怎么办",
    "AirPods 5 无法充电怎么办",
    "HomePod 3 离线了怎么办",
    "Archer AX550 无线掉线怎么办",
    # Sibling-model ambiguity (two models mentioned)
    "AirPods 4 和 AirPods Pro 2 蓝牙连不上",
    "HomePod mini 与 HomePod 2 隔空播放失败",
    "Archer AX55 和 Archer AX73 网速很慢",
    # Multi-issue ambiguity (two distinct issues for one model)
    "AirPods 4 蓝牙连不上而且充不进电",
    "Archer AX55 总是掉线而且进不去后台",
    # Unsupported fault or missing model
    "HomePod mini 电池坏了怎么办",
    "AirPods 4 充电盒丢了能补买吗",
    "我的耳机连不上且网速很慢",
)


def _ngram_vector(text: str) -> Counter[str]:
    norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()
    grams = Counter()
    compact = norm.replace(" ", "")
    for n in (2, 3):
        for i in range(max(0, len(compact) - n + 1)):
            grams[compact[i:i + n]] += 1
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
    """Deterministic character-ngram cosine index used strictly for offline ablation."""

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


def _expected_ids(model_idx: int, fault_idx: int) -> set[str]:
    prefix = f"RRCN.K1.M{model_idx}F{fault_idx}S"
    return {row["evidence_id"] for row in ROWS if row["evidence_id"].startswith(prefix)}


def _evaluate_mode(
    mode: str,
    bm25: BM25Index,
    dense: OfflineDenseProxyIndex,
    top_k: int = 3,
) -> dict[str, Any]:
    all_ids = {row["evidence_id"] for row in ROWS}
    recalls = []
    mrrs = []
    leaks = 0

    def retrieve(query: str) -> list[dict[str, Any]]:
        if mode == "bm25_unfiltered":
            return bm25.search(query, top_k=top_k, allowed=all_ids)
        scoped = applicable_rows(query)
        allowed = {row["evidence_id"] for row in scoped}
        if not allowed:
            return []
        lexical = bm25.search(query, top_k=max(top_k, 5), allowed=allowed)
        if mode == "bm25_scoped":
            return lexical[:top_k]
        if mode == "hybrid_rrf_scoped":
            semantic = dense.search(query, top_k=max(top_k, 5), allowed=allowed)
            return reciprocal_rank_fusion(semantic, lexical, top_k=top_k)
        raise ValueError(f"Unknown ablation mode: {mode}")

    for query, model_idx, fault_idx in POSITIVE_QUERIES:
        expected = _expected_ids(model_idx, fault_idx)
        target_model = MODELS[model_idx]
        hits = retrieve(query)
        hit_ids = [row["evidence_id"] for row in hits]
        recalls.append(len(expected & set(hit_ids)) / len(expected))
        rr = 0.0
        for rank, eid in enumerate(hit_ids, start=1):
            if eid in expected:
                rr = 1.0 / rank
                break
        mrrs.append(rr)
        if any(row["model"] != target_model for row in hits):
            leaks += 1

    rejected_negatives = sum(1 for neg in NEGATIVE_QUERIES if not retrieve(neg))
    n_pos = len(POSITIVE_QUERIES)
    n_neg = len(NEGATIVE_QUERIES)
    return {
        "mode": mode,
        "corpus_rows": len(ROWS),
        "positive_queries": n_pos,
        "negative_queries": n_neg,
        "recall_at_3": round(sum(recalls) / n_pos, 4),
        "mrr_at_3": round(sum(mrrs) / n_pos, 4),
        "cross_model_leakage_rate": round(leaks / n_pos, 4),
        "negative_rejection_rate": round(rejected_negatives / n_neg, 4),
    }


def run_ablation() -> dict[str, Any]:
    bm25 = BM25Index(ROWS)
    dense = OfflineDenseProxyIndex(ROWS)
    results = {
        mode: _evaluate_mode(mode, bm25, dense)
        for mode in ("bm25_unfiltered", "bm25_scoped", "hybrid_rrf_scoped")
    }
    return {
        "corpus_id": "RR-CN-K1",
        "corpus_rows": len(ROWS),
        "models": len(MODELS),
        "disclaimer": "Deterministic offline ablation using BM25 + character-ngram dense proxy; NOT Qwen3-Embedding/Reranker.",
        "results": results,
    }


def main() -> None:
    print(json.dumps(run_ablation(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
