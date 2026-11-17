<p align="center"><img src="web/public/logo.svg" width="88" height="88" alt="RetailResolve"></p>

# RetailResolve

[English](README.en.md) · [中文演示指南](docs/DEMO_ZH.md) · [架构](#系统架构) · [本地运行](#本地运行) · [验收与评测](#验收与评测)

RetailResolve 是一个在零售沙箱内处理真实业务状态的客服 Agent 项目。它可以查订单、准备退换货或修改，并在取得用户确认后调用工具执行。本项目展示的重点是如何把对话中的请求、工具权限、交易确认和可核验结果串成一条可审计的链路。

![中文离线演示：预览、确认、取消和查询](assets/demo-zh.gif)

上图来自[固定中文回放](web/replays/00-cancel-order-zh.jsonl)的实际页面。脚本模型生成提议，真实本地 MCP 执行沙箱工具，SQLite 记录变更。订单状态与退款记录只代表沙箱事实，资金到账、邮件送达和真人接手都需要独立证据。 [演示步骤与复现命令](docs/DEMO_ZH.md)

## 系统架构

```mermaid
flowchart LR
    U["客户"] --> W["中文 Web 工作台 / API / CLI"]
    W --> S["会话与工作流 · LangGraph + SQLite 检查点"]
    S --> A["单 Agent 或多角色协作"]
    A --> P["Request Plan · 任务、订单与进度"]
    A --> K["按需 Skill · 政策与操作指导"]
    A --> M["本地 stdio MCP · 身份、归属与工具权限"]
    M --> D["SQLite · 订单、预览、确认与业务事件"]
    D --> G["Response Guard · 以可观察事实核验回复"]
    G --> W
```

单 Agent 可完成一条完整业务链路。多 Agent 模式按当前任务选择主角色，辅助角色受各自工具权限限制。Request Plan 记录用户请求，Skill 提供操作指导，业务授权由服务端依据会话、订单、预览与确认核验。

### 两阶段写操作

```mermaid
sequenceDiagram
    participant U as 客户
    participant A as Agent
    participant M as MCP 服务
    participant D as SQLite
    U->>A: 请求取消本人待处理订单
    A->>M: 核验身份并查询订单
    A->>M: 提交取消参数以准备预览
    M->>D: 保存待确认操作
    M-->>A: 返回完整预览，订单仍为 pending
    A-->>U: 展示详情并等待下一轮确认
    U->>A: 明确确认这笔订单
    A->>M: 使用相同参数提交操作
    M->>D: 事务内核对有效确认、状态和幂等约束
    D-->>M: 写入订单状态与业务事件
    M-->>A: 返回可核验结果
    A-->>U: Guard 根据记录发布最终回复
```

## 上游与二次开发

上游为 [zaughterCoding/OrderWeave](https://github.com/zaughterCoding/OrderWeave)，本仓库导入节点为 `d9fee3964ba4598a6da715c0c5ca1efb65de374c`。LangGraph 工作流、MCP 工具模式、SQLite 沙箱和两阶段写操作源自上游基础。许可证和外部基准等素材见 [MIT 许可证](LICENSE)及[第三方告知](THIRD_PARTY_NOTICES.md)。

| RetailResolve 改造 | 验证关注点 |
|---|---|
| Request Plan | 同类任务独立身份、订单归属、去重和歧义澄清。比较对象不当作实际订单目标 |
| Skill 与角色权限对齐 | 按需加载真正使用的流程，写入仍需服务端授权 |
| Web MCP 生命周期 | 会话关闭和异常时回收 MCP 子进程及检查点资源 |
| 撤回与未知结果保护 | 撤回后旧确认失效，未知写入结果不盲目重试 |
| 回复事实核验 | Guard 按工具与业务记录约束表述，最终发布与 SSE 一致 |
| 固定订单状态政策 | 商品修改后地址和支付方式不再接受变更，普通 `pending` 订单仍按政策执行 |
| 中文交付 | 中文界面与会话默认值、实际离线回放和可复现的安全演示 |

## 本地运行

验证配置为 Windows 运行 Node.js 和浏览器，WSL2 Ubuntu 运行 Python 3.12、API、pytest 和 stdio MCP。Windows 可通过 `wsl.exe` 进入项目目录在 WSL 内执行 Python 命令。Web 构建在 Windows 使用 Node.js 22 和锁定依赖完成。原生 Windows Python 的完整测试另有平台条件。

先在 Windows PowerShell 进入准备共用的仓库目录并构建前端：

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

在 WSL 进入同一份工作树（Windows 盘通常挂载到 `/mnt/<盘符>/`），安装 Python 依赖并启动后端：

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

打开 `http://127.0.0.1:8010`。首次访问默认简体中文并播放内置中文录制，可用右上角切换英文。界面切换保留偏好，现有业务会话语言保持创建时的选择。下次新建会话时使用当时的选择。

内置回放仅播放已记录事件，无需模型密钥、沙箱种子、Redis、ChromaDB 或本地知识模型。要[复现实验](docs/DEMO_ZH.md)，先准备固定沙箱资产。已有资产可用 `uv run --locked python -m evaluation.prepare_assets` 校验，首次下载使用同命令的 `--download` 选项。

API 与 CLI 入口分别为 `uv run --locked python -m api.main` 与 `uv run --locked python -m api.main --cli`。运行实时 Web 会话、API 或 CLI 需要配置 `.env.example` 所示的模型与预算，并取得单独的付费授权。本地地址可通过 `API_HOST`、`API_PORT`、`ORDERWEAVE_WEB_HOST` 和 `ORDERWEAVE_WEB_PORT` 配置。[Compose](compose.yml)仅提供可选存储依赖。本仓库所列证据均为本地验收。

## 验收与评测

| 证据 | 版本与结果 |
|---|---|
| 核心冻结验收 | `15bb9927caa09b358cf1b575c6efd53c41720d96`。默认 MCP 30 秒首跑 300 通过、1 失败、1 跳过，失败为初始化超时。按运行手册用 90 秒复跑 301 通过、1 跳过。跳过项需要原生 Windows 内存接口。49 项专项通过 |
| 官方题 40 历史真实试验 | `6ce9153b21326dfeabaae552afba9ce8f3f70786` 单次 `deepseek-flash`，`USER_STOP`，DB、NL 和组合 reward 均为 `1.0`，28 次请求 |
| 官方题 11 历史真实试验 | 同一 `6ce9153` 版本，单次 `deepseek-flash`，`USER_STOP`，DB 与组合 reward 为 `1.0`，原始 NL 为 `NOT_APPLICABLE`，33 次请求。该次 Request Plan 内部订单归属验收失败 |
| 官方题 11 冻结版验证 | `15bb992` 使用六轮归档客户消息和模型响应做脚本模型离线重放，通过本地 MCP、SQLite、Guard 与最终 SSE 检查 |
| 中文演示 | 固定三轮中文输入，真实本地 MCP，脚本模型。展示确认后只写入一次，并查询实际订单状态 |
| 中文交付验收 | WSL 全量 304 通过、1 跳过，最后的 Web 元数据与演示专项 4 通过。Windows 上 TypeScript、Vite 构建和浏览器语言行为验证通过 |

两次历史真实试验的运行 ID 分别为 `rr-6ce9153-t40-1794829020931` 和 `rr-6ce9153-t11-1794831868764`。本项目的这些证据均限定到对应版本、资产和样本。未绑定任务在证据不足时继续待核实。

## 相关文档

- [中文固定演示](docs/DEMO_ZH.md)
- [英文说明](README.en.md)
- [Skill 审查](docs/RETAIL_SKILL_AUDIT.md) · [Request Plan 修复记录](docs/REQUEST_PLAN_RECONCILIATION.md)
- [测试运行手册](docs/TEST_RUNBOOK.md)
