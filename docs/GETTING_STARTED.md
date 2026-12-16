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

## 普通 API 与 CLI

普通 API 和 CLI 默认进入零售流程。旧配置若显式设置了 `RETAIL_MODE=false`，请删除该配置或设为 true。若原本需要轻量路径，使用 `RETAIL_AGENT_MODE=single`。Web 实时会话也会提示迁移，历史回放仍可直接播放。使用示例中的显式数据路径，填写正值 `RETAIL_INPUT_CNY_PER_MTOK`、`RETAIL_OUTPUT_CNY_PER_MTOK` 和适用的 `RETAIL_BUDGET_CNY`。本地账本在发送前预留，供应商实际计费独立核对。

```bash
# 启动普通 API。健康探针只查询运行状态
uv run --locked python -m api.main
```

默认服务为 `http://127.0.0.1:8000`。从另一个终端可以先执行只读探针：

```bash
curl http://127.0.0.1:8000/health
```

Web 实时会话与普通 API 需要登录。先按[账号初始化指引](../SECURITY_V1_2.md#配置与演示账号)创建本地演示账号。工作台使用登录表单，独立 API 可使用 `POST /auth/token` 获取 Bearer 凭据。首次 `POST /chat` 发送 `message`，续接时附上服务端返回的 `conv_id`。本地 CLI 启动方式如下。

```bash
uv run --locked python -m api.main --cli
```

同时运行独立实验时，应使用不同业务库、checkpoint、账本及事件文件。画像启用时还需隔离命名空间。[PostgreSQL Web 入口](../api/postgres_web.py) · [数据路径](#模型资产和数据路径)

公开 `GET /health` 只返回健康状态。监控、Trace、指标、技能和知识诊断由管理员访问。 [完整权限矩阵](../SECURITY_V1_2.md#http-权限矩阵)

历史客服入口的 `POST /eval/run`、`/knowledge/add` 和 `/knowledge/upload` 已退役。评测通过 harness 运行，零售知识材料按固定语料装配。 [评测入口](../evaluation/README.md) · [知识配置](#检索与画像可选项)

## 准备 Full 资源

中文 Full 的 API、CLI 和 Web 使用同一套资源条件。先在受信任的本地环境准备 Redis、HTTP Chroma、MiniLM 缓存和经过校验的 Qwen 快照。Compose 默认端口发布未限制为回环，先按[服务暴露说明](#监听端口与服务暴露)核对环境。仅当需要服务且具备本地访问边界时启动：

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

在专用本地 .env 配置 Full 和模型位置。Web 也可为新会话直接选择 Full。

```dotenv
RETAIL_RUNTIME_PROFILE=full
RETAIL_LANGUAGE=zh
RETAIL_QWEN_PYTHON=./data/embedding-env/bin/python
RETAIL_QWEN_MODEL_DIR=./data/models
```

模型目录须包含固定版本的 Qwen Embedding 与 Reranker，MiniLM 缓存可用 CHROMA_EMBEDDING_CACHE 指定。Full 会检查 Redis、HTTP Chroma、公开 Knowledge V2 和本地模型初始化。资源缺失时会报告失败，应用在保持 Full 配置的情况下停止本次启动。 [Qwen 环境与校验](../evaluation/README.md#可选-qwen-本地检索wsl) · [Knowledge V2](../knowledge/retail_v2/README.md) · [RAG 设计](RAG_DESIGN.md)


## 配置参考

应用先读取进程环境，再从仓库根 .env 补齐缺失项。Web 会话可显式选择 Profile、架构和语言，优先于同名入口缺省值。固定能力的旧设置只有在与目标 Profile 一致时才兼容。切换 Full 后若仍有 RETAIL_ENABLE_MEMORY=false、RETAIL_ENABLE_KNOWLEDGE=false 或 RETAIL_SUPPORT_ENABLED=false，启动会指出冲突项，删除这些设置即可使用 Full 默认值。RETAIL_MODE=false 仍返回迁移错误。

| 能力 | Lite | Full | 历史 Eval 配置 |
| --- | --- | --- | --- |
| 默认角色与语言 | Multi、中文；Single、英文可选 | Multi、中文；Single 可选 | 各评测显式配置 |
| 工作流与上下文 | LangGraph、compiled | 同 Lite | 保留各阶段快照 |
| 技能与发布 | on-demand、Request Plan、Response Guard、Publish Revision | 同 Lite | 由历史测试条件决定 |
| Memory、Knowledge | 关闭 | Redis + Chroma Memory，公开 Knowledge V2 | 专项 Profile 自行装配 |
| 检索与 Support | 关闭 | Qwen Embedding、Hybrid、Qwen Reranker，cn-v1 支持六型号排障 | 专项 Profile 自行装配 |
| Task Facts | 默认关闭，可显式开启 | 默认关闭，可显式开启 | 由各 Profile 决定 |
| 用户画像、Semantic Routing | 关闭 | 默认关闭。画像依赖经过身份核验的 Memory，语义路由只支持 Full Multi | 由各 Profile 决定 |

普通 API 和 CLI 的 MCP 超时缺省 30 秒，Thinking 缺省跟随供应商。Web 保留 60 秒超时和关闭 Thinking 的固定会话参数，以维持原有会话停机与账本口径。预算和费率仍由各入口提供。评测继续使用显式快照，包含 legacy、window 和 inline 等历史对照。 [评测配置](../evaluation/harness/config.py) · [费用估算](#费用估算与结算策略)


## 模型、资产和数据路径

- 零售 API/CLI 读取 `ANTHROPIC_API_KEY` 与 `LLM_MODEL`，允许 `ANTHROPIC_MODEL` 回退。兼容提供方须配置 `ANTHROPIC_BASE_URL`。Web 使用同一组凭据与模型名称。录制回放不调用供应商。
- 三个产品入口读取仓库根 .env，已有进程变量优先。Web 监听、目录、容量与预算仍在模块加载期读取。HARNESS_ENV_FILE 供独立评测使用。
- 示例种子及政策位于 `data/retail-assets/`，使用 `RETAIL_SEED_PATH` 和 `RETAIL_POLICY_PATH`。零售解析器两项缺省指向历史 `evaluation/data/retail_sandbox/`。Web 缺省走 harness 的 `HARNESS_SEED_PATH`、`HARNESS_POLICY_PATH` 和 τ² 目录。建议保留示例的显式路径。
- API/CLI 的 `RETAIL_DB_PATH`、`RETAIL_CHECKPOINT_PATH`、`RETAIL_BUDGET_LEDGER` 和 `RETAIL_EVENT_LOG` 用于隔离业务和账本。Web 在 `ORDERWEAVE_WEB_SESSIONS` 下按会话创建，默认 `data/web-sessions`。并行会话容量默认 4（`ORDERWEAVE_WEB_MAX_SESSIONS`）。
- 可通过 ORDERWEAVE_RETAIL_SKILLS_DIR 指定按需 Skill 目录。ORDERWEAVE_SKILLS_DIR 保留给零售 inline 兼容路径。RETAIL_CONTEXT_BUDGET_TOKENS 缺省为 32,000。

## 费用估算与结算策略

- **Web 实时会话**从进程环境读取 `ORDERWEAVE_WEB_SESSION_BUDGET_CNY`，每个会话默认 0.5 元。Web 在模块加载时读取这项配置，需在启动命令的环境中预先设置。`build_session_runtime` 为每个会话创建独立账本，并从 harness 传入固定费率，输入 2 元、输出 8 元，单位均为每百万 Token。普通 API／CLI 的预算和费率变量只作用于普通入口。 [Web 入口](../api/web_console.py) · [Harness 配置](../evaluation/harness/config.py)
- **离线脚本/直接运行时**从 `RETAIL_INPUT_CNY_PER_MTOK` 和 `RETAIL_OUTPUT_CNY_PER_MTOK` 读取正数费率，单位同上。`RETAIL_BUDGET_CNY` 的代码默认值为 5 元，示例 `.env` 设置为 1 元（早期独立 `api/main.py` 入口已移除）。[运行时配置](../agents/retail_runtime.py)

账本在请求发出前按估计输入上界和请求允许的最大输出量预留预算。收到有效用量后，通用 `legacy` 策略把普通输入、缓存读取和缓存写入合并，按同一输入费率结算，再计入输出。Web 的模型名精确为 `deepseek-flash` 时，harness 选择 `deepseek_flash_cache_20261024`。这项策略使用固定历史费率，普通输入及缓存写入为 2 元、缓存读取为 0.04 元、输出为 8 元，单位均为每百万 Token。它以请求预留时间按 UTC+8 判定，周一至周五的 09:00–12:00、14:00–18:00 按全价，其余时段按半价，起始时间计入、结束时间排除，且没有法定节假日日历。Web 的其他模型使用 `legacy`，仍按 Web 固定费率估算。响应缺少有效用量时，本地账本按预留金额记账。 [账本实现](../evaluation/retail_ledger.py)

Web 固定费率来自代码中的历史价格，账本据此做本地预算和用量估算。如果供应商费率或适用规则有变化，Web 账本可能低估或高估费用。0.5 元的默认预算只约束 Web 的本地预留与记账，实际费用以供应商当期账单为准。

## 检索与画像可选项

- Full 使用 Qwen Embedding、Hybrid 和 Qwen Reranker。cn-v1 使用 RR-CN-K1 与通用配对语料，旧 USD 环境使用 Knowledge V2。旧语料与替代检索配置仍由独立评测装配。
- RETAIL_SUPPORT_COLLECTION 指定公共集合基础名，实际名称包含语料与向量身份。启动校验已有集合，检测到冲突时停止。
- RETAIL_PROFILE_ENABLED 可显式设置为 true。产品画像只在业务会话已绑定经核验账户后读写。
- RETAIL_TASK_FACTS 默认 false，可设 true 或 per_turn 使用逐轮提取，或设 event_driven 试用事件驱动提取。RETAIL_MEMORY_RECALL 默认 legacy，可设 on_demand 试用按需情景检索。 [P4 配置与验证](../evaluation/P4_RESULTS.md)
- RETAIL_SEMANTIC_ROUTING 可在中文 Full Multi 显式开启。RETAIL_SEMANTIC_MODEL_PATH 可指向已经准备的工件。 [知识设计](RAG_DESIGN.md) · [Agent 与记忆设计](AGENT_DESIGN.md)


## 监听端口与服务暴露

| 组件 | 默认地址或发布方式 |
| --- | --- |
| 普通 API | `API_HOST=127.0.0.1`、`API_PORT=8000` |
| Web 工作台 | `ORDERWEAVE_WEB_HOST=127.0.0.1`、`ORDERWEAVE_WEB_PORT=8010` |
| Vite 开发服务器 | 5173，`/api` 代理目标为 `127.0.0.1:8010` |
| Compose Redis | `6380:6379`（`REDIS_PORT` 可调），发布规则未指定回环地址 |
| Compose Chroma | `8002:8000`（`CHROMA_PORT` 可调），发布规则未指定回环地址 |

Compose 的发布端口可能监听所有接口，API 监听地址不会改变 Docker 服务的绑定。只在可信本机网络运行。需要限制服务暴露时，可在本机独立 Compose 配置中把端口映射显式绑定 `127.0.0.1`，或用宿主机防火墙限制。Redis 示例值为演示配置。Chroma 配置未设置生产认证。 [Compose 源码](../compose.yml) · [可信边界](TOOL_SECURITY.md)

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

导出只在身份、预览、确认、SQLite、事件、Guard 与最终 SSE 的断言全部通过后发生。操作 ID、会话 ID 与时间戳由新运行生成。轻量演示无需 Redis、ChromaDB、本地检索模型或模型供应商凭证。历史 DeepSeek 试验见[验收与评测](../evaluation/RESULTS.md#v4-final-合并结果)。实时模型交互需要单独的付费授权。

## 真实模型录制

[历史 P5C 工作台](../assets/p5c-workbench.jpg)保留旧版界面，最新真实模型中文消费者界面 30 秒演示见[首页 GIF](../assets/live-demo-cn-v130.gif)与[项目首页](../README.md)。

启动 Web 工作台，从「录制回放」选择「真实模型录制 · 三轮取消订单」。在 HTTPS 或本地 localhost／127.0.0.1 页面，浏览器读取公开 JSONL 后会与录制元数据中的 SHA-256 比对。可从任意回合查看 LangGraph 路径、模型输出、MCP 工具结果、Response Guard 和 SQLite 快照。选择第 2 轮，查看订单字段 `status` 从 `pending` 变为 `cancelled`。 [公开事件](../web/replays/06-real-cancel-order-zh.jsonl) · [录制元数据](../web/replays/06-real-cancel-order-zh.meta.json)

| 项目 | 实际记录 |
| --- | --- |
| 生成时间 | 2026-11-18 18:59:50（北京时间），会话 `20261118-185941-dd3edf` |
| 业务与录制代码 SHA | [`3ab1dab85a80453ef293c95d802c76e451f2cb3b`](https://github.com/zzhyyds857857/RetailResolve/commit/3ab1dab85a80453ef293c95d802c76e451f2cb3b) |
| 供应商与模型 | DeepSeek 官方 Anthropic 兼容接口。请求与响应 `model` 均为 `deepseek-flash`。官方文档对应版本为 DeepSeek-V4.1-Flash-1017 |
| 架构与结果 | 中文多 Agent，三轮完成。16 次有效模型响应，5 次本地 stdio MCP 调用，另有 1 次本地 Skill 加载 |
| Token | 输入 64,349，含缓存命中 50,812、未命中 13,537，输出 1,004。16 次使用量均与账本逐笔一致 |
| 本地账本 | ¥0.01856924，保留 6 位小数的回放值为 ¥0.018569。本次上限 ¥0.45，零未结算预留、零超界。费率按官方 Token 元数据与时段在本地结算，供应商最终账单未独立核实 |
| 公开文件 SHA-256 | `71fdf17148d337f16d8f79ca95e6ebb82eaaf6eb340332ee48ec9ca93c8f0208` |

最新中文 PostgreSQL Full 栈真实模型 30 秒操作演示见[消费者界面实拍 GIF](../assets/live-demo-cn-v130.gif)；下方保留历史 SQLite 三轮取消录制说明（对应 `web/replays/06-real-cancel-order-zh.jsonl`）。

三轮输入与前面的固定演示相同。第 1 轮核验沙箱身份、加载取消 Skill、读取订单并展示待确认操作，SQLite 订单保持 `pending`。第 2 轮记录后续明确确认，订单只取消一次。第 3 轮经 MCP 查询到 `cancelled` 与一笔沙箱退款，最终答复明确实际到账无法核实。126 条公开事件保留原始顺序、工具输入和结果、已发布回复与 SQLite 差异，并省略模型系统提示、最近请求上下文和供应商响应 ID。原始事件、SQLite 与预算账本在本地保留。回放只读取公开事件。 [DeepSeek 官方模型及计费](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

首次尝试使用录制代码 `ed7ef8d0902032721a6ad723b5785a59340ff414`。第二轮 Request Plan 遇到一次连接错误，业务取消完成后停止验收，第三轮未发送。首次尝试账本计入 ¥0.02457472，其中 ¥0.011270 为失败请求的保守预留扣记。两次账本合计 ¥0.04314396，首次尝试原始证据保留本地。两次尝试只覆盖该固定沙箱场景。

## P2 上下文与 Token 估算

API、CLI 和实时 Web 共用 `RETAIL_CONTEXT_STRATEGY`。`legacy` 为 Lite 和 Full 默认策略。`shadow` 在实际发送边界记录估算值，原上下文策略继续决定请求内容。显式 `tokenizer` 允许已验证范围内的校准值参与 Compiled Context 的快照去重。`adaptive` 增加历史公共商品投影，当前角色和任务满足条件且请求超过软预算时才执行。历史 Eval 配置继续使用各自的冻结策略。

如需试用分词器，准备固定版本的本地 `tokenizer.json`，将路径写入 `RETAIL_TOKENIZER_PATH`，用 `deepseek-flash` 和官方 Anthropic 兼容入口 `https://api.deepseek.com/anthropic`。文件 SHA-256 为 `c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b`。运行时只读本地文件。无路径、哈希不匹配和不匹配的服务均可从影子轨迹看到回退原因。 [固定版本 tokenizer.json](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/blob/314113f8a7dadb388215396ba5fbee2c610a04d6/tokenizer.json)

`RETAIL_CONTEXT_BUDGET_TOKENS` 是产品软预算，默认 32,000。估算的独立测试上限为 12,473 个实际输入 Token，对应分词器原始估算上限 12,785。超出观察范围时使用保守的上下文回退策略。费用仍由原请求字节上界和账本计算。 [P2 数据与结果](../evaluation/RESULTS.md#p2-token-估算与上下文专项)

## 历史 USD / SQLite Full 说明（P5C 基线）

当前正式中文演示使用 `cn-v1` 人民币 PostgreSQL 环境（见[PostgreSQL 产品模式](POSTGRES_PRODUCT.md#中文展示环境-cn-v1)与[Docker 部署指南](DEPLOYMENT.md)）；以下为历史 USD / SQLite P5C 基线说明。

使用现有 Full 默认值启动。中文交互的历史业务数据库仍为合成美元沙箱，P5B 曾出现中文预览和回执币种符号差异。P5C 验证了美元预览与回执，S12 Multi 第六轮普通明细中部分金额省略币种。项目演示覆盖沙箱交易。 [P5C 实测和限制](../evaluation/P5_RESULTS.md#p5c-真实定向结果)

中文回放首选「无线耳机排障转退货（8 轮）」，也可选择「公开退货政策咨询（2 轮）」。两项来自已封存的真实 P5C 评测。历史取消录制保留原版本与原话。配置详情在录制模式下为只读。 [公开回放与证据](TESTING.md#公开回放与证据)
