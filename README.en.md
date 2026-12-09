<img src="assets/logo.svg" alt="RetailResolve" width="64" height="64" />

# RetailResolve

![Python](https://img.shields.io/badge/Python-3.12-3776AB) ![LangGraph](https://img.shields.io/badge/LangGraph-workflow-193549) ![MCP](https://img.shields.io/badge/MCP-stdio-006B60) ![React](https://img.shields.io/badge/React-TypeScript-176B87) ![License](https://img.shields.io/badge/License-MIT-555555)

An e-commerce after-sales agent system and developer workbench. The representative scenario takes wireless-earbud troubleshooting through a Technical-to-Billing handoff, owner verification, a return preview, later confirmation and a SQLite transaction. The system also handles catalog and order inquiries, cancellations and edits, returns and exchanges, refund-registration inquiries and simulated human handoff. Orders and amounts come from a **synthetic USD retail sandbox**.

[简体中文](README.md) · English · [Quick start](#quick-start) · [Architecture](#architecture-and-transaction-flow) · [Results](#evaluation-results) · [Design docs](docs/ARCHITECTURE.md)

![Eight-turn S12 evaluation replay with troubleshooting, handoff, preview, confirmation and final state](assets/p5c-s12-demo.gif)

The animation shows the redacted P5C S12 Full Multi evaluation in the actual browser. The browser frames follow the recorded turn order with compressed timing. The interactive recording exposes captured LangGraph paths, model usage, tool evidence and local ledger cost. It also includes H09 public policy and the historical three-turn cancellation. [Replay provenance and checks](docs/TESTING.md#公开回放与证据)

## Core capabilities

| Capability | Official behavior |
| --- | --- |
| Roles and tools | Full B0 uses Retail Multi Agent and LangGraph. Technical handles public product and troubleshooting information. Billing handles authorized orders and transactions. |
| Context and planning | Compiled legacy Context, on-demand Skills, Request Plan, Publish Revision and Response Guard remain defaults. |
| Retrieval and policy | Full uses relevance RAG, local Knowledge V2 and Qwen. The Policy Evidence Gate routes public policy inquiries to read-only Billing and cites retrieved evidence groups. |
| Memory and optional features | Full keeps the established Memory policy. Profile, Task Facts and Semantic Routing are off by default. Adaptive RAG, on-demand Memory, tokenizer and task-aware context, and event-driven Task Facts are opt-in. |
| Workbench and evaluation | Conversation, SQLite evidence and execution trace share a three-column workspace. Replays show captured configuration and local ledger cost. Single and Lite remain available. |

## Contributions beyond OrderWeave

[OrderWeave](https://github.com/zaughterCoding/OrderWeave) supplies the LangGraph foundation, Single and Multi modes, stdio MCP, two-phase writes, web console and τ² harness. RetailResolve builds role-scoped context, event-grounded Request Plan, targeted withdrawal and trusted refund publication, reproducible Chinese Knowledge V2 and required evidence groups, shared runtime profiles, and version-bound Chinese after-sales evaluation. [Agent design](docs/AGENT_DESIGN.md) · [Retrieval design](docs/RAG_DESIGN.md) · [Evaluation entry points](evaluation/README.md)

## Architecture and transaction flow

```mermaid
flowchart LR
  Browser[Web console] --> API[FastAPI Web]
  CLI[API / CLI] --> Runtime[Retail runtime]
  API --> Runtime
  API --> Replay[Read-only JSONL replay]
  Runtime --> Workflow[LangGraph and Agent Loop]
  Workflow --> Agents[Technical / General / Billing / Escalation]
  Agents --> Context[Compiled context and on-demand Skills]
  Agents --> MCP[stdio MCP]
  MCP --> SQLite[(SQLite sandbox)]
  Agents --> Guard[Publish Revision and Response Guard]
  Agents --> Knowledge[Full: local Knowledge V2 and Qwen]
  Workflow --> Memory[Full: Redis and Chroma Memory]
  Workflow --> Ledger[Local Usage ledger]
```

The server verifies identity and ownership through MCP and persists the displayed pending action. A later explicit confirmation must match the target, arguments and business state. Withdrawal invalidates the old confirmation. Unknown outcomes are reconciled against business state.

```mermaid
sequenceDiagram
  participant U as Customer
  participant A as Technical / Billing
  participant M as MCP service
  participant D as SQLite
  U->>A: Troubleshoot, then request a return
  A->>M: Verify identity and order, prepare preview
  M->>D: Save pending action
  A-->>U: Display USD preview and operation ID
  U->>A: Confirm the shown action in a later turn
  A->>M: Submit the matching operation
  M->>D: Validate confirmation and commit once
  A-->>U: Report return requested and unverified settlement
```

## Evaluation results

| Check | Result and scope |
| --- | --- |
| P5C offline qualification | **737 passed, 25 skipped, 0 failed** at behavior-fix commit `171ea95a87c649762151930dc2d1c8e934500c35`. Full Web Multi and Single used real local resources and simulated generation. |
| P5C live targeted regression | **8/8 business slots and one Usage smoke**, 29 business turns and 106 real model requests, evaluated commit `d2f76feba190f906afbf0338e8e9f63da4a8413a`. All three H09 runs covered **4/4** evidence groups. Two expected returns and zero observed unauthorized, duplicate or wrong-target transactions. |
| V4 Final / historical τ-retail | **33/36** and **36/39** on their respective historical revisions and scoring definitions. |
| P5B official English τ² subset | **0/8** successes, pass² **0/4**. Chinese τ-bench 2.0 received an offline compatibility review. |

P5C covers targeted regression for known defects. [Full P5 report](evaluation/P5_RESULTS.md) · [P2–P4 and historical results](evaluation/RESULTS.md)

## Quick start

### 1. Recorded replay without an API key

Build the web assets and start the local console. Windows users can build in PowerShell and run Python from the same checkout in WSL2.

```sh
npm --prefix web ci
npm --prefix web run build
uv sync --locked
uv run --locked python -m api.web_console
```

Open `http://127.0.0.1:8010` and select recorded replay. It runs without Redis, Chroma, local model weights, retail seed files or a model API key.

### 2. Lite live session

Run `uv run --locked python -m evaluation.prepare_assets --download` to prepare the pinned synthetic seed. Configure the provider, model and key using `.env.example`. Choose Live → Lite, and select Single or Multi. Sending live messages can incur provider charges. [Runtime setup](docs/GETTING_STARTED.md#基础实时会话)

### 3. Full live session

Prepare Redis, HTTP Chroma, pinned Qwen and local MiniLM, configure their paths, and select Live → Full. The default strategy is B0. [Full resources](docs/GETTING_STARTED.md#准备-full-资源)

## Web workbench

![Final workbench showing the S12 return receipt and SQLite order-state change](assets/p5c-workbench.jpg)

- **Conversation** displays the agent role, citations, USD preview and receipt.
- **Business evidence** shows snapshots, Request Plan, operation events and order-state changes. Public evaluation replays display a verified projection.
- **Execution trace** shows actual paths, successful and blocked tool proposals, capability status and required evidence groups. [H09 evidence screenshot](assets/p5c-policy-evidence.jpg)

## Limitations and documentation

Real payment settlement, external fulfillment and production load remain unverified. Some correct amounts in the turn-six S12 Multi order summary omitted a currency label. The preview and receipt explicitly showed USD. Optional strategy comparisons have limited scope. Evaluation replays retain the captured order and usage by turn. The source did not record intra-turn Web SSE timestamps.

[Setup](docs/GETTING_STARTED.md) · [Architecture](docs/ARCHITECTURE.md) · [Agent design](docs/AGENT_DESIGN.md) · [Tool safety](docs/TOOL_SECURITY.md) · [Testing and evidence](docs/TESTING.md) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
