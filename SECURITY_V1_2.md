# RetailResolve v1.2 账号与会话安全

基于 v1.1.0 的 `0c2e25186b279afee2d1484b6e53478a9b692c96`。业务库、图 Checkpoint、预算账本仍使用现有 SQLite 和 AsyncSqliteSaver。用于 USD 合成零售售后演示。

## 身份和授权

| 标识 | 来源和作用 |
| --- | --- |
| `account_id` | 账号初始化时由服务端生成。HTTP 从已验证凭据恢复 AuthPrincipal。 |
| `auth_session_id` | 认证数据库生成的可过期、可撤销凭据记录。 |
| `session_id` | 由对应产品入口生成，在共享认证库持久登记账号、入口和客户授权摘要。独立 API 的字段名为 `conv_id`。 |
| `thread_id` | 由现有 RetailWorkflow 从业务库路径、内部 actor 和会话 ID 派生。 |
| `sandbox_customer_id` | 服务端账号授权映射内、通过原有邮箱或姓名与邮编核验的沙箱客户。 |
| `run_id` | 一次 Agent 执行的标识概念。现有服务保留请求 Trace ID，本阶段未增加持久 run 注册表。 |

`api/auth.py` 为两套 FastAPI 应用提供账号、认证和会话授权服务。Web 同源请求使用 HttpOnly、SameSite=Strict Cookie。HTTPS 自动使用 Secure。Cookie 的修改请求要求服务端派生的 `X-CSRF-Token`，并校验有提供的 Origin。独立 API 客户端可使用 `/auth/token` 获得 Bearer；两种凭据传输方式在服务端区别记录，都解析为 AuthPrincipal。会话有效期为 8 小时，注销和运营撤销从同一数据库生效，SSE 在发送事件前复核。凭据使用 CSPRNG 产生，数据库仅存 SHA-256 摘要。密码使用独立随机盐和 PBKDF2-HMAC-SHA256（600,000 轮）。登录按账号、连接端 IP 和全局做固定时间窗限流。 [密码哈希参考](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) · [CSRF 参考](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)

HTTP 会话由服务端登记账号归属。提交已知会话 ID、请求身份字段或客户端身份头均无法取得他人身份。两个入口都检查同一份所有权记录。会话的授权摘要与当前账号授权对应，授权集合变化使旧会话不可通过客户入口访问。Web 活跃运行时仍由 SessionManager 管理。

进入 Agent 前，账号授权被映射到业务 SQLite 的会话客户授权表。私有 stdio MCP 继续从服务端元数据读取内部 actor、会话和轮次，RetailStore 在身份匹配与读写约束中独立检查授权客户。MCP 工具参数无法自选账号。原有本地 CLI 和离线评测使用其内部 actor 命名空间。端点级未授权请求在 Agent、MCP、计费和客户事件订阅之前拒绝。已授权回合里的自然语言仍可能进入 Agent，业务层会拒绝异主身份核验、订单查询或操作。

## 配置与演示账号

两套应用应指向同一个私有 `RETAIL_AUTH_DB`，本地缺省路径为 `data/auth.sqlite`。账号按需初始化，仓库无默认密码。环境变量示例仅包含空配置。对于 `APP_ENV=production`，必须明确配置私有认证 SQLite 的绝对路径和 HTTPS 的 `RETAIL_AUTH_ORIGIN`，缺任一项会中止启动。HTTPS 代理只信任实际反代 IP 提供的转发协议头。认证库、运行数据目录、Redis 和 Chroma 应在受限网络和文件边界内。两套应用不再开放通配 CORS。

以下命令使用不回显的交互式密码提示。将例子里的客户标识替换为本地 USD 沙箱已经导入的不同客户。管理员账号默认不绑定沙箱客户。客户端只向登录端点提交账号和密码，后续调用使用 Cookie 或 Bearer。

```text
uv run python -m api.auth demo-a --customer CUSTOMER_A
uv run python -m api.auth demo-b --customer CUSTOMER_B
uv run python -m api.auth demo-ops --role admin
uv run python -m api.auth demo-a --revoke-sessions
```

## HTTP 权限矩阵

| 应用 | 路由 | 权限 |
| --- | --- | --- |
| 独立 API | `GET /health` | 公开，只返回健康状态。 |
| Web | `GET /api/web/health`、`/scenarios`、`/graph`、`/profiles` 和工作台静态资源 | 公开健康或固定展示契约，不读私有业务记录或执行模型。 |
| 两套应用 | `POST /auth/login`、`/token`，Web 带 `/api/web` 前缀 | 验证登录凭据和来源，限流。 |
| 两套应用 | `GET /auth/me`、`POST /auth/logout`，Web 带 `/api/web` 前缀 | 有效凭据，Cookie 注销需要 CSRF 证明。 |
| 独立 API | `POST /chat` | 认证。已有 `conv_id` 需同账号归属，新会话由服务端建档。 |
| 独立 API | `/trace/tools`、`/trace/tool/{request_id}`、`/monitor`、`/metrics` | 管理员。 |
| 独立 API | `/skills`、`POST /skills/reload`、`POST /search`、`/knowledge/stats` | 管理员。 |
| Web | `POST /api/web/sessions` | 认证。 |
| Web | `DELETE /api/web/sessions/{id}`、`POST /turns`、`GET /db`、`GET /snapshots`、`GET /snapshots/{turn}`（会话子路由） | 认证和对象所有权；DB 字段经过客户投影。 |
| Web | `/api/web/diagnostics/sessions/{id}` 和 `/events` | 管理员，集中保留完整诊断事件与运行诊断。 |
| Web | `GET /api/web/replays`、`/replays/builtin/{name}` | 已发布的合成演示和脱敏回放固定清单。列表仅向当前账号补充其录制。 |
| Web | `GET /api/web/replays/recorded/{name}` | 认证和对象所有权，读取本阶段生成的 `customer-events.jsonl`。 |
| 两套应用 | FastAPI OpenAPI、Swagger 和 ReDoc | HTTP 路由未开放。 |

管理员是系统权限。技术、计费、人工转接是内部 Agent 角色。管理员的原始诊断可能含测试客户资料和模型上下文，应该只在受限环境访问。Prometheus 采集需要管理员 Bearer 或部署一条受控采集通道。

## 客户事件、快照和录制

订单投影以业务库内经过业务核验且在账号授权集合中的客户为过滤条件。订单查询只读该客户的订单，返回订单号和状态，快照与模板 baseline 使用相同字段白名单。工具输入、失败/跳过结果和内部 Trace 不扩大查询范围。待确认投影仅使用已展示过的同客户操作记录，并检查订单归属。

客户 SSE 按类型重新构造，不回传用户输入。工作台使用提交时已经持有的文本。进度使用已知图节点的开始和结束，终态在现有 Publish Revision 和 Response Guard 流程后发送，发布过的预览和业务状态从持久业务记录投影。客户消费者拿不到模型草稿、Prompt、工具输入及结果、内部 Guard 记录、全量诊断快照或费用账本。客户录制使用同一投影。管理员诊断另写 `diagnostics.jsonl`。旧 `events.jsonl` 原件保留，缺归属或只含原始日志的目录不进入客户录制列表或资源接口。

## 验证与限制

本阶段保留 Full B0、Lite、Single/Multi、Request Plan、Publish Revision、Response Guard 和历史脱敏回放的原业务语义。旧 HTTP 客户端需要先认证，删除请求中的自报身份字段，并使用服务端签发的会话 ID。工作台会话运行时重建、持久回合去重、全局模型预算、分布式协调及长期记忆治理仍属于后续阶段。

端点在回合准入时校验账号。凭据撤销会拒绝后续请求并中止后续 SSE 事件，已经通过准入的业务操作仍按原事务完成或核对。Web 运行时容量在本进程内管理，也不会通过关闭其他账号的会话抢占资源。

| 验证 | 本地结果 |
| --- | --- |
| 认证安全、真实本地 stdio MCP、知识报告、业务事务与 Web 定向回归 | 63 通过，1 跳过。覆盖 8 项新增安全测试。 |
| 独立 API 响应再收敛后的 HTTP、安全与 stdio MCP 复测 | 17 通过，0 失败。 |
| TypeScript、Vite 临时目录构建、Git 差异检查 | 通过。 |

跳过项是显式要求隔离 Redis、Chroma 和锁定 Qwen 资源的 Full Web 集成测试。当前环境完成了 Full 产品默认配置断言和已发布 P5C 回放回归。完整离线 pytest 与分支 CI 结果见 PR #72。真实付费模型请求为 0。
