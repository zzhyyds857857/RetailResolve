# 系统架构

RetailResolve 是一套本地虚构零售售后沙箱。模型负责理解、规划和调用工具，订单与会话事实落在 SQLite。文档以 PR #59 合并后的[业务基线](TEST_REPORT.md#最终业务基线)描述当前实现。启用条件见[配置矩阵](CONFIGURATION.md)。

```mermaid
flowchart LR
    WEB["Web 实时会话"] --> FIX["固定会话配置"]
    API["普通 API"] --> ENV["零售配置 from_env"]
    CLI["CLI"] --> ENV
    FIX --> R["RetailRuntime"]
    ENV --> R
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
- Redis 和 Chroma 为可选 Memory/知识路径提供存储。Profile 与 Task Facts 的更新和可见范围各有独立规则。 [上下文和记忆](CONTEXT_MEMORY.md) · [检索](RAG_DESIGN.md)
- 工具、模型、节点、预算与发布共有运行事件，Web 通过 SSE 呈现。普通 API 提供 `/health`、`/monitor`、`/trace/tools`、`/trace/tool/{request_id}` 与 `/metrics`，实际内容随运行时和事件可用性而变。回合的服务端发布边界是持久化回复，浏览器收讫需要单独证明。 [事件实现](../monitor/live_events.py) · [零售监控](../monitor/retail_metrics.py)

### 兼容路径

普通 API 和 CLI 在未启用 `RETAIL_MODE` 时使用旧通用客服路径。零售运行时内另有 `RETAIL_WORKFLOW_MODE=legacy`，这是零售回合执行方式的兼容选项。Web 实时会话固定使用零售 LangGraph，历史固定回放无需实例化模型或业务工具。
