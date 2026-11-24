<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[简体中文](README.md) · [Chinese demos](docs/DEMO_ZH.md) · [Architecture](#architecture) · [Run locally](#run-locally) · [Validation](#validation) · [Documentation](docs/README.md)

RetailResolve is a customer-service agent workbench for a fictional retail sandbox. It can verify a customer, look up their orders, prepare a change, and execute it through local MCP after explicit confirmation in a later turn. The console shows the reply, tool trace, and SQLite business records so readers can check what happened at each step.

![Actual DeepSeek replay showing the Chinese conversation, MCP trace, and SQLite changes](assets/real-model-demo-zh.gif)

This three-turn Chinese multi-agent sandbox demo used DeepSeek's `deepseek-flash`, with **16 model responses** and **5 local MCP calls**. The first turn verifies the customer and previews the cancellation. The second cancels the order **once after explicit confirmation**. The third checks the order again and distinguishes a sandbox refund record from receipt of funds. Verification covers this one fixed scenario. [Public replay JSONL](web/replays/06-real-cancel-order-zh.jsonl) · [Recording metadata and SHA-256](web/replays/06-real-cancel-order-zh.meta.json) · [Demo guide](docs/DEMO_ZH.md#真实模型录制)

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

### Deterministic offline demo

In Replay, choose **Scripted demo · Cancel a pending order (Chinese, offline)**. The three fixed turns use real local MCP and isolated SQLite and can be rerun to verify two-phase confirmation. The Simplified Chinese interface defaults to the verified real-model recording when it passes SHA-256 verification and falls back to the fixed scripted demo when it is unavailable. Playback reads saved events. [Scripted JSONL](web/replays/00-cancel-order-zh.jsonl) · [Scripted demo GIF](assets/demo-zh.gif) · [Zero-cost reproduction](docs/DEMO_ZH.md#零费用复现)

## Validation

Development and paid evaluation for this stage are frozen at [`a7e950b82c518598cb7b0756efea711bc42ba888`](https://github.com/zzhyyds857857/RetailResolve/commit/a7e950b82c518598cb7b0756efea711bc42ba888). The three formal Chinese pilots received **40 model responses** and settled **CNY 0.07333192** in the local ledger. All three original automated results were `FAIL`. A separate manual review documented one sandbox cancellation with a refund record in the second C01 run and one partial-return registration in the standalone C03 run. It did not override the scores or establish that funds reached a payment account. These pilots are distinct from the recording above, offline regression tests, and historical τ² results. [Pilot results and limitations](evaluation/RESULTS.md#中文真实模型试跑) · [Redacted evidence index](docs/EVIDENCE_INDEX.md#最终阶段中文试跑证据)

The earlier business freeze at [`41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e`](https://github.com/zzhyyds857857/RetailResolve/commit/41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e) recorded **329 passed, 1 skipped, and 0 failed** in the full WSL pytest suite. The skipped test requires a Windows memory API. Coverage includes Technical tool and context isolation, retail routing, seven transaction writes, Task 11, and the fixed Chinese demo. The 162 paired routing records are deterministic scripted tests. These are historical results for that commit, not new test results for the final-stage freeze. [Offline acceptance](docs/FINAL_ACCEPTANCE.md)

The `main` commit that merged the final acceptance documentation is `28804420ebc6b17d206d98d637ad201133654368`. The business freeze and documentation commit are recorded separately. [Historical evidence index](docs/EVIDENCE_INDEX.md)

## Documentation

[Documentation index](docs/README.md) · [Chinese demo](docs/DEMO_ZH.md) · [Test runbook](docs/TEST_RUNBOOK.md)

## Origin and changes

RetailResolve builds on OrderWeave, imported at `d9fee3964ba4598a6da715c0c5ca1efb65de374c`. [OrderWeave](https://github.com/zaughterCoding/OrderWeave) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
