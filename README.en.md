<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[中文](README.md) · [Setup](docs/GETTING_STARTED.md) · [Architecture](docs/ARCHITECTURE.md) · [Evaluation](evaluation/RESULTS.md)

RetailResolve is a multi-agent customer support system for e-commerce after-sales service, built on [OrderWeave](https://github.com/zaughterCoding/OrderWeave). Its representative case follows wireless-earbud troubleshooting and user feedback through a Technical-to-Billing handoff, return preview, confirmation, and transaction. It also supports other products and variants, account and order lookups, order cancellations and edits, returns and exchanges, refund registration inquiries, and simulated human handoff. It uses synthetic data and a local SQLite sandbox. External commerce, payment, warehouse, and live support systems are outside the integration scope.

The API, CLI, and live Web sessions use Retail Runtime. The defaults are Multi Agent, LangGraph, compiled context, on-demand skills, Request Plan, Response Guard, and Publish Revision. Retail Single Agent retains retail execution for lightweight use, ablations, and historical reproduction. The public default is Lite. Chinese Full sessions on Web, API, and CLI enable public Knowledge V2, hybrid retrieval, Qwen reranking, Memory, and scoped earbud troubleshooting. Full Web sessions share the public index and inference workers within the app. [Configuration reference](docs/GETTING_STARTED.md#配置参考)

P2 adds local tokenizer observation of final SDK requests and an opt-in context-selection comparison. Lite and Full default to the established compiled context policy. The evaluation separates historical provider Usage from predicted synthetic context lengths. [P2 evaluation](evaluation/RESULTS.md#p2-token-估算与上下文专项)

![Recorded Chinese cancellation conversation](assets/real-model-demo-zh.gif)

The built-in recording plays without provider credentials. [Replay guide](docs/GETTING_STARTED.md#回放与零费用复现) · [Recording metadata](web/replays/06-real-cancel-order-zh.meta.json)

## What RetailResolve adds

OrderWeave already provided LangGraph, single- and multi-agent modes, stdio MCP, two-phase confirmation, the web console, and a τ² harness. RetailResolve adds event-grounded Request Plan progress, targeted withdrawal, unknown-write reconciliation, role-specific context isolation, and deterministic publication of trusted refund facts. It also adds a reproducible Chinese Knowledge V2 corpus, hybrid retrieval with Qwen reranking, and a fixed Chinese after-sales evaluation.

**Stack**　Python 3.12, uv, FastAPI, LangGraph, Anthropic SDK, MCP, SQLite, React, TypeScript, and Vite. Optional retrieval and memory use Redis, Chroma, BM25, MiniLM and Qwen embedding and reranking. [System architecture](docs/ARCHITECTURE.md)

## Run locally

Build the web frontend in PowerShell. Use npm directly on Linux.

```powershell
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

Start the console from WSL2 Ubuntu or Linux with Python 3.12 available.

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

Open `http://127.0.0.1:8010` and choose recorded replay. Live sessions and the regular API and CLI require pinned synthetic assets and local provider configuration. [Setup guide](docs/GETTING_STARTED.md)

## V4 Final evaluation

| Measure | Result |
| --- | --- |
| Strict passes, custom Chinese after-sales matrix | **33/36 (91.67%)**, with three original S09 failures |
| Completion | **36/36 sessions, 105/105 turns, 11/12 scenario types passing all three runs** |
| Local sandbox transactions and MCP | **132 actual forwards**, 9 authorized cancellations, 3 authorized return requests, zero observed unauthorized or duplicate writes in effective slots |
| Context compaction | **24 deterministic events** matched to SDK sends |
| Historical full offline regression | **616 passed, 27 skipped, 0 failed** |

The V4 result combines two execution segments and one independent replacement session. The original interruption remains a separate record, for 37 total session attempts. Scores refer to the [evaluated V4 commit](https://github.com/zzhyyds857857/RetailResolve/commit/90bd4bf59a34fa9a9e3f38c4ea4e066050ecc983). This custom evaluation is separate from official τ-retail scoring. The sandbox uses synthetic data. Local refund registration does not establish external settlement. Production deployment, high concurrency, external payments, and fulfillment remain untested. [Results and limitations](evaluation/RESULTS.md#v4-final-合并结果)

The v1.0.1 candidate asks for both identity details and the order ID when both are missing. It explicitly corrects a reported USD amount when a single cancellation refund matches the original payment exactly. That historical candidate was validated with targeted offline tests, archived-draft replay, and the full pytest suite.

## P5 live evaluation

P5B closed all 26 frozen slots with 613 real model requests. The official English τ² subset recorded 0/8 successes and pass² of 0/4. The Chinese v2.0 compatibility review was offline. Live integration requires tool, task, and scoring adaptation. [P5B results](evaluation/P5_RESULTS.md#p5b-真实批次结果)

P5C completed nine targeted regression slots on a separately frozen revision. All nine passed independent review. H09 covered all four public policy evidence groups. Both earbud return paths submitted one return after a USD 226.49 preview and subsequent confirmation. Full keeps the B0 defaults. The product uses a synthetic USD retail sandbox. [P5C results and limitations](evaluation/P5_RESULTS.md#p5c-真实定向结果)

## Documentation

[Setup and demos](docs/GETTING_STARTED.md) · [Architecture and workflows](docs/ARCHITECTURE.md) · [Agent design](docs/AGENT_DESIGN.md) · [Tool safety](docs/TOOL_SECURITY.md) · [RAG design](docs/RAG_DESIGN.md) · [Testing and evidence](docs/TESTING.md) · [Evaluation entry points](evaluation/README.md)

[MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## Adaptive RAG

Full defaults to `relevance`. Set `RETAIL_RETRIEVAL_STRATEGY=adaptive` to try original-query retrieval, bounded follow-up search, conditional local reranking, and citation checks. Set `RETAIL_ADAPTIVE_RERANK=false` to disable reranking on this path. Lite keeps its existing resource profile. [RAG design](docs/RAG_DESIGN.md) · [Offline evaluation](evaluation/README.md#p3-adaptive-rag)

P4 adds opt-in on-demand Memory recall and event-driven Task Facts for comparing episodic queries, model context and extraction calls. Full keeps its existing Memory policy, with Task Facts, Profile and Semantic Routing disabled by default. [P4 settings and results](evaluation/P4_RESULTS.md)
