# PostgreSQL 多实例回合与 HTTP 幂等

适用于 [PostgreSQL Web](POSTGRES_PRODUCT.md)。组件级验证与单机 Docker Compose Lite 双实例（Nginx 轮询负载均衡 + 2×FastAPI Lite + 共享 PostgreSQL，离线夹具）均已完成验收，详见 [Docker 部署指南](DEPLOYMENT.md#5-c--lite-双实例启动与负载均衡)。Full 双实例（受单机内存限制）、生产高可用与大规模压力测试仍不在当前验收范围内。

## 目标与边界

同一账号可以并行使用多个会话。一个会话有一个持久 thread，同一时间只有一个活动 Run。一个 Run 表示一次已准入的逻辑发送，与一个 Attempt 一一对应。Runtime 只缓存本机执行资源。订单、确认、账本、安全锚点与正式发布仍由既有 PostgreSQL 表保存。

## 部署与接口

停掉旧执行器后，用原初始化命令 python -m api.postgres_init <seed> 应用 002_runs.sql。不能混跑旧版执行器。两个进程都使用同一 RETAIL_POSTGRES_DSN、RETAIL_POSTGRES_EXECUTOR=1，并使用相同的全局和账号上限。实例锁要求直连或会话级连接，不适用事务级连接代理。只读实例可用 RETAIL_POSTGRES_EXECUTOR=0。

| 配置 | 默认值 | 约束 |
| --- | ---: | --- |
| RETAIL_MAX_RUNS | 4 | 库内活动回合 |
| RETAIL_ACCOUNT_RUNS | 2 | 同账号活动回合 |
| ORDERWEAVE_WEB_MAX_SESSIONS | 4 | 单实例 Runtime，满时优先关闭空闲会话 |

POST /api/web/sessions/{id}/turns 只接受 message，要求一个 Idempotency-Key，长度 1–128，允许 ASCII 字母、数字、点、下划线、冒号和连字符。当前授权和归属校验通过后，按账号、会话、入口和 Key 查重。摘要取去除首尾空白后的 UTF-8 消息 SHA-256。同 Key 不同内容返回 409。忙碌 409 和限额 429 在准入前返回，不占用 Key。

首次发送返回 SSE 和 X-Run-Id。重试返回 JSON，或直接 GET /api/web/sessions/{id}/runs/{run_id}。状态为 running、completed 或 review_required，正式结果通过 attempt_id 关联原业务轮次和发布记录。前端用 sessionStorage 保存未完成请求的 Key 与 Run 标识，同一标签页可通过重试原消息恢复。不同标签页不共享重试状态。SSE 断线不取消执行，无跨实例事件广播。

## 一致性与故障

注册表短事务串行检查配额、写 Run、绑定 Attempt 和登记 dirty。部分唯一索引限制每会话一个 running。获准后验证前一安全锚点、Checkpoint、业务轮次、原待确认操作和 Ledger。缓存轮次落后时重新装配。推理期间不持有准入事务。业务事务校验活动资格、派发许可和原授权，沿用订单行锁、预览版本和 op_id。成功时同事务提交锚点与 completed。

每个执行进程用独立序列号持有专属连接锁。启动、提交和查询 Run 时检查锁，丢锁后释放活动配额并保留 dirty。仅在本进程明确确认尚未交给回合任务时，启动失败可恢复原锚点对应的准入状态。原 Key 仍指向待核对 Run。已经发出的请求可能完成，未知费用保留，禁止自动接管、重放或按时间清理。数据库未判定旧连接消失前保守占用配额。

## 复现

Docker Compose Lite 双实例零费用隔离验收命令与准入守卫见 [部署指南](DEPLOYMENT.md#6-零费用双实例隔离验收环境与准入条件)（使用独立验收卷、断网 `internal` 后端网络与 [`deploy/acceptance/verify_multi.py`](../deploy/acceptance/verify_multi.py)）。

在 Linux 安装锁定的 dev 和 postgres 依赖，提供固定 seed、policy 及专用测试库的 RETAIL_POSTGRES_TEST_ADMIN_DSN，执行 python -m pytest -q -s tests/test_postgres_product.py。测试创建并销毁独立数据库，使用真实 Web 进程、PostgreSQL 和 MCP stdio，模型为脚本传输。并行测试在模型入口等待全部四个回合到达，核对进程号、活动数和预留数后继续。GitHub Offline checks 只覆盖既有无资产测试。逐项实测数据见同一功能 PR。
