# RetailResolve 文档导航

[中文 README](../README.md) · [English README](../README.en.md)

## 项目与复现

| 文档 | 内容 |
| --- | --- |
| [系统架构](../README.md#系统架构) | 单 Agent、零售多 Agent、角色职责及服务端 MCP 边界 |
| [本地运行](../README.md#本地运行) | Web、API、CLI 与环境配置 |
| [真实模型演示](DEMO_ZH.md#真实模型录制) | DeepSeek 多 Agent 三轮案例、回放来源和 SHA-256 |
| [确定性离线演示](DEMO_ZH.md#零费用复现) | 固定脚本录制、复现步骤和沙箱状态 |
| [最终离线验收](FINAL_ACCEPTANCE.md) | 当前冻结提交、测试成绩、资产摘要及复现命令 |
| [当前测试入口](FINAL_ACCEPTANCE.md#当前冻结版复现入口) | 完整与专项离线用例 |
| [测试运行手册](TEST_RUNBOOK.md) | 各历史阶段的环境、步骤与判据 |

## 历史与工程证据

- [验收证据索引](EVIDENCE_INDEX.md) 记录版本、结果、环境、限制与维护者本地证据路径。
- [历史测试报告](TEST_REPORT.md)、[覆盖矩阵](TEST_MATRIX.md)、[基线报告](baseline-test-report.md) 和 [τ² 历史成绩](../evaluation/RESULTS.md) 分别保留原验收口径。
- [订单状态政策修复](ORDER_STATUS_POLICY_FIX.md)、[Request Plan 订单关联](REQUEST_PLAN_RECONCILIATION.md)、[Skill 审计](RETAIL_SKILL_AUDIT.md) 和 [Response Guard 工程报告](evidence-grounded-response-report.md) 记录专项约束。 [评测使用说明](../evaluation/README.md)

## 已知非阻塞技术债

旧通用客服模式的 `EscalationAgent` 在元数据中声明交接相关工具。其确定性 `handle()` 直接返回人工处理建议及摘要，`tools_used=[]`。零售模拟交接由零售模式分别处理。 [旧通用 EscalationAgent](../agents/agent_orchestrator.py#L652) · [零售 EscalationAgent](../agents/retail_multi_agent.py#L418)
