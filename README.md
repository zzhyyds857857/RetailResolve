<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[English](README.en.md) · [中文演示](docs/DEMO_ZH.md) · [系统架构](#系统架构) · [本地运行](#本地运行) · [验收与评测](#验收状态) · [文档导航](docs/README.md)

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

## 验收状态

2026-12-01 最终 DeepSeek 补测为 **L3 FAIL、L2 NOT_RUN、L1 NOT_RUN**。L3 验证真实混合检索、重排、Technical 到 Billing 交接、身份绑定及合法空参账户读取。模型随后查询了固定场景之外的另一笔同客户订单，评测门禁在 MCP 转发前停止，合成业务数据库保持原状态。30 次有效模型响应，5 次成功 MCP 转发，0 次交易。

在最终行为一致的候选上，完整离线 pytest 为 **573 通过、27 跳过、0 失败**。

此前真实补评保留 **L1 PASS、L2 PARTIAL、L3 FAIL**。已记录的退款交易均为沙箱登记，支付渠道实际处理和到账没有核实。 [测试总报告](docs/TEST_REPORT.md#最终收尾与真实结果) · [功能覆盖矩阵](docs/TEST_MATRIX.md)

### 可选能力与运行边界

- RAG 可选 Dense 或 Hybrid 检索。Hybrid 融合向量结果与 BM25，并按配置启用 Qwen 重排。有限售后知识使用有来源的公开合成语料。详见 [知识库 V2](knowledge/retail_v2/README.md)。
- Memory 使用 Redis 保存会话数据、Chroma 保存向量记忆和画像。Profile、Task Facts、上下文压缩按配置启用。跨会话延续与画像质量的验证范围见覆盖矩阵。
- 如需本地在线会话，复制示例为本地 `.env` 后配置 `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL`、`LLM_MODEL` 和预算。DeepSeek 兼容地址为 `https://api.deepseek.com/anthropic`，可选模型为 `deepseek-flash`。密钥只保存在自己的本地环境。启用需要服务的能力前，可执行 `docker compose up -d redis chromadb`，核对 `REDIS_URL`、`CHROMA_HOST` 和 `CHROMA_PORT`。服务默认绑定到本机。基础回放不需要这些服务或密钥。
- 在 WSL 的锁定环境中可执行 `uv run --locked python -B -m pytest -q -rs`。固定场景、种子路径和可选资源的要求见 [运行手册](docs/TEST_RUNBOOK.md) 与 [正式验收协议](docs/FINAL_LIVE_VALIDATION.md)。

### 目录速查

| 路径 | 内容 |
| --- | --- |
| `api/`、`web/` | FastAPI、Web 工作台及公开回放 |
| `agents/`、`core/` | Agent 循环、角色路由、LangGraph、Request Plan 和上下文 |
| `mcp_tools/`、`skills/` | 零售工具、SQLite 状态、检索与按需操作指引 |
| `memory/`、`knowledge/` | 会话记忆、画像、任务事实和公开知识语料 |
| `evaluation/`、`tests/`、`docs/` | 固定评测入口、回归和证据索引 |

## 相关文档

[文档导航](docs/README.md) · [中文演示](docs/DEMO_ZH.md) · [测试运行手册](docs/TEST_RUNBOOK.md)

## 上游与二次开发

RetailResolve 以 OrderWeave 为基础，在导入提交 `d9fee3964ba4598a6da715c0c5ca1efb65de374c` 上继续开发。 [OrderWeave](https://github.com/zaughterCoding/OrderWeave) · [MIT 许可证](LICENSE) · [第三方告知](THIRD_PARTY_NOTICES.md)
