<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[English](README.en.md) · [中文演示](docs/DEMO_ZH.md) · [系统架构](#系统架构) · [本地运行](#本地运行) · [验收与评测](#验收与评测) · [文档导航](docs/README.md)

RetailResolve 是一个用于虚构零售沙箱的客服 Agent 工作台。客服可以核验客户身份、查本人订单、准备交易变更，并在客户后续明确确认后，通过本地 MCP 执行。工作台展示回复、工具轨迹和 SQLite 中的业务记录，便于核对每一步发生了什么。

![真实 DeepSeek 回放中的中文对话、MCP 轨迹和 SQLite 订单变化](assets/real-model-demo-zh.gif)

这段中文多 Agent 沙箱演示使用 DeepSeek `deepseek-flash`，三轮共获得 **16 次模型响应**，执行 **5 次本地 MCP 调用**。第一轮核验并展示取消预览，第二轮在用户明确确认后**取消订单一次**，第三轮重新查询订单并区分沙箱退款记录与实际到账。验收覆盖这一次固定场景。 [公开回放 JSONL](web/replays/06-real-cancel-order-zh.jsonl) · [录制元数据与 SHA-256](web/replays/06-real-cancel-order-zh.meta.json) · [演示指南](docs/DEMO_ZH.md#真实模型录制)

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

访问 `http://127.0.0.1:8010`。内置录制可在没有模型密钥、外部种子、Redis、ChromaDB 或本地检索模型的环境播放。独立复跑使用固定 τ² 资产，可用 `uv run --locked python -m evaluation.prepare_assets` 核对。首次获取用同一命令的 `--download` 选项。 [中文离线复现](docs/DEMO_ZH.md#零费用复现)

API 用 `uv run --locked python -m api.main` 启动，默认端口为 `8000`。添加 `--cli` 进入终端。实时模型会话使用显式提供方、模型和预算配置。 [环境变量示例](.env.example)

### 工作台操作

用「会话来源」选择实时或录制回放。实时模式可选择单 Agent 或多 Agent，切换架构会从新会话开始。录制回放沿用该录制的语言、Agent 架构和原始事件，可暂停、重播和调速。对话回合关联执行轨迹与 SQLite 快照，业务证据栏显示准备、待确认和已执行的事件以及字段差异。

### 确定性离线演示

在「录制回放」可手动选择「脚本模型演示 · 取消待处理订单（中文离线演示）」。三轮固定脚本通过真实本地 MCP 和隔离 SQLite，可用于复现两阶段确认和检查回归。简体中文默认优先播放已通过 SHA-256 校验的真实录制，真实录制不可用时回退到这一脚本录制。回放只读取事件。 [脚本 JSONL](web/replays/00-cancel-order-zh.jsonl) · [脚本演示 GIF](assets/demo-zh.gif) · [零费用复现](docs/DEMO_ZH.md#零费用复现)

## 验收与评测

### 最终阶段与冻结

工程开发和付费评测阶段在提交 [`a7e950b82c518598cb7b0756efea711bc42ba888`](https://github.com/zzhyyds857857/RetailResolve/commit/a7e950b82c518598cb7b0756efea711bc42ba888) 冻结。三次中文正式试跑共收到 **40 次模型响应**，本地账本结算 **¥0.07333192**，三次原始自动评分均为 `FAIL`。独立人工复核记录了第二次 C01 的一次沙箱取消及退款登记，以及独立 C03 的一次部分退货登记，不改判自动结果，不合并计算成功率。这些记录不证明实际退款到账，也不属于上方演示或历史 τ² 成绩。 [结果与局限](evaluation/RESULTS.md#中文真实模型试跑) · [脱敏证据索引](docs/EVIDENCE_INDEX.md#最终阶段中文试跑证据)

### 最终离线验收

历史业务冻结提交 [`41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e`](https://github.com/zzhyyds857857/RetailResolve/commit/41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e) 的 WSL 全量 pytest 为 **329 通过、1 跳过、0 失败**。跳过项依赖 Windows 专属内存接口。通过范围覆盖 Technical 工具与上下文隔离、零售路由、七类交易写入、Task 11 和中文固定演示。162 对路由对照为确定性脚本测试。这份成绩只归属于该历史提交，不是最终阶段冻结版本的新测试结果。 [离线验收](docs/FINAL_ACCEPTANCE.md)

上述历史验收的文档合并提交为 `28804420ebc6b17d206d98d637ad201133654368`，不是当前 `main` 的版本说明。

### 第一批可选配置验收

Memory、Task Facts、Profile 已在提交 [`b6ee7dbf7ff93e50e230f57a941854664deb2542`](https://github.com/zzhyyds857857/RetailResolve/commit/b6ee7dbf7ff93e50e230f57a941854664deb2542) 完成可信本地沙箱验收。G0/G4 使用同版代码和隔离数据，运行真实 Redis、HTTP Chroma、缓存 MiniLM、SQLite 和 stdio MCP。模型请求使用 SDK 模拟 HTTP，真实 DeepSeek 请求 0 次，实际费用 ¥0。Knowledge、Semantic Routing 和 Support 的完整验收仍受原始资产缺失阻塞。 [验收结果及边界](evaluation/RESULTS.md#第一批可选配置验收) · [证据索引](docs/EVIDENCE_INDEX.md#第一批可选配置冻结证据)

### 可选公开知识库 V2

V2 提供可逐字节复建的中文零售知识、商品目录与有限耳机沙箱说明。需要时通过显式配置选用。 [构建、来源和复现](knowledge/retail_v2/README.md)

### 历史验证与评测

历史评测、分支候选和各批次原始日志分别绑定到被测版本。 [证据索引](docs/EVIDENCE_INDEX.md) · [历史测试报告](docs/TEST_REPORT.md)

## 相关文档

[文档导航](docs/README.md) · [中文演示](docs/DEMO_ZH.md) · [测试运行手册](docs/TEST_RUNBOOK.md)

## 上游与二次开发

RetailResolve 以 OrderWeave 为基础，在导入提交 `d9fee3964ba4598a6da715c0c5ca1efb65de374c` 上继续开发。 [OrderWeave](https://github.com/zaughterCoding/OrderWeave) · [MIT 许可证](LICENSE) · [第三方告知](THIRD_PARTY_NOTICES.md)
