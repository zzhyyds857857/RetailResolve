# 零售售后业务与典型流程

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

发布前守卫需要订单状态和业务事件作证。下轮可重新查询已取消状态和沙箱退款记录。公开三轮演示覆盖这一条路径。 [真实录制](DEMO_ZH.md#真实模型录制)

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

已完成撤回的轮次省略失效的计划澄清。撤回失败或目标歧义仍需要澄清。历史真实 L1 通过双目标及重复确认路径，最终回复修复有离线证据，最后一轮真实 L1 未启动。 [计划](AGENT_DESIGN.md#request-plan) · [结果](TEST_REPORT.md#三项修复的验证)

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

当前可选 Support 的资料范围是固定耳机与配对步骤。最终 L3 实际覆盖排障、Hybrid/Rerank、证据引用、身份绑定、交接和目标订单读取。随后查询了固定场景白名单之外的同客户订单，评测在 MCP 转发前停止。图中的预览和执行是设计路径，最后一次补测未到达。 [检索](RAG_DESIGN.md) · [真实结果](TEST_REPORT.md#2026-12-01-真实执行)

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
