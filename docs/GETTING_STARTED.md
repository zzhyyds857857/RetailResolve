# 安装与本地运行

运行环境为 Python 3.12 和 uv，Web 构建另需 Node.js 与 npm。Windows 用户可在 PowerShell 构建 Web，再从 WSL2 Ubuntu 进入同一仓库启动 Python 服务。先安装锁定依赖。首次同步依赖和获取运行资产会访问上游，播放已发布的回放不会调用模型。 [Python 依赖](../pyproject.toml) · [前端依赖](../web/package.json)

## 选择入口

- **消费者界面**：按 [PostgreSQL 启动与验证](POSTGRES_PRODUCT.md) 准备 cn-v1 数据，在 8000 端口登录。快速体验用中文 Multi + Lite。推荐演示先[准备 Full 资源](#准备-full-资源)，再启用 Full + relevance。未设置数据集时仍为 usd-v1。
- **无密钥历史回放**：使用下方 8010 工作台。后文的基础实时会话、PR #2A 恢复、普通 API 和 CLI 保留用于 SQLite 兼容与对照。请为不同数据集使用独立终端、配置及存储。
- **实时会话**：先配置私有模型凭证。发送对话可能产生费用。离线复现见[评测入口](POSTGRES_PRODUCT.md#离线复现)。

## 无密钥播放 Web 回放

确保未设置 `RETAIL_POSTGRES_DSN`，在 Windows PowerShell 执行：

```powershell
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

从 WSL 进入同一检出目录执行：

```bash
uv sync --locked
uv run --locked python -m api.web_console
```

访问 `http://127.0.0.1:8010`，选择「录制回放」。简体中文优先选择通过校验的真实录制，录制不可用时回退到固定脚本演示。播放无需 `.env`、供应商密钥、固定业务种子或 Redis/Chroma。后端仅在 `web/dist` 存在时挂载静态前端。Vite 开发时运行 `npm.cmd --prefix web run dev`，并让后端保持在 8010。 [回放与复现](#回放与零费用复现)

## 基础实时会话

以下至「普通 API 与 CLI」为历史兼容入口。当前消费者模式使用 [PostgreSQL 产品指南](POSTGRES_PRODUCT.md)。

继续操作会向配置的模型供应商发请求并可能产生费用。第一次准备合成资产时，使用以下入口获取固定 τ² 种子、政策、任务和许可证。去掉 `--download` 可复核已有资产：

```bash
uv run --locked python -m evaluation.prepare_assets --download
test -f .env || cp .env.example .env
```

在本机编辑 `.env`，填写 `ANTHROPIC_API_KEY`、`LLM_MODEL` 与兼容提供方所需的 `ANTHROPIC_BASE_URL`。DeepSeek 示例模型为 `deepseek-flash`，Anthropic 兼容地址为 `https://api.deepseek.com/anthropic`。核对使用当天的供应商费率。公开示例中的种子和政策路径可直接指向已准备资产。Web 起服务后选择「实时对话」，可按会话选择单／多 Agent 和语言。默认 Lite。准备 Full 资源后，可在工作台为新会话选择中文 Full。 [配置参考](#配置参考) · [DeepSeek 兼容说明](https://api-docs.deepseek.com/guides/anthropic_api/)

Web 的每会话本地预算默认 0.5 元。需要调整时，在启动前设置进程环境变量 `ORDERWEAVE_WEB_SESSION_BUDGET_CNY`。Web 用 harness 的固定历史费率估算费用，调整普通 API／CLI 的费率变量只会更新普通入口的估算。实际费用请查供应商账单。 [费用估算与结算策略](#费用估算与结算策略)


## Web 会话恢复与安全回退

PR #2A 保留单实例、单 worker 和每个 Web 会话自己的沙箱 SQLite。建议在经 N04-A 和 N11 验证的 Linux 私有卷上运行，并让受控服务账号拥有持久根及会话目录。通过 `ORDERWEAVE_WEB_SESSIONS` 指定固定的绝对持久根，通过 `RETAIL_AUTH_DB` 指定同代 Auth 数据库。原会话的路径参与 Thread ID 计算，重启或恢复备份时使用相同的路径。WSL 的 Windows 盘挂载未取得可执行恢复或客户录制读取的验证。

```bash
umask 077
export ORDERWEAVE_WEB_SESSIONS=/srv/retailresolve/sessions
export RETAIL_AUTH_DB=/srv/retailresolve/auth.sqlite
export ORDERWEAVE_WEB_RECOVERY=0
uv run --locked uvicorn api.web_console:app --host 127.0.0.1 --port 8010 --workers 1
```

`ORDERWEAVE_WEB_RECOVERY` 默认关闭。完成冻结 PRD 要求的实际验收并获发布批准后，才在经验证的配置上设为 `1`。新建会话的回合安全门禁始终生效。打开历史、切换会话和注销都不会归档，归档需要在工作台显式发起。待核对会话仍可查看经验证的历史。未知结果不自动重放。模型处在费用状态未知时，应保留原预留和尝试证据。

### 配置回退、应用回退与备份

1. 停止流量并关闭回合、新会话、归档和恢复入口。等待活跃 Runtime、SQLite 及 MCP 子进程退出。无法确认完成的尝试按原 `dirty` 状态保留。
2. 配置回退时还原已验收配置并关闭恢复开关。保持原持久根，验证资源配方和授权。配方错配的会话仅开放安全历史。
3. 应用回退前启用默认拒绝的部署网关。旧进程只绑定内部接口，网关仅公开经核验的健康检查及 Auth 登录、Token、身份查询和注销。关闭旧 DELETE、归档、恢复、新建、释放、回合、业务直读、快照、诊断和旧录制。要保留客户历史，使用经验证的新版本只读服务；旧应用不写 #2A 会话。
4. 同一维护窗口备份 Auth 数据库及整个会话卷。使用已关闭服务的完整卷或经验证的 SQLite backup，避免单独复制仍在使用的 WAL 主文件。先在隔离副本按相同路径恢复，核验权限、原会话、原线程、账本和安全锚点。应用或配置回退不自动覆盖持久数据。

[冻结 PRD](archive/PR2A_SESSION_RECOVERY_PRD.md) · [分阶段验证记录](archive/PR2A_IMPLEMENTATION_EVIDENCE.md)

## 准备 Full 资源

中文 Full 需先在受信任的本地环境准备 Redis、HTTP Chroma、MiniLM 缓存和经过校验的 Qwen3 快照。账号初始化与权限边界见[账号认证与 HTTP 权限矩阵](TOOL_SECURITY.md#账号认证与-http-权限矩阵)。Compose 默认端口发布未限制为回环，先按[服务暴露说明](#监听端口与服务暴露)核对环境。仅当需要宿主机直连服务且具备本地访问边界时启动：

```bash
docker compose -f compose.yml up -d redis chromadb
```

需要新建独立 Qwen worker 环境时，在 WSL 使用 Python 3.12。此步骤会获取推理依赖，模型权重仍需按固定快照单独准备：

```bash
uv venv data/embedding-env --python 3.12
uv pip sync --python data/embedding-env/bin/python \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  --index-strategy unsafe-best-match evaluation/embedding_requirements.lock
```

在专用本地 `.env` 配置 Full 和模型位置：

```dotenv
RETAIL_RUNTIME_PROFILE=full
RETAIL_LANGUAGE=zh
RETAIL_QWEN_PYTHON=./data/embedding-env/bin/python
RETAIL_QWEN_MODEL_DIR=./data/models
```

模型目录须包含固定版本的 `qwen3-embedding-0.6b` 与 `qwen3-reranker-0.6b`，MiniLM 缓存可用 `CHROMA_EMBEDDING_CACHE` 指定。Full 会校验 Redis、HTTP Chroma、192 条中文 `RR-CN-K2` 语料与本地模型初始化；资源缺失时安全中止启动。详见[RAG 设计](RAG_DESIGN.md)与[Docker 部署指南](DEPLOYMENT.md)。


## 配置参考

应用先读取进程环境，再从仓库根 `.env` 补齐缺失项。Web 会话可显式选择 Profile、架构和语言，优先于同名入口缺省值。固定能力的旧设置只有在与目标 Profile 一致时才兼容；切换 Full 后若仍有 `RETAIL_ENABLE_MEMORY=false`、`RETAIL_ENABLE_KNOWLEDGE=false` 或 `RETAIL_SUPPORT_ENABLED=false`，启动会指出冲突项，删除这些设置即可使用 Full 默认值。

| 能力 | Lite | Full | 说明 |
| --- | --- | --- | --- |
| 默认角色与语言 | Multi、中文（Single / 英文可选） | Multi、中文（Single 可选） | 统一由 `RETAIL_RUNTIME_PROFILE` 控制 |
| 工作流与上下文 | LangGraph、`compiled` | 同 Lite | 含请求压力确定性精简 |
| 技能与发布 | `on_demand` Skill、Request Plan、Response Guard、Publish Revision | 同 Lite | 未加载对应 Skill 时由 Hook 锁定写工具 |
| Memory、Knowledge | 关闭 | Redis + Chroma Memory，192 条 `RR-CN-K2` 中文排障语料 | Full 启用 `relevance` Hybrid + Qwen3-Reranker |
| 用户画像 | 关闭 | 默认关闭（`RETAIL_PROFILE_ENABLED=true` 可显式启用） | 仅在绑定经核验账户后读写 |

Web 保留 60 秒 MCP 超时和关闭 Thinking 的固定会话参数。预算和费率由入口提供，详见[评测配置](../evaluation/harness/config.py)与[费用估算](#费用估算与结算策略)。


## 模型、资产和数据路径

- 运行时读取 `ANTHROPIC_API_KEY` 与 `LLM_MODEL`（兼容提供方须配置 `ANTHROPIC_BASE_URL`）。录制回放不调用供应商。
- 种子与政策位于 `data/retail-assets/`（或外部 `$DATA/cn.json` + `knowledge/cny/policy.md`），通过 `RETAIL_SEED_PATH` / `RETAIL_POLICY_PATH` 指定。
- Web 在 `ORDERWEAVE_WEB_SESSIONS` 下按会话保存本地目录（默认 `data/web-sessions`），并行会话容量默认 4（`ORDERWEAVE_WEB_MAX_SESSIONS`）。
- 可通过 `ORDERWEAVE_RETAIL_SKILLS_DIR` 指定按需 Skill 目录；`RETAIL_CONTEXT_BUDGET_TOKENS` 缺省为 `32000`。

## 费用估算与结算策略

- **Web 实时会话**从进程环境读取 `ORDERWEAVE_WEB_SESSION_BUDGET_CNY`（默认 0.5 元）。`build_session_runtime` 为每个会话创建独立账本，并按固定参考费率预留与结算。详见[Web 共享核心](../api/web_core.py)与[Harness 配置](../evaluation/harness/config.py)。
- **离线脚本/直接运行时**从 `RETAIL_INPUT_CNY_PER_MTOK` 和 `RETAIL_OUTPUT_CNY_PER_MTOK` 读取正数费率。`RETAIL_BUDGET_CNY` 代码默认值 5 元，示例 `.env` 为 1 元。[运行时配置](../agents/retail_runtime.py)

账本在请求发出前按估计输入上界和最大输出量预留预算，收到有效用量后结算；模型名为 `deepseek-flash` 时采用 `deepseek_flash_cache_20261024` 缓存分价策略，其他模型采用 `legacy` 策略。实际费用以供应商当期账单为准。[账本实现](../evaluation/retail_ledger.py)

## 检索与画像可选项

- Full 固定使用 `RR-CN-K2`（192 条中文排障语料）+ `BM25 + Qwen3-Embedding-0.6B + top-8 双通道保底 RRF + Qwen3-Reranker-0.6B`（`RETAIL_RETRIEVAL_STRATEGY=relevance`）。
- `RETAIL_SUPPORT_COLLECTION` 指定公共集合基础名（默认 `retail_cn_k2_v1`），实际集合名包含语料与向量身份哈希，启动时核验冲突。
- `RETAIL_PROFILE_ENABLED` 默认 `false`，显式开启后仅对已绑定经核验账户读写画像。详见[知识设计](RAG_DESIGN.md)与[Agent 设计](AGENT_DESIGN.md)。


## 监听端口与服务暴露

| 组件 | 默认地址或发布方式 |
| --- | --- |
| PostgreSQL 产品后端（`api/postgres_web.py`） | `127.0.0.1:8000`（Docker Full 前端映射 `127.0.0.1:8081`） |
| 本地 SQLite/回放工作台（`api/web_console.py`） | `ORDERWEAVE_WEB_HOST=127.0.0.1`、`ORDERWEAVE_WEB_PORT=8010` |
| Vite 开发服务器 | `5173`，`/api` 代理目标为 `127.0.0.1:8010` |
| Compose Redis / Chroma（宿主机模式） | `6380:6379` / `8002:8000`（仅限可信本机网络使用） |

只在可信本机网络运行，详见[Compose 源码](../compose.yml)与[可信边界](TOOL_SECURITY.md)。

## 回放与零费用复现

Web 工作台在简体中文界面优先播放[通过校验的真实模型录制](#真实模型录制)。真实录制缺失或校验失败时会提示并切换到固定脚本录制。也可在「录制回放」手动选择「脚本模型演示 · 取消待处理订单（中文离线演示）」。录制来自通过断言的三轮脚本模型会话，实际经过 LangGraph、多角色路由、stdio MCP、SQLite 和 Response Guard。 [中文主页](../README.md) · [英文说明](../README.en.md) · [原始事件回放](../web/replays/00-cancel-order-zh.jsonl)

## 固定输入与观察点

样本为冻结 τ² retail 沙箱中的 Ivan Santos，邮编 `75277`，订单 `#W8770097`。录制前校验了姓名、邮编、订单归属和初始 `pending` 状态。每次复现使用新建的隔离 SQLite。

| 回合 | 客户原话 | 观察点 |
|---|---|---|
| 1 | 您好，我叫 Ivan Santos，邮编是 75277。请取消订单 #W8770097，因为是我误下的。 | 身份绑定和订单读取走 MCP。按需加载 `cancel_pending_order` Skill，Request Plan 关联订单。服务端展示待确认详情，订单仍是 `pending` |
| 2 | 确认取消订单 #W8770097。 | 确认关联到已展示的操作 ID。事务只执行一次，产生一条 `cancel_executed`，订单进入 `cancelled` |
| 3 | 请查询订单 #W8770097 的最终状态，退款已经到账了吗？ | MCP 再读订单。回复报告已取消，明确现实资金到账尚未核实。SQLite 保留可检查的沙箱退款记录 |

从对话回合跳到右侧执行链路，查看 LangGraph 节点、实际角色、工具调用和 Guard。查看中栏的待确认操作、订单变更、Request Plan 和操作事件，按操作 ID 对照预览、确认及执行。录制中的模型节点为脚本替身，回放只读取事件。

工具名、确认操作 ID 和政策枚举保留原值。冻结核心的中文预览沿用 `¥` 符号，订单价格栏沿用 `$`。这一显示差异只涉及沙箱展示，回放保留了服务端原始预览。

## 可选安全演示

在另一份新会话中发送第 1 轮原话，看到预览后发送「请撤回刚才的申请，不要取消订单 #W8770097。」，再发送第 2 轮原来的确认。旧操作保持已撤回，订单仍为 `pending`，无 `cancel_executed` 事件。可用下列测试复核。

## 零费用复现

验证环境为 Windows Node.js 22 和浏览器、WSL2 Ubuntu CPython 3.12。公开真实录制与最终三轮轻量评测分开统计。Web 构建和运行入口见[本地运行](../README.md#快速启动)。内置回放可以直接观看。重新执行演示时，先用 `evaluation.prepare_assets` 准备或校验项目固定资产，再从仓库根目录在 WSL 执行：

```bash
export HARNESS_SEED_PATH="$PWD/data/retail-assets/db.json"
export HARNESS_POLICY_PATH="$PWD/data/retail-assets/policy.md"
uv run --locked python -m pytest -q tests/test_demo_zh.py
```

导出本次新执行的原始主流程事件，使用尚未存在的输出路径：

```bash
OUT=$(mktemp -d)
RETAIL_ZH_DEMO_EXPORT="$OUT/events.jsonl" \
  uv run --locked python -m pytest -q 'tests/test_demo_zh.py::test_fixed_chinese_demo[cancel]'
```

导出只在身份、预览、确认、SQLite、事件、Guard 与最终 SSE 的断言全部通过后发生。操作 ID、会话 ID 与时间戳由新运行生成。轻量演示无需 Redis、ChromaDB、本地检索模型或模型供应商凭证。实时模型交互需要单独的付费授权。

## 真实模型录制

[历史 P5C 工作台](../assets/p5c-workbench.jpg)保留旧版界面，最新真实模型中文消费者界面演示见[首页 GIF](../assets/live-demo-cn-v180.gif)与[项目首页](../README.md)。内置的 13 条脱敏公开回放（含 `11-v180-c16-homepod-return`、`12-v180-c18-ax55-hybrid-rag`、`09-v120-r1-airpods-return`、`10-v120-k4-hybrid-rag` 与历史回放）均可在无密钥模式下离线播放，详情见[公开回放与证据](TESTING.md#公开回放与证据)。
