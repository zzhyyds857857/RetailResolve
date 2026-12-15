# Docker Compose 部署指南（三套部署方案）

本文档说明 RetailResolve 的三套独立 Docker Compose 部署方案（均运行在 `cn-v1` 中文人民币沙箱与专用 PostgreSQL 上，互不覆盖既有 [`compose.yml`](../compose.yml) 与 [`compose.postgres.yml`](../compose.postgres.yml)）：

- **A · Lite 单实例**：[`compose.product.yml`](../compose.product.yml)（React + Nginx + 1×FastAPI Lite + PostgreSQL，默认 `127.0.0.1:8080`）
- **B · Full 单实例**：[`compose.full.yml`](../compose.full.yml)（React + Nginx + 1×FastAPI Full + PostgreSQL + Redis + HTTP Chroma + 独立 Qwen stdio 推理环境 + MiniLM ONNX，默认 `127.0.0.1:8081`）
- **C · Lite 双实例**：[`compose.multi.yml`](../compose.multi.yml)（React + Nginx 轮询负载均衡 + 2×FastAPI Lite 执行实例 + 共享 PostgreSQL，默认 `127.0.0.1:8082`）

> **设计取舍与边界**：单机 WSL2 可用内存约 **7.564 GiB**，而 Full 单实例热内存约 **5.322–5.518 GiB**，因此采用 **Full 单实例展示完整 Agent / Hybrid RAG / Memory / Support 能力，Lite 双实例验证分布式工程能力**。**Full 双实例未实际验收**；以上部署均面向本机回环隔离环境，**不代表生产高可用、生产压力测试或公网 TLS 部署**。

---

## 三套方案对比

| 维度 | A · Lite 单实例 (`compose.product.yml`) | B · Full 单实例 (`compose.full.yml`) | C · Lite 双实例 (`compose.multi.yml`) |
|---|---|---|---|
| Compose 项目名 | `retailresolve-product-lite` | `retailresolve-product-full` | `retailresolve-product-multi` |
| 后端镜像 target / 标签 | `target: runtime` (`retailresolve-backend:lite`, ~785MB) | `target: runtime-full` (`retailresolve-backend:full`, ~2.28GB) | `target: runtime` (`retailresolve-backend:lite`, ~785MB) |
| 执行实例数 | 1 (`backend`) | 1 (`backend-full`) | 2 (`backend-a` + `backend-b`，均为 `RETAIL_POSTGRES_EXECUTOR=1`) |
| Nginx 配置 | [`web/nginx.conf`](../web/nginx.conf) | [`web/nginx.conf`](../web/nginx.conf) | [`web/nginx.multi.conf`](../web/nginx.multi.conf)（无粘性轮询 + Docker DNS 动态 `resolve`） |
| 默认回环端口 | `127.0.0.1:8080` | `127.0.0.1:8081` | `127.0.0.1:8082` |
| 核心运行参数 | `RETAIL_RUNTIME_PROFILE=lite` | `RETAIL_RUNTIME_PROFILE=full`, `RETAIL_RETRIEVAL_STRATEGY=relevance` | `RETAIL_RUNTIME_PROFILE=lite`, `RETAIL_MAX_RUNS=4`, `RETAIL_ACCOUNT_RUNS=2` |
| 外部只读挂载 | `cn.json` | `cn.json` + `/models/qwen` + `/models/chroma_cache` | `cn.json` |
| 实测热内存参考 | ~120 MiB（整栈） | `backend-full` 5.322–5.518 GiB（整栈 ~5.4–5.6 GiB） | `backend-a` 142.2 MiB + `backend-b` 140.0 MiB（整栈 ~362 MiB） |
| 适用场景 | 轻量快速体验与最小容器验收 | 完整展示六型号排障、Hybrid RAG、Memory 与 Support | 演示负载均衡、跨实例会话续接、HTTP 幂等、事务竞争、全局并发限额与故障保护 |

---

## 环境要求

- Linux 或 Windows + WSL2（Ubuntu 24.04）
- Docker Engine 24+ 与 Docker Compose v2（已验证：Docker 29.1.3 / Compose 2.40.3 / Nginx 1.27.5）
- **内存建议**：A/C（Lite 单/双实例）1 GiB+ 即可；B（Full 单实例）加载两份 Qwen 0.6B float32 权重，建议宿主机/WSL 可用内存至少 **7.5 GiB（含合理 Swap）**。

## 配置文件一览

| 文件 | 用途 |
|---|---|
| [`Dockerfile`](../Dockerfile) | 共享多阶段后端镜像：`runtime`（Lite，非 root UID 10001）与 `qwen-builder` + `runtime-full`（Full，新增 `/opt/qwen-env` 与精确白名单 `knowledge/retail_v2`） |
| [`.dockerignore`](../.dockerignore) | 默认拒绝规则，精确放行运行源码、`evaluation/embedding_requirements.lock` 与 `knowledge/retail_v2` 4 个固定文件；排除 `.env`、虚拟环境、缓存、本地 DB、测试脚本和模型权重 |
| [`web/Dockerfile`](../web/Dockerfile) | 前端多阶段镜像：Node 22 `npm ci && npm run build` 产出交由非 root Nginx 1.27.5（UID 101）提供 |
| [`web/nginx.conf`](../web/nginx.conf) / [`web/nginx.multi.conf`](../web/nginx.multi.conf) | 单实例代理与双实例轮询负载均衡配置（保留 `Host $http_host`、Cookie/Origin/CSRF、SSE 无缓冲与 300s 超时、禁止自动重试业务 POST） |
| [`compose.product.yml`](../compose.product.yml) / [`.env.product.example`](../.env.product.example) | A · Lite 单实例编排与环境模板 |
| [`compose.full.yml`](../compose.full.yml) / [`.env.full.example`](../.env.full.example) | B · Full 单实例编排与环境模板 |
| [`compose.multi.yml`](../compose.multi.yml) / [`.env.multi.example`](../.env.multi.example) | C · Lite 双实例编排与环境模板 |
| [`deploy/acceptance/`](../deploy/acceptance/verify_multi.py) | 独立测试专用零费用离线 HTTP 模型夹具、override 与双实例 A–H 验收脚本（与正式 Compose 完全分离） |

---

## 1. 准备 `cn-v1` 固定种子资产（三套方案共用）

在仓库外的独立绝对目录（如 `/srv/retailresolve/cn-v1`）准备并校验 `cn.json`，确保非 root 容器用户（UID 10001）可读：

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

政策文件 `knowledge/cny/policy.md`（SHA-256 `1e4f3c4a8eb8dd6c54c4f6cb51142e98742e27be0e05b2c04be9abff6baa5ed2`）随后端镜像打包并自动校验。

---

## 2. 准备 Full 模型挂载目录（仅 B · Full 需要）

Full 模式固定离线运行（`HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`），不会在运行时联网下载模型，资源缺失时会显式报 `ProfileError` 而不自动降级为 Lite。

在仓库外准备两个只读挂载目录并赋予 UID `10001` 只读权限（`chmod -R a+rX`）：

1. **`RETAIL_QWEN_MODEL_DIR`**（挂载至 `/models/qwen:ro`）：包含按 [`mcp_tools/qwen_embedding.py`](../mcp_tools/qwen_embedding.py) 与 [`mcp_tools/qwen_reranker.py`](../mcp_tools/qwen_reranker.py) 校验的 `qwen3-embedding-0.6b/` 与 `qwen3-reranker-0.6b/`。
2. **`CHROMA_EMBEDDING_CACHE`**（挂载至 `/models/chroma_cache:ro`）：包含 `onnx_models/all-MiniLM-L6-v2/onnx/` 下的全部 6 个 ONNX/tokenizer 文件。

---

## 3. A · Lite 单实例启动

```bash
cp .env.product.example .env.product
chmod 600 .env.product
# 私密填写 RETAIL_DATA_DIR、RETAIL_POSTGRES_PASSWORD 及模型凭据

docker compose --env-file .env.product -f compose.product.yml config --quiet
docker compose --env-file .env.product -f compose.product.yml build
docker compose --env-file .env.product -f compose.product.yml up -d --wait

docker compose --env-file .env.product -f compose.product.yml exec backend \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cn --customer xue_li_9219
docker compose --env-file .env.product -f compose.product.yml exec backend \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cancel --customer junjie_liu_6635
```

访问：`http://127.0.0.1:8080`（健康探针 `/api/web/health`，运行模式 `/api/web/profiles`）。

---

## 4. B · Full 单实例启动

```bash
cp .env.full.example .env.full
chmod 600 .env.full
# 私密填写 RETAIL_DATA_DIR、RETAIL_QWEN_MODEL_DIR、CHROMA_EMBEDDING_CACHE、
# RETAIL_POSTGRES_PASSWORD、REDIS_PASSWORD 及模型凭据

docker compose --env-file .env.full -f compose.full.yml config --quiet
docker compose --env-file .env.full -f compose.full.yml build
docker compose --env-file .env.full -f compose.full.yml up -d --wait

docker compose --env-file .env.full -f compose.full.yml exec backend-full \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cn --customer xue_li_9219
docker compose --env-file .env.full -f compose.full.yml exec backend-full \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cancel --customer junjie_liu_6635
```

访问：`http://127.0.0.1:8081`。`/api/web/health` 返回 200 表示 FastAPI 与 PostgreSQL 就绪；Qwen Embedding/Reranker、MiniLM 与 Chroma 公共集合在首个 Full 会话打开时加载并跨会话复用（首次冷启动约 57.6s，重启后重载约 40.5s，热 Hybrid RAG 约 3.0s，热内存约 5.3–5.5 GiB）。

---

## 5. C · Lite 双实例启动与负载均衡

```bash
cp .env.multi.example .env.multi
chmod 600 .env.multi
# 私密填写 RETAIL_DATA_DIR、RETAIL_POSTGRES_PASSWORD 及模型凭据

docker compose --env-file .env.multi -f compose.multi.yml config --quiet
docker compose --env-file .env.multi -f compose.multi.yml build
docker compose --env-file .env.multi -f compose.multi.yml up -d --wait

# 校验 Nginx 配置并查看容器状态
docker compose --env-file .env.multi -f compose.multi.yml exec -T frontend nginx -t
docker compose --env-file .env.multi -f compose.multi.yml ps -a

# 交互式创建本地账号（db-init 已完成幂等初始化；账号写入共享 PostgreSQL，两实例立即可见）
docker compose --env-file .env.multi -f compose.multi.yml exec backend-a \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cancel --customer junjie_liu_6635
docker compose --env-file .env.multi -f compose.multi.yml exec backend-a \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cn --customer xue_li_9219
```

访问：`http://127.0.0.1:8082`。

**Nginx 负载均衡与可用性说明（[`web/nginx.multi.conf`](../web/nginx.multi.conf)）**：

- `backend-a` 与 `backend-b` 采用轮询分配，不启用 `ip_hash` 或粘性 Cookie，使用独立运行时卷（`retailresolve-product-multi-runtime-a` / `-b`），共享同一专用 PostgreSQL。
- 通过 `resolver 127.0.0.11 valid=5s ipv6=off` + `zone` + `server ... resolve max_fails=1 fail_timeout=5s`（Nginx 1.27.5 开源版原生支持）实现 Docker 内部 DNS 动态刷新：后端容器重建更换 IP 后无需重启 Nginx 即可在约 5 秒内自动更新上游地址。
- 使用被动失败剔除（`max_fails/fail_timeout`），**不是持续主动健康探测**。
- `/api/web/sessions/*/turns` 显式设置 `proxy_next_upstream off`、`proxy_buffering off` 与 `proxy_read_timeout 300s`；专用写/状态变更路径（`/api/web/auth/(login|logout|token)`、`/api/web/sessions/*`（含 `DELETE`）、`/api/web/sessions/*/(open|archive|release)`）同样显式设置 `proxy_next_upstream off`，完全禁止任何代理重试（含发送前连接切换）。
- 普通 `/api/`（各 `GET/HEAD` 只读接口及与列表共用 URI 的 `/api/web/sessions`）设置 `proxy_next_upstream error timeout`（**未开启 `non_idempotent`**）：`GET/HEAD` 读请求在连接错误或超时时自动切换至另一实例；非幂等 `POST /api/web/sessions` 一旦发出绝不重放，仅在请求字节尚未发出前的 TCP 连接失败时允许回退至另一实例。
- 脱敏访问日志仅输出方法、路径（不含查询串/Cookie/请求体）、状态码与 `upstream_addr`，可用于核验实际流量分配。

---

## 6. 零费用双实例隔离验收环境与准入条件

零费用验收使用 [`deploy/acceptance/compose.multi.fixture.yml`](../deploy/acceptance/compose.multi.fixture.yml)，与正式双实例部署（`retailresolve-product-multi`、`127.0.0.1:8082`、`retailresolve_cn_multi`）**完全隔离**：

- **独立项目与端口**：项目名固定为 `retailresolve-product-multi-acceptance`，默认回环端口为 `127.0.0.1:8083`（Nginx）与 `127.0.0.1:19091`（离线夹具控制面），不占用正式 `8080`/`8081`/`8082`。
- **独立数据库与数据卷**：使用专用数据库 `retailresolve_cn_multi_acceptance` 与显式命名卷 `retailresolve-multi-acceptance-{pgdata,runtime-a,runtime-b}`，绝不读写正式卷。
- **网络层零费用边界**：`postgres`、`db-init`、`backend-a`、`backend-b` 仅挂载到 `internal: true` 的 `retailresolve-multi-acceptance-internal` 网络（无默认外网路由，已实测外网 IP 与外部供应商域名在网络层直接阻断），仅 `frontend` 与 `llm-fixture` 额外桥接 `retailresolve-multi-acceptance-edge` 以暴露本机回环端口。
- **脚本准入保护（Fail-Closed）**：[`deploy/acceptance/verify_multi.py`](../deploy/acceptance/verify_multi.py) 在执行任何写入、停机、重建或强杀前强制核验：目标属于专用验收项目、镜像为 `retailresolve-backend:lite`、`ANTHROPIC_BASE_URL=http://llm-fixture:9000`、`ANTHROPIC_API_KEY` 为固定无效测试键、双后端连接同一独立验收库且仅在 `internal: true` 网络上、未挂载任何正式卷、`base_url` 与验收前端端口一致、数据集为 `cn-v1` 且目标测试订单（`#W8770097`、`#W1013897` 等）处于干净初始状态。任一项不满足立即以退出码 `2` 中止，**绝不自动清空数据库或重置订单，且不输出任何真实密码或密钥**。重复执行前需显式创建干净的独立验收卷。

```bash
# 使用私有未跟踪测试环境文件启动隔离验收栈（默认 127.0.0.1:8083 / 19091）
docker compose --env-file /path/to/.env.multi.acceptance \
  -f compose.multi.yml \
  -f deploy/acceptance/compose.multi.fixture.yml \
  up -d --wait

# 运行全部准入守卫 + A–H 验收项（真实供应商请求次数为 0）
python -u deploy/acceptance/verify_multi.py \
  --env-file /path/to/.env.multi.acceptance \
  --base-url http://127.0.0.1:8083 \
  --fixture-url http://127.0.0.1:19091
```

---

## 7. 日志、停止、重启、数据卷保留与回退

```bash
# 查看日志（将 compose 文件与 env 文件按方案替换为 A/B/C）
docker compose --env-file .env.multi -f compose.multi.yml logs -f frontend backend-a backend-b

# 优雅停止并保留所有持久化命名数据卷（请勿加 -v，切勿执行 docker volume prune）
docker compose --env-file .env.multi -f compose.multi.yml down

# 重新启动（db-init 幂等复核，保留所有账号、会话、订单和正式历史）
docker compose --env-file .env.multi -f compose.multi.yml up -d --wait
```

独立命名数据卷清单：
- **A · Lite 单实例（正式）**：`retailresolve-product-lite-pgdata`、`retailresolve-product-lite-runtime`
- **B · Full 单实例（正式）**：`retailresolve-product-full-pgdata`、`retailresolve-product-full-redis`、`retailresolve-product-full-chroma`、`retailresolve-product-full-runtime`
- **C · Lite 双实例（正式）**：`retailresolve-product-multi-pgdata`、`retailresolve-product-multi-runtime-a`、`retailresolve-product-multi-runtime-b`
- **双实例零费用验收（独立测试卷）**：`retailresolve-multi-acceptance-pgdata`、`retailresolve-multi-acceptance-runtime-a`、`retailresolve-multi-acceptance-runtime-b`

**配置回退**：先优雅 `down` 清理活跃 Runtime、MCP stdio 与 Qwen worker -> 还原已验收环境文件或镜像标签 -> 保留原数据卷重新 `up -d --wait`。

---

## 8. 已验证范围与声明

- **A · Lite 单实例**：15 项容器/Nginx/浏览器最小部署验收全部通过（零费用离线夹具）。
- **B · Full 单实例**：`evaluation.cn_retrieval` 12/12 正例 + 3/3 负例、AirPods 4 排障转退货、Archer AX55 真实 Hybrid RAG、Redis/Chroma Memory 隔离、缺失模型 fail-closed、重启恢复与 Chromium 界面验收全部通过（零费用离线夹具）。
- **C · Lite 双实例**：在独立隔离验收栈（`127.0.0.1:8083`，独立验收卷与 `internal: true` 断网后端网络）中通过全部准入守卫、负例拦截与 A–H 验收，包括无粘性轮询、`#W8770097` 跨实例续接、并发同 Key 幂等、`#W1013897` 跨实例确认竞争单赢家、全局 4 / 单账号 2 并发限额（429/409 且零多余预算预留）、停机后备实例可读与重建后动态 DNS 更新、强杀在途实例后 `review_required` + `dirty` + 保留未结预留 + 409 拒绝自动重放、Nginx 增量 SSE 与断线回读、跨实例跨用户 404 隔离及 Chromium 界面验收（零费用离线夹具）。
- **免责声明**：上述三套部署验收均采用离线 HTTP 模型夹具，真实供应商请求次数为 **0**，不代表真实模型性能或自主任务成功率；最新完整真实模型业务成功率仍为 **NOT_MEASURED**；Full 单实例验证完整 Agent / RAG / Memory，Lite 双实例验证分布式业务协调与可靠性；**Full 双实例未验收**；**公网部署、生产高可用与大规模 QPS 压测均未验证**。
