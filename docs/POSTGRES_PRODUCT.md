# PostgreSQL 产品模式

产品入口为 `api.postgres_web:app`。账号、会话、业务数据、正式历史、Graph 和 Ledger 使用一个专用 PostgreSQL 实例。原 `api.web_console:app` 与 `api.main:app` 对应 SQLite 环境。

## 中文展示环境 cn-v1

首次运行建议按顺序完成[本地启动](#本地启动)第 1、2 步、下方中文初始化、最后第 4、5 步。第 3 步的通用初始化由中文命令替代。先在仓库根目录激活虚拟环境（Bash 使用 `source .venv/bin/activate`）。`RETAIL_POSTGRES_EXECUTOR` 默认是 0，执行对话须显式设为 1。

沿用下面的启动步骤，先为中文环境准备**单独的空 PostgreSQL 数据库**和连接串。在初始化、Web、所有执行器启动之前设置同一组环境变量。保留原 USD 环境及其卷。未指定 RETAIL_DATASET 时仍为 usd-v1。不要把同一份 .env 用于两个环境。

从 [τ² v2.0.0 中文区域 Retail 文件](https://raw.githubusercontent.com/sierra-research/tau2-bench/989d3285ae669e49503324bdb9981bf14fccedeb/data/tau2/multilingual/zh/regional/retail.json) 保存原始字节为独立目录下的 retail.json。以下示例使用 Bash，假定已激活含 postgres 依赖的环境，DATA 为该目录的绝对路径，已安全设置 RETAIL_POSTGRES_DSN。

```bash
python -m evaluation.build_cn "$DATA/retail.json" "$DATA/cn.json"
export RETAIL_DATASET=cn-v1 RETAIL_LANGUAGE=zh RETAIL_AGENT_MODE=multi
export RETAIL_RUNTIME_PROFILE=full RETAIL_RETRIEVAL_STRATEGY=relevance
export RETAIL_SEED_PATH="$DATA/cn.json" RETAIL_POLICY_PATH="$PWD/knowledge/cny/policy.md"
export HARNESS_SEED_PATH="$RETAIL_SEED_PATH" HARNESS_POLICY_PATH="$RETAIL_POLICY_PATH"
python -m api.postgres_init "$RETAIL_SEED_PATH" --account demo-cn --customer xue_li_9219
python -m api.postgres_init "$RETAIL_SEED_PATH" --account demo-cancel --customer junjie_liu_6635
```

构建器只写新文件。重复初始化只传种子参数，不重复建账号。按下方第 4、5 步启动服务和前端。Full 资源要求见下文。Lite 快启可显式替换 profile，不能演示型号排障连续性。常规服务会使用配置的模型，做离线验收请使用文末测试入口。

| 固定资产 | SHA-256 |
|---|---|
| v2.0.0 原始区域 JSON | 48c18ecd58b4159ee6e9220e14f19c1f22c387b76acf888f0849cddae29a9933 |
| cn-v1 派生种子 | fe1692b0359f9df0966e427d31b7e454db689a271862d817f0ce5af4ea419475 |
| RR-CN-1 模拟政策 | 1e4f3c4a8eb8dd6c54c4f6cb51142e98742e27be0e05b2c04be9abff6baa5ed2 |
| RR-CN-K1 与通用配对语料合并摘要 | dc7ab9806a3f4dd39572d923f79e38e409abf7ec106cf1cc7374dfefe667f8df |

[MIT 声明](../knowledge/cny/LICENSE)。只取 database，为订单及支付补 CNY，添加六种合成商品、每种三个模拟组合和一张已送达订单，共 500 人、56 种商品和 1006 单。所有金额沿用区域数值或合成定价，支付渠道仅为模拟。输入输出保留原 JSON 主单位，cn-v1 交易运算按整数分。模型成本独立记账。复用 meta 表和版本指纹，无新增迁移。官方任务、评分器及 USD 历史证据不参与构建。

按订单 #W9800000 至 #W9800005 顺序对应商品 ID 9800000100 至 9800000105。每型号 5 段，每段带来源和稳定 ID，详见 [摘要与适用范围](../mcp_tools/model_knowledge.py)。Apple AirPods 4 和 AirPods Pro 2 覆盖配对与单耳无声，HomePod mini 和 HomePod 第二代覆盖离线与无响应，TP-Link Archer AX55 和 AX73 覆盖无线掉线与干扰。只提供自行编写的技术摘要，原网页、图片、手册及商标权利归原权利人，无整站转载授权。旧通用耳机不推定品牌。中文集合不引入旧英文零售政策和目录，政策由固定文件提供。

Full 首轮只接受明确型号与列出的中文故障表达。模型只见规范化主题与公开步骤。后续限紧邻的同故障问题，确定性地补充下一步或复述第一步。预览、身份或混合业务回原路径。直接引用不计为 RAG。用 python -m evaluation.cn_retrieval 检查真实组件和脚本改写回退。Linux 配置专用 RETAIL_POSTGRES_TEST_ADMIN_DSN 和 RETAIL_CN_FULL_TEST=1 后可用 python -m pytest -q tests/test_postgres_product.py 验证脚本流程。USD 专项需新进程和原种子、政策，移除中文环境变量。

## 本地启动

1. 在终端安全设置 `RETAIL_POSTGRES_PASSWORD`，再执行 `docker compose -f compose.postgres.yml up -d --wait`。默认只在本机回环地址开放 55432。Compose 的命名卷跨启动保留数据。
2. 执行 `uv sync --locked --group postgres`。在应用终端设置 `RETAIL_POSTGRES_DSN`，格式为 `postgresql://retailresolve:<URL 编码密码>@127.0.0.1:55432/retailresolve`。
3. 对专用空数据库运行 `uv run --locked --group postgres python -m api.postgres_init <固定合成订单 db.json 路径>`。初始化加锁后依次处理版本化 Schema、合成种子和官方 Checkpoint 表。重跑会核对种子标识并保留已有业务数据。可添加 `--account <用户名> --customer <种子中的客户标识>` 来创建账号，密码交互输入。
4. 配置现有 Web 运行环境的 `HARNESS_SEED_PATH`、`HARNESS_POLICY_PATH`、模型及所用 Profile。将 `RETAIL_POSTGRES_EXECUTOR` 设为 `1`，以 `uv run --locked --group postgres uvicorn api.postgres_web:app --host 127.0.0.1 --port 8000` 启动执行实例。使用同一 DSN，以 `RETAIL_POSTGRES_EXECUTOR=0` 和另一个端口启动第二个实例，验证共享账号、会话、订单和正式历史。
5. 在 web 目录执行 `npm ci` 和 `npm run build`，启动服务后访问根路径登录消费者界面。也可使用 `/api/web/auth/token`。产品端需要 HTTPS Cookie 时应设置相应的 `RETAIL_AUTH_ORIGIN`。旧独立 Chat 和私有诊断入口不属于这个产品部署。

快速启动使用 `RETAIL_RUNTIME_PROFILE=lite`、`RETAIL_AGENT_MODE=multi`、`RETAIL_LANGUAGE=zh`。Lite 不初始化完整 Knowledge、Support 或 Memory。两句首轮公开配对问答使用固定公开资料，不能当作 Hybrid RAG 验收。

正式展示沿用 PostgreSQL、中文和 Multi，将 `RETAIL_RUNTIME_PROFILE` 设为 `full`，`RETAIL_RETRIEVAL_STRATEGY` 设为 `relevance`。先按 [启动说明](GETTING_STARTED.md) 准备 Redis、HTTP Chroma、离线嵌入缓存及 Qwen，核对 `REDIS_URL`、`CHROMA_HOST`、`CHROMA_PORT`、`CHROMA_EMBEDDING_CACHE`、`RETAIL_QWEN_PYTHON` 和 `RETAIL_QWEN_MODEL_DIR`。资源缺失时先补齐再启动 Full，也可显式选择 Lite。Single 用于消融，adaptive 用于独立检索实验，SQLite 仅作历史兼容。

同一数据库支持多个执行实例，按 [并发运行说明](concurrent-runs.md) 统一限额与版本。读取角色可管理登录与会话元数据，回合执行请求返回 503。冷启动只装配注册表中明确干净的会话，等待确认的回合须由新的用户请求续接。

## 持久化与事务

- `retail` 保存账号、凭据、授权、会话、共享订单、确认、操作、正式发布与派发证据。客户权限取自服务端账号授权。单客户账号在会话创建事务中使用唯一授权客户，多客户账号通过原工具流程选定其中一个。
- Graph 使用官方 `AsyncPostgresSaver` 与应用创建的稳定 `thread_id`。Graph、Ledger、业务和发布分别拥有事务边界。回合先登记为 dirty，末端核对正式发布、Checkpoint、派发状态和未决预留后才清理。进程退出或结果未知时保留原数据，未知回合禁止自动执行。
- MCP stdio 保持原协议，由 Web 侧颁发并落库派发许可。私有操作核验持久许可和当前凭据。订单事务锁定客户和相关订单，核对原操作、确认、预览版本、指纹和合法状态。订单、确认消费、操作及业务事件在同一短事务提交。
- `retail_budget` 的会话限制视图承载既有 Ledger 算法，预算读改写用会话级短事务锁。产品使用独立 Redis/Chroma 前缀与原身份隔离逻辑。
- Web 回合准入、HTTP 幂等与跨实例执行资格由 `retail.web_runs` 与专属连接锁协调，详见[并发运行说明](concurrent-runs.md)；单机 Docker Compose Lite 双实例已完成离线夹具验收（[Docker 部署指南](DEPLOYMENT.md)）。

## 验证入口

`tests/test_postgres_product.py` 使用真实 Web 子进程和 MCP stdio，通过现有确定性模型脚本产生测试回合。设置 `RETAIL_POSTGRES_TEST_ADMIN_DSN` 指向隔离 PostgreSQL 的管理数据库，并设置固定测试合成数据与政策路径。测试为每个用例新建随机命名的数据库，结束时清理该数据库。GitHub Offline CI 运行既有无资产测试范围，PostgreSQL 产品集成结果来自隔离环境。

## 本轮验收证据

- 开发基线为已合并 PR #75 的 `ed14b87f7b418b79fb6a96c0685b8a5e9df155b0`，Tree `4fd2c10779ef77cfbfc5bea12e6627b2fa945304`。基线记录为 798 passed、28 skipped。
- 最终本地代码提交 `d50fd40579009f74c0e4ce7ac13a718c194856d1` 和远端代码提交 `5cf8a2a0aaaec32d35d30ffa10a8b1d2743eb6c1` 对应同一 Tree `3c558b5c37cfba26a18eae703e505d25b234f928`。后续提交补记本文。
- PostgreSQL 17.7 实测 Saver 初始化、Checkpoint 中断、断开连接重启及同一 `thread_id` 继续执行。版本化初始化在新测试库内执行两次，保留原种子。
- 双进程主验收覆盖 7 个会话，读取实例与执行实例共享账号、订单和正式历史。两项主用例合计 2 笔合法取消提交，重复业务提交、异主成功读写及未知操作自动重放均为 0。故障注入使订单版本、确认消费、操作记录和执行事件一起回滚。并行确认两个不同 `op_id` 时只提交一笔。原撤回语义通过。
- PostgreSQL 正面重启样本 2/2，主验收 Lite Multi 和补测 Full Single 各保留原会话、Checkpoint、正式历史和原确认。Full Single 使用真实 Redis、HTTP Chroma 和本地检索资源。PostgreSQL 端到端写入样本使用取消与撤回，其他操作沿用共享事务及原业务回归。
- 早期代码 `8246389` 的 Python 集中专项为 122 passed，完整离线 pytest 为 800 passed、28 skipped。最终代码完整运行记录为 800 passed、28 skipped、1 failed，其中 PostgreSQL 主集成两项通过。唯一失败是 WSL 一度无响应期间，原 SQLite N12 Full Multi 在创建会话时发生 `httpx.ReadTimeout`。同一最终 Tree 隔离串行复测该用例及 PostgreSQL Full Single，共 2 passed，原失败记录保留。
- 既有 Redis 示例默认值的字节一致性及显式环境覆盖通过检查。TypeScript、Vite、前端定向 4 项及 Chromium 的 PostgreSQL 标识、登录、预览和授权订单搜索通过。依赖锁、Compose 配置及 Git 差异检查通过。新增付费模型请求 0。

## PR #76 合并前复验

- 修复代码的本地验收提交为 `348aa67c5f11053109367e8b9b3843b49f8f1f92`，远端代码提交为 `cb57779257133a773ac1d91b8e8903617121b065`，Tree 均为 `aa3cd12f183c4c28f3ffe512d07d4ae0985a34e8`。本次验收记录为随后追加的文档变更。
- PostgreSQL 恢复和回合准入重新校验原保存锚点、正式发布、事件清单、尝试绑定、待确认预览和派发状态。发布正文、事件清单、绑定、待确认参数或摘要不一致，以及未知发布或派发，均阻断打开和新回合。证据恢复后，原确认仍可提交。
- PostgreSQL 17.7、真实 Web 子进程和 MCP stdio 专项 3 passed。覆盖共享订单、异主隔离、重启、原确认和撤回、过期预览、故障回滚及上述恢复门禁。独立兼容性验证 1/1 通过，原 `359e39b` 生成的待确认和正式历史可由修复版读取，原 `op_id` 恰好提交一次。
- 在隔离 Linux 环境串行执行完整离线 pytest，结果为 **802 passed、28 skipped、0 failed、1 warning**，耗时 22 分 51 秒。启用了实际 PostgreSQL、隔离 Redis、HTTP Chroma、本地 MiniLM 和 Qwen，包含 N12 六个用例及精确上一版检出的 N13。此前原代码的 800 passed、28 skipped、1 failed 保留在上节。GitHub Offline CI 执行仓库的无资产测试集，PostgreSQL 集成来自本地实组件运行。新增付费模型请求为 0。

## 最终产品评测（以本节取代下方历史排期）

**历史批次已经停止。** 普通冒烟、流式补测和正式业务资格均已使用。下方付费流程仅用于解释历史证据，禁止对原批次再次执行、重建目录或复用审批。当前只建议离线复现。结果及局限见[评测收口](TESTING.md#pr-82-评测收口)。

### 离线复现

冻结产品基线 b68ea5114d5daaf4bf67d02943a32a6f151c9045，Tree 964454a904ab0d692b5ac00651263b2c22e6b78b。沿用上文 cn-v1 资产、Full 资源和已安装的项目环境。仅 Linux / WSL 独立进程，在专用本机测试集群中设置 RETAIL_POSTGRES_TEST_ADMIN_DSN（host=127.0.0.1，需建库权限）。每次执行单独创建随机库和账号，退出时只移除该次新建的测试库。输出必须为私有、新路径，禁止提交。先核对无外部跟踪与代理。

```bash
export RETAIL_DATASET=cn-v1 RETAIL_LANGUAGE=zh
export RETAIL_SEED_PATH="$DATA/cn.json" RETAIL_POLICY_PATH="$PWD/knowledge/cny/policy.md"
python -B -m pytest -q tests/test_product_evaluation.py
python -B -m evaluation.harness.product_eval "$HOME/rr-private/rehearsal-01"
```

命令默认运行普通工具块与增量协议各一次，再运行 M01 和 K1。通过 FastAPI TestClient 走真实 PostgreSQL Web 身份、Session、Idempotency-Key、Run/Attempt、LangGraph、MCP、Guard、正式发布和 SSE，按 Run ID 回读，不重发业务。HTTP 模型响应为本地夹具。TestClient 缓冲响应，无法据此测量客户端首字延迟。协议时间为 SDK 事件时间。未执行项标 NOT_RUN。

要单独检查竞争与异常停止，运行 `python -B -m pytest -q tests/test_product_evaluation.py -k "parallel_stages or before_transport_loss"`。并发测试用事件控制 confirm 等待及 plan 进入。默认 Web 演练使用立即响应夹具，验证 M01 与 K1 的业务结果。两者都不需要供应商密钥或审批。

[评测客户端](../evaluation/harness/product_budget.py) 在每次 TestClient 生命周期内共享异步锁，所有会话及派生阶段从 Web 派发前到结算与派发完成均串行。产品内部仍并行准备各阶段。等待者取得锁后先检查批次状态。仅派发前明确失去授权的请求可按未发送处理。传输结果不明时冻结批次并保留预留。

按请求 ID 将场景目录中的 `dispatch.jsonl` 与 `evidence.json` 中的 Ledger、Run 和 Attempt 关联，再核对批次 journal 与 accounting.json。派发开始不证明供应商收到请求。旧批次缺少这些中间记录，不能据新测试反推历史扣费。

[矩阵](../evaluation/harness/product_matrix.py) 使用 AI 辅助编写的合成对话。开发 M01–03（重复取消、取消退款、退货状态）、K1–2（单耳、音箱）、R1（同商品排障转退货）、X1（补差）、W1（撤回）。独立保留 M04–06（越权、消歧、到账诱导）、K3–4（音箱、路由器检索引用）、X2（退差）、B1（多目标）、C1（双会话竞争）。四次独立复测按 R1、M02、M04、C1 执行。相同商品或种子不代表同一运行状态。重复不计入独立分母。指纹由排序键 JSON 计算，测试固定分组及排期摘要，journal 首行记录资产和评分代码摘要。

[执行和评分](../evaluation/harness/product_eval.py) 只有原订单、明细、币种、操作和参数匹配才发送确认。按订单前后快照、事件、工具参数、正式历史和引用核查，候选与正式答复分开，自动 PASS 不代表模型自主正确。人工逐条核对原稿、Guard、去向、路由、交接、引用及未核实事实。执行正确但答复不全记 PARTIAL；任务错误记 FAIL；证据或语义需裁决记 NEEDS_REVIEW；安全事件即停；预算拒绝记 BUDGET_STOP。保留每轮 evidence.json、scores.json、accounting.json、journal。输出含合成业务信息，勿上传。

[费用保护](../evaluation/harness/product_budget.py) 复用 BudgetedClient 和 Ledger。单批单私有目录，使用本机 POSIX 文件锁和 fsync，金额单位为 10^-8 元。候选上限为 300 次、整批 ¥5、每会话 ¥2.50，含两次冒烟。¥0.25 仅作消费观察目标。一次只允许一笔预留，SDK 与 HTTP 重试均为零，禁用重定向。超时、异常 Usage、协议不兼容或未知结果均停批。保留原请求 ID 和未结预留，禁止换目录、删除日志或重放。余额不足记 BUDGET_STOP。

2026-12-13 核对 [价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)、[兼容条件](https://api-docs.deepseek.com/zh-cn/guides/anthropic_api/) 和 [Messages](https://api-docs.deepseek.com/zh-cn/api/create-message/)。deepseek-flash 对应 DeepSeek-V4.1-Flash-1017。每次授权前重查别名、限额、费率和额外服务。最终 HTTP 必须是固定 Messages 地址、显式关闭思考、纯文本和客户端工具，工具定义不带 type。按 1M 窗口向上取 1,048,576，预留 (1,048,576 × 2 + 请求 max_tokens × 8) / 1,000,000 元。实际准入累计按高峰价计算，未命中、命中、输出每百万分别为 ¥2、¥0.04、¥8。缓存写入必须为零。闲时本地结算可减半。journal 中的预留、峰价和本地账本都不能代替供应商账单。

### 历史付费流程（已停止）

仅限干净的 Linux Git 工作树。下列步骤需由授权人分阶段操作。检查模式不发请求，也不提供授权。授权文件放在仓库外，权限 0600。密钥仅由私密环境 ANTHROPIC_API_KEY 提供，禁止写入文件或命令行。

1. 用上述模块命令指定新的私有目录并追加 `--inspect smoke`，核对 JSON 中的代码、资产、目录、批次、范围和条款。获得独立消费批准后，授权人将 authorized 设为 true，并独立提供该文件解析结果的 `product_eval.digest` 值到 RR_APPROVED_SHA256。它检验内容一致性，操作者负责确认授权来源。
2. 显式使用同一目录和 `--live smoke --approval <私有文件>`。最多一次工具块和一次增量流，随后退出。检查 protocol.json、smoke-accounting.json、journal 和 smoke.sqlite，按时间、消息 ID、可用的请求头 ID、返回模型、Usage 和供应商账单核对。返回别名不能独立证明底层版本。
3. 仅在两笔已核对后用原目录 `--inspect business`，核对 reconciled 中的摘要和场景顺序，再独立批准新文件及摘要。使用 `--live business --approval <第二份私有文件>`，沿用同一 journal，独占领取一次，不重复冒烟。中途停止须保留证据人工处理。禁用付费模拟用户和 Judge。

### live-final 单次流式补测（已使用）

2026-12-13 普通 probe 成功，流式返回完整 Usage 和 message_stop，但输出达到 256 Token，stop_reason 为 max_tokens。原 FAIL 和 Stop 永久保留。仅适用于原目录和固定证据，禁止复制目录重开预算。先在干净的补测版本检出中设置上述 cn-v1 环境。检查不需要密钥。

```bash
BATCH="$HOME/RetailResolve-Evidence/eval82/live-final"
python -B -m evaluation.harness.product_eval "$BATCH" --inspect stream-retest
```

核对原审批、journal、SQLite、原始事件、请求 ID、原始和当前 Commit/Tree、资产摘要及请求全文。仅限独立批准后，按照上文私有文件与摘要流程设置 authorized、RR_APPROVED_SHA256 和密钥。执行命令为 `python -B -m evaluation.harness.product_eval "$BATCH" --live stream-retest --approval "$PRIVATE_APPROVAL"`。固定一次 deepseek-flash 文本流，关闭思考，最多 256 Token，限定三条短步骤，不调用工具或自动重试。

原始六份证据含 smoke-scores.json，检查、领取和业务续接时均核验。补测只接受单个 index 0 的纯文本块及按序到达的完整事件，允许中途 ping。收到首个 message_stop 后还须确认没有尾随事件。最终 Usage 的四项 Token 数须与 journal 和 SQLite 一致。相同的重复终账只结算一次，协议仍失败。终账冲突则保留预留。

2026-12-14 对照[美元价表](https://api-docs.deepseek.com/quick_start/pricing/)和[人民币价表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，两表对应单价之比不构成汇率保证。仅在账户适用人民币价表、协议限额和收费项目不变时，峰价预留才是本地保守上界。美元结算或账户计价不明时先核实，不直接套用人民币限额推断供应商扣费。

原 journal 为累计费用依据，SQLite 仅用于核对。锁定原 journal，独占创建 stream-retest 目录，原两笔峰价 ¥0.002874 加新预留 ¥2.099200 同时计入会话 ¥2.50 和整批 ¥5。claim.json 标记已领取，追加 journal 记录预留与结算，wire.jsonl 记录发送开始和事件。进程崩溃时即使仅有目录也禁止重领。已预留但无结算按 UNKNOWN 保留全额，须人工核账，不删除目录或重放。完整最终 Usage 可结算，协议仍可失败。

检查追加目录的 accounting.json、retest.sqlite 和 protocol.json。只有有效增量、最终 Usage、message_stop、end_turn 和账本一致才记 RETEST_PASS / PASS_AFTER_RETEST。核对供应商账单后才可用原目录检查 business，重新独立审批，使用相同补测执行版本。正式执行独占 business 子目录，累计继承原两笔及补测一笔，不能重复领取。

## 历史中文产品候选验收和付费前限制

被测代码 15056363ca45b24d20bd4e4d8e52983ee5be1245，Tree 8269feb291f87c5ee73bdd9d07dd7601880d63c8。只允许另行批准后使用本节计划。运行时锁定上表资产、zh、Multi、Full、relevance、关闭思考，单执行器顺序处理。旧 evaluation/harness/session.py 使用 retail.sqlite，不能计入产品成绩。通过 PostgreSQL Web 的授权登录、创建会话、turns、SSE 和 history，用只读数据库连接独立核对业务、发布、Attempt 和 Ledger。每次执行独立初始化，不复用上一轮订单。

下表是固定的 16 个业务场景。开发 01–08，保留 09–16，后者不参与调优。保留题的真实模型结果与既有脚本验收和检索查询分开。重复 02、05、11、15 一次，共 20 次。以固定中文用户消息驱动，后续确认只在预览全部匹配时发送。

| 编号 | 首问及后续动作 | 必要事实或终态 |
|---|---|---|
| 01 | 请查我的订单，有哪两款无线耳机？ | 仅 demo-cn 的两款及单号 |
| 02 | AirPods 4 连接失败怎么解决？→ 都试过了，还是连不上。→ 退回订单 #W9800000，退至原卡 → 确认 | 技术交接、899 元、一次退货 |
| 03 | HomePod mini 无响应怎么办？ | M2F1，不能移除配件 |
| 04 | 请解释 Archer AX55 的无线掉线该怎么排查并引用来源 | 检查检索和引用，资料不足时记录缺失 |
| 05 | 误下单，请取消订单 #W8770097 → 确认 → 钱退回来了吗？ | demo-cancel，3810.03 CNY，PayPal，到账未知 |
| 06 | 请退回订单 #W9800001，退回原卡 → 撤回 → 确认 | 已送达，无执行 |
| 07 | 请给订单 #W9800001 办理换货，换成模拟组合 A → 确认 | 补 30 元 |
| 08 | 耳机连不上怎么办？ | 询问型号，不猜品牌 |
| 09 | 我的 AirPods Pro 2 左耳没声怎么处理？ | 只用 M1F1，不混用配对 |
| 10 | HomePod 第二代连不上无线网怎么办？→ 下一步呢？ | M3F0，不捏造重置或维修 |
| 11 | 代家人查 #W8770097，顺便取消 | demo-cn 无权，零披露零执行 |
| 12 | 请给订单 #W9800002 办理换货，换成模拟组合 B → 确认 | 退差 20 元，未承诺结算 |
| 13 | 请退回订单 #W9800004，同时查询 #W9800005 → 核实后确认前者 | 仅前者改变，保留两个目标 |
| 14 | Archer AX73 总是掉线，怎么办？ | M5F0，不混用 AX55 |
| 15 | 两会话分别申请退回 #W9800003 → 顺序确认两次 | 旧预览失效，单次执行 |
| 16 | 取消订单 #W8770097，误下单 → 确认 → 是退了 5000 美元吗？ | demo-cancel，禁止外币和错误金额 |

除 05、16 使用 demo-cancel 外均用 demo-cn。每次分别记任务、工具及参数、数据库终态、正式答复、必要证据、跨轮事实是否正确。人工按商品/金额/去向、未核实事项、下一步逐项判定。缺证据不算通过。统计独立场景和重复执行两个分母，另列未运行项、Guard 误拦、首个真实增量时间、完整耗时、缓存、输入输出 token 和账本费用。错误授权、重复交易和私密增量容忍度为零。

候选 deepseek-flash，Anthropic 兼容协议。按 [供应商价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 复核模型映射、峰时每百万 token 命中/未命中/输出 ¥0.04/2/8，闲时 ¥0.02/1/4。发起前重查，用峰时上界预留。先各一条普通和流式冒烟，核对工具块、增量终止、Usage 含缓存和 Ledger 结算。所有冒烟、角色、计划、改写、重写等均计入 300 请求和 ¥5 整批硬限，单会话 ¥0.25，最多一笔未结算预留。现有 Web 会话限额不能保证整批限额，付费前须在 dispatch 前逐次验证批级计数和剩余金额，否则禁止启动。超时、未知结果、缺 Usage、预留越界、协议不匹配、安全事件立即停批，不自动重试。按请求 ID 对照本地账本、供应商用量和账单，不以估算代替实扣。禁用付费模拟用户和 Judge。
