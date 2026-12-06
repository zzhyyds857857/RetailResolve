# 上下文工程、Memory、Profile 与 Task Facts

| 数据 | 内容 | 持久化与作用域 |
| --- | --- | --- |
| 会话消息与工具往返 | 用户输入、角色工具调用与结果、已发布回复 | SQLite 会话日志。compiled 模式用事件和工具往返构造请求材料，window 使用可见轮次窗口 |
| Context State | 大纲、摘要、截断或保留信息 | 与会话关联。上下文预算约束拼装后的模型输入，当前轮业务证据优先 |
| Request Plan | 用户目标、订单关联、操作进度 | SQLite，作用域为会话。业务状态来自 Store |
| Task Facts | 用户已表达的结构化事实和值及变更 | SQLite，会话作用域。必须启用提取，在 compiled 模式供上下文使用 |
| Memory | 近期历史、压缩摘要和向量情节 | 可选。Redis 承载会话数据与投递状态，Chroma 承载向量情节 |
| Profile | 经过校验的用户画像字段 | 可选且依赖 Memory。按隔离的用户键标识，在同一命名空间下可跨会话 |

### 上下文构造

[Context Engine](../core/context_engine.py) 和 [RetailService](../agents/retail_agent.py) 根据当前回合、持久化历史、工具和业务适用性拼装输入。任务事实提取以本轮用户内容为依据，结构化操作必须通过字段、引用和值的校验。压缩和事实提取都有独立的预算阶段。Technical 角色使用受限上下文，私有历史、订单摘要、记忆和与当前公开任务无关的交接不会直接进入其模型输入。 [Technical 角色](../agents/retail_multi_agent.py) · [事实校验](../memory/task_facts.py)

### 请求压力下的确定性精简

只有 compiled 上下文且客户端提供正整数输入预测上限时，才走保留历史、发送前按需精简的配置。Agent Loop 在组装系统提示、工具 schema 和消息后预测序列化请求大小。预测值超限且有来自当前视图的可信历史快照时，精简重复状态字段与已出现的记忆回声，只在预测值下降时采用结果。当前状态、历史独有字段与工具回执仍保留，持久化对话记录不因该回调重写。预算门禁继续约束精简后的输入。window 模式与未提供上限的客户端不使用此路径。 [运行时选择](../agents/retail_runtime.py) · [精简实现](../core/context_engine.py) · [发送前入口](../agents/agent_loop.py)

PR #58 使用 131,072 的保守预测上限，23 次精简均与 SDK 实际发送匹配。预测值最大的请求从 185,483 降到 125,480，约 32.35%。实际 Token 和费用分别使用供应商 usage 与账本核对。该精简回调新增摘要模型请求 0 次，与既有 Memory 在 3 个八轮 S12 会话中各执行一次工作记忆摘要是两个独立路径。 [实测与边界](../evaluation/RESULTS.md#pr-58-定向结果与上下文精简)

### Memory 与 Profile 的失败边界

[MemoryManager](../memory/conversation_memory.py) 使用身份和命名空间隔离会话。零售运行时关闭跨会话历史读取，Profile 在显式启用时仍按用户提供已存画像。历史压缩通过 Redis 版本检查和 Outbox 协调 Chroma 投递，允许后续恢复。Redis 与 Chroma 是最终一致的。画像校验限制结构、字段和序列化字节。单命名空间使用一个写入运行时。损坏画像或存储异常可以降级为无画像，不能因此添加交易事实。 [画像校验](../memory/profile_validation.py) · [Redis 协议](../memory/redis_protocol.py)

Web 实时会话固定关闭 Memory、Profile 和 Task Facts。普通零售 API 和 CLI 可以配置这些能力。真实 F2 曾运行相应路径，跨会话召回、边界与恢复主要来自离线对照。 [配置矩阵](CONFIGURATION.md) · [功能矩阵](TEST_MATRIX.md)
