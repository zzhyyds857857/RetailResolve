# RetailResolve 文档导航

[中文 README](../README.md) · [English README](../README.en.md)

## 项目与运行

| 文档 | 内容 |
| --- | --- |
| [安装和运行](GETTING_STARTED.md) | 无密钥回放、基础实时、API、CLI 与可选 RAG/Memory |
| [配置项与各入口](CONFIGURATION.md) | 公开示例、运行时缺省、Web 固定 profile、Compose 发布边界 |
| [中文演示](DEMO_ZH.md) | 固定脚本复现、真实模型录制、执行版本与哈希 |

## 技术设计

| 文档 | 内容 |
| --- | --- |
| [系统架构](ARCHITECTURE.md) | 入口、运行时、工作流、工具、持久化及可选链路 |
| [业务与流程](BUSINESS_FLOW.md) | 七类写操作及取消、撤回、交接和未知结果时序 |
| [Agent 设计](AGENT_DESIGN.md) | Agent Loop、LangGraph、多 Agent、Request Plan、动态 Skill |
| [上下文和记忆](CONTEXT_MEMORY.md) | 会话历史、Memory、Profile、Task Facts 与角色隔离 |
| [工具安全](TOOL_SECURITY.md) | MCP、服务端权限、事务、恢复与发布守卫 |
| [RAG 设计](RAG_DESIGN.md) | 知识来源、Dense、BM25、Hybrid、Rerank 和引用 |
| [项目演进](PROJECT_EVOLUTION.md) | 上游已有能力、改造范围、修复及证明 |

## 最终收尾

- [最终业务基线](TEST_REPORT.md#最终业务基线) 记录当前完整离线回归及版本。[历史补测](TEST_REPORT.md#最终收尾与真实结果)保留原始判定。
- [功能覆盖矩阵](TEST_MATRIX.md) 区分真实独立验证、运行过、离线验证、部分验证和未验证。
- [测试运行手册](TEST_RUNBOOK.md) 区分当前复现入口与历史作业方案。
- [评测方法](../evaluation/README.md) · [历版评测与最终冒烟](../evaluation/RESULTS.md#自建中文真实模型重复性与专项评测) · [公开证据索引](EVIDENCE_INDEX.md)。

## 历史与工程证据

[原项目接管基线](baseline-test-report.md) · [历史离线冻结](FINAL_ACCEPTANCE.md) · [历史真实准入](FINAL_LIVE_VALIDATION.md) · [订单资格修复](ORDER_STATUS_POLICY_FIX.md) · [Request Plan 关联](REQUEST_PLAN_RECONCILIATION.md) · [Skill 审计](RETAIL_SKILL_AUDIT.md) · [回复一致性改造](evidence-grounded-response-report.md)

历史文件沿用原位置与章节锚点。各早期批次的 FAIL、PARTIAL、NOT_RUN 或排期描述只适用于当时的版本。维护者存档保留原材料和迁移映射。

## 已知非阻塞技术债

旧通用客服的 EscalationAgent 直接返回人工处理建议和摘要。零售 Escalation 记录模拟交接，两条路径的工具行为分别核对。 [旧通用实现](../agents/agent_orchestrator.py) · [零售实现](../agents/retail_multi_agent.py)
