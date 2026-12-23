# 评测与离线回归

本目录聚焦中文产品主线的冻结基准与离线消融组件；早期 USD/τ²/P2–P5 实验脚手架与历史阶段报告已从主分支剥离，完整历史存档保留于 Git Tag `v1.9.0-pre-prune`。

## 目录索引

| 分类 | 文件 / 目录 | 说明 |
| --- | --- | --- |
| **中文端到端基准** | `cn_retail_20/`, `cn_retail_20_eval.py`, `run_cn_retail_20_docker.py`, `CN_RETAIL_20_RESULTS.md` | 20 题 / 43 轮 `CN-Retail-20` 冻结基准、0 费用干跑与隔离 Docker Full 栈实测编排 |
| **中文 RAG 消融** | `cn_rag_eval/`, `cn_rag_ablation.py`, `cn_rag_qwen_ablation.py`, `cn_retrieval.py`, `CN_RAG_ABLATION_RESULTS.md` | 192 条 `RR-CN-K2` 在 `CN-RAG-72` 与 `CN-RAG-30-ZERO` 上的离线 BM25 / Dense / Hybrid / Qwen3-Rerank 消融 |
| **PostgreSQL 产品离线演练** | `harness/product_eval.py`, `harness/product_matrix.py`, `harness/product_budget.py`, `harness/product_fixture.py`, `harness/product_retest.py`, `harness/config.py` | PostgreSQL Web 离线夹具演练、Run 幂等与账本门禁 |
| **公共账本与数据准备** | `build_cn.py`, `prepare_assets.py`, `retail_ledger.py`, `postgres_ledger.py`, `retail_budget.py`, `retail_metrics.py`, `score_results.py`, `embedding_requirements.*` | 中文合成种子构建、上游资产 SHA256 校验、预算账本与指标汇总 |

## 常用离线验证命令（0 API 费用）

```bash
# 1. 与 GitHub Actions Offline CI 一致的资产无关离线测试
uv run --locked --offline python -B -m pytest -q -rs \
  tests/test_product_evaluation.py tests/test_retail_metrics.py tests/test_retail_ledger.py \
  tests/test_public_stream.py tests/test_retail_plan.py tests/test_runtime_profiles.py \
  tests/test_qwen_reranker.py tests/test_p5c_replay_redaction.py tests/test_auth_security.py \
  tests/test_security_adversarial.py tests/test_cn_market.py tests/test_cn_retail_20.py \
  tests/test_multi_acceptance_guard.py tests/test_public_release.py \
  tests/test_web_console.py::test_evaluation_trace_replays_are_verified_and_read_only

# 2. CN-Retail-20 冻结基准 0 费用干跑（不发送任何网络/模型请求）
uv run --locked python -m evaluation.cn_retail_20_eval --evidence-dir /tmp/cn20-dryrun

# 3. RR-CN-K2 离线 BM25 / 词法消融（0 费用）
uv run --locked python -m evaluation.cn_rag_ablation
```

> **口径声明**：`CN-Retail-20` 等基准均为小规模受控合成验证，大规模线上真实模型统计准确率保持 `NOT_MEASURED`。
