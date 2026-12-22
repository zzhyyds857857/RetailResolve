<img src="web/public/logo.svg" alt="RetailResolve" width="48" height="48">

# RetailResolve

[简体中文](README.md) · English · [Setup](docs/POSTGRES_PRODUCT.md) · [Docker deployment](docs/DEPLOYMENT.md) · [Test evidence](docs/TESTING.md)

An AI support desk for consumer electronics and smart home products. Customers can troubleshoot a device, look up products and orders, request a cancellation, return or exchange, and check a refund in the same conversation. They can review or withdraw a proposed change before confirming it.

**Synthetic retail sandbox.** The Chinese demo uses CNY orders and simulated policies. Refunds, payment methods and human handoffs are sandbox records. No payment processor, carrier or live support desk is connected.

![Live DeepSeek consumer UI demo: HomePod mini 192-entry RR-CN-K2 5s rerank to confirmed return and Archer AX73 OOS refusal](assets/live-demo-cn-v180.gif)

*Consumer UI captured live (27s walkthrough) · Chinese CNY PostgreSQL Full stack · real DeepSeek `deepseek-flash` execution (HomePod mini USB orange-light troubleshooting via 192-entry `RR-CN-K2` citing `RRCN.K2.M2F4S1` → compound return preview CNY 1,099.00 with unverified-arrival boundary → confirmed single PostgreSQL write + Archer AX73 OpenWrt flashing `τ=0.50` zero-leak refusal).*

## From troubleshooting to a return

The following AirPods 4 walkthrough illustrates the end-to-end flow (completed by DeepSeek `deepseek-flash` in the controlled `v1.2.0` targeted check `R1` and the `v1.3.0` 5-case targeted check `R1_natural`, covering two-stage preview, single MCP submission, and PostgreSQL final-state verification; see Evidence and limits below).

1. **“My earbuds won’t connect.”** Ask for the model when unclear. Technical uses applicable guidance. Support distinguishes suggested steps from steps the customer says they tried.
2. **“I tried everything. I want a return.”** Billing checks ownership and the matching item. The return preview for demo order `#W9800000` shows **CNY 899.00** and the original payment method.
3. **Confirm or withdraw.** On explicit confirmation in a later turn, the system rechecks the preview and order version before recording the return request in PostgreSQL. A submitted return, a recorded refund and receipt of funds are separate facts.

## Architecture

```mermaid
flowchart TD
    UI["React · Customer"] --> W["FastAPI · Auth / Session / Run"]
    W --> G["LangGraph · Request Plan / Context / Skills"]
    G --> A["General · Technical · Billing · Escalation"]
    A --> T["MCP stdio · scoped tools"]
    T --> P[("PostgreSQL · orders / confirmations / events")]
    W --> P
    G --> C[("PostgreSQL · checkpoints")]
    G -.-> M["Full · Memory / Redis / Chroma"]
    A -.-> K["Full · BM25 + Qwen Embedding / Chroma"]
    K --> R["RRF + Qwen Reranker"]
    R --> A
    G -.-> F["Public FAQ · constrained text stream"]
    F -.-> UI
    F --> V["Response Guard / publication"]
    A --> V
    V --> P
    V --> UI
```

Dashed edges are conditional. Only eligible public troubleshooting can show constrained text before publication. The final reply replaces the preview. Private order and transaction drafts stay internal.

- **Multiple goals and permissions.** Request Plan tracks unfinished work. Roles receive scoped context and load skills on demand. MCP checks identity, order ownership and confirmation.
- **Models and evidence.** The Chinese corpus has expanded to [`RR-CN-K2`](mcp_tools/model_knowledge.py) (**192** original structured Chinese troubleshooting entries: 6 models × 32 entries across two earbuds, two smart speakers and two routers, preserving all 66 legacy `RRCN.K1.*` IDs and adding 126 `RRCN.K2.*` fine-grained & distractor entries). Full mode applies a **32-candidate single-model coarse filter**, `BM25 + Qwen3-Embedding-0.6B` with a **dual-channel `top-8` floor RRF** (`Dense Top-5 + BM25 Top-3`), and lossless CPU-accelerated `Qwen3-Reranker-0.6B` (`sdpa` + shared prefix KV-cache + 2-label projection, ~4.98s mean per rerank, anchored to `original_query`, `τ = 0.50` OOS cutoff). Direct public guidance is counted separately from retrieval.
- **Recovery and duplicate prevention.** HTTP idempotency keys link a Run to its Attempt. After a disconnect, clients read the original Run. Row locks, order versions and operation IDs protect writes. Uncertain outcomes require reconciliation.

[Architecture](docs/ARCHITECTURE.md) · [Agents](docs/AGENT_DESIGN.md) · [Retrieval](docs/RAG_DESIGN.md) · [Tool permissions](docs/TOOL_SECURITY.md) · [Streaming](docs/CUSTOMER_STREAMING.md) · [Concurrency](docs/concurrent-runs.md)

## Quick start

Use Bash on Linux or WSL with Python 3.12, uv, Node.js and npm. B and C also require Docker Compose.

### A · Keyless historical replay

```bash
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm --prefix web ci
npm --prefix web run build
uv sync --locked
uv run --locked python -m api.web_console
```

Use a clean shell without `RETAIL_POSTGRES_DSN`. Open [the developer workbench](http://127.0.0.1:8010) and select recorded replay (录制回放). Bundled public replays (`web/replays/`, including `11-v180-c16-homepod-return` for the `v1.8.0` CNY HomePod mini compound return flow, `12-v180-c18-ax55-hybrid-rag` for `v1.8.0` Archer AX55 192-entry Hybrid RAG, plus `09-v120-r1-airpods-return`, `10-v120-k4-hybrid-rag`, historical `07-p5c-s12-multi`, `08-p5c-h09-policy`, `06-real-cancel-order-zh`, and scripted demos) require no model key or model calls.

### B · PostgreSQL + Multi + Lite

Clone and build the frontend as in A. Use a fresh, dedicated database. Defaults are `usd-v1` and Chinese Multi + Lite. This example explicitly selects `cn-v1`. Keep the USD volume separate.

1. Follow the [asset and startup guide](docs/POSTGRES_PRODUCT.md) to save the pinned τ² v2.0.0 Chinese regional file as `$DATA/retail.json`. Set `DATA` to an absolute, writable directory outside the repository.
2. Set `RETAIL_POSTGRES_PASSWORD` and `RETAIL_POSTGRES_DSN` privately in the shell. The default server is `127.0.0.1:55432`, with user and database both named `retailresolve`.
3. Configure `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` and `LLM_MODEL` as in [.env.example](.env.example). **Live chat can incur provider charges.**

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

Choose a password during initialization and sign in as `demo-cn` at the [customer UI](http://127.0.0.1:8000). Build the seed and create the account once. For restarts keep the environment and run only the last line. Lite does not initialize the full knowledge base, Support or Memory.

### C · Recommended demo · CNY + PostgreSQL + Multi + Full + relevance

Stop the Web process from B and keep its environment and database. Prepare the MiniLM cache, Qwen Embedding and Reranker snapshots and a separate worker using [Full setup](docs/GETTING_STARTED.md#准备-full-资源). Configure Redis and HTTP Chroma on ports 6380 and 8002 by default. Use an isolated network. Skip the first line if those services are already running.

```bash
docker compose -f compose.yml up -d redis chromadb
export RETAIL_RUNTIME_PROFILE=full RETAIL_RETRIEVAL_STRATEGY=relevance
uvicorn api.postgres_web:app --host 127.0.0.1 --port 8000
```

Return to [port 8000](http://127.0.0.1:8000). SQLite and the earlier workbench support historical reproduction. Single is an ablation option. Adaptive retrieval/context, tokenizer context, on-demand episodic memory (`on_demand`), semantic routing, profiling and Task Facts are off by default (both context and memory strategies default to `legacy`). The steps above launch the Web process directly on the host; for the three formal Docker Compose deployments—single-instance Lite (`compose.product.yml`, `:8080`), single-instance Full (`compose.full.yml`, `:8081`, ≥7.5 GiB RAM recommended, verifying full Agent/RAG/Memory), and dual-instance Lite (`compose.multi.yml`, `:8082`, verifying distributed coordination and reliability)—plus the isolated zero-cost acceptance stack (`:8083`, dedicated acceptance volumes and `internal` egress-blocked backend network), see [Docker deployment](docs/DEPLOYMENT.md).

## Evidence and limits

| Scope and revision | Result |
|---|---|
| [V4 Final](evaluation/RESULTS.md#v4-final-合并结果) · `90bd4bf` | Historical Chinese synthetic cases, **33/36 (91.67%)** strict passes |
| [P5C](evaluation/P5_RESULTS.md#p5c-真实定向结果) · `d2f76fe` | Historical USD / SQLite, **9/9** after independent review, including 8 business slots and 1 smoke check |
| PostgreSQL CNY · `4b58330` | Real components with offline HTTP model fixtures. M01 three-turn cancellation and K1 public streaming passed |
| DeepSeek · `19b1ba2` → `a54d2a6` | Tool block passed. The original stream hit the output limit. One retest passed · PASS_AFTER_RETEST |
| Live business run · `a54d2a6` | **NOT_MEASURED** · Evaluation concurrency conflict stopped the run. 1 FAIL, 19 NOT_RUN, no completed case |
| Docker Compose & `v1.2.0` RC real-component acceptance · `PR #84–#86` + `fix/final-release-readiness` | Zero-cost offline-fixture acceptance passed for single Lite (`:8080`), single Full (`:8081`, including `evaluation.cn_retrieval` fixed-corpus **12/12 positive, 3/3 negative**), dual Lite (`:8082`), and isolated acceptance stack (`:8083`); latest `v1.2.0` RC images verified in isolated stacks for PostgreSQL integration (`23 passed, 1 skipped` Lite/CN + `1 passed` `test_cn_full_case`), K4 real Hybrid RAG + Qwen Reranker (3/3 hits + 5/5 negatives empty), and Chinese policy Q&A (cn-v1 Lite/Full & USD compat); dual Full, public deployment, production HA and large-scale QPS load tests remain unverified |
| `v1.2.0` targeted live-model check · `e6c09138` (main batch `v1.2.0-live-r1k4-b6`) | DeepSeek `deepseek-flash`, **`R1 + K4` both PASS** (22 settled requests, `UNKNOWN = 0`, CNY 0.0431; combined `b3+b4+b6` total 45 requests, CNY 0.1006). `R1` completed AirPods 4 (`#W9800000`) troubleshooting → return preview → confirmed single MCP write with PostgreSQL final state `return requested`; `K4` exercised autonomous Hybrid RAG (`BM25 + Qwen3-Embedding + Chroma + RRF + Qwen3-Reranker`) with zero degradation, matching `RRCN.K1.M4F0S0/S1/S2` and zero fabricated citations. **Targeted 2-case verification only; not a large-scale statistical accuracy rate** |
| `v1.2.1` Chinese boundary fixes · `99cfe7b1` | Fixed Chinese order-before-verb target extraction in `agents/retail_plan.py` (surfaced by `v1.2.0` batch `b4`) and `cn-v1` model troubleshooting guidance guard; local offline CI regression **`532 passed, 8 skipped, 0 failed`** (no paid live-model re-run on `v1.2.1`) |
| `v1.3.0` polish & 5-case targeted live check · `0cbfb44` (batch `v1.2.2-live-targeted-b1`) | Full offline regression **`979 passed, 56 skipped, 0 failed`** (Offline CI subset `568 passed, 7 skipped, 0 failed`); offline ablation (`evaluation.cn_rag_ablation`) on the 66-entry `RR-CN-K1` corpus improved Recall@3 / cross-model leakage / negative rejection from `63.19% / 45.83% / 0%` (`bm25_unfiltered`) to `100% / 0% / 100%` (`hybrid_rrf_scoped`). In an ephemeral isolated PostgreSQL/Redis/Chroma Full stack with DeepSeek `deepseek-flash`, all 5 targeted live scenarios passed (**5/5 PASS**): `R1_natural`, `M_addr`, `W_withdraw`, `K4_expanded` (full BM25 + Qwen3-Embedding + Chroma + RRF + Qwen3-Reranker chain on new `M4F2` entries), and `K_neg` (multi-model/unlisted refusal with zero leakage); 55 settled requests, `UNKNOWN = 0`, conservative peak ledger **CNY 0.1160** (hard cap CNY 0.50). **Targeted 5-case verification only; not a large-scale statistical accuracy rate** |
| [`CN-Retail-20`](evaluation/CN_RETAIL_20_RESULTS.md) Chinese benchmark & `Single vs Multi` ablation (batches `cn-retail-20-multi-b2` / `cn-retail-20-single-b1`) | Frozen 20-task / 43-turn benchmark (`cn-v1` + PostgreSQL + 66-entry `RR-CN-K1`, isolated Docker Full stack, DeepSeek `deepseek-flash` `k = 1`). **Multi**: **19/20 PASS (95.0%)**, 0 safety violations, 0 `UNKNOWN`, 232 requests, CNY 0.4236 (88.18% cache hit); **Single**: **19/20 PASS (95.0%)**, 0 safety violations, 0 `UNKNOWN`, 195 requests (-15.9%), CNY 0.3520 (-16.9%, 90.98% cache hit). Both complementary misses (`C16` Multi write-tool pruning on compound intent; `C11` Single re-asking identity on a bound session) had 0 unauthorized writes. **Controlled `k = 1` 20-task benchmark only** |
| `v1.5.0` bug closures, `RR-CN-K2`, [`CN-RAG-72`](evaluation/CN_RAG_ABLATION_RESULTS.md) ablation & [9/9 targeted live validation](evaluation/V150_LIVE_VALIDATION.md) · `6ebea27` (batches `v150-targeted-live-b1/b2`) | Closed `C16` (Multi compound intent), `C11` (Single bound identity) and `T07` (reranker anchored to `original_query`); expanded KB to **192-entry `RR-CN-K2`** with 32-candidate single-model coarse filtering. Zero-cost local Qwen 4-way ablation (`CN-RAG-72`, 54 pos + 18 neg): `Hybrid + Qwen3-Reranker (τ=0.50)` led with **Recall@1 `0.9630` / Recall@3 `1.0000` / MRR@5 `0.9815` / NDCG@5 `0.9826`**, 0% cross-model leakage, 100% unlisted refusal, and 37.5% known-model OOS rejection (0 positive loss). Isolated live re-validation (`C16` + `C11` + `T01–T07`) closed **9/9 PASS** (80/80 settled, `UNKNOWN = 0`, **CNY 0.1835**). **Targeted 9-case verification only** |
| `v1.6.0` test hygiene, bounded refactoring & [`CN-RAG-30-ZERO`](evaluation/CN_RAG_ABLATION_RESULTS.md#5-v160-零词面重合口语压测消融cn-rag-30-zero30-题0-api-费用) zero-overlap RAG stress ablation (0 API cost) | Cleaned 6 retired `api.main` references in `tests/test_retail_confirmation.py` (3 migrated / 3 removed, **81/81 passed**); extracted `api/web_snapshots.py`, `api/web_replay_loader.py` and `agents/retail_prompts.py` with full top-level re-exports; Offline CI + `test_cn_retail_20` + `test_web_console` **599 passed, 7 skipped, 0 failed**, frontend `tsc --noEmit` + Vite build passed. Added frozen 30-query zero-overlap colloquial stress set (30/30 `0.00%` title+symptom bigram overlap; `3.63%` avg full-doc overlap); `--network none` local Qwen 4-way ablation (CNY 0.00): `BM25 only` R@1 `0.3000` → `Dense only` `0.6667` → `Hybrid (RRF)` `0.4000` → **`Hybrid + Qwen3-Reranker` `0.9000` (+60.00 pp vs BM25 / +23.33 pp vs Dense), Recall@3 `0.9667`, Recall@5 `1.0000`, MRR@5 `0.9344`** (zero loss at `τ = 0.50`) |
| `v1.7.0` `top-8` dual-channel floor RRF, lossless `Qwen3-Reranker` CPU acceleration & adversarial security CI (0 API cost) | Eliminated 3 `top-8` truncation misses on `CN-RAG-30-ZERO` (`Dense Top-5 + BM25 Top-3` floor raised `R@8` from `0.9000` to **`1.0000`** with zero loss on `CN-RAG-72`); accelerated `Qwen3-Reranker-0.6B` with `float32 + sdpa + batch=8 + shared prefix KV-cache + 2-label projection` (0 new deps; empirically rejected slow emulated `bf16` and calibration-breaking dynamic `INT8`), cutting production `top-8` rerank latency to **`4.98–5.00 s`** (~4.8× faster than `v1.6.0` `top-16`, 2.4× faster than `top-8` baseline; `3,853.9 MiB` peak RSS): `CN-RAG-72` R@1 `0.9630` / NDCG@5 **`0.9855`** / 3/8 OOS rejection (6-decimal match), `CN-RAG-30-ZERO` R@1 rose to **`0.9333` (28/30)** / MRR@5 **`0.9511`** (0 loss at `τ = 0.50`). Added 23 asset-free adversarial security tests (`tests/test_security_adversarial.py`) to Offline CI and a 5-minute main-path map in `docs/ARCHITECTURE.md`; Offline CI 21 modules + `test_cn_retail_20` + `test_web_console` **`624 passed, 7 skipped, 0 failed`**, `test_retail_confirmation` **81/81 passed** |
| `v1.8.0` current-stack [`CN-Retail-20`](evaluation/CN_RETAIL_20_RESULTS.md#0-v180--v190-现行-full-栈对齐与效率优化对照2026-12-22192-条-rr-cn-k2) alignment & showcase assets (batch `cn-retail-20-v180-multi-b2`) | Re-ran the frozen 20-task / 43-turn benchmark on the current `v1.7.0` Full stack (192-entry `RR-CN-K2` + `top-8` dual-channel floor RRF + 5s lossless Qwen reranker + `C16` compound-intent fix) in an ephemeral isolated Docker stack (DeepSeek `deepseek-flash`, `k = 1`): **Multi `20 / 20 PASS (100.0%)`**, 0 safety violations, 0 `UNKNOWN`, 229/229 settled, **CNY 0.4614** (88.09% cache hit; prior batch `b1` passed 15/16 and surfaced a cross-turn evaluator citation bug fixed before `b2`, CNY 0.3729, combined CNY 0.8343, 0 `UNKNOWN`). Exported 2 sanitized public replays (`11-v180-c16-homepod-return`, `12-v180-c18-ax55-hybrid-rag`) from sealed `b2` evidence, captured an updated consumer UI GIF (`assets/live-demo-cn-v180.gif`, 27s / 293.5 KB), and removed the legacy `v1.3.0` GIF; Offline CI 21 modules + `test_cn_retail_20` + `test_web_console` **`625 passed, 7 skipped, 0 failed`**, `test_retail_confirmation` **81/81 passed**, frontend `tsc --noEmit` + Vite build passed. **Controlled `k = 1` 20-task benchmark only** |
| `v1.9.0` batched cold indexing, safe `plan`/`intent` short-circuit & multi-turn model inheritance (batch `cn-retail-20-v190-multi-b1`) | Batched `KnowledgeBase.upsert_evidence` (48 rows/batch) to eliminate 180s cold-index timeout risk on 197 rows (`--internal` Chroma verified `178.6 s` cold build / `0.03 s` idempotent no-op); added deterministic short-circuits for low-ambiguity `plan`/`intent` stages and guarded multi-turn active-model inheritance with `original_query` rerank anchoring and adversarial tests. Same-stack `CN-Retail-20` Multi re-run (DeepSeek `deepseek-flash`, `k = 1`) held **`20 / 20 PASS`**, 0 safety violations, 0 `UNKNOWN`, cutting total LLM requests from `229` to **`182` (-20.5%)** (`plan` `43→27`, `intent` `32→2`, zero reduction to `roles`/`confirm`), LLM wait time by **-16.9%**, and conservative peak cost from CNY 0.4614 to **CNY 0.4084 (-11.5%**, 89.51% cache hit); Offline CI 21 modules + `test_cn_retail_20` + `test_web_console` **`629 passed, 7 skipped, 0 failed`**, `test_retail_confirmation` **81/81 passed**. **Controlled `k = 1` 20-task benchmark only** |

Results have separate denominators. `v1.2.0` (2 cases), `v1.3.0` (5 cases), `CN-Retail-20` (20 cases `k = 1`, historical 66-entry and `v1.8.0` 192-entry runs reported separately) and `v1.5.0` (9 targeted cases) are controlled synthetic benchmarks, so overall large-scale live-model statistical accuracy remains **NOT_MEASURED**; public deployment, production HA and large-scale load tests remain unverified. See [test evidence](docs/TESTING.md), [Docker deployment](docs/DEPLOYMENT.md) and [evaluation methods](evaluation/README.md).

## Credits and license

Built on [OrderWeave](https://github.com/zaughterCoding/OrderWeave), including its LangGraph workflow, MCP integration, two-stage writes and evaluation foundations. RetailResolve adds Chinese model-specific troubleshooting, role isolation, refund verification and PostgreSQL session recovery for multiple users.

[MIT](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [τ² MIT](knowledge/cny/LICENSE) · [Model and source references](mcp_tools/model_knowledge.py)
