# RetailResolve 文档导航

[中文 README](../README.md) · [English README](../README.en.md)

## 项目与运行

| 文档 | 内容 |
| --- | --- |
| [系统架构](../README.md#系统架构) | 单 Agent、零售多 Agent、角色职责及服务端 MCP 边界 |
| [本地运行](../README.md#本地运行) | Web、API、CLI 与环境配置 |
| [真实模型演示](DEMO_ZH.md#真实模型录制) | DeepSeek 多 Agent 三轮案例、回放来源和 SHA-256 |
| [确定性离线演示](DEMO_ZH.md#零费用复现) | 固定脚本录制、复现步骤和沙箱状态 |
| [评测方法](../evaluation/README.md) | 资产无关检查、离线汇总及带授权的历史试跑入口 |
| [结果与局限](../evaluation/RESULTS.md) | 历史 τ²、离线回归和本阶段中文真实试跑分列 |
| [最终阶段证据索引](EVIDENCE_INDEX.md#最终阶段中文试跑证据) | 工程冻结版本、三次原始判定、人工复核及校验摘要 |

播放录制无需模型凭据、外部种子或可选服务。实时会话的依赖和配置见本地运行指南。

## 最终收尾

- [测试总报告](TEST_REPORT.md#最终收尾与真实结果) 并列记录 12 月 1 日真实补测及停因、最终离线回归和历史评分。
- [功能覆盖矩阵](TEST_MATRIX.md) 标注当前实现及不同证据等级。
- [固定场景及历史协议](FINAL_LIVE_VALIDATION.md) 用于复现原始评测和理解执行约束。

## 历史与工程证据

- [历史离线验收](FINAL_ACCEPTANCE.md) 保留两个早期冻结版本的成绩、资源摘要与复现命令；[测试运行手册](TEST_RUNBOOK.md) 保留当时的步骤、判据和未执行计划。
- [历史测试报告](TEST_REPORT.md)、[覆盖矩阵](TEST_MATRIX.md)、[接管基线](baseline-test-report.md) 保留各自的验收口径。
- [订单状态政策修复](ORDER_STATUS_POLICY_FIX.md)、[Request Plan 订单关联](REQUEST_PLAN_RECONCILIATION.md)、[Skill 审计](RETAIL_SKILL_AUDIT.md) 和 [Response Guard 工程报告](evidence-grounded-response-report.md) 记录专项约束。

## 已知非阻塞技术债

旧通用客服模式的 `EscalationAgent` 在元数据中声明交接相关工具。其确定性 `handle()` 直接返回人工处理建议及摘要，`tools_used=[]`。零售模拟交接由零售模式分别处理。 [旧通用 EscalationAgent](../agents/agent_orchestrator.py#L652) · [零售 EscalationAgent](../agents/retail_multi_agent.py#L418)
