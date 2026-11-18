<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[English](README.en.md) · [中文固定演示](docs/DEMO_ZH.md) · [系统架构](#系统架构) · [本地运行](#本地运行) · [验收与评测](#验收与评测) · [文档导航](docs/README.md)

RetailResolve 是一个用于虚构零售沙箱的客服 Agent 工作台。客服可以核验客户身份、查本人订单、准备交易变更，并在客户后续明确确认后，通过本地 MCP 执行。工作台展示回复、工具轨迹和 SQLite 中的业务记录，便于核对每一步发生了什么。

![中文回放展示订单预览、明确确认、取消与状态查询](assets/demo-zh.gif)

中文固定录制由脚本模型、真实本地 MCP 和隔离 SQLite 生成。Web 控制台可直接播放原始录制，也可按演示指南运行同一脚本用例。 [原始录制](web/replays/00-cancel-order-zh.jsonl) · [演示指南](docs/DEMO_ZH.md)

## 系统架构

```mermaid
flowchart LR
    U["Web / API / CLI"] --> W["LangGraph 会话工作流"]
    W --> A["单 Agent 或零售多 Agent"]
    A --> M["本地 stdio MCP"]
    M --> S["SQLite 业务事务"]
    S --> G["Response Guard"]
    G --> U
```

零售单 Agent 可独立处理完整业务流程。零售多 Agent 由 LangGraph 根据当前任务选择主角色，支持角色受各自工具权限约束。Request Plan 保留独立任务身份，并根据业务证据核对订单归属。旧通用客服模式保留原有通用评分与协作逻辑，零售角色与工具边界适用于零售模式。

| 零售角色 | 职责 |
| --- | --- |
| General | 接待、身份核验、本人订单查询、政策说明与需求澄清 |
| Technical | 公开商品目录查询和计算，有限耳机支持启用时可查询适用知识 |
| Billing | 订单交易、退换及订单变更，使用受服务端确认约束的写工具 |
| Escalation | 响应合适的转人工需求，记录沙箱内的模拟交接 |

零售意图的本地语义接受、拒绝回退和语义关闭共用角色选择策略。明确的独立商品目录问题可交给 Technical，政策、订单和混合请求由相应业务角色处理。待确认交易、人工交接、有限耳机支持和监控降级参与路由。Technical 的主辅工具范围和模型输入都经过权限限制。模型可见本轮问题与允许的公开或支持证据，私有订单历史、摘要、记忆及交接内容被隔离。

### 两阶段写操作

1. 按需 Skill 提供政策与操作说明，SkillGate 要求在使用受保护写工具前加载对应 Skill。
2. MCP 服务端核验会话与订单归属，准备完整变更详情并等待用户在后续轮次明确确认。
3. 服务端再次核验有效确认和参数，使用事务及幂等约束执行。撤回会使待确认授权失效。写入结果未知时停止本轮工具调用，由持久化业务证据支持后续核对。

Response Guard 根据工具结果与业务事件核验回复。订单状态、退款记录和人工交接属于本地沙箱，真实支付、邮件送达和客服接手需要独立验证。 [Skill 与工具审计](docs/RETAIL_SKILL_AUDIT.md)

## 技术栈

Python 3.12、FastAPI、LangGraph、本地 stdio MCP、SQLite、React、TypeScript 和 Vite。Redis 与 ChromaDB 是可选服务。 [Compose 配置](compose.yml)

## 本地运行

在 Windows PowerShell 构建前端。

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

从 WSL2 Ubuntu 进入同一工作树，安装锁定的 Python 依赖并启动后台。

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

访问 `http://127.0.0.1:8010`。内置录制可在没有模型密钥、外部种子、Redis、ChromaDB 或本地检索模型的环境播放。独立复跑使用固定 τ² 资产，可用 `uv run --locked python -m evaluation.prepare_assets` 核对。首次获取用同一命令的 `--download` 选项。 [完整复现入口](docs/FINAL_ACCEPTANCE.md#当前冻结版复现入口)

API 用 `uv run --locked python -m api.main` 启动，默认端口为 `8000`。添加 `--cli` 进入终端。实时模型会话使用显式提供方、模型和预算配置。 [环境变量示例](.env.example)

### 工作台操作

用「会话来源」选择实时或录制回放。实时模式可选择单 Agent 或多 Agent，切换架构会从新会话开始。录制回放沿用该录制的语言、Agent 架构和原始事件，可暂停、重播和调速。对话回合关联执行轨迹与 SQLite 快照，业务证据栏显示准备、待确认和已执行的事件以及字段差异。

简体中文默认播放三轮**脚本模型演示**。模型步骤使用固定脚本，LangGraph、MCP、Response Guard 和隔离 SQLite 由项目实际执行。回放只读取事件。 [中文演示指南](docs/DEMO_ZH.md)

### 真实模型演示

在「录制回放」选择「真实模型录制 · 三轮取消订单」。这份中文多 Agent 会话使用 DeepSeek 官方兼容接口，实际返回的模型 ID 为 `deepseek-flash`。16 次有效模型响应驱动本地工作流，实际调用 5 次 stdio MCP。第一轮展示取消预览并保留 `pending`，第二轮明确确认后执行一次取消，第三轮从沙箱重新查询并区分退款记录与实际到账。

本地预算账本计入 ¥0.01856924，单次上限 ¥0.45。回放无需供应商凭证。验证范围是该固定沙箱的三轮流程。 [录制与对账说明](docs/DEMO_ZH.md#真实模型录制) · [公开事件](web/replays/06-real-cancel-order-zh.jsonl) · [来源与 SHA-256](web/replays/06-real-cancel-order-zh.meta.json)

![真实 DeepSeek 回放中的中文对话、MCP 和 SQLite 变化](assets/real-model-demo-zh.gif)

## 验收与评测

### 最终离线验收

业务冻结提交 [`41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e`](https://github.com/zzhyyds857857/RetailResolve/commit/41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e) 的 WSL 全量 pytest 为 **329 通过、1 跳过、0 失败**。跳过项依赖 Windows 专属内存接口。通过范围覆盖 Technical 工具与上下文隔离、零售路由、七类交易写入、Task 11 和中文固定演示。162 对路由对照为确定性脚本测试。真实语义分类、付费模型效果与生产服务仍待验证。 [最终验收](docs/FINAL_ACCEPTANCE.md)

最终验收文档合并后的 `main` 为 `28804420ebc6b17d206d98d637ad201133654368`。业务冻结 SHA 和文档提交各自记录。

### 历史验证与评测

历史评测、分支候选和各批次原始日志分别绑定到被测版本。 [证据索引](docs/EVIDENCE_INDEX.md) · [历史测试报告](docs/TEST_REPORT.md)

## 相关文档

[文档导航](docs/README.md) · [中文演示](docs/DEMO_ZH.md) · [测试运行手册](docs/TEST_RUNBOOK.md)

## 上游与二次开发

RetailResolve 以 OrderWeave 为基础，在导入提交 `d9fee3964ba4598a6da715c0c5ca1efb65de374c` 上继续开发。 [OrderWeave](https://github.com/zaughterCoding/OrderWeave) · [MIT 许可证](LICENSE) · [第三方告知](THIRD_PARTY_NOTICES.md)
