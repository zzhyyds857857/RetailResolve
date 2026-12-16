# Agent 运行、路由与请求清单

[PostgreSQL 产品](POSTGRES_PRODUCT.md)推荐使用中文 Multi，由 General、Technical、Billing 和 Escalation 组成。早期通用客服的角色、路由和工具已经退出产品。零售 Single Agent 和 Multi Agent 继续复用 AgentLoop、MCP、权限和发布机制，运行差异可用于消融。cn-v1 的 Technical 可按明确型号查找耳机、音箱和路由器资料。受限公开排障可直接引用步骤，详见[流式边界](CUSTOMER_STREAMING.md)。 [入口差异](GETTING_STARTED.md#配置参考)

### Agent Loop 与评测 harness

[AgentLoop](../agents/agent_loop.py) 把状态和工具 schema 发给模型，解析 tool use，调用相应处理器，再把 tool result 回填给模型。轮次、调用预算、可用工具和钩子限制下一步。每轮模型和工具调用进入事件轨迹。写入确认、授权和数据库事务由零售层执行。

[产品演练](../evaluation/harness/product_eval.py)通过 PostgreSQL Web API 进入真实会话，按 Run 回读正式回复并核对数据库终态。[历史评测 harness](../evaluation/harness/run.py) 装配被测运行时及独立会话，把模型响应、工具、账本、数据库和评分关联到固定槽位。离线集成可替换供应商传输，真实本地 MCP 和 SQLite 仍可执行。官方 τ² worker、冻结中文场景和完整 pytest 分别有各自口径。 [测试和评测入口](../evaluation/README.md)

### LangGraph 与角色协作

[RetailWorkflow](../agents/retail_workflow.py) 从 `prepare_state` 和 `route_agent` 开始。单 Agent 使用 `run_agent`。多 Agent 选择角色，交接后合成候选回复，最后更新结果。必要时 `wait_user` 挂起并保存待处理引用，后续输入从 `resume_input` 进入新回合。处于恢复状态时，可以走 `recover_result` 核对业务记录。

| 角色 | 工作职责 | 执行约束 |
| --- | --- | --- |
| General | 身份核验、常规订单查询、政策与任务澄清 | 主角色可使用授予的业务工具，写入仍走确认 |
| Technical | 公开商品目录、算术、适用的有限产品知识与排障 | 私有上下文隔离，采用角色自己的输入和公开工具范围 |
| Billing | 取消、退换、订单变更和退款记录说明 | 主角色可办理交易，辅助角色的工具范围为只读 |
| Escalation | 记录适用的模拟人工交接 | 只产生沙箱交接记录 |

零售意图、目标和已有业务状态共同参与选择。中文语义路由是多 Agent 可选的分类路径，其接受、拒绝回退和关闭后都使用同一角色选择策略。保证角色权限和确认的是执行层。 [角色工具](../agents/retail_multi_agent.py) · [选择与合成](../agents/agent_orchestrator.py) · [意图](../core/intent_recognizer.py)

### Request Plan

[计划模块](../agents/retail_plan.py) 管理待推进的用户目标。每个目标有独立任务 ID、种类、可能的订单引用、状态和证据。模型建议的新增、撤回、关联和澄清需核对本轮原话、订单归属与当前持久版本。缺乏证据时保留澄清。已经验证的业务事件可以推进对应目标。任务 ID 与预览的操作 ID 在执行前后分别使用。

当前计划需要允许的写工具和目标一致。计划处理轮次、会话、持久版本或当前目标不可靠时，受保护的准备和提交停止。有效定向撤回仍可独立处理。后续回合重新核对。 [目标关联修复](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/REQUEST_PLAN_RECONCILIATION.md) · [场景和测试](ARCHITECTURE.md#多目标与定向撤回)

### 动态 Skill

[RetailSkillLibrary](../core/retail_skills.py) 将常驻政策与动作章节分开。按需模式（`on_demand`，当前产品默认主线）让模型先用 `load_skill` 获取该动作的政策和操作指南，`SkillGateHook` 再检查写工具对应的加载记录。compiled 上下文可以恢复已持久化的工具往返，window 只维护可见轮次窗口。[SkillManager](../core/skill_loader.py)（`inline` 静态关键词注入）仅保留用于单 Agent 兼容与历史消融，与主线按需 Skill 仅共享轻量 front-matter 解析函数。技能内容提供办理规则，身份、交易授权与工具权限由其各自的服务端校验。 [钩子](../agents/retail_hooks.py) · [Skill 历史审查](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/RETAIL_SKILL_AUDIT.md)

### 默认主线与默认关闭 / 兼容模块边界

| 能力维度 | 默认主线实现 | 默认关闭 / 兼容路径 | 保留理由与边界 |
| --- | --- | --- | --- |
| Skill 加载 | `core/retail_skills.py`（`on_demand` + `SkillGateHook`） | `core/skill_loader.py`（`inline` 静态注入） | 仅服务历史单 Agent 兼容与单元测试 |
| 上下文策略 | `core/context_engine.py`（`compiled` + `legacy` 压缩） | `core/context_selection.py`（`adaptive` / `tokenizer`） | 仅在显式配置时用于 P2 消融对照 |
| 检索策略 | Full `relevance`（Hybrid + Qwen Rerank） | `mcp_tools/adaptive_retrieval.py`（`adaptive`） | 默认关闭，仅用于 P3/P3.1 专项对照 |
| 记忆召回与画像 | Full `legacy` 记忆；Lite 关闭 | `on_demand` 记忆召回、`memory/profile_validation.py` | 默认关闭，避免未授权跨会话偏好漂移 |
| 结构化事实与语义路由 | `agents/retail_plan.py` + `core/intent_recognizer.py` | `memory/task_facts.py`、`core/retail_semantic_router.py` | 默认关闭，作为可选增强/消融保留 |

## 上下文与记忆

| 数据 | 内容 | 持久化与作用域 |
| --- | --- | --- |
| 会话消息与工具往返 | 用户输入、角色工具调用与结果、已发布回复 | 会话日志。compiled 模式用事件和工具往返构造请求材料，window 使用可见轮次窗口 |
| Context State | 大纲、摘要、截断或保留信息 | 与会话关联。上下文预算约束拼装后的模型输入，当前轮业务证据优先 |
| Request Plan | 用户目标、订单关联、操作进度 | 业务库，作用域为会话。业务状态来自 Store |
| Task Facts | 用户已表达的结构化事实和值及变更 | 业务库（SQLite / PostgreSQL），会话作用域。默认关闭，必须显式启用提取后才在 compiled 模式供上下文使用 |
| Memory | 近期历史、压缩摘要和向量情节 | 可选。Redis 承载会话数据与投递状态，Chroma 承载向量情节 |
| Profile | 经过校验的用户画像字段 | 可选且依赖 Memory。按隔离的用户键标识，在同一命名空间下可跨会话 |

### 上下文构造

[Context Engine](../core/context_engine.py) 和 [RetailService](../agents/retail_agent.py) 根据当前回合、持久化历史、工具和业务适用性拼装输入。任务事实提取以本轮用户内容为依据，结构化操作必须通过字段、引用和值的校验。压缩和事实提取都有独立的预算阶段。Technical 角色使用受限上下文，私有历史、订单摘要、记忆和与当前公开任务无关的交接不会直接进入其模型输入。 [Technical 角色](../agents/retail_multi_agent.py) · [事实校验](../memory/task_facts.py)

### 请求压力下的确定性精简

只有 compiled 上下文且客户端提供正整数输入预测上限时，才走保留历史、发送前按需精简的配置。Agent Loop 在组装系统提示、工具 schema 和消息后预测序列化请求大小。预测值超限且有来自当前视图的可信历史快照时，精简重复状态字段与已出现的记忆回声，只在预测值下降时采用结果。当前状态、历史独有字段与工具回执仍保留，持久化对话记录不因该回调重写。预算门禁继续约束精简后的输入。window 模式与未提供上限的客户端不使用此路径。 [运行时选择](../agents/retail_runtime.py) · [精简实现](../core/context_engine.py) · [发送前入口](../agents/agent_loop.py)

PR #58 使用 131,072 的保守预测上限，23 次精简均与 SDK 实际发送匹配。预测值最大的请求从 185,483 降到 125,480，约 32.35%。实际 Token 和费用分别使用供应商 usage 与账本核对。该精简回调新增摘要模型请求 0 次，与既有 Memory 在 3 个八轮 S12 会话中各执行一次工作记忆摘要是两个独立路径。 [实测与边界](../evaluation/RESULTS.md#pr-58-定向结果与上下文精简)

### Memory 与 Profile 的失败边界

[MemoryManager](../memory/conversation_memory.py) 使用身份和命名空间隔离会话。零售运行时关闭跨会话历史读取，Profile 在显式启用时仍按用户提供已存画像。历史压缩通过 Redis 版本检查和 Outbox 协调 Chroma 投递，允许后续恢复。Redis 与 Chroma 是最终一致的。画像校验限制结构、字段和序列化字节。单命名空间使用一个写入运行时。损坏画像或存储异常可以降级为无画像，不能因此添加交易事实。 [画像校验](../memory/profile_validation.py) · [Redis 协议](../memory/redis_protocol.py)

Web Full 启用现有 Redis 工作记忆与 Chroma 私有集合，每个会话使用不同命名空间。产品画像默认关闭，显式开启后依据业务会话已绑定经核验账户读取与写入。Task Facts 与 Semantic Routing 默认关闭。回合观测区分能力配置、成功装配和实际调用。真实 F2 证据继续对应其历史配置。 [配置矩阵](GETTING_STARTED.md#配置参考) · [功能矩阵](TESTING.md#当前功能与有效证据)

## P2 模型输入视图

正式入口可显式选择 `shadow`、`tokenizer` 或 `adaptive`。影子估算来自 Anthropic SDK HTTP 请求钩子，发生在 AgentLoop 请求钩子和 BudgetedClient 请求装配之后。角色及辅助阶段共享估算入口。记录仅包含估算、耗时、回退、供应商输入 Usage 和费用上界。

任务感知视图复用已绑定的用户、当前角色和 Request Plan。只有 General 或 Billing 在本轮明确提供唯一商品及关联订单、仅有一个活动目标、没有待确认或未匹配操作且请求达到软预算时，才投影更早的无关公开商品查询结果。投影保留商品标识、历史来源说明和原 Tool Use / Tool Result ID。当前工具结果、授权和交易记录、用户表述、目标、撤回和未知写入证据继续走原有路径。Technical 继续用其受限输入。协议不完整时保留原请求视图，完整会话日志继续持久化。

去重与投影在派生消息中构造，不生成摘要模型请求。需要更多保护字段时允许保留超出软预算的视图，发送前继续由原费用门禁决定能否发送。 [评测方法](../evaluation/README.md#p2-离线对照方法)


### P4 的记忆与事实提取

`RETAIL_MEMORY_RECALL=on_demand` 对整句问候、致谢和少量独立公共支付方式问题做按需召回。打开待确认操作、Request Plan 活动目标、相关 Support Packet，或存在读取与计划错误时，继续查询情景记忆。Redis 快照、Outbox 恢复、写入和压缩仍沿用原流程。对 Compiled Context 的当前及历史状态投影做逐字去重，保留没有出现在当前对话视图中的文本。原始日志和业务记录保留完整。Technical 仍由角色视图隔离。

产品会话优先使用已发布的可见对话进行消歧。业务库与 MCP 提供业务事实，当前用户消息和服务端确认记录决定授权，当前 Request Plan 与本轮表达解释任务目标。Memory、Profile、摘要、Task Facts 和 Handoff 都是参考输入。Profile 记录更新时刻，当前读取没有时间过期判断，因此旧偏好仍可能被读取。

`RETAIL_TASK_FACTS=event_driven` 只在完整且独立的问候和致谢中记录安全跳过。其余输入走既有预算阶段和原文校验，包括短确认、否定、条件、撤回和模糊代词。安全跳过推进 SQLite 已处理回合。提取失败保留原事实和原处理位置，可在同轮重试。Request Plan、身份核验及确认独立运行。 [P4 对照](../evaluation/P4_RESULTS.md)

## P5B 历史交接与发布结果

S12 由 Technical 排障转 Billing 退货，经预览和后续确认写入正确事务。P5B 的 H09 政策咨询出现路由和证据覆盖缺口。S12 中文金额显示差异记为部分通过，美元沙箱的数值与事务记录保持正确。 [P5 实测](../evaluation/P5_RESULTS.md#p5b-真实批次结果)

P5C 的三个 H09 政策轮均从 Technical 进入 Billing 只读取证，四组必要证据逐项引用。S12 的 Multi 和 Single 在后续确认后各写入一笔正确退货，预览与回执明确显示美元。 [P5C 实测](../evaluation/P5_RESULTS.md#p5c-真实定向结果)
