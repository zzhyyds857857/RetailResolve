<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[简体中文](README.md) · [Fixed Chinese demo](docs/DEMO_ZH.md) · [Architecture](#architecture) · [Run locally](#run-locally) · [Validation](#validation) · [Documentation](docs/README.md)

RetailResolve is a customer-service agent workbench for a fictional retail sandbox. It can verify a customer, look up their orders, prepare a change, and execute it through local MCP after explicit confirmation in a later turn. The console shows the reply, tool trace, and SQLite business records so readers can check what happened at each step.

![Chinese replay showing an order preview, explicit confirmation, cancellation, and status lookup](assets/demo-zh.gif)

Scripted model responses, real local MCP, and isolated SQLite produced the fixed Chinese recording. The console plays the recorded session, and the demo guide explains how to rerun the scenario. [Original recording](web/replays/00-cancel-order-zh.jsonl) · [Demo guide](docs/DEMO_ZH.md)

## Architecture

```mermaid
flowchart LR
    U["Web / API / CLI"] --> W["LangGraph session workflow"]
    W --> A["Single agent or retail multi-agent"]
    A --> M["Local stdio MCP"]
    M --> S["SQLite transactions"]
    S --> G["Response Guard"]
    G --> U
```

A single retail agent can handle the full workflow. In multi-agent mode, LangGraph selects a primary role for the current task, with separate tool permissions for supporting roles. Request Plan tracks individual tasks and uses business evidence to associate them with orders. The legacy general customer-service mode retains its original scoring and collaboration logic. The role and tool boundaries below apply to retail mode.

| Retail role | Responsibility |
| --- | --- |
| General | Intake, identity verification, the customer's order lookup, policy questions, and clarification |
| Technical | Public catalog lookup and calculation, plus applicable knowledge retrieval when limited earbud support is enabled |
| Billing | Transactions, returns, exchanges, and order changes using tools subject to server-side confirmation |
| Escalation | Records a simulated handoff in the sandbox for eligible requests |

Retail intent routing applies the same role policy after local semantic acceptance, fallback, or semantic routing being disabled. Clear standalone catalog queries can go to Technical. The relevant business role handles policy, order, and mixed requests. Pending confirmation, handoff, limited earbud support, and monitor degradation also inform routing. Technical's tool scope and model input are restricted in primary and supporting roles. The model receives the current question and allowed public or support evidence. Private order history, summaries, memory, and handoff content are isolated.

### Two-phase writes

1. On-demand Skills supply policy and operating instructions. SkillGate requires the corresponding Skill before protected write tools can run.
2. The MCP server checks session identity and order ownership, prepares the full change, and waits for explicit confirmation in a later turn.
3. The server checks authorization and arguments again, then applies transactional and idempotency safeguards. Withdrawal invalidates pending authorization. An uncertain write stops tool calls for the current turn and leaves reconciliation to persistent business evidence.

Response Guard checks replies against tool results and business events. Order status, refund records, and handoffs are sandbox facts. Actual settlement, email delivery, and human pickup require independent verification. [Skill and tool audit](docs/RETAIL_SKILL_AUDIT.md)

## Technology stack

Python 3.12, FastAPI, LangGraph, local stdio MCP, SQLite, React, TypeScript, and Vite. Redis and ChromaDB are optional services. [Compose configuration](compose.yml)

## Run locally

Build the frontend in Windows PowerShell.

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

Open the same checkout from WSL2 Ubuntu, install the locked Python dependencies, and start the backend.

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

Visit `http://127.0.0.1:8010`. The built-in recording plays without model credentials, external seed data, Redis, ChromaDB, or a local retrieval model. Reruns use pinned τ² assets. Run `uv run --locked python -m evaluation.prepare_assets` to verify them and add `--download` for initial retrieval. [Reproduction commands](docs/FINAL_ACCEPTANCE.md#当前冻结版复现入口)

Start the API with `uv run --locked python -m api.main`, which defaults to port `8000`. Add `--cli` for the terminal client. Live model sessions use explicit provider, model, and budget configuration. [Environment example](.env.example)

### Workbench controls

The session source selects Live or Replay. In Live mode, switching between single agent and multi-agent starts a fresh session. Replay retains the recorded language, architecture, and events. Use playback, pause, restart, and speed controls, then select a turn to inspect its trace and SQLite snapshot. The business pane shows preparation, confirmation, execution, and field-level changes.

The default Simplified Chinese selection is the three-turn **scripted model demo**. The model steps use scripted responses and the project runs LangGraph, MCP, Response Guard, and the isolated SQLite database. Replay reads the saved events. [Chinese demo guide](docs/DEMO_ZH.md)

### Real-model demo

In Replay, select **Verified model recording · Three-turn order cancellation**. The Chinese multi-agent session used DeepSeek's official compatible endpoint and returned the model ID `deepseek-flash`. Sixteen model responses and five stdio MCP calls drove the sandbox workflow. The first turn previews the cancellation and leaves the order `pending`, the second cancels exactly once after explicit confirmation, and the third reads back the cancellation and explains that refund receipt is unverified.

The local ledger recorded CNY 0.01856924 against a CNY 0.45 session cap. Replay needs no provider credentials. The verification covers this three-turn sandbox scenario. [Recording and reconciliation notes](docs/DEMO_ZH.md#真实模型录制) · [Published events](web/replays/06-real-cancel-order-zh.jsonl) · [Provenance and SHA-256](web/replays/06-real-cancel-order-zh.meta.json)

![Actual DeepSeek replay with conversation, MCP results, and SQLite changes](assets/real-model-demo-zh.gif)

## Validation

The frozen business commit [`41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e`](https://github.com/zzhyyds857857/RetailResolve/commit/41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e) recorded **329 passed, 1 skipped, and 0 failed** in the full WSL pytest suite. The skipped test requires a Windows memory API. Coverage includes Technical tool and context isolation, retail routing, seven transaction writes, Task 11, and the fixed Chinese demo. The 162 paired routing records are deterministic scripted tests. Live semantic classification, paid model results, and production services remain unverified. [Final acceptance](docs/FINAL_ACCEPTANCE.md)

The `main` commit that merged the final acceptance documentation is `28804420ebc6b17d206d98d637ad201133654368`. The business freeze and documentation commit are recorded separately. [Historical evidence index](docs/EVIDENCE_INDEX.md)

## Documentation

[Documentation index](docs/README.md) · [Chinese demo](docs/DEMO_ZH.md) · [Test runbook](docs/TEST_RUNBOOK.md)

## Origin and changes

RetailResolve builds on OrderWeave, imported at `d9fee3964ba4598a6da715c0c5ca1efb65de374c`. [OrderWeave](https://github.com/zaughterCoding/OrderWeave) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
