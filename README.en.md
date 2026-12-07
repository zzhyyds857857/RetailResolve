<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[简体中文](README.md) · [Demo](#demo) · [Retail capabilities](#retail-capabilities) · [Architecture](#architecture) · [Run locally](#run-locally) · [Validation](#validation) · [Documentation](docs/README.md)

RetailResolve is a **fictional retail after-sales sandbox**. It connects multiple customer goals across turns to orders, pending actions, and business events. The model interprets changes of mind, checks identity and order evidence, and coordinates roles. A local stdio MCP server executes confirmed transactions, and the reply is checked against SQLite facts. The workbench shows model decisions, tool calls, and business changes together.

## Demo

![Real-model replay of a three-turn cancellation](assets/real-model-demo-zh.gif)

This Chinese multi-agent recording ran on `3ab1dab85a80453ef293c95d802c76e451f2cb3b`. Across three turns, DeepSeek `deepseek-flash` verifies identity, displays a preview, processes one synthetic cancellation after a later confirmation, and reports that receipt of funds is unverified. The recording has **16 valid model responses and 5 MCP calls**, tracked as a separate demo. [Public replay](web/replays/06-real-cancel-order-zh.jsonl) · [Recording revision and checksum](web/replays/06-real-cancel-order-zh.meta.json) · [Demo guide](docs/DEMO_ZH.md#真实模型录制)

### Deterministic offline demo

The workbench also includes a scripted replay. Built-in playback requires neither credentials nor external seed data. Rerunning the scripted case uses synthetic assets and local MCP. [Offline JSONL](web/replays/00-cancel-order-zh.jsonl) · [Reproduction](docs/DEMO_ZH.md#零费用复现)

## Retail capabilities

Read operations cover identity lookup by email or name and ZIP, the bound customer's account and orders, public product and variant details, arithmetic, and applicable policy. Optional Technical support covers a fixed earbuds corpus and records troubleshooting feedback. Escalation records a simulated handoff in the sandbox.

| Seven writes | Main constraints |
| --- | --- |
| Cancel an order | The customer's order must be exactly `pending`, with an allowed reason |
| Modify order items | `pending`, with an eligible replacement, price difference, and the customer's payment method checked |
| Modify shipping address | Exactly `pending`, with all required address fields. Item-modified orders are rejected |
| Modify payment | Exactly `pending`, with one original payment record, a different owned method, and adequate gift-card balance where applicable |
| Request a return | `delivered`, eligible order items, and the original payment method or an existing gift card owned by the customer |
| Request an exchange | `delivered`, a different available variant of the same product, and a checked price difference |
| Modify account address | A bound customer account and validated address. This is separate from order shipping address |

Each write requires a preview and a later explicit confirmation. A recorded refund is an entry in the sandbox ledger. External processing and receipt require independent evidence. [Business rules and workflows](docs/BUSINESS_FLOW.md) · [Tool contract](agents/retail_tools.py)

## Architecture

```mermaid
flowchart LR
    Replay["Web replay"] --> Recorded["Recorded events"]
    Web["Web live"] --> Fixed["Fixed profile"]
    Api["API and CLI"] --> Config["Retail environment"]
    Fixed --> R["RetailRuntime"]
    Config --> R
    R --> S["RetailService and LangGraph"]
    S --> Context["Context, Request Plan, Skill"]
    Context --> Agent["Single Agent or multi-Agent roles"]
    Agent --> Loop["AgentLoop and permission hooks"]
    Loop --> MCP["stdio MCP Client and Server"]
    MCP --> SQL["SQLite business state and confirmations"]
    Loop -.-> Rag["Optional RAG"]
    Context -.-> Mem["Optional Memory and Profile"]
    S --> Guard["Response Guard and Publish Revision"]
    SQL --> Guard
    Guard --> Output["Published reply and events"]
```

Web live sessions use a fixed lightweight retail profile. The standard API and CLI configure optional retrieval and Memory through their runtime settings. The standard API and CLI select the legacy general-support path when retail mode is disabled. [System architecture](docs/ARCHITECTURE.md) · [Configuration by entry point](docs/CONFIGURATION.md)

## Core design

| Design | Purpose and implementation |
| --- | --- |
| Agent Loop and LangGraph | The loop exchanges model and tool results. LangGraph handles turn state, confirmation interrupts, and recovery. [Agent design](docs/AGENT_DESIGN.md) |
| Role collaboration and Request Plan | General handles ordinary inquiries, Technical handles limited troubleshooting, Billing handles after-sales transactions, and Escalation records simulated handoffs. Request Plan tracks separate goals using order ownership and business events. [Routing and planning](docs/AGENT_DESIGN.md#langgraph-与角色协作) |
| Dynamic Skill and context | Skills supply applicable operation rules on demand. Compiled context preserves tool exchanges and isolates private data from Technical. [Context](docs/CONTEXT_MEMORY.md) |
| MCP, confirmation, and idempotency | Local MCP checks identity, ownership, action state, and confirmation. Withdrawal invalidates an operation. An unknown write result stops automatic resending. [Tool security](docs/TOOL_SECURITY.md) |
| RAG, Memory, Profile, and Task Facts | Optional hybrid retrieval merges dense and BM25 candidates with RRF and can use Qwen reranking. Redis working memory, profiles, and stated facts have separate scopes. [RAG](docs/RAG_DESIGN.md) · [Context and Memory](docs/CONTEXT_MEMORY.md) |
| Response Guard and Publish Revision | Published claims are checked against tool results, visible previews, and business events. Configured triggers can request one budgeted revision. [Publication checks](docs/TOOL_SECURITY.md#response-guard-与-publish-revision) |
| Deterministic context compaction | With compiled context and a client-supplied input projection ceiling, oversized requests can omit repeated historical snapshot fields while preserving current state and business evidence. [Trigger and scope](docs/CONTEXT_MEMORY.md#请求压力下的确定性精简) |
| Deterministic refund publication | The service uses the bound user’s verified order and SQLite refund records to publish the registered amount, verified payment method if available, and unconfirmed receipt status. [Refund publication](docs/TOOL_SECURITY.md#退款事实发布) |
| Observability and Eval | The workbench streams steps, calls and SQLite snapshots. The evaluation harness separates scenario slots, usage, state, and scoring. [Evaluation methods](evaluation/README.md) |

### Two-phase writes

The runtime verifies identity and targets, then displays a server-generated preview. MCP checks the state and authorization again when a later user message confirms. The published reply can be checked against the order and operation event. Other diagrams cover targeted withdrawal, Technical-to-Billing handoff, and uncertain write results. [Business workflows](docs/BUSINESS_FLOW.md)

## Origin and changes

The imported OrderWeave already had LangGraph, stdio MCP, single/multi-agent paths, seven writes, two-phase confirmation, a web console, and a τ² harness. RetailResolve fixed stale withdrawal authorization, unsafe reattempts after unknown results, Web MCP teardown, and gaps in response evidence. It strengthened target association, Technical isolation, monitoring, and recovery, and added reproducible Chinese Knowledge V2, limited Support, a real-model replay, and pinned Chinese evaluation scenarios. [Comparison and evidence](docs/PROJECT_EVOLUTION.md)

## Technology stack

Python 3.12, uv, FastAPI, LangGraph, Anthropic SDK, stdio MCP, and SQLite form the core. The Web app uses React, TypeScript, and Vite. Optional retrieval and Memory use Redis, Chroma, MiniLM ONNX, BM25, and Qwen Embedding/Reranker. Evaluation uses pytest, SDK mock transport, and optional isolated τ² workers. [Locked dependencies](pyproject.toml) · [Web manifest](web/package.json)

| Directory | Responsibility |
| --- | --- |
| `agents/`, `core/` | Turns, roles, routing, planning, context, and Skills |
| `mcp_tools/`, `skills/` | Retail tools, SQLite transactions, retrieval, and operation guides |
| `memory/`, `knowledge/`, `monitor/` | Memory, facts, public evidence, and events |
| `api/`, `web/` | Standard API, CLI, workbench, and replays |
| `evaluation/`, `tests/`, `docs/` | Evaluation entry points, verification, and technical documentation |

## Run locally

### Workbench controls

Switch between recorded and live sessions. In replay, select a turn to inspect model events, tool calls, publication checks, and SQLite field changes. Newly created live sessions use the selected single- or multi-agent mode.

### Play a replay without credentials

Build the locked frontend from Windows PowerShell:

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

From WSL2 Ubuntu in the same checkout with Python 3.12:

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

Open `http://127.0.0.1:8010` and select a recorded replay. [Windows and WSL setup](docs/GETTING_STARTED.md#无密钥播放-web-回放)

### Start a live session, API, or CLI

Prepare pinned τ² synthetic assets and the sample configuration:

```bash
uv run --locked python -m evaluation.prepare_assets --download
test -f .env || cp .env.example .env
```

Set the local model, credentials, and endpoint as described in the [run guide](docs/GETTING_STARTED.md#基础实时会话). Use Live mode for a Web conversation. For the standard retail API or CLI, set `RETAIL_MODE=true`, the pinned assets, an explicit budget, and both per-million-token rates:

```bash
# API
uv run --locked python -m api.main

# CLI
uv run --locked python -m api.main --cli
```

### Optional features

| Feature | Web live sessions | Standard retail API and CLI |
| --- | --- | --- |
| LangGraph, compiled context, on-demand Skills, Request Plan, publish revision | Fixed on | Enabled by the example and configurable |
| Memory, Profile, Task Facts, Knowledge, Semantic Routing, Support | Fixed off | Disabled by the example and available with explicit settings and assets |
| Recorded replay | Available without provider credentials | Play through the workbench |

The full optional RAG/Memory configuration needs Redis, HTTP Chroma, MiniLM, and pinned Qwen workers. Compose publishes Redis `6380:6379` and Chroma `8002:8000` without specifying a loopback binding. Use an isolated local network or explicitly restrict the listeners. [Optional setup](docs/GETTING_STARTED.md#启用可选-rag-和-memory) · [Ports and exposure](docs/CONFIGURATION.md#监听端口与服务暴露)

## Validation

The accepted business code is `8f364f130771493f45f1e86dc4c3e6d6d46738c1`, Git Tree `8d71facfdeba2e6066e94925e0b66cc9a123d771`.

| Verification | Result |
| --- | --- |
| PR #59 full offline pytest | **616 passed, 27 skipped, 0 failed**. Targeted offline regression recorded 264 passed, 17 skipped, 0 failed. |
| PR #59 post-merge GitHub Offline CI | Six-module, asset-free subset: **203 passed, 10 skipped**. [Run](https://github.com/zzhyyds857857/RetailResolve/actions/runs/47618785541) |
| V4 Final custom Chinese repeatability evaluation | **33/36 strict passes (91.67%)**, 36/36 complete sessions and 105/105 turns. All three runs passed for 11/12 scenario types. Two execution segments with one fresh replacement session. [V4 Final results](evaluation/RESULTS.md#v4-final-合并结果) |
| Historical V3 custom Chinese repeatability evaluation | **26/36 strict passes (72.22%)**, with all three runs passing for 7/12 scenario types. |
| Historical PR #58 targeted real-model evaluation | **11/15 strict passes**, with 15/15 sessions and 51/51 turns completed. S12, S05, and S06 each passed 3/3. |
| PR #59 real-model refund smoke | **2/2**. Both colloquial questions kept the verified order and published its local refund record with receipt explicitly unconfirmed. |

The sandbox uses synthetic retail data. Cancellations and return requests change local business state. Refund records establish local registration only. External processor acknowledgments, independent external refund IDs, and links to original payment transactions are unavailable. Deterministic publication applies to recognized refund fact queries, including the two added utterances and their punctuation variants. Production deployment, high concurrency, and external transactions remain untested. Each evaluation is reported against its own revision. [Test report](docs/TEST_REPORT.md#最终业务基线) · [Historical results](evaluation/RESULTS.md#自建中文真实模型重复性与专项评测) · [Evidence index](docs/EVIDENCE_INDEX.md)

## Documentation

[Documentation index](docs/README.md) · [Evidence index](docs/EVIDENCE_INDEX.md) · [Test runbook](docs/TEST_RUNBOOK.md)

RetailResolve is based on [OrderWeave](https://github.com/zaughterCoding/OrderWeave), imported at `d9fee3964ba4598a6da715c0c5ca1efb65de374c`. [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
