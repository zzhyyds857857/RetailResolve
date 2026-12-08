# 安装与本地运行

运行环境为 Python 3.12 和 uv，Web 构建另需 Node.js 与 npm。Windows 用户可在 PowerShell 构建 Web，再从 WSL2 Ubuntu 进入同一仓库启动 Python 服务。先安装锁定依赖。首次同步依赖和获取运行资产会访问上游，播放已发布的回放不会调用模型。 [Python 依赖](../pyproject.toml) · [前端依赖](../web/package.json)

## 无密钥播放 Web 回放

在 Windows PowerShell 执行：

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

继续操作会向配置的模型供应商发请求并可能产生费用。第一次准备合成资产时，使用以下入口获取固定 τ² 种子、政策、任务和许可证。去掉 `--download` 可复核已有资产：

```bash
uv run --locked python -m evaluation.prepare_assets --download
test -f .env || cp .env.example .env
```

在本机编辑 `.env`，填写 `ANTHROPIC_API_KEY`、`LLM_MODEL` 与兼容提供方所需的 `ANTHROPIC_BASE_URL`。DeepSeek 示例模型为 `deepseek-flash`，Anthropic 兼容地址为 `https://api.deepseek.com/anthropic`。核对使用当天的供应商费率。公开示例中的种子和政策路径可直接指向已准备资产。Web 起服务后选择「实时对话」，可按会话选择单／多 Agent 和语言。Web 固定为轻量配置。 [配置参考](#配置参考) · [DeepSeek 兼容说明](https://api-docs.deepseek.com/guides/anthropic_api/)

Web 的每会话本地预算默认 0.5 元。需要调整时，在启动前设置进程环境变量 `ORDERWEAVE_WEB_SESSION_BUDGET_CNY`。Web 用 harness 的固定历史费率估算费用，调整普通 API／CLI 的费率变量只会更新普通入口的估算。实际费用请查供应商账单。 [费用估算与结算策略](#费用估算与结算策略)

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

真实会话使用 `POST /chat`，JSON 字段为 `message`、`user_id`、`conv_id`。使用响应中的会话 ID 续接。独立 CLI 入口如下：

```bash
uv run --locked python -m api.main --cli
```

API 与 CLI 同时运行独立实验时，应使用不同业务库、checkpoint、账本及事件文件。画像启用时还需隔离命名空间。[入口源码](../api/main.py) · [数据路径](#模型资产和数据路径)

API 保留 `GET /health`、`/monitor`、`/trace/tools`、`/trace/tool/{request_id}`、`/metrics` 和 Skill 目录。启用知识组件时可调用 `POST /search` 和 `GET /knowledge/stats`。旧客服的 `POST /eval/run`、`/knowledge/add` 和 `/knowledge/upload` 已退役。评测通过 harness 运行，零售知识材料按固定语料装配。 [评测入口](../evaluation/README.md) · [知识配置](#检索与画像可选项)

## 启用可选 RAG 和 Memory

以下是**普通零售 API 或 CLI** 的可选配置路径。先在受信任的本地环境准备 Redis、HTTP Chroma、MiniLM 缓存和经过校验的 Qwen 快照。Compose 默认端口发布未限制为回环，先按[服务暴露说明](#监听端口与服务暴露)核对环境。仅当需要服务且具备本地访问边界时启动：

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

在专用本地 `.env` 使用以下能力开关，另行填写正确的模型路径、Redis URL 和预算。关闭不使用的可选能力。

```dotenv
RETAIL_LANGUAGE=zh
RETAIL_ENABLE_KNOWLEDGE=true
RETAIL_KNOWLEDGE_CORPUS=retail-knowledge-v2
RETAIL_EMBEDDING_MODEL=qwen
RETAIL_RETRIEVAL_MODE=hybrid
RETAIL_RERANKER_MODEL=qwen
RETAIL_ENABLE_MEMORY=true
RETAIL_PROFILE_ENABLED=true
RETAIL_TASK_FACTS=true
RETAIL_SUPPORT_ENABLED=false
RETAIL_SEMANTIC_ROUTING=false
```

`RETAIL_QWEN_PYTHON` 指向独立虚拟环境启动器，`RETAIL_QWEN_MODEL_DIR` 包含两个固定模型子目录。Worker 依赖和权重校验见[Qwen 环境](../evaluation/README.md#可选-qwen-本地检索wsl)。`CHROMA_EMBEDDING_CACHE` 用于 MiniLM 缓存，留空时 Memory 使用项目下的默认目录。启用有限 Support 时使用独立集合并依照适用语料约束。 [Knowledge V2](../knowledge/retail_v2/README.md) · [RAG 设计](RAG_DESIGN.md) · [Memory 设计](AGENT_DESIGN.md#上下文与记忆)

## 配置参考

下表的“示例”指复制 [`.env.example`](../.env.example) 后的配置。普通 API 和 CLI 使用 [from_env](../agents/retail_runtime.py) 解析零售配置。Web 实时会话由 [build_session_runtime](../api/web_console.py) 构造独立配置。专项评测可传入显式配置，结果按运行快照归档。

| 能力或设置 | 普通 API / CLI 示例 | 零售解析器在变量缺省时 | Web 实时会话 |
| --- | --- | --- | --- |
| 零售模式 `RETAIL_MODE` | 省略 | 缺省进入零售，显式旧值报迁移错误 | 固定零售，回放独立 |
| `RETAIL_AGENT_MODE`、`RETAIL_LANGUAGE` | `multi`、`zh` | `multi`、`zh` | 默认 `multi`、`zh`，可按会话选择 `single` 或 `en` |
| `RETAIL_WORKFLOW_MODE` | `langgraph` | `langgraph`，兼容 `legacy` | 固定 `langgraph` |
| `RETAIL_CONTEXT_MODE`、`RETAIL_SKILL_MODE` | `compiled`、`on_demand` | 同示例，另支持 `window`、`inline` | 固定 `compiled`、`on_demand` |
| `RETAIL_REQUEST_PLAN`、`RETAIL_PUBLISH_REVISION` | 均 `true` | 均 `true` | 固定开启 |
| `RETAIL_ENABLE_MEMORY`、`RETAIL_ENABLE_KNOWLEDGE` | 均 `false`，可启用 | 均 `true`，需准备资源或显式关闭 | 固定关闭 |
| `RETAIL_PROFILE_ENABLED`、`RETAIL_TASK_FACTS` | 均 `false`，可启用 | 均 `false`。Profile 依赖 Memory，Task Facts 在 compiled 上下文中供模型读取 | 固定关闭 |
| `RETAIL_SEMANTIC_ROUTING` | `false`，可启用 | `true`，只在中文多 Agent 构造分类器 | 固定关闭 |
| `RETAIL_SUPPORT_ENABLED` | `false`，可启用 | `false`，启用时需中文零售及知识检索 | 固定关闭 |
| `RETAIL_MODEL_THINKING` | 空，沿用供应商默认 | 空 | 固定传入禁用 |
| 预算及费率 | `RETAIL_BUDGET_CNY=1`，两项每百万 Token 费率需填写 | 本地预算 5 元，`RETAIL_INPUT_CNY_PER_MTOK` 与 `RETAIL_OUTPUT_CNY_PER_MTOK` 必须为正值 | `ORDERWEAVE_WEB_SESSION_BUDGET_CNY` 缺省 0.5 元。费率固定，见[费用估算与结算策略](#费用估算与结算策略) |
| MCP 超时 | 可设置 `RETAIL_MCP_TIMEOUT_SECONDS` | 30 秒 | 固定 60 秒 |

Response Guard 由零售服务统一执行。Publish Revision 与 Request Plan 可通过普通入口配置，Request Plan 依赖 compiled 上下文。legacy 工作流、window 上下文和 inline Skill 供零售兼容和对照使用。Web 的会话配置与独立评测配置仍分别装配。

Web 的资产、模型凭据和入口选项可配置，零售能力开关不覆盖其固定 profile。最终真实 L3 使用独立 F2 profile，包含 Support、Hybrid、Qwen、Memory、Profile 和 Task Facts。真实 L2/L1 的 F0 及官方 harness 的各种 profile 按各自装配逻辑解释。 [评测配置](../evaluation/harness/config.py) · [实际覆盖](TESTING.md#当前功能与有效证据)

## 模型、资产和数据路径

- 零售 API/CLI 读取 `ANTHROPIC_API_KEY` 与 `LLM_MODEL`，允许 `ANTHROPIC_MODEL` 回退。兼容提供方须配置 `ANTHROPIC_BASE_URL`。Web 的 `model_settings` 要求 `LLM_MODEL`，并读取同名密钥和地址。录制回放不调用供应商。
- 普通 API/CLI 会读取仓库根 `.env`，已有进程变量优先。Web lifespan 通过 harness 读取 `HARNESS_ENV_FILE`（缺省仓库根 `.env`），覆盖已读取的同名进程配置。Web 的监听、会话目录、容量上限和预算有模块加载期读取项，应在启动命令的环境中预先设置。
- 示例种子及政策位于 `data/retail-assets/`，使用 `RETAIL_SEED_PATH` 和 `RETAIL_POLICY_PATH`。零售解析器两项缺省指向历史 `evaluation/data/retail_sandbox/`。Web 缺省走 harness 的 `HARNESS_SEED_PATH`、`HARNESS_POLICY_PATH` 和 τ² 目录。建议保留示例的显式路径。
- API/CLI 的 `RETAIL_DB_PATH`、`RETAIL_CHECKPOINT_PATH`、`RETAIL_BUDGET_LEDGER` 和 `RETAIL_EVENT_LOG` 用于隔离业务和账本。Web 在 `ORDERWEAVE_WEB_SESSIONS` 下按会话创建，默认 `data/web-sessions`。并行会话容量默认 4（`ORDERWEAVE_WEB_MAX_SESSIONS`）。
- `ORDERWEAVE_RETAIL_SKILLS_DIR` 可替换零售按需 Skill 目录。`ORDERWEAVE_SKILLS_DIR` 用于零售 Single Agent 的 inline Skill 加载。 `RETAIL_CONTEXT_BUDGET_TOKENS` 缺省 32,000，是拼装输入的预算。

## 费用估算与结算策略

- **Web 实时会话**从进程环境读取 `ORDERWEAVE_WEB_SESSION_BUDGET_CNY`，每个会话默认 0.5 元。Web 在模块加载时读取这项配置，需在启动命令的环境中预先设置。`build_session_runtime` 为每个会话创建独立账本，并从 harness 传入固定费率，输入 2 元、输出 8 元，单位均为每百万 Token。普通 API／CLI 的预算和费率变量只作用于普通入口。 [Web 入口](../api/web_console.py) · [Harness 配置](../evaluation/harness/config.py)
- **普通零售 API／CLI**从 `RETAIL_INPUT_CNY_PER_MTOK` 和 `RETAIL_OUTPUT_CNY_PER_MTOK` 读取正数费率，单位同上。`RETAIL_BUDGET_CNY` 的代码默认值为 5 元，示例 `.env` 设置为 1 元。普通入口始终使用通用的 `legacy` 策略，即使也选择了 `deepseek-flash`。 [API／CLI 入口](../api/main.py) · [运行时配置](../agents/retail_runtime.py)

账本在请求发出前按估计输入上界和请求允许的最大输出量预留预算。收到有效用量后，通用 `legacy` 策略把普通输入、缓存读取和缓存写入合并，按同一输入费率结算，再计入输出。Web 的模型名精确为 `deepseek-flash` 时，harness 选择 `deepseek_flash_cache_20261024`。这项策略使用固定历史费率，普通输入及缓存写入为 2 元、缓存读取为 0.04 元、输出为 8 元，单位均为每百万 Token。它以请求预留时间按 UTC+8 判定，周一至周五的 09:00–12:00、14:00–18:00 按全价，其余时段按半价，起始时间计入、结束时间排除，且没有法定节假日日历。Web 的其他模型使用 `legacy`，仍按 Web 固定费率估算。响应缺少有效用量时，本地账本按预留金额记账。 [账本实现](../evaluation/retail_ledger.py)

Web 固定费率来自代码中的历史价格，账本据此做本地预算和用量估算。如果供应商费率或适用规则有变化，Web 账本可能低估或高估费用。0.5 元的默认预算只约束 Web 的本地预留与记账，实际费用以供应商当期账单为准。

## 检索与画像可选项

| 配置 | 实际行为 |
| --- | --- |
| `RETAIL_KNOWLEDGE_CORPUS=retail-knowledge-v2` | 公开 V2，仅支持中文。空值需匹配历史 `RETAIL_KNOWLEDGE_PATH` 及固定哈希 |
| `RETAIL_EMBEDDING_MODEL`、`RETAIL_RETRIEVAL_MODE`、`RETAIL_RERANKER_MODEL` | `qwen/minilm`、`dense/bm25/hybrid`、`qwen/llm`。示例采用 `qwen/hybrid/qwen`。LLM 重排可能产生模型调用 |
| `RETAIL_QWEN_PYTHON`、`RETAIL_QWEN_MODEL_DIR` | 独立虚拟环境启动器与权重根目录，缺省 `data/embedding-env` 与 `data/models`。保持启动器路径，避免跳过虚拟环境 |
| `RETAIL_COLLECTION`、`RETAIL_SUPPORT_COLLECTION` | 知识和 Support 分别使用集合名，Support 集合不得与普通集合同名。独立测试使用新集合 |
| `RETAIL_SEMANTIC_MODEL_PATH` | 可显式指向仓库已跟踪的 V1 工件。默认 `core/retail_semantic_model.json` 在公开树不存在 |
| `REDIS_URL`、`CHROMA_HOST`、`CHROMA_PORT` | 可选服务连接。启用 Memory 时还需 MiniLM，`CHROMA_EMBEDDING_CACHE` 指向其缓存根 |
| `RETAIL_MEMORY_KEY_PREFIX`、`RETAIL_MEMORY_COLLECTION_SUFFIX` | 独立实验隔离 Redis 键和 Chroma 集合。Profile 按用户标识读取，在单命名空间中保持一个写入运行时 |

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

验证环境为 Windows Node.js 22 和浏览器、WSL2 Ubuntu CPython 3.12。公开真实录制与最终三轮轻量评测分开统计。Web 构建和运行入口见[本地运行](../README.md#本地运行)。内置回放可以直接观看。重新执行演示时，先用 `evaluation.prepare_assets` 准备或校验项目固定资产，再从仓库根目录在 WSL 执行：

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

导出只在身份、预览、确认、SQLite、事件、Guard 与最终 SSE 的断言全部通过后发生。操作 ID、会话 ID 与时间戳由新运行生成。轻量演示无需 Redis、ChromaDB、本地检索模型或模型供应商凭证。历史 DeepSeek 试验见[验收与评测](../README.md#v4-final-验收)。实时模型交互需要单独的付费授权。

## 真实模型录制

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

[控制台回放 GIF](../assets/real-model-demo-zh.gif)使用实际 Web 页面录制，播放速度为 4 倍，在确认或执行后短暂停留。

三轮输入与前面的固定演示相同。第 1 轮核验沙箱身份、加载取消 Skill、读取订单并展示待确认操作，SQLite 订单保持 `pending`。第 2 轮记录后续明确确认，订单只取消一次。第 3 轮经 MCP 查询到 `cancelled` 与一笔沙箱退款，最终答复明确实际到账无法核实。126 条公开事件保留原始顺序、工具输入和结果、已发布回复与 SQLite 差异，并省略模型系统提示、最近请求上下文和供应商响应 ID。原始事件、SQLite 与预算账本在本地保留。回放只读取公开事件。 [DeepSeek 官方模型及计费](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

首次尝试使用录制代码 `ed7ef8d0902032721a6ad723b5785a59340ff414`。第二轮 Request Plan 遇到一次连接错误，业务取消完成后停止验收，第三轮未发送。首次尝试账本计入 ¥0.02457472，其中 ¥0.011270 为失败请求的保守预留扣记。两次账本合计 ¥0.04314396，首次尝试原始证据保留本地。两次尝试只覆盖该固定沙箱场景。
