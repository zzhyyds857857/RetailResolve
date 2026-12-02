# 配置项与各运行入口

下表的“示例”指复制 [`.env.example`](../.env.example) 后的配置。普通 API 和 CLI 使用 [from_env](../agents/retail_runtime.py) 解析零售配置。Web 实时会话由 [build_session_runtime](../api/web_console.py) 构造独立配置。专项评测可传入显式配置，结果按运行快照归档。

| 能力或设置 | 普通 API / CLI 示例 | 零售解析器在变量缺省时 | Web 实时会话 |
| --- | --- | --- | --- |
| 零售模式 `RETAIL_MODE` | `true` | 未设时 API / CLI 进入旧通用模式 | 固定零售 |
| `RETAIL_AGENT_MODE`、`RETAIL_LANGUAGE` | `multi`、`zh` | `multi`、`zh` | 会话界面选择 `single` / `multi` 与 `zh` / `en` |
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

Web 的资产、模型凭据和入口选项可配置，零售能力开关不覆盖其固定 profile。最终真实 L3 使用独立 F2 profile，包含 Support、Hybrid、Qwen、Memory、Profile 和 Task Facts。真实 L2/L1 的 F0 及官方 harness 的各种 profile 按各自装配逻辑解释。 [评测配置](../evaluation/harness/config.py) · [实际覆盖](TEST_MATRIX.md)

## 模型、资产和数据路径

- 零售 API/CLI 读取 `ANTHROPIC_API_KEY` 与 `LLM_MODEL`，允许 `ANTHROPIC_MODEL` 回退。兼容提供方须配置 `ANTHROPIC_BASE_URL`。Web 的 `model_settings` 要求 `LLM_MODEL`，并读取同名密钥和地址。录制回放不调用供应商。
- 普通 API/CLI 会读取仓库根 `.env`，已有进程变量优先。Web lifespan 通过 harness 读取 `HARNESS_ENV_FILE`（缺省仓库根 `.env`），覆盖已读取的同名进程配置。Web 的监听、会话目录、容量上限和预算有模块加载期读取项，应在启动命令的环境中预先设置。
- 示例种子及政策位于 `data/retail-assets/`，使用 `RETAIL_SEED_PATH` 和 `RETAIL_POLICY_PATH`。零售解析器两项缺省指向历史 `evaluation/data/retail_sandbox/`。Web 缺省走 harness 的 `HARNESS_SEED_PATH`、`HARNESS_POLICY_PATH` 和 τ² 目录。建议保留示例的显式路径。
- API/CLI 的 `RETAIL_DB_PATH`、`RETAIL_CHECKPOINT_PATH`、`RETAIL_BUDGET_LEDGER` 和 `RETAIL_EVENT_LOG` 用于隔离业务和账本。Web 在 `ORDERWEAVE_WEB_SESSIONS` 下按会话创建，默认 `data/web-sessions`。并行会话容量默认 4（`ORDERWEAVE_WEB_MAX_SESSIONS`）。
- `ORDERWEAVE_RETAIL_SKILLS_DIR` 可替换零售按需 Skill 目录。`ORDERWEAVE_SKILLS_DIR` 属于旧加载器或 inline 兼容路径。 `RETAIL_CONTEXT_BUDGET_TOKENS` 缺省 32,000，是拼装输入的预算。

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
