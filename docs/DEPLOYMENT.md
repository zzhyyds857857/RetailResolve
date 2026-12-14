# Docker Compose 部署指南（第一阶段 · 单实例 Lite）

本文档说明如何使用独立应用编排文件 [`compose.product.yml`](../compose.product.yml) 部署 RetailResolve 第一阶段单实例 Lite 中文产品环境（`cn-v1`）。

> 本部署保留既有 [`compose.yml`](../compose.yml)（Redis / Chroma）和 [`compose.postgres.yml`](../compose.postgres.yml)（独立 PostgreSQL）原样不变，使用独立的 Compose 项目名 `retailresolve-product-lite`、独立内部网络与独立持久化数据卷，不会覆盖旧 USD 数据卷或运行中的本地依赖容器。

## 部署架构

```text
Browser (127.0.0.1:8080)
  └── frontend (Nginx 1.27 Alpine, non-root UID 101)
        ├── /          -> React 静态构建产物（SPA 路由回退）
        └── /api/...   -> backend (FastAPI api.postgres_web:app, Python 3.12, non-root UID 10001)
                            ├── MCP stdio 子进程 (mcp_tools.retail_server)
                            └── postgres (PostgreSQL 17.7 Alpine, 仅内部网络，不对外暴露端口)
```

固定运行配置：

- `RETAIL_DATASET=cn-v1`
- `RETAIL_LANGUAGE=zh`
- `RETAIL_AGENT_MODE=multi`
- `RETAIL_RUNTIME_PROFILE=lite`
- `RETAIL_POSTGRES_EXECUTOR=1`

## 环境要求

- Linux 或 Windows + WSL2（Ubuntu 24.04）
- Docker Engine 24+ 与 Docker Compose v2（已验证：Docker 29.1.3 / Compose 2.40.3）
- 准备 `cn-v1` 种子资产所需的 Python 3.12 环境（或直接通过构建好的 `backend` 镜像执行 `evaluation.build_cn`）

## 配置文件

| 文件 | 用途 |
|---|---|
| [`Dockerfile`](../Dockerfile) | 后端多阶段镜像：Python 3.12、`uv.lock` + `--group postgres`、非 root 用户 `retail`（UID 10001）、入口 `api.postgres_web:app` |
| [`.dockerignore`](../.dockerignore) | 默认拒绝规则，排除 `.env`、虚拟环境、缓存、本地数据库、测试和私有数据 |
| [`web/Dockerfile`](../web/Dockerfile) | 前端多阶段镜像：Node 22 `npm ci && npm run build` 产出交由非 root Nginx 1.27 提供 |
| [`web/nginx.conf`](../web/nginx.conf) | SPA 静态托管、`/api/` 反向代理、`Host $http_host` 转发、SSE 禁用缓冲与长超时、禁用副作用请求自动重试 |
| [`compose.product.yml`](../compose.product.yml) | 完整单实例 Lite 编排：`postgres`、`db-init`、`backend`、`frontend` |
| [`.env.product.example`](../.env.product.example) | 私有部署环境变量模板（无真实密钥或密码） |

## 1. 准备 `cn-v1` 固定资产

在仓库外的独立绝对目录（如 `/srv/retailresolve/cn-v1`）保存 τ² v2.0.0 中文区域原始文件并派生 `cn.json`，确保非 root 容器用户（UID 10001）具备只读权限：

```bash
export RETAIL_DATA_DIR=/srv/retailresolve/cn-v1
mkdir -p "$RETAIL_DATA_DIR"

curl -fsSL \
  https://raw.githubusercontent.com/sierra-research/tau2-bench/989d3285ae669e49503324bdb9981bf14fccedeb/data/tau2/multilingual/zh/regional/retail.json \
  -o "$RETAIL_DATA_DIR/retail.json"
echo "48c18ecd58b4159ee6e9220e14f19c1f22c387b76acf888f0849cddae29a9933  $RETAIL_DATA_DIR/retail.json" | sha256sum -c -

python -m evaluation.build_cn "$RETAIL_DATA_DIR/retail.json" "$RETAIL_DATA_DIR/cn.json"
echo "fe1692b0359f9df0966e427d31b7e454db689a271862d817f0ce5af4ea419475  $RETAIL_DATA_DIR/cn.json" | sha256sum -c -

chmod 755 "$RETAIL_DATA_DIR"
chmod 644 "$RETAIL_DATA_DIR/cn.json"
```

政策文件 `knowledge/cny/policy.md`（SHA-256 `1e4f3c4a8eb8dd6c54c4f6cb51142e98742e27be0e05b2c04be9abff6baa5ed2`）随后端镜像打包，初始化与启动阶段均会自动校验。

## 2. 配置私有环境变量

复制模板为未跟踪文件 `.env.product`（已由 `.gitignore` 忽略），在本地私密填写数据库密码、模型供应商凭据及 `RETAIL_DATA_DIR`：

```bash
cp .env.product.example .env.product
chmod 600 .env.product
```

> 实时对话将向 `ANTHROPIC_BASE_URL` 配置的模型供应商发起请求并可能产生费用。零费用验收请仅使用独立测试夹具，勿将测试配置混入 `.env.product` 或 `compose.product.yml`。

## 3. 检查配置与构建镜像

```bash
docker compose --env-file .env.product -f compose.product.yml config --quiet
docker compose --env-file .env.product -f compose.product.yml build
```

## 4. 一键启动与数据库初始化

```bash
docker compose --env-file .env.product -f compose.product.yml up -d --wait
```

启动顺序由健康检查与依赖条件自动控制：

1. `postgres` 启动并通过 `pg_isready` 健康检查；
2. `db-init` 执行 `python -m api.postgres_init /data/cn-v1/cn.json`，校验 `cn-v1` 种子与政策摘要，应用版本化迁移、导入合成种子并初始化 LangGraph Checkpoint 表，完成后自动退出（退出码 0）；重复执行时仅校验摘要，不覆盖已有订单、会话或账号数据；
3. `backend` 启动 `api.postgres_web:app` 并通过 `/api/web/health` 检查；
4. `frontend`（Nginx）启动并通过 `/nginx-health` 检查。

## 5. 创建本地演示账号

账号需按需交互式创建，密码通过终端安全输入，不写入 Compose 或环境变量文件。重复为同名账号执行会被唯一约束拒绝，不会重复建号或重置密码：

```bash
docker compose --env-file .env.product -f compose.product.yml exec backend \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cn --customer xue_li_9219

docker compose --env-file .env.product -f compose.product.yml exec backend \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cancel --customer junjie_liu_6635
```

## 6. 访问地址与健康检查

- 消费者前端（仅本机回环）：`http://127.0.0.1:8080`（可通过 `RETAIL_WEB_PORT` 调整）
- 后端健康探针（经 Nginx）：`curl http://127.0.0.1:8080/api/web/health`
- 运行模式探针（经 Nginx）：`curl http://127.0.0.1:8080/api/web/profiles`
- 容器状态检查：

```bash
docker compose --env-file .env.product -f compose.product.yml ps -a
```

## 7. 日志查看、停止、重启与数据卷保留

```bash
# 查看日志
docker compose --env-file .env.product -f compose.product.yml logs -f backend frontend

# 仅重启应用服务（保留数据卷与业务数据）
docker compose --env-file .env.product -f compose.product.yml restart backend frontend

# 停止并移除容器（保留命名数据卷 retailresolve-product-lite-pgdata）
docker compose --env-file .env.product -f compose.product.yml down

# 重新启动（db-init 幂等复核后保留所有账号、会话、订单和正式历史）
docker compose --env-file .env.product -f compose.product.yml up -d --wait
```

> 请勿执行 `docker compose ... down -v` 或 `docker volume prune`，以免删除持久化数据库卷 `retailresolve-product-lite-pgdata`。

## 8. 配置回退

1. 先停止入口流量并优雅关闭容器，让 `backend` 清理活跃 Runtime 与 MCP stdio 子进程：`docker compose --env-file .env.product -f compose.product.yml down`。
2. 还原已验收的 `.env.product` 配置或切回上一个已知正常的镜像标签 / Git 提交。
3. 保留原有 `retailresolve-product-lite-pgdata` 数据卷直接重新启动：`docker compose --env-file .env.product -f compose.product.yml up -d --wait`。
4. 如需回退到宿主机裸跑流程，可继续使用既有 [`compose.postgres.yml`](../compose.postgres.yml) 与 [`docs/POSTGRES_PRODUCT.md`](POSTGRES_PRODUCT.md) 说明的独立环境。

## 9. 第一阶段验证范围与已知限制

- **已验证（零费用离线 HTTP 模型夹具 + 真实容器 + Nginx + PostgreSQL + Chromium）**：配置校验、镜像构建、非 root 运行、PostgreSQL/FastAPI/Nginx 健康检查、静态资源与 SPA 路由回退、浏览器登录/注销、Cookie/Origin/CSRF 校验、会话创建、订单查询、取消订单预览、后续确认与单次提交、HTTP `Idempotency-Key` 防重与冲突拒绝、业务重复确认防重、退款状态查询、跨用户隔离（404 与零信息泄露）、`Wireless Earbuds` 公开配对流式增量传输（Nginx 无缓冲）、以及 `down / up` 重启后数据与会话恢复。
- **当前 Lite 模式限制**：Lite 不初始化 Full 知识库、Support V2、Memory、Redis、Chroma 或 Qwen Embedding/Reranker，因此 `cn-v1` 六型号排障连续性与 Hybrid RAG 流式能力留待第二阶段 Full 模式及双实例部署。
- **验收声明**：上述部署验收使用独立测试专用离线 HTTP 模型夹具，真实供应商请求次数为 0，不代表真实模型自主任务成功率。
