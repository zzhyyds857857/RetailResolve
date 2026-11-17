# RetailResolve

[简体中文](README.md) · [Fixed Chinese demo](docs/DEMO_ZH.md) · [Offline recording](web/replays/00-cancel-order-zh.jsonl) · [Final acceptance (Chinese)](docs/FINAL_ACCEPTANCE.md)

RetailResolve is a retail customer-service agent workbench for a fictional sandbox. A conversation can verify a customer, read their orders, prepare a complete change, wait for a later user confirmation, and execute the approved change through a local stdio MCP server. SQLite records business state and LangGraph records workflow progress. The Web console shows the conversation, database evidence and execution trace.

## Origin and changes

RetailResolve builds on [zaughterCoding/OrderWeave](https://github.com/zaughterCoding/OrderWeave), imported into this repository at `d9fee3964ba4598a6da715c0c5ca1efb65de374c`. The upstream project provided the LangGraph workflow, local MCP boundary, SQLite sandbox and two-phase writes. See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).

- Request Plan preserves separate task identities and links orders using customer and business evidence.
- On-demand Skills and role-specific tool permissions match the supported retail policies.
- Web session lifecycle management releases the MCP child process and checkpoint resources.
- Withdrawal invalidates old confirmations. Uncertain write results are protected against blind retries.
- Response Guard uses observable tool results and business events to check the published reply.
- Address and payment changes require a `pending` order. The server rejects those changes after item modification changes the order status.
- The console opens in Simplified Chinese unless a saved preference selects English. The language of an existing business session is fixed at creation.

## Run locally

The verified delivery setup uses Windows for Node and the browser, and WSL2 Ubuntu for Python 3.12, the API, pytest and stdio MCP.

In Windows PowerShell, clone the repository and build the frontend:

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

Open the same checkout from WSL through the Windows drive mount, then start the backend:

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

Open `http://127.0.0.1:8010`. The built-in recording needs no model credentials or external sandbox assets. The fixed scenario can be re-executed using its [scripted test and instructions](docs/DEMO_ZH.md). A lightweight demo does not require Redis, ChromaDB or a local retrieval model.

The API entry point is `uv run --locked python -m api.main` on port 8000. Add `--cli` for the terminal client. Live model interaction requires a configured provider, a budget and separate paid authorization. The repository’s [Compose configuration](compose.yml) runs optional Redis and ChromaDB services.

## Validation

Final offline acceptance at `41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e` on `main` recorded **329 passed, 1 Windows-specific skip, and no failures** in WSL. Scripted tests exercised real local stdio MCP, isolated SQLite, Technical isolation, retail routing, seven transaction writes, and the Task 11 and Chinese replays. The 162 paired routing records are deterministic scripted tests. Live semantic and paid models remain unverified. The preceding freeze at `70280e45594c68bf84bb15d6cae3ad63d7e475e2` recorded **317 passed and 1 Windows-specific skip**. See the [Chinese acceptance report](docs/FINAL_ACCEPTANCE.md) for evidence and reproduction steps.

Earlier validation:

- Earlier core `15bb9927caa09b358cf1b575c6efd53c41720d96`: 301 passed, 1 platform skip with the runbook’s 90-second MCP setting. The initial 30-second run recorded 300 passed, 1 MCP startup timeout and 1 platform skip. The focused suite passed 49 tests.
- Historical real run at `6ce9153b21326dfeabaae552afba9ce8f3f70786`: official task 40 completed with DB, NL and combined rewards `1.0`, using 28 requests. Task 11 completed with DB and combined rewards `1.0`, original NL `NOT_APPLICABLE`, and 33 requests. The internal Request Plan association check failed in that historical task 11 run.
- That earlier core replays the archived six-turn task 11 with a scripted client. The Chinese demo also uses a scripted client and real local MCP. A sandbox refund record does not establish that funds have arrived.

[Architecture diagrams and evaluation details](README.md#系统架构) · [Test runbook](docs/TEST_RUNBOOK.md)
