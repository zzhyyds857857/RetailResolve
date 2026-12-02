# Agent 运行、路由与请求清单

### Agent Loop 与评测 harness

[AgentLoop](../agents/agent_loop.py) 把状态和工具 schema 发给模型，解析 tool use，调用相应处理器，再把 tool result 回填给模型。轮次、调用预算、可用工具和钩子限制下一步。每轮模型和工具调用进入事件轨迹。写入确认、授权和数据库事务由零售层执行。

[评测 harness](../evaluation/harness/run.py) 装配被测运行时及独立会话，把模型响应、工具、账本、数据库和评分关联到固定槽位。离线集成可替换供应商传输，真实本地 MCP 和 SQLite 仍可执行。官方 τ² worker、冻结中文场景和完整 pytest 分别有各自口径。 [测试和评测入口](../evaluation/README.md)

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

当前计划需要允许的写工具和目标一致。计划处理轮次、会话、持久版本或当前目标不可靠时，受保护的准备和提交停止。有效定向撤回仍可独立处理。后续回合重新核对。 [目标关联修复](REQUEST_PLAN_RECONCILIATION.md) · [场景和测试](BUSINESS_FLOW.md#多目标与定向撤回)

### 动态 Skill

[RetailSkillLibrary](../core/retail_skills.py) 将常驻政策与动作章节分开。按需模式让模型先用 `load_skill` 获取该动作的政策和操作指南，`SkillGateHook` 再检查写工具对应的加载记录。compiled 上下文可以恢复已持久化的工具往返，window 只维护可见轮次窗口。inline 是兼容方式。技能内容提供办理规则，身份、交易授权与工具权限由其各自的服务端校验。 [钩子](../agents/retail_hooks.py) · [Skill 历史审查](RETAIL_SKILL_AUDIT.md)
