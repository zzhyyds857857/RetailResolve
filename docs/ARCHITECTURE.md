# 系统架构

RetailResolve 是运行在本地合成数据与 SQLite 沙箱中的电商售后系统。Multi Agent 是主架构，Retail Single Agent 提供轻量执行和评测对照，两者复用 RetailService、AgentLoop、MCP 工具、确认和发布链路。无线耳机排障转退货是一个跨角色案例，其余商品仍可使用通用商品查询及订单售后。 [入口配置](GETTING_STARTED.md#配置参考) · [历史业务基线](TESTING.md#最终业务基线)

```mermaid
flowchart LR
    WEB["Web 实时会话"] --> ENV
    ENV --> PUBR["应用公共 Qwen 与知识索引"]
    API["普通 API"] --> ENV["零售配置 from_env"]
    CLI["CLI"] --> ENV
    ENV --> R["RetailRuntime"]
    PUBR -.-> R
    R --> S["RetailService"]
    S --> G["LangGraph 回合状态与 checkpoint"]
    S --> CTX["会话上下文、Request Plan 与 Skill"]
    G --> ONE["零售单 Agent"]
    G --> MANY["零售多 Agent 路由、角色与合成"]
    CTX --> ONE
    CTX --> MANY
    ONE --> LOOP["AgentLoop 与工具钩子"]
    MANY --> LOOP
    LOOP --> MCP["stdio MCP Client 与 Server"]
    MCP --> DB["SQLite 订单、确认与操作事件"]
    LOOP -.-> KN["可选知识检索"]
    CTX -.-> MEM["可选 Memory 与 Profile"]
    G --> PUB["结果更新、守卫与发布"]
    DB --> PUB
    PUB --> E["发布回复与运行事件"]
```

### 三种入口

| 入口 | 输入与输出 | 生命周期 |
| --- | --- | --- |
| [Web](../api/web_console.py) | 会话选择语言和架构，回合 API 返回 SSE，工作台把节点、工具及数据库快照关联到同一回合 | 每会话创建独立业务库、账本和 checkpoint。SessionManager 管理并发、回合执行与关闭。录制回放走独立读取路径 |
| [普通 API](../api/main.py) | `POST /chat` 接收 `user_id`、`conv_id` 和 `message`，返回回复与相关状态 | FastAPI lifespan 创建并关闭零售运行时。请求体身份用于可信本地沙箱的逻辑隔离 |
| [CLI](../api/main.py) | 终端接受同一会话的多轮消息，打印回复和工具摘要 | 零售 CLI 复用同一运行时，按会话 ID 恢复可读状态 |

### 数据与权限边界

- [RetailRuntime](../agents/retail_runtime.py) 装配模型预算客户端、业务 Store、MCP、Agent、可选检索和 Memory。业务固定政策按哈希核验。
- [RetailService](../agents/retail_agent.py) 负责回合开始、确认与任务状态、上下文准备、守卫和发布。[RetailWorkflow](../agents/retail_workflow.py) 组织节点、等待与恢复。被打断的回合通过已保存证据核对。
- SQLite 业务库记录绑定身份、待办、确认决定、操作和公开历史。LangGraph checkpoint 编排下一步。二者承担不同职责，业务事务以 SQLite 为准。
- stdio MCP 子进程使用同一沙箱业务数据库。模型的工具参数经过运行时和服务端核验。只读商品资料、客户私有数据和写工具分别受角色及身份约束。 [工具与事务](TOOL_SECURITY.md)
- 已识别的退款事实查询在服务端汇合到确定性发布。目标来自绑定用户的可信订单，登记金额和渠道来自业务库。 [退款事实发布](TOOL_SECURITY.md#退款事实发布)
- Redis 和 Chroma 为可选 Memory/知识路径提供存储。Profile 与 Task Facts 的更新和可见范围各有独立规则。 [上下文和记忆](AGENT_DESIGN.md#上下文与记忆) · [检索](RAG_DESIGN.md)
- 工具、模型、节点、预算与发布共有运行事件，Web 通过 SSE 呈现。普通 API 提供 `/health`、`/monitor`、`/trace/tools`、`/trace/tool/{request_id}` 与 `/metrics`，实际内容随运行时和事件可用性而变。回合的服务端发布边界是持久化回复，浏览器收讫需要单独证明。 [事件实现](../monitor/live_events.py) · [零售监控](../monitor/retail_metrics.py)

### 兼容路径

普通 API、CLI 和 Web 实时会话使用统一的 Lite / Full 能力解析。Full 的 Qwen Embedding、Reranker 和公共索引由应用持有，按模型身份、知识版本与集合配置复用。会话各自拥有预算客户端、ToolManager、SQLite、Checkpoint、MCP 与 Memory 命名空间。关闭会话时释放独占资源，应用关闭时等待会话退出并释放共享 Worker。录制回放可独立读取，历史评测仍使用显式配置。 [入口配置](GETTING_STARTED.md#配置参考) · [评测配置](../evaluation/README.md#一条命令的评测-harness)

## 典型业务流程

会话通过邮箱或姓名加邮编核验合成客户。已绑定身份可以读取自己的账户、订单和状态。公开商品工具查询商品类型、商品和具体变体，另有本地算术。订单中的成交金额和支付记录来自业务库。商品目录价格用于目录咨询。模拟人工交接只写入沙箱记录。 [工具定义](../agents/retail_tools.py) · [业务库](../mcp_tools/retail_store.py)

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
    participant M as MCP 与 SQLite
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

当前可选 Support 的资料范围是固定耳机与配对步骤。最终 L3 实际覆盖排障、Hybrid/Rerank、证据引用、身份绑定、交接和目标订单读取。随后查询了固定场景白名单之外的同客户订单，评测在 MCP 转发前停止。图中的预览和执行是设计路径，最后一次补测未到达。 [检索](RAG_DESIGN.md) · [真实结果](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/TEST_REPORT.md#2026-12-01-真实执行)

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

MCP 连接异常与业务拒绝属于不同状态。发生歧义后应以 SQLite 的操作和订单记录核对，避免自动重发。 [未知结果实现](TOOL_SECURITY.md#unknown-result-与-fail-closed)

## P2 分词观测与费用门禁

`ContextEngine` 生成角色受限的模型可见视图，SQLite 保存原始对话和业务证据。`AgentLoop` 在请求钩子之后应用显式的上下文策略。随后 `BudgetedClient` 按原上界预留费用，SDK 钩子可观测实际发送的序列化请求，账本依旧依据真实 Usage 或原保守规则结算。Lite 和 Full 的能力装配、Qwen Worker 生命周期、MCP、Memory 和会话隔离沿用 P1。Web 只输出标量估算和能力轨迹。 [配置](GETTING_STARTED.md#p2-上下文与-token-估算)

## 正式配置与评测边界

P5B 和 P5C 真实评测保留 Full 的 Multi Agent、LangGraph、既有 Memory 和 relevance RAG。SQLite 使用合成美元数据，身份和订单归属均由沙箱工具约束。银行结算、物流、邮件与生产认证处于本次验证范围之外。 [P5 实测](../evaluation/P5_RESULTS.md#p5b-真实批次结果)
