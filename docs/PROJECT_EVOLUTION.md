# 从 OrderWeave 到 RetailResolve

比较基线为原始导入提交 `d9fee3964ba4598a6da715c0c5ca1efb65de374c`，下表的历史对照版本为 `fe70075f321d687335f6a0fbc11d2db87c9bd788`。依据是上述两个 Git 对象的目录和实现差异、修复记录及对应版本的验收。后续 PR #58 和 PR #59 的上下文精简、确定性退款发布与最终验收见[业务基线](TEST_REPORT.md#最终业务基线)。旧上游 τ² 成绩按原项目口径保留。 [上游仓库](https://github.com/zaughterCoding/OrderWeave) · [基线实测](baseline-test-report.md)

| 方向 | 导入时已具备 | 后续变化及价值 | 证据 |
| --- | --- | --- | --- |
| Agent 与交易 | LangGraph、单／多 Agent、stdio MCP、七类写操作和两阶段确认 | 修复撤回后旧确认可写、未知结果重发和 Web MCP 生命周期故障。加入严格 pending、同变体换货限制和回合恢复证据 | [业务修复](ORDER_STATUS_POLICY_FIX.md) · [冻结验证](FINAL_ACCEPTANCE.md) |
| 多目标、角色和上下文 | 已有 Request Plan、角色路由与上下文机制 | 强化独立目标身份、证据关联及澄清范围。限制 Technical 私有输入与写权限，整理中文 Skill、目的明确的商品路由和跨角色交接 | [计划修复](REQUEST_PLAN_RECONCILIATION.md) · [角色设计](AGENT_DESIGN.md) |
| 回复和运行可见性 | 已有工具追踪、日志、Guard 和工作台 | 扩大英文与复合回复的证据核查，强化发布修订和持久化时间边界。补充零售监控和 Skill 目录可见性，改进工作台回放及证据联动 | [回复改造](evidence-grounded-response-report.md) · [工作台演示](DEMO_ZH.md) |
| Memory、Profile 和 Task Facts | 已有记忆、画像和任务事实模块 | 加强命名空间身份隔离、Redis 压缩投递、画像容量与覆盖保护，以及事实操作校验 | [上下文与记忆](CONTEXT_MEMORY.md) · [G4 证据](../evaluation/RESULTS.md#第一批可选配置验收) |
| 检索与有限支持 | 已有 Dense、BM25、Hybrid、Qwen 组件及支持角色 | 发布可核验的 46 条中文 Knowledge V2 和分类工件，支持明确的本地 Qwen 路径，接入有证据的耳机排障、反馈与 Billing 交接 | [V2 语料](../knowledge/retail_v2/README.md) · [检索验收](../evaluation/RESULTS.md#knowledge-v2-与-qwen-本地检索归档) |
| 评测 | 已有 τ² harness、SQLite、账本与评分 | 增加中文受控确定场景、版本及资产核验、usage 边界、一次性槽位与可复核的原始判定，新增资产无关 CI | [方法](../evaluation/README.md) · [最终结果](TEST_REPORT.md) |

基线报告中列出的撤回、未知结果、Web 生命周期和英文回复问题对应导入版本。当前修复范围以专项证据为准。最终真实 L3、L2 与 L1 的判定仍分别为 FAIL、NOT_RUN 和 NOT_RUN。 [范围矩阵](TEST_MATRIX.md)
