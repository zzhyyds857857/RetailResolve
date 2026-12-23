# Agent 运行、路由与请求清单

[PostgreSQL 产品](POSTGRES_PRODUCT.md)推荐使用中文 Multi，由 General、Technical、Billing 和 Escalation 组成。早期通用客服的角色、路由和工具已经退出产品。零售 Single Agent 和 Multi Agent 继续复用 AgentLoop、MCP、权限和发布机制，运行差异可用于消融。cn-v1 的 Technical 可按明确型号查找耳机、音箱和路由器资料。受限公开排障可直接引用步骤，详见[流式边界](CUSTOMER_STREAMING.md)。 [入口差异](GETTING_STARTED.md#配置参考)

### Agent Loop 与评测 harness

[AgentLoop](../agents/agent_loop.py) 把状态和工具 schema 发给模型，解析 tool use，调用相应处理器，再把 tool result 回填给模型。轮次、调用预算、可用工具和钩子限制下一步。每轮模型和工具调用进入事件轨迹。写入确认、授权和数据库事务由零售层执行。

[产品演练](../evaluation/harness/product_eval.py)通过 PostgreSQL Web API 进入真实会话，按 Run 回读正式回复并核对数据库终态。离线集成可替换供应商传输，真实本地 MCP 和 SQLite 仍可执行。官方 τ² 桥接、冻结中文场景和完整 pytest 分别有各自口径。 [测试和评测入口](../evaluation/README.md)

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

[RetailSkillLibrary](../core/retail_skills.py) 将常驻政策与动作章节分开。按需模式（`on_demand`，当前产品默认主线）让模型先用 `load_skill` 获取该动作的政策和操作指南，`SkillGateHook` 再检查写工具对应的加载记录。compiled 上下文可以恢复已持久化的工具往返，window 只维护可见轮次窗口；`inline` 模式直接将整份政策常驻提示词（已移除旧版关键词静态注入加载器 `SkillManager`）。技能内容提供办理规则，身份、交易授权与工具权限由其各自的服务端校验。 [钩子](../agents/retail_hooks.py) · [Skill 历史审查](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/RETAIL_SKILL_AUDIT.md)

### 默认主线与兼容模块边界

| 能力维度 | 唯一正式主线实现 | 兼容 / 保留路径 | 说明 |
| --- | --- | --- | --- |
| Skill 加载 | `core/retail_skills.py`（`on_demand` + `SkillGateHook`） | `inline` 全文政策模式 | 默认按需加载，未加载对应 Skill 时写工具由 Hook 锁定 |
| 上下文策略 | `core/context_engine.py`（`compiled` + 确定性精简） | `window` 可见轮次窗口 | 已剥离历史 `context_selection` / `token_estimator` 实验开关 |
| 检索策略 | Full `relevance`（192 条 `RR-CN-K2` + Hybrid + Qwen Rerank） | Lite 关闭检索 | 已剥离历史 USD V2 语料与 `adaptive_retrieval` 实验分支 |
| 记忆与画像 | Full `legacy` 记忆；Lite 关闭 | `memory/profile_validation.py`（默认关闭） | 已剥离历史 `task_facts` 与 `retail_semantic_router` 实验分支 |
| 业务规划与意图 | `agents/retail_plan.py` + `core/intent_recognizer.py` + 规则短路 | — | 已剥离历史 T17 无线耳机专项支持（`retail_support.py`） |

## 上下文与记忆

| 数据 | 内容 | 持久化与作用域 |
| --- | --- | --- |
| 会话消息与工具往返 | 用户输入、角色工具调用与结果、已发布回复 | 会话日志。compiled 模式用事件和工具往返构造请求材料，window 使用可见轮次窗口 |
| Context State | 大纲、摘要、截断或保留信息 | 与会话关联。上下文预算约束拼装后的模型输入，当前轮业务证据优先 |
| Request Plan | 用户目标、订单关联、操作进度 | 业务库，作用域为会话。业务状态来自 Store |
| Memory | 近期历史、压缩摘要和向量情节 | 可选。Redis 承载会话数据与投递状态，Chroma 承载向量情节 |
| Profile | 经过校验的用户画像字段 | 可选且依赖 Memory。按隔离的用户键标识，在同一命名空间下可跨会话 |

### 上下文构造

[Context Engine](../core/context_engine.py) 和 [RetailService](../agents/retail_agent.py) 根据当前回合、持久化历史、工具和业务适用性拼装输入。Technical 角色使用受限上下文，私有历史、订单摘要、记忆和与当前公开任务无关的交接不会直接进入其模型输入。 [Technical 角色](../agents/retail_multi_agent.py)

### 请求压力下的确定性精简

只有 compiled 上下文且客户端提供正整数输入预测上限时，才走保留历史、发送前按需精简的配置。Agent Loop 在组装系统提示、工具 schema 和消息后预测序列化请求大小。预测值超限且有来自当前视图的可信历史快照时，精简重复状态字段与已出现的记忆回声，只在预测值下降时采用结果。当前状态、历史独有字段与工具回执仍保留，持久化对话记录不因该回调重写。预算门禁继续约束精简后的输入。window 模式与未提供上限的客户端不使用此路径。 [运行时选择](../agents/retail_runtime.py) · [精简实现](../core/context_engine.py) · [发送前入口](../agents/agent_loop.py)

PR #58 使用 131,072 的保守预测上限，23 次精简均与 SDK 实际发送匹配。预测值最大的请求从 185,483 降到 125,480，约 32.35%。实际 Token 和费用分别使用供应商 usage 与账本核对。该精简回调新增摘要模型请求 0 次，与既有 Memory 在 3 个八轮 S12 会话中各执行一次工作记忆摘要是两个独立路径。 [实测与边界](../evaluation/RESULTS.md#pr-58-定向结果与上下文精简)

### Memory 与 Profile 的失败边界

[MemoryManager](../memory/conversation_memory.py) 使用身份和命名空间隔离会话。零售运行时关闭跨会话历史读取，Profile 在显式启用时仍按用户提供已存画像。历史压缩通过 Redis 版本检查和 Outbox 协调 Chroma 投递，允许后续恢复。Redis 与 Chroma 是最终一致的。画像校验限制结构、字段和序列化字节。单命名空间使用一个写入运行时。损坏画像或存储异常可以降级为无画像，不能因此添加交易事实。 [画像校验](../memory/profile_validation.py) · [Redis 协议](../memory/redis_protocol.py)

Web Full 启用现有 Redis 工作记忆与 Chroma 私有集合，每个会话使用不同命名空间。产品画像默认关闭，显式开启后依据业务会话已绑定经核验账户读取与写入。回合观测区分能力配置、成功装配和实际调用。历史 P2/P4/P5 消融存档保留在 Git Tag `v1.9.0-pre-prune` 中。
