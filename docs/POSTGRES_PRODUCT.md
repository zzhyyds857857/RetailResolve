# PostgreSQL 产品模式

产品入口为 `api.postgres_web:app`。账号、会话、业务数据、正式历史、Graph 和 Ledger 使用一个专用 PostgreSQL 实例。原 `api.web_console:app` 与 `api.main:app` 对应 SQLite 环境。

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
- 后续任务的接入点是 Web 回合准入与持久化尝试。此阶段保留单执行实例、不同会话的独立上下文及共享数据库读访问。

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
