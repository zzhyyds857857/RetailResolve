<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[English](README.en.md) · [演示](#运行演示) · [业务能力](#业务能力) · [架构](#系统架构) · [运行](#本地运行) · [验收](#验收状态) · [文档](docs/README.md)

RetailResolve 是一个**虚构零售售后 Agent 沙箱**。它把多轮对话里的多个目标与实际订单、待确认操作和业务事件关联起来。模型可以核验身份、查询本人订单、理解改口并协调角色。服务端通过 stdio MCP 执行已获确认的交易，依据 SQLite 检查回复。工作台让用户沿同一回合核对模型决策、工具调用和业务变化。

## 运行演示

![真实模型三轮取消订单回放](assets/real-model-demo-zh.gif)

这段中文多 Agent 录制来自 `3ab1dab85a80453ef293c95d802c76e451f2cb3b`。DeepSeek `deepseek-flash` 的三轮会话核验身份、展示取消预览、在后续明确确认后完成一次合成取消，并在查询退款时说明实际到账未核实。录制有 **16 次有效模型响应、5 次 MCP 调用**，属于独立演示口径。 [真实回放](web/replays/06-real-cancel-order-zh.jsonl) · [录制版本与哈希](web/replays/06-real-cancel-order-zh.meta.json) · [完整观测点](docs/DEMO_ZH.md#真实模型录制)

### 确定性离线演示

工作台也提供固定脚本回放，可对照预览、确认、业务库与最终回复。内置回放无需密钥或外部种子。重新执行脚本演示时使用合成种子和本地 MCP。 [离线 JSONL](web/replays/00-cancel-order-zh.jsonl) · [零费用复现](docs/DEMO_ZH.md#零费用复现)

## 业务能力

读取包括邮箱或姓名加邮编核验、本人账户和订单、公开目录及变体查询、算术与适用政策。有限 Technical 支持可根据固定耳机资料排障和记录反馈。人工交接是沙箱内的模拟记录。

| 七类写操作 | 主要业务约束 |
| --- | --- |
| 取消订单 | 订单属于当前客户，状态恰为 `pending`，理由符合固定枚举 |
| 修改订单商品 | `pending`，核对替换变体、差价和本人支付方式 |
| 修改配送地址 | `pending`，验证完整地址，商品已修改的状态被拒绝 |
| 修改支付方式 | `pending`，核对单笔原付款、不同的本人支付方式与礼品卡余额 |
| 退货申请 | `delivered`，仅限原订单商品，使用原支付方式或本人已有礼品卡 |
| 换货申请 | `delivered`，更换同商品的不同可用变体，核对价差 |
| 修改账户默认地址 | 绑定本人账户，验证地址字段，独立于订单配送地址 |

所有写操作都必须经预览与后续确认。退款登记是沙箱支付记录，实际渠道处理和到账需要独立证据。 [业务规则和流程](docs/BUSINESS_FLOW.md) · [工具契约](agents/retail_tools.py)

## 系统架构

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

Web 实时会话固定使用轻量零售配置。普通 API 和 CLI 使用环境配置，支持独立启用知识检索与 Memory 等能力。普通 API／CLI 未启用零售模式时进入旧通用客服路径。 [系统架构与状态](docs/ARCHITECTURE.md) · [入口配置](docs/CONFIGURATION.md)

## 核心设计

| 设计 | 解决的问题与实现入口 |
| --- | --- |
| Agent Loop 与 LangGraph | Loop 处理模型和工具往返。LangGraph 编排回合、待确认中断和结果恢复。 [Agent 设计](docs/AGENT_DESIGN.md) |
| 角色协作与 Request Plan | General、Technical、Billing、Escalation 分担任务。目标独立编号，用订单归属和业务事件推进。 [角色与计划](docs/AGENT_DESIGN.md#langgraph-与角色协作) |
| 动态 Skill 与上下文 | 按需加载操作规则并校验加载状态。compiled 上下文保留工具往返，并隔离 Technical 的私有数据。 [上下文](docs/CONTEXT_MEMORY.md) |
| MCP、确认和幂等 | stdio MCP 核对身份、归属、操作指纹与确认。定向撤回使旧操作失效。未知结果阻止自动重发，后续使用持久记录核对。 [工具安全](docs/TOOL_SECURITY.md) |
| RAG、Memory、Profile 与 Task Facts | Dense、BM25、Hybrid 及 Qwen 重排用于适用证据。会话历史、画像和用户事实按独立范围维护。 [检索](docs/RAG_DESIGN.md) · [记忆](docs/CONTEXT_MEMORY.md) |
| Response Guard 与 Publish Revision | 以工具结果、可见预览和业务事件校验回复。触发条件满足时可请求一次预算内修订。 [发布约束](docs/TOOL_SECURITY.md#response-guard-与-publish-revision) |
| 可观察性与 Eval | 工作台以 SSE 展示节点、模型、工具和 SQLite 快照。评测 harness 以独立槽位核对用量、状态及判据。 [评测方法](evaluation/README.md) |

### 两阶段写操作

先核验身份和目标，再展示服务端生成的预览。后续明确确认后，MCP 再核对状态与授权并提交事务。回复可按实际订单状态和操作事件检查。另有多目标定向撤回、Technical 到 Billing 交接和写入未知后核对的流程图。 [主要业务流程](docs/BUSINESS_FLOW.md)

## 上游与二次开发

OrderWeave 导入时已具备 LangGraph、stdio MCP、单／多 Agent、七类写操作、两阶段确认、Web 工作台和 τ² harness。RetailResolve 修复了撤回后旧授权、未知结果重发、Web MCP 关闭和回复证据问题，强化任务目标关联、Technical 隔离、零售监控及历史恢复。新增可复建的中文 Knowledge V2、有限 Support、真实回放和中文固定场景验收。 [上游对比与证据](docs/PROJECT_EVOLUTION.md)

## 技术栈

核心为 Python 3.12、uv、FastAPI、LangGraph、Anthropic SDK、stdio MCP 和 SQLite。前端使用 React、TypeScript、Vite。可选检索和记忆使用 Redis、Chroma、MiniLM ONNX、BM25 及 Qwen Embedding/Reranker。评测采用 pytest、SDK 模拟传输与可选的独立 τ² worker。 [锁定依赖](pyproject.toml) · [前端清单](web/package.json)

### 目录速查

| 路径 | 职责 |
| --- | --- |
| `agents/`、`core/` | 回合、角色、编排、计划、上下文与 Skill |
| `mcp_tools/`、`skills/` | 业务工具、SQLite 事务、检索与操作指南 |
| `memory/`、`knowledge/`、`monitor/` | 记忆、事实、公开知识和事件 |
| `api/`、`web/` | 普通 API、CLI、工作台与回放 |
| `evaluation/`、`tests/`、`docs/` | 评测入口、验证与技术文档 |

## 本地运行

### 工作台操作

工作台可以切换录制与实时会话。回放中可按轮定位模型、工具、Guard 和 SQLite 字段变化。切换单 Agent 或多 Agent 后，新建立的实时会话使用所选架构。

### 先播放离线回放

Windows PowerShell 安装锁定的前端依赖并构建：

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

从 WSL2 Ubuntu 进入同一仓库，使用 Python 3.12：

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

打开 `http://127.0.0.1:8010`。如果已构建前端，可直接播放内置录制。[Windows／WSL 安装](docs/GETTING_STARTED.md#无密钥播放-web-回放)

### 实时会话、API 和 CLI

准备固定的 τ² 合成资产和示例配置：

```bash
uv run --locked python -m evaluation.prepare_assets --download
test -f .env || cp .env.example .env
```

按[运行指南](docs/GETTING_STARTED.md#基础实时会话)在本地填写模型、凭据和地址，再用「实时对话」启动 Web 会话。普通零售 API 与 CLI 使用 `RETAIL_MODE=true`、固定资产、显式预算和两项每百万 Token 费率：

```bash
# API
uv run --locked python -m api.main

# CLI
uv run --locked python -m api.main --cli
```

### 可选能力与运行边界

| 能力 | Web 实时 | 普通零售 API／CLI |
| --- | --- | --- |
| LangGraph、compiled、按需 Skill、Request Plan、发布修订 | 固定启用 | 示例启用，可配置 |
| Memory、Profile、Task Facts、Knowledge、Semantic Routing、Support | 固定关闭 | 示例关闭，有资源时按需启用 |
| 固定回放 | 支持，无需供应商凭据 | 使用工作台播放 |

完整 RAG／Memory 需要显式启用、准备 Redis、HTTP Chroma、MiniLM 和固定 Qwen worker。Compose Redis `6380:6379` 与 Chroma `8002:8000` 未限制回环绑定，应在可信本地网络或显式限制监听后使用。 [可选配置](docs/GETTING_STARTED.md#启用可选-rag-和-memory) · [监听说明](docs/CONFIGURATION.md#监听端口与服务暴露)

## 验收状态

产品冻结于 `fe70075f321d687335f6a0fbc11d2db87c9bd788`，Tree 为 `dec032586ca2b02195ffc08c1af228f7b028a8fa`。完整离线评测在 `24f605e` 候选记录 **573 passed、27 skipped、0 failed**。现有 GitHub CI 运行六个模块的资产无关子集。最终真实补测在 `860145b` 记录 **L3 FAIL、L2 NOT_RUN、L1 NOT_RUN**。L3 有 Hybrid、重排、排障交接及空参账户读取的实证，因固定场景之外的订单查询在 MCP 转发前终止。此前真实补评为 **L1 PASS、L2 PARTIAL、L3 FAIL**。 [版本和结果](docs/TEST_REPORT.md) · [覆盖等级](docs/TEST_MATRIX.md) · [CI 定义](.github/workflows/offline.yml)

真实退货闭环、最终 L2/L1、完整官方 τ²、实际支付与履约以及生产负载仍缺最终验证。项目以可信本地沙箱方式使用。 [验证口径](evaluation/README.md)

### 历史验证与评测

早期 OrderWeave τ²、分阶段离线回归、正式中文 C01/C03 和公开录制各有独立执行版本及分母。 [历史归档](evaluation/RESULTS.md) · [测试总报告](docs/TEST_REPORT.md)

## 相关文档

[文档导航](docs/README.md) · [证据索引](docs/EVIDENCE_INDEX.md) · [测试运行手册](docs/TEST_RUNBOOK.md)

RetailResolve 源自 [OrderWeave](https://github.com/zaughterCoding/OrderWeave)，导入提交 `d9fee3964ba4598a6da715c0c5ca1efb65de374c`。 [MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)
