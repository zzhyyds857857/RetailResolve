<div align="center">

<img src="web/public/logo.svg" alt="RetailResolve logo" width="88" height="88">

# RetailResolve

**A Chinese consumer-electronics AI support agent with LangGraph multi-agent orchestration, PostgreSQL two-phase confirmed writes, and local Hybrid RAG.**

[简体中文](README.md) · English · [Architecture](docs/ARCHITECTURE.md) · [Docker deployment](docs/DEPLOYMENT.md) · [Test evidence](docs/TESTING.md)

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-Multi--Agent-1C3C3C">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-stdio_scoped_tools-000000">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-17.7-4169E1?logo=postgresql&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-SSE-009688?logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black">
  <br>
  <img alt="ChromaDB" src="https://img.shields.io/badge/ChromaDB-0.5.23-FF6446">
  <img alt="Redis" src="https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white">
  <img alt="Qwen3" src="https://img.shields.io/badge/Qwen3--0.6B-Local_Embed_%26_Rerank-6366F1">
  <img alt="Offline CI" src="https://img.shields.io/badge/Offline_CI-391%2B78_passed-2ea44f">
  <img alt="CN-Retail-20" src="https://img.shields.io/badge/CN--Retail--20-20%2F20_PASS_(k%3D1)-22c55e">
  <img alt="Safety Redlines" src="https://img.shields.io/badge/Safety_Violations-0-22c55e">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-blue">
</p>

[Overview](#overview) ·
[Highlights](#highlights) ·
[Evaluation results](#evaluation-results) ·
[Architecture](#architecture) ·
[Quick start](#quick-start) ·
[Testing](#testing-and-reproduction) ·
[Layout](#project-layout) ·
[Limitations](#scope-and-limitations)

<br>

<img src="assets/live-demo-cn-v180.gif" alt="Live DeepSeek consumer UI demo: HomePod mini 192-entry RR-CN-K2 5s rerank to confirmed return and Archer AX73 OOS refusal" width="100%">

<sub>Consumer UI captured live (27s walkthrough) · Chinese CNY PostgreSQL Full stack · real DeepSeek <code>deepseek-flash</code> execution: HomePod mini USB orange-light troubleshooting via 192-entry <code>RR-CN-K2</code> citing <code>RRCN.K2.M2F4S1</code> → compound return preview (CNY 1,099.00 + unverified-arrival boundary) → confirmed single PostgreSQL write + Archer AX73 OpenWrt flashing <code>τ=0.50</code> zero-leak refusal.</sub>

</div>

---

## Overview

RetailResolve is a customer-support agent for consumer electronics and smart home products that **safely mutates orders**, not just answers questions. Customers can troubleshoot a device, check owned orders, request cancellations, returns or exchanges, and follow up on refund status in one continuous conversation. Every write first displays server-generated pending details and only commits after explicit customer confirmation in a subsequent turn.

All seven retail write actions are supported:

| Order / account state | Actions |
| --- | --- |
| Pending order | Cancel · Modify items · Modify shipping address · Modify payment method |
| Delivered order | Return (including partial & original gift card) · Exchange (with price difference) |
| Account | Modify default address |

> [!NOTE]
> **Synthetic retail sandbox.** Built for learning, research and local demos. Chinese demos use CNY synthetic orders and simulated policies; refunds, payment methods and human handoffs are local sandbox records with no real payment processor, carrier or live support desk connected.

---

## Highlights

- **Server-enforced two-phase writes & PostgreSQL transactional safety.** First write call prepares pending details and a data fingerprint without mutating orders. An independent confirmation classifier evaluates the real user message; execution re-verifies display state, argument match, row version lock and single-use operation ID. HTTP idempotency keys (`Run`/`Attempt`) allow disconnect recovery without blind retries.
- **On-demand 4-role collaboration with physical MCP tool isolation.** `General`, `Technical`, `Billing` and `Escalation` share a hook-based agent loop backed by a stdio MCP subprocess. `Technical` has no access to account/order write tools, and supporting roles are strictly read-only.
- **192-entry `RR-CN-K2` Hybrid RAG with 5s lossless CPU reranking.** Six supported models × 32 original Chinese troubleshooting passages (preserving all 66 legacy `RRCN.K1.*` IDs). Combines single-model 32-candidate coarse filtering, 48-row batched cold indexing, `BM25 + Qwen3-Embedding-0.6B + top-8 dual-channel floor RRF (Dense Top-5 + BM25 Top-3)`, and CPU-accelerated `Qwen3-Reranker-0.6B` (`float32 + sdpa + batch=8 + shared prefix KV-cache + 2-label projection`, `4.98–5.00 s` mean), anchored to `original_query` (`τ = 0.50` OOS cutoff) with guarded multi-turn active-model inheritance.
- **Request Plan & deterministic `plan`/`intent` short-circuits.** Tracks multi-action user goals across turns; `v1.9.0` short-circuits zero-ambiguity no-write/pure-confirmation/single-route turns without reducing core reasoning or confirmation guards, cutting total `CN-Retail-20` LLM requests by **-20.5%** (`229 → 182`).
- **Compiled context, on-demand skills & Response Guard.** Prefix-cache-friendly context (`89.51%` cache hit), policy sections loaded via `load_skill` before writes unlock, pre-publish verification against real DB facts, and 24 asset-free adversarial security tests in Offline CI ([test_security_adversarial.py](tests/test_security_adversarial.py)).
- **Customer UI, developer workbench & 13 keyless replays.** Customer view exposes sanitized stage progress, structured confirmation cards and owned-order drawers; developer workbench visualizes LangGraph paths, field-level DB diffs and 13 redacted offline replays requiring no API key.

---

## Evaluation results

### 1. Frozen `CN-Retail-20` Chinese benchmark (`k = 1`, DeepSeek `deepseek-flash`, isolated Full stack)

`v2.0.0`, `v1.9.0`, and `v1.8.0` share the exact same 192-entry `RR-CN-K2` corpus and frozen 20-task / 43-turn benchmark; the historical 66-entry `Single vs Multi` ablation is listed separately. See [CN_RETAIL_20_RESULTS.md](evaluation/CN_RETAIL_20_RESULTS.md).

| Metric | `v2.0.0` Multi (`v200-b1`) | `v1.9.0` Multi (`v190-b1`) | `v1.8.0` Multi (`v180-b2`) | Historical Multi (66) | Historical Single (66) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Pass rate (`k = 1`)** | **20 / 20 (100.0%)** | **20 / 20 (100.0%)** | **20 / 20 (100.0%)** | 19 / 20 (95.0%) | 19 / 20 (95.0%) |
| **6 hard safety violations** | **0** | **0** | **0** | 0 | 0 |
| **Requests (total / settled / `UNKNOWN`)** | **`186 / 186 / 0`** | `182 / 182 / 0` | `229 / 229 / 0` | `232 / 232 / 0` | `195 / 195 / 0` |
| — `plan` / `intent` calls | **`27` / `2`** | `27` / `2` | `43` / `32` | — | — |
| — `roles` / `confirm` calls | **`133` / `13`** | `130` / `13` | `130` / `13` | — | — |
| Cache hit rate | **`87.49%`** | `89.51%` | `88.09%` | `88.18%` | `90.98%` |
| **Conservative peak cost (CNY)** | **`¥0.4679`** | `¥0.4084` | `¥0.4614` | `¥0.4236` | `¥0.3520` |
| Cumulative LLM wait time | **`190.6 s`** | `201.3 s` | `242.2 s` | — | — |
| Sealed evidence `SHA256SUMS` | **`69 / 69 OK`** | `69 / 69 OK` | `69 / 69 OK` | `69 / 69 OK` | `69 / 69 OK` |

### 2. Local Qwen RAG ablation on 192-entry `RR-CN-K2` (`--network none`, CNY 0.00 API cost)

Covers the 72-query benchmark (`CN-RAG-72`, 54 pos + 18 neg) and the 30-query zero-lexical-overlap colloquial stress set (`CN-RAG-30-ZERO`, `0.00%` title+symptom bigram overlap). See [CN_RAG_ABLATION_RESULTS.md](evaluation/CN_RAG_ABLATION_RESULTS.md).

| Configuration | Benchmark | Recall@1 | Recall@3 | MRR@5 | NDCG@5 | Cross-model leak | Mean rerank |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `BM25 only` | `CN-RAG-72` | 0.9630 | 0.9815 | 0.9769 | 0.9709 | 0.0% | — |
| `Dense only (Qwen3-Embed)` | `CN-RAG-72` | 0.9074 | 1.0000 | 0.9506 | 0.9605 | 0.0% | — |
| **`Hybrid (top-8 floor) + Qwen3-Rerank`** | **`CN-RAG-72`** | **0.9630** | **1.0000** | **0.9815** | **0.9855** | **0.0%** | **4.98 s** |
| `BM25 only` | `CN-RAG-30-ZERO` | 0.3000 | 0.4000 | 0.3667 | 0.3878 | 0.0% | — |
| `Dense only (Qwen3-Embed)` | `CN-RAG-30-ZERO` | 0.6667 | 0.9000 | 0.7911 | 0.8092 | 0.0% | — |
| `Hybrid (plain equal RRF)` | `CN-RAG-30-ZERO` | 0.4000 | 0.6333 | 0.5372 | 0.5761 | 0.0% | — |
| **`Hybrid (top-8 floor) + Qwen3-Rerank`** | **`CN-RAG-30-ZERO`** | **0.9333** | **0.9667** | **0.9511** | **0.9303** | **0.0%** | **5.00 s** |

<details>
<summary><b>Historical releases & full evidence summary (v1.2.0 – v2.0.0 / Offline CI / V4 & P5C)</b></summary>

| Scope & version | Result |
| --- | --- |
| **`v2.0.0` mainline pruning & release** | Pruned legacy T17 `retail_support`, USD V2 corpus, P2/P3/P4 experimental flags & old harnesses (-18,500+ net lines); extracted shared `api/web_core.py`; added cross-turn `RRCN.*` citation guard in `Response Guard`; fresh `runtime-full` image live run `cn-retail-20-v200-multi-b1` **20/20 PASS** (0 violations, 186/186 settled, 0 `UNKNOWN`, ¥0.4679, 190.6 s serial LLM, `SHA256SUMS 69/69 OK`); Offline CI + `test_web_console` **`391 passed, 3 skipped, 0 failed`**, frontend `tsc + vite build` passed |
| **`v1.9.0` efficiency & batched cold index** | 48-row batched cold index, deterministic `plan`/`intent` short-circuits & active-model inheritance; `cn-retail-20-v190-multi-b1` **20/20 PASS** (182/182 settled, 0 `UNKNOWN`, ¥0.4084, 201.3 s) |
| **`v1.8.0` alignment & showcase** | `cn-retail-20-v180-multi-b2` **20/20 PASS** (CNY 0.4614; prior `b1` 15/16 fixed cross-turn citation bug, CNY 0.3729, 0 `UNKNOWN`); exported `11-v180-c16-homepod-return` / `12-v180-c18-ax55-hybrid-rag` and 27s live GIF |
| **`v1.7.0` retrieval & security CI** | `top-8` dual-channel floor RRF (`CN-RAG-30-ZERO` `R@8 0.9000→1.0000`), lossless CPU `Qwen3-Reranker` speedup (`4.98–5.00 s`), 23 adversarial security CI tests, CNY 0.00 |
| **`v1.6.0` hygiene & stress ablation** | Restored `test_retail_confirmation` 81/81; split `web_snapshots`/`web_replay_loader`/`retail_prompts`; added `CN-RAG-30-ZERO` 30-query zero-overlap ablation, CNY 0.00 |
| **`v1.5.0` `RR-CN-K2` & re-validation** | Expanded to 192-entry `RR-CN-K2`; closed `C16`, `C11` & `T07` (`original_query` rerank anchor); 9-case targeted live run **9/9 PASS** (80/80 settled, 0 `UNKNOWN`, CNY 0.1835; archived at `v1.9.0-pre-prune`) |
| **`v1.3.0` 5-case targeted run** | Storage decomposition, 66-entry `RR-CN-K1`, 5 targeted live scenarios **5/5 PASS** (55 settled, 0 `UNKNOWN`, CNY 0.1160) |
| **`v1.2.0` / `v1.2.1` Docker acceptance** | Offline-fixture acceptance passed for Lite single (`:8080`), Full single (`:8081`), Lite dual (`:8082`) & isolated stack (`:8083`); targeted live `R1 + K4` **2/2 PASS** (CNY 0.0431) |
| **Historical baselines (V4 / P5C)** | Historical Chinese SQLite **33/36 (91.67%)**; historical USD/SQLite **9/9** (full reports archived at Git tag `v1.9.0-pre-prune`) |

</details>

> **Denominator note**: All batches have separate denominators. `CN-Retail-20` (20 cases, `k = 1`) and targeted checks are controlled synthetic benchmarks; overall production-scale live-model statistical accuracy remains **`NOT_MEASURED`**.

---

## Architecture

```mermaid
flowchart TD
    UI["React · Customer UI / Developer Workbench"] --> W["FastAPI · Auth / Session / Run Idempotency"]
    W --> G["LangGraph · Request Plan / Context / Skills"]
    G --> A["General · Technical · Billing · Escalation"]
    A --> T["MCP stdio · role-scoped tools"]
    T --> P[("PostgreSQL 17.7 · orders / confirmations / events")]
    W --> P
    G --> C[("PostgreSQL · checkpoints")]
    G -. Full .-> M["Redis working memory · Chroma episodic memory"]
    A -. Full .-> K["RR-CN-K2 (192) · BM25 + Qwen3-Embedding / Chroma"]
    K --> R["top-8 floor RRF + Qwen3-Reranker (5s CPU)"]
    R --> A
    G -. Public FAQ .-> F["Constrained public text stream"]
    F -.-> UI
    F --> V["Response Guard / publication"]
    A --> V
    V --> P
    V --> UI
```

Deep-dive docs: [Architecture](docs/ARCHITECTURE.md) · [Agents](docs/AGENT_DESIGN.md) · [Hybrid RAG](docs/RAG_DESIGN.md) · [Tool security](docs/TOOL_SECURITY.md) · [Streaming](docs/CUSTOMER_STREAMING.md) · [Concurrency](docs/concurrent-runs.md)

---

## Quick start

Use Bash on Linux or WSL with Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 18+ and npm (B and C also require Docker Compose).

### A · Keyless offline replay (1-minute demo)

```bash
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm --prefix web ci && npm --prefix web run build
uv sync --locked
uv run --locked python -m api.web_console
```

Run in a clean shell without `RETAIL_POSTGRES_DSN`, open [http://127.0.0.1:8010](http://127.0.0.1:8010) and choose **Replay** (`录制回放`) to inspect all 13 bundled public traces (including `11-v180-c16-homepod-return` and `12-v180-c18-ax55-hybrid-rag`) with zero API keys or model calls.

### B · Local live run (CNY + PostgreSQL + Multi + Lite)

Follow [docs/POSTGRES_PRODUCT.md](docs/POSTGRES_PRODUCT.md) to save the pinned τ² v2.0.0 Chinese regional file as `$DATA/retail.json`, privately set `RETAIL_POSTGRES_PASSWORD`, `RETAIL_POSTGRES_DSN` and model credentials from [.env.example](.env.example) (**live chat can incur provider charges**):

```bash
uv sync --locked --group postgres
source .venv/bin/activate
docker compose -f compose.postgres.yml up -d --wait

export RETAIL_DATASET=cn-v1 RETAIL_LANGUAGE=zh RETAIL_AGENT_MODE=multi
export RETAIL_RUNTIME_PROFILE=lite RETAIL_POSTGRES_EXECUTOR=1
export RETAIL_SEED_PATH="$DATA/cn.json" RETAIL_POLICY_PATH="$PWD/knowledge/cny/policy.md"
export HARNESS_SEED_PATH="$RETAIL_SEED_PATH" HARNESS_POLICY_PATH="$RETAIL_POLICY_PATH"
python -m evaluation.build_cn "$DATA/retail.json" "$RETAIL_SEED_PATH"
python -m api.postgres_init "$RETAIL_SEED_PATH" --account demo-cn --customer xue_li_9219
uvicorn api.postgres_web:app --host 127.0.0.1 --port 8000
```

### C · Recommended Full stack & Docker Compose

Prepare the MiniLM cache and pinned local `Qwen3-Embedding-0.6B` / `Qwen3-Reranker-0.6B` snapshots per [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md#准备-full-资源). For containerized deployments — Lite single (`compose.product.yml`, `:8080`), Full single (`compose.full.yml`, `:8081`, ≥7.5 GiB RAM recommended), Lite dual (`compose.multi.yml`, `:8082`) and the isolated zero-cost acceptance stack (`:8083`) — see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## Testing and reproduction

```bash
# Offline CI suite (no private datasets, no real LLM calls)
uv run --locked --offline python -B -m pytest -q -rs \
  tests/test_product_evaluation.py tests/test_retail_metrics.py tests/test_retail_ledger.py \
  tests/test_public_stream.py tests/test_retail_plan.py tests/test_runtime_profiles.py \
  tests/test_qwen_reranker.py tests/test_p5c_replay_redaction.py tests/test_auth_security.py \
  tests/test_security_adversarial.py tests/test_cn_market.py tests/test_cn_retail_20.py \
  tests/test_multi_acceptance_guard.py tests/test_public_release.py \
  tests/test_web_console.py

# Zero-cost CN-Retail-20 dry run
uv run --locked python -m evaluation.cn_retail_20_eval --evidence-dir /tmp/cn20-dryrun
```

---

## Project layout

```text
api/           FastAPI backend (PostgreSQL product entrypoint, shared web_core, auth/recovery, console)
agents/        4-role multi-agent orchestration, hook loop, LangGraph workflow, Request Plan, Response Guard
core/          Context engine, intent recognizer, skill loader, web attempts
mcp_tools/     stdio MCP server/client, PostgreSQL/SQLite stores, RR-CN-K2 corpus, Hybrid RAG & Qwen workers
memory/        Redis working memory, Chroma episodic memory & profile validation
monitor/       Live SSE trace spans, performance monitoring & Prometheus metrics
evaluation/    Frozen CN-Retail-20 / CN-RAG-72 / CN-RAG-30-ZERO benchmarks, Docker orchestrator & ledgers
knowledge/     CNY simulated policy (knowledge/cny)
skills/        On-demand runtime policy skills (SKILL.md)
web/           React + TypeScript customer UI, developer workbench, replay exporters & bundled replays
deploy/        Dual-instance offline acceptance stack & deterministic LLM fixtures
tests/         Offline regressions, adversarial security tests, replay redaction & PostgreSQL integration
docs/          Architecture map, agent/RAG/security design, deployment guides & test evidence
```

---

## Scope and limitations

- Sandbox only: no real payments, refund receipts, carriers or live support agents.
- Controlled synthetic benchmarks only: overall production-scale live-model statistical accuracy remains `NOT_MEASURED`.
- Public internet exposure (TLS/WAF), multi-instance Full scaling and high-QPS load testing (single local Qwen worker peaks around ~3.85 GiB RSS) remain unverified. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#架构权衡与生产演进路线) for architectural trade-offs and the production evolution roadmap.

## Credits and license

Built on [OrderWeave](https://github.com/zaughterCoding/OrderWeave) (LangGraph workflow, MCP tool boundary, two-phase confirmed writes and evaluation foundations), extending it with 192-entry Chinese consumer-electronics troubleshooting (`RR-CN-K2`), role isolation, refund-arrival verification, PostgreSQL multi-user session recovery and Docker Compose deployments.

Licensed under [MIT](LICENSE). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [knowledge/cny/LICENSE](knowledge/cny/LICENSE).
