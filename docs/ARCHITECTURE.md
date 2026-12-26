# 系统架构

消费者从 [React 界面](../web/src/Customer.tsx) 登录 [PostgreSQL Web](../api/postgres_web.py)。推荐展示使用 `cn-v1`、中文 Multi、Full 和 `relevance`。下图虚线标明可选资源和受限公开流。Lite 不连接完整知识库或 Memory。

## 5 分钟读懂正式主链路（`cn-v1` + PostgreSQL + Full）

仓库已移除历史实验开关（T17 `retail_support`、USD V2 语料、`adaptive_retrieval`、`task_facts`、`semantic_routing`、`context_selection` 与历史评测脚手架），聚焦唯一正式主线（PostgreSQL + Multi-Agent + `RR-CN-K2` + `on_demand` Skill + `compiled` Context），仅保留 SQLite `RetailStore` 与 `api/web_console.py` 作为离线测试与无密钥回放底座。按以下核心文件自顶向下阅读即可：

| 层级 | 核心文件 | 职责边界 |
| --- | --- | --- |
| 消费端前端 | [web/src/Customer.tsx](../web/src/Customer.tsx) | 登录、会话列表、安全 SSE 进度/流式渲染、右侧白名单订单抽屉、确认/撤回交互 |
| Web 与并发入口 | [api/postgres_web.py](../api/postgres_web.py) · [api/web_core.py](../api/web_core.py) · [api/web_console.py](../api/web_console.py) | 正式 PostgreSQL 入口与本地 SQLite/回放控制台平级复用 `web_core.py`（会话生命周期、SSE 回合执行、通用路由、快照 `web_snapshots.py`、回放 `web_replay_loader.py`） |
| 认证与会话登记 | [api/auth.py](../api/auth.py) · [api/postgres_storage.py](../api/postgres_storage.py) | PBKDF2/Cookie 账号认证、授权客户白名单（`authorized_customer_ids`）、Run/Attempt 状态机持久化 |
| 运行时装配 | [agents/retail_runtime.py](../agents/retail_runtime.py) · [agents/runtime_resources.py](../agents/runtime_resources.py) | Lite/Full 能力解析、预算账本、进程级 Qwen Embedding/Reranker 与公共 Chroma 索引复用 |
| 回合与工作图 | [agents/retail_agent.py](../agents/retail_agent.py) · [agents/retail_workflow.py](../agents/retail_workflow.py) | 回合状态机、确认判定、Request Plan、LangGraph `AsyncPostgresSaver` 检查点与恢复节点 |
| 多角色编排 | [agents/retail_multi_agent.py](../agents/retail_multi_agent.py) · [agents/retail_hooks.py](../agents/retail_hooks.py) | General / Technical / Billing / Escalation 角色工具隔离、按需 Skill 门禁、未知写入中断钩子 |
| 事实发布守卫 | [agents/retail_response_guard.py](../agents/retail_response_guard.py) · [agents/retail_refund_facts.py](../agents/retail_refund_facts.py) | 强制核验业务事件/预览/退款登记，拦截虚构执行或虚构到账 |
| 业务事务与 MCP | [mcp_tools/postgres_retail_store.py](../mcp_tools/postgres_retail_store.py) · [mcp_tools/retail_domain.py](../mcp_tools/retail_domain.py) · [mcp_tools/retail_client.py](../mcp_tools/retail_client.py) | stdio MCP 子进程、两阶段预览/确认/撤回事务、订单行锁与版本号乐观校验 |
| Hybrid RAG 与重排 | [mcp_tools/model_knowledge.py](../mcp_tools/model_knowledge.py) · [mcp_tools/hybrid_retrieval.py](../mcp_tools/hybrid_retrieval.py) · [mcp_tools/tool_manager.py](../mcp_tools/tool_manager.py) · [mcp_tools/qwen_reranker.py](../mcp_tools/qwen_reranker.py) | 192 条 `RR-CN-K2` 单型号 32 候选粗过滤、BM25 + Qwen3-Embedding 融合、锚定原问题的 `Qwen3-Reranker-0.6B` 与 `τ=0.50` 超纲拦截 |

> 其余目录说明：`evaluation/cn_retail_20/` 与 `evaluation/cn_rag_eval/` 为现役中文冻结评测基准；历史 P2/P3/P4/P5/τ² 消融存档保留在 Git Tag `v1.9.0-pre-prune` 中。

```mermaid
flowchart LR
    Browser["消费者界面"] --> API["FastAPI · 账号与会话"]
    API --> Run["幂等键 / Run / Attempt"]
    Run --> G["LangGraph · Context / Plan / Skill"]
    G --> Role["General / Technical / Billing / Escalation"]
    Role --> MCP["stdio MCP"] --> DB[("PostgreSQL")]
    G --> CP["AsyncPostgresSaver"] --> DB
    G -.-> Memory["Redis / Chroma 会话记忆"]
    Role -.-> RAG["Hybrid / RRF / Qwen 重排"]
    G -.-> FAQ["公开排障"] -.-> Browser
    FAQ --> Guard["事实核验与正式发布"]
    Role --> Guard
    Guard --> DB
    Guard --> Browser
```

[并发与恢复](concurrent-runs.md)说明多实例执行资格和回读规则。单机 Docker Compose Lite 双实例（Nginx 轮询负载均衡，离线夹具）已完成验收，见[Docker 部署指南](DEPLOYMENT.md#5-c--lite-双实例启动与负载均衡)；Full 双实例、公网部署、生产高可用与大规模 QPS 压测未验证。

### 兼容入口（SQLite）

| 入口 | 输入与输出 | 生命周期 |
| --- | --- | --- |
| [Web](../api/web_console.py) | 登录后选择语言和架构，客户回合 SSE 提供安全进度、已发布回复和业务状态；支持无密钥加载 `web/replays/` 内置公开回放 | 会话归属存入共享认证库，每会话使用独立业务库、账本和 checkpoint。SessionManager 管理运行时，录制与诊断各有权限边界（只读快照与回放加载已拆分至 `api/web_snapshots.py`、`api/web_replay_loader.py`） |

> 注：早期演示用的 `api/main.py`（普通 `/chat` API 与交互式 CLI）已在清理重构中退役，当前唯一正式产品入口为 [api/postgres_web.py](../api/postgres_web.py)，SQLite 兼容/回放入口为 [api/web_console.py](../api/web_console.py)。

### 数据与权限边界

- [RetailRuntime](../agents/retail_runtime.py) 装配模型预算客户端、业务 Store、MCP、Agent、可选检索和 Memory。业务固定政策按哈希核验。
- [RetailService](../agents/retail_agent.py) 负责回合开始、确认与任务状态、上下文准备、守卫和发布。[RetailWorkflow](../agents/retail_workflow.py) 组织节点、等待与恢复。被打断的回合通过已保存证据核对。
- PostgreSQL 业务库记录绑定身份、待办、确认决定、操作和公开历史。LangGraph checkpoint 编排下一步。二者承担不同职责，业务事务以对应数据库的订单和操作事件为准。
- stdio MCP 子进程使用同一沙箱业务数据库。模型的工具参数经过运行时和服务端核验。只读商品资料、客户私有数据和写工具分别受角色及身份约束。 [工具与事务](TOOL_SECURITY.md)
- 已识别的退款事实查询在服务端汇合到确定性发布。目标来自绑定用户的可信订单，登记金额和渠道来自业务库。 [退款事实发布](TOOL_SECURITY.md#退款事实发布)
- Redis 和 Chroma 为可选 Memory/知识路径提供存储。Profile 与 Task Facts 的更新和可见范围各有独立规则。 [上下文和记忆](AGENT_DESIGN.md#上下文与记忆) · [检索](RAG_DESIGN.md)
- 客户 SSE 只接收经安全投影的进度与结果。临时文本与历史发布分离，见[消费者流式边界](CUSTOMER_STREAMING.md)，认证与路由权限见[账号认证与 HTTP 权限矩阵](TOOL_SECURITY.md#账号认证与-http-权限矩阵)。

### 兼容路径

普通 API、CLI 和 Web 实时会话使用统一的 Lite / Full 能力解析。Full 的 Qwen Embedding、Reranker 和公共索引由应用持有，按模型身份、知识版本与集合配置复用。会话各自拥有预算客户端、ToolManager、SQLite、Checkpoint、MCP 与 Memory 命名空间。关闭会话时释放独占资源，应用关闭时等待会话退出并释放共享 Worker。录制回放可独立读取，历史评测仍使用显式配置。 [入口配置](GETTING_STARTED.md#配置参考) · [评测配置](../evaluation/README.md#一条命令的评测-harness)

## 典型业务流程

消费者先登录账号，工具在该账号获授权的合成客户范围内核验身份。邮箱或姓名加邮编可用于定位客户，用户自报的订单号不能授予权限。已绑定身份可以读取自己的账户、订单和状态。公开商品工具查询商品类型、商品和具体变体，另有本地算术。订单中的成交金额和支付记录来自业务库。商品目录价格用于目录咨询。模拟人工交接只写入沙箱记录。 [工具定义](../agents/retail_tools.py) · [PostgreSQL 业务库](../mcp_tools/postgres_retail_store.py)

| 写操作 | 工具 | 业务条件 |
| --- | --- | --- |
| 取消订单 | `cancel_pending_order` | 自己的订单，状态恰为 `pending`，取消理由须符合固定枚举。交易登记原支付方式退款 |
| 改商品 | `modify_pending_order_items` | `pending`，核对订单商品、可用替换变体、价差与本人支付方式 |
| 改配送地址 | `modify_pending_order_address` | `pending`，校验完整地址。服务端准备及执行均拒绝 `pending (item modified)` |
| 改支付方式 | `modify_pending_order_payment` | `pending`，原订单只有一条付款记录，选择不同的本人支付方式，核对礼品卡余额 |
| 退货 | `return_delivered_order_items` | `delivered`，仅限该订单商品，使用原支付方式或本人现有礼品卡 |
| 换货 | `exchange_delivered_order_items` | `delivered`，同商品的可用不同变体，核对价差及本人支付方式 |
| 改默认账户地址 | `modify_user_address` | 关联到已绑定客户，校验地址字段，与订单地址是两个操作 |

所有写操作都经过服务端预览、后续明确确认和执行时复核。退货和换货登记 `return requested` 或 `exchange requested`。沙箱退款登记可反映交易金额与方式，仓库、邮箱、支付渠道和实际到账需要外部证据。 [Domain](../mcp_tools/retail_domain.py) · [确认安全](TOOL_SECURITY.md)

## 两阶段订单取消

```mermaid
sequenceDiagram
    participant U as 客户
    participant S as RetailService
    participant A as Agent
    participant M as MCP 与业务库
    U->>S: 提供身份及取消意图
    S->>A: 准备本轮上下文
    A->>M: 核验归属并请求取消
    M-->>A: 待确认操作 ID 和预览
    S-->>U: 发布预览，订单仍为 pending
    U->>S: 后续轮明确确认
    S->>M: 按已展示操作记录确认
    A->>M: 执行对应取消请求
    M-->>S: 事务结果与 cancel_executed
    S-->>U: 依据业务记录发布回复
```

发布前守卫需要订单状态和业务事件作证。下轮可重新查询已取消状态和沙箱退款记录。公开三轮演示覆盖这一条路径。 [真实录制](GETTING_STARTED.md#真实模型录制)

## 多目标与定向撤回

```mermaid
flowchart TD
    A["创建并分别展示订单 A、B 的预览"] --> B["客户明确撤回订单 A"]
    B --> C{"能否识别唯一范围"}
    C -->|能| D["A 的待确认操作失效，B 保持待确认"]
    C -->|不能| E["澄清指的是哪项操作"]
    D --> F["客户另行确认 B"]
    F --> G["仅 B 获得提交资格"]
```

已完成撤回的轮次省略失效的计划澄清。撤回失败或目标歧义仍需要澄清。历史真实 L1 通过双目标及重复确认路径，最终回复修复有离线证据，最后一轮真实 L1 未启动。 [计划](AGENT_DESIGN.md#request-plan) · [结果](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/TEST_REPORT.md#三项修复的验证)

## Technical 排障与 Billing 交接

```mermaid
flowchart LR
    A["公开商品与证据查询"] --> B["排障步骤与用户反馈"]
    B --> C{"用户是否明确选择售后"}
    C -->|仍为条件式请求| D["继续排障，保留条件"]
    C -->|明确选择| E["Billing 接手并核验客户和订单"]
    E --> F["满足资格时生成预览"]
    F --> G["后续确认与事务"]
```

当前 `cn-v1` Full 通过 `RR-CN-K2` 覆盖 6 型号共 192 条原创结构化排障文档（见[知识设计](RAG_DESIGN.md)），并由 `Technical` 只读角色完成检索与排查后交接给 `Billing` 执行订单核验与两阶段写确认（端到端闭环实测见 `CN-Retail-20` 中的 `C15–C17`）。早期 USD / V2 阶段 L3 历史记录保留于 [历史测试报告](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/TEST_REPORT.md#2026-12-01-真实执行)。

## 写入结果未知后的核对

```mermaid
flowchart LR
    A["写调用返回结果未知"] --> B["停止本轮后续业务工具"]
    B --> C["保留调用状态和已确认的持久证据"]
    C --> D["后续回合或恢复节点核对业务记录"]
    D --> E{"能否证明执行结果"}
    E -->|能| F["报告可证实状态"]
    E -->|不能| G["保持未知，提示只读核对"]
```

MCP 连接异常与业务拒绝属于不同状态。发生歧义后应以业务库的操作和订单记录核对，避免自动重发。 [未知结果实现](TOOL_SECURITY.md#unknown-result-与-fail-closed)

## P2 分词观测与费用门禁

`ContextEngine` 生成角色受限的模型可见视图，会话存储保存原始对话和业务证据。`AgentLoop` 在请求钩子之后应用显式的上下文策略。随后 `BudgetedClient` 按原上界预留费用，SDK 钩子可观测实际发送的序列化请求，账本依旧依据真实 Usage 或原保守规则结算。Lite 和 Full 的能力装配、Qwen Worker 生命周期、MCP、Memory 和会话隔离沿用 P1。Web 只输出标量估算和能力轨迹。 [配置](GETTING_STARTED.md#p2-上下文与-token-估算)

## 正式配置与评测边界

当前产品验证范围见 [CN-Retail-20 结果](../evaluation/CN_RETAIL_20_RESULTS.md) 与 [CN-RAG 消融结果](../evaluation/CN_RAG_ABLATION_RESULTS.md)。历史 USD/SQLite 阶段报告（P3–P5 / V4）已归档于 Git Tag `v1.9.0-pre-prune`。

## 架构权衡与生产演进路线

当前版本面向确定性可控的合成零售沙箱完成收口；若进一步向真实高并发生产环境演进，核心架构取舍与下一步改造边界如下：

1. **确定性规则守卫 vs 开放域语义校验**：当前 [Response Guard](../agents/retail_response_guard.py) 与 [Request Plan](../agents/retail_plan.py) 在 7 类固定交易动作内采用零延迟正则与事务事件核验，换取了 `0` 违规底线与低成本；若扩展到更复杂的开放业务域，规则维护成本会上升，演进方向是收敛为配置化领域策略 Schema + 独立轻量校验模型（SLM）兜底。
2. **Multi-Agent vs Single-Agent 权衡**：实测消融（[CN-Retail-20 消融](../evaluation/CN_RETAIL_20_RESULTS.md#1-历史消融核心结果2026-12-17k--1full--relevance66-条-rr-cn-k1)）表明，在 7 个工具的复杂度下，Single 在费用（`-16.9%`）与延迟（`-12.6%`）上更省；正式主线仍保留 4 角色 Multi-Agent，核心收益在于通过 `Technical` 物理工具白名单隔离将“排障检索”与“账户/订单写入”解耦，防止长上下文或提示注入跨越权限边界。
3. **进程内本地重排向独立推理服务拆解**：当前 Full 模式的 `Qwen3-Embedding-0.6B` / `Qwen3-Reranker-0.6B` 以进程内 CPU Worker 运行（峰值 RSS ~3.85 GiB、精排均值 ~5.0 s），适合单机零外网复现但不利于多实例水平扩展；生产化应将其剥离为独立无状态推理服务（GPU / ONNX Runtime / 远程 Rerank API），并配套真实订单/支付/物流 Adapter 与多模型 `pass^k` 压力评测。
