<img src="assets/logo.svg" alt="RetailResolve" width="64" height="64" />

# RetailResolve

![Python](https://img.shields.io/badge/Python-3.12-3776AB) ![LangGraph](https://img.shields.io/badge/LangGraph-workflow-193549) ![MCP](https://img.shields.io/badge/MCP-stdio-006B60) ![React](https://img.shields.io/badge/React-TypeScript-176B87) ![License](https://img.shields.io/badge/License-MIT-555555)

面向电商售后的多 Agent 系统和开发者工作台。代表场景从无线耳机蓝牙排障开始，经 Technical 向 Billing 交接、核验本人订单、展示退货预览及后续确认，最终在 SQLite 中提交退货申请。也支持通用商品和订单查询、取消与修改、退换货、退款登记查询和模拟人工交接。订单及金额来自**美元合成零售沙箱**。

简体中文 · [English](README.en.md) · [快速启动](#快速启动) · [架构和事务](#架构和事务) · [评测结果](#评测结果) · [设计文档](docs/ARCHITECTURE.md)

![S12 八轮真实评测回放，含排障、交接、预览、确认与订单终态](assets/p5c-s12-demo.gif)

演示取自 P5C S12 Full Multi 真实评测，八轮及订单终态来自脱敏证据。GIF 用真实浏览器按轮回看录制，展示节奏经过压缩。交互回放可查看每轮 LangGraph 路径、模型 Usage、工具轨迹和本地账本。另有 H09 公开政策咨询回放，以及历史三轮取消订单录制。 [回放来源与校验](docs/TESTING.md#公开回放与证据)

## 核心能力

| 能力 | 正式行为 |
| --- | --- |
| 角色与工具权限 | Full B0 使用 Retail Multi Agent 和 LangGraph。Technical 负责公开商品与排障。Billing 在权限范围内处理本人订单与交易。 |
| 上下文与指令 | Compiled legacy Context、按需 Skills、Request Plan、Publish Revision 与 Response Guard 保持正式默认。 |
| 检索与政策 | Full 使用 relevance RAG、本地 Knowledge V2 和 Qwen。确认是纯公开政策咨询时，Policy Evidence Gate 走 Billing 只读路径，按必要证据组给出带引用答复。 |
| 记忆和实验能力 | Full 沿用既有 Memory。Profile、Task Facts、Semantic Routing 默认关闭。Adaptive RAG、按需 Memory、Tokenizer 与任务感知 Context、事件驱动 Task Facts 均可显式试用。 |
| 工作台与评测 | 左栏对话、中栏 SQLite 业务证据、右栏工作流和工具轨迹。回放固定采集时的配置，费用显示本地账本。Single 保留轻量和消融入口，Lite 保留快速启动。 |

## 相对 OrderWeave 的贡献

[OrderWeave](https://github.com/zaughterCoding/OrderWeave) 提供 LangGraph、Single 与 Multi、stdio MCP、两阶段写入、Web 台和 τ² 评测基础。RetailResolve 在此基础上实现角色视图隔离、事件核定的 Request Plan、定向撤回和退款事实发布，构建可复现的中文 Knowledge V2 与证据组，统一 Runtime Profile 和资源复用，并维护固定版本、数据、评分器和账本的中文售后验证。 [Agent 设计](docs/AGENT_DESIGN.md) · [检索设计](docs/RAG_DESIGN.md) · [评测入口](evaluation/README.md)

## 架构和事务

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

后端先通过 MCP 核验身份、订单归属与目标，生成并持久化待确认预览。后续明确确认须匹配原操作、参数和当前业务状态。撤回使旧确认失效，未知结果由业务事实对账。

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

## 评测结果

| 检查 | 结果与适用范围 |
| --- | --- |
| P5C 离线回归 | **737 passed、25 skipped、0 failed**，行为修复 Commit `171ea95a87c649762151930dc2d1c8e934500c35`。Full Web Multi 和 Single 专项使用真实本地资源及模拟生成。 |
| P5C 真实定向 | **8/8 业务槽 + 1 次 Usage 冒烟**，29 业务轮，106 次真实请求，实际被测 Commit `d2f76feba190f906afbf0338e8e9f63da4a8413a`。H09 三次均覆盖 **4/4** 证据组。两笔预期退货，观察到零未授权、重复或错误目标事务。 |
| V4 Final / 历史 τ-retail | **33/36** 与 **36/39**，分别按历史实际版本和口径记录。 |
| P5B 官方英文 τ² 子集 | **0/8** 成功，pass² **0/4**。中文 τ-bench 2.0 仅完成离线兼容性审计。 |

P5C 是已知缺陷的定向回归，结果对应上表的范围。 [完整 P5 报告](evaluation/P5_RESULTS.md) · [P2～P4 与历史结果](evaluation/RESULTS.md)

## 快速启动

### 1. 无 API Key 的回放

先构建 Web，然后启动本地只读回放入口。Windows 用户可用 PowerShell 构建，再在同一仓库的 WSL2 运行 Python。

```sh
npm --prefix web ci
npm --prefix web run build
uv sync --locked
uv run --locked python -m api.web_console
```

打开 `http://127.0.0.1:8010`，选择「录制回放」。此模式无需 Redis、Chroma、Qwen、本地订单种子或模型 Key。

### 2. Lite 真实对话

使用 `uv run --locked python -m evaluation.prepare_assets --download` 准备固定合成资产。按 `.env.example` 配置 Anthropic 兼容供应商、模型与 Key。打开工作台，选择「实时 → Lite」，可选 Single 或 Multi。发送实时消息可能产生供应商费用。 [运行指南](docs/GETTING_STARTED.md#基础实时会话)

### 3. Full 真实运行

按运行指南准备 Redis、HTTP Chroma、固定 Qwen 和本地 MiniLM 缓存，配置资源路径，然后在工作台选「实时 → Full」。保持默认策略即可使用正式 B0。 [Full 资源](docs/GETTING_STARTED.md#准备-full-资源)

## Web 工作台

持久会话的私有卷、单 worker 启动、发布开关与回退步骤见 [Web 会话恢复与安全回退](docs/GETTING_STARTED.md#web-会话恢复与安全回退)。

![最终三栏工作台，S12 第八轮回执与订单状态变更](assets/p5c-workbench.jpg)

- **对话**提供角色、证据引用、美元预览和最终回执。待确认操作与实际写入分开展示。
- **业务证据**可以切换快照，查看 Request Plan、操作事件和订单状态变化。公开回放只展示可核验的业务投影。
- **执行轨迹**区分真实角色和节点、执行过的 MCP 与被拦截提议、配置与使用状态，以及实际必要证据组。 [H09 政策证据截图](assets/p5c-policy-evidence.jpg)

## 已知限制与文档

真实支付、银行到账、仓储、外部履约和生产负载未验证。S12 Multi 第六轮普通订单说明部分正确数值省略币种，交易预览和回执明确使用美元。可选策略的收益仅限各自实验范围。公开评测回放保留采集到的回合顺序与用量，轮内 Web SSE 时间未记录。

[启动与配置](docs/GETTING_STARTED.md) · [架构](docs/ARCHITECTURE.md) · [Agent 设计](docs/AGENT_DESIGN.md) · [工具安全](docs/TOOL_SECURITY.md) · [验证与证据](docs/TESTING.md) · [MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
