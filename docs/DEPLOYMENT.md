# Docker Compose 部署指南（单实例 Lite 与 Full）

本文档说明如何使用独立应用编排文件部署 RetailResolve 的单实例中文产品环境（`cn-v1`）：

- **第一阶段 · Lite**：[`compose.product.yml`](../compose.product.yml)（React + Nginx + FastAPI + PostgreSQL）
- **第二阶段 · Full + relevance**：[`compose.full.yml`](../compose.full.yml)（React + Nginx + FastAPI Full + PostgreSQL + Redis + HTTP Chroma + 独立 Qwen stdio 推理环境 + 本地 MiniLM 缓存）

> 两套部署均保留既有 [`compose.yml`](../compose.yml)（Redis / Chroma）和 [`compose.postgres.yml`](../compose.postgres.yml)（独立 PostgreSQL）原样不变，分别使用独立的 Compose 项目名、内部网络、命名数据卷与本机回环端口，互不覆盖。

---

## Lite 与 Full 核心区别

| 维度 | 第一阶段 · Lite (`compose.product.yml`) | 第二阶段 · Full (`compose.full.yml`) |
|---|---|---|
| Compose 项目名 | `retailresolve-product-lite` | `retailresolve-product-full` |
| 后端镜像 target / 标签 | `target: runtime` (`retailresolve-backend:lite`, ~785MB) | `target: runtime-full` (`retailresolve-backend:full`, ~2.28GB) |
| 默认回环端口 | `127.0.0.1:8080` | `127.0.0.1:8081` |
| 核心运行参数 | `RETAIL_RUNTIME_PROFILE=lite` | `RETAIL_RUNTIME_PROFILE=full`, `RETAIL_RETRIEVAL_STRATEGY=relevance` |
| 依赖容器 | `postgres`, `db-init`, `backend`, `frontend` | `postgres`, `redis`, `chromadb`, `db-init`, `backend-full`, `frontend` |
| 独立推理环境与语料 | 不含 PyTorch / Transformers / `retail_v2` | 含 `/opt/qwen-env`（CPU PyTorch + Transformers 锁依赖）及精确白名单 `knowledge/retail_v2` |
| 外部只读挂载 | `cn.json` | `cn.json` + `/models/qwen`（Qwen Embedding & Reranker）+ `/models/chroma_cache`（MiniLM ONNX） |
| 检索 / 排障 / 记忆 | 仅支持通用 `Wireless Earbuds` 公开配对流式；不含 Hybrid RAG、Support V2 与 Redis/Chroma Memory | 完整启用 BM25 + Qwen Embedding + HTTP Chroma + RRF + Qwen Reranker、六型号 Support 连续性与 Redis/Chroma 记忆 |
| 实测热内存参考（WSL 7.6 GiB） | ~120 MiB（整栈） | `backend-full` 约 5.3–5.5 GiB（1 个 Embedding + 1 个 Reranker worker 跨会话复用） |

---

## 环境要求

- Linux 或 Windows + WSL2（Ubuntu 24.04）
- Docker Engine 24+ 与 Docker Compose v2（已验证：Docker 29.1.3 / Compose 2.40.3）
- **内存建议**：Lite 模式 1 GiB+ 即可；Full 模式加载两份 Qwen 0.6B float32 权重，建议宿主机/WSL 可用内存至少 **7.5 GiB（含合理 Swap）**。

## 配置文件一览

| 文件 | 用途 |
|---|---|
| [`Dockerfile`](../Dockerfile) | 共享多阶段后端镜像：`runtime`（Lite，非 root UID 10001）与 `qwen-builder` + `runtime-full`（Full，新增 `/opt/qwen-env` 与 `knowledge/retail_v2`） |
| [`.dockerignore`](../.dockerignore) | 默认拒绝规则，精确放行运行源码、`evaluation/embedding_requirements.lock` 与 `knowledge/retail_v2` 4 个固定文件；排除 `.env`、虚拟环境、缓存、本地 DB、私有 JSONL 和模型权重 |
| [`web/Dockerfile`](../web/Dockerfile) | 前端多阶段镜像：Node 22 `npm ci && npm run build` 产出交由非 root Nginx 1.27（UID 101）提供 |
| [`web/nginx.conf`](../web/nginx.conf) | SPA 托管、`/api/` 反向代理、`Host $http_host`、SSE 禁用缓冲与 300s 超时、`proxy_next_upstream off` |
| [`compose.product.yml`](../compose.product.yml) / [`.env.product.example`](../.env.product.example) | 第一阶段 Lite 编排与环境模板 |
| [`compose.full.yml`](../compose.full.yml) / [`.env.full.example`](../.env.full.example) | 第二阶段 Full 编排与环境模板 |

---

## 1. 准备 `cn-v1` 固定种子资产（Lite & Full 共用）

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

## 2. 准备 Full 模型挂载目录（仅 Full 需要）

Full 模式运行在完全离线环境（`HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`），不会在运行时联网下载模型，资源缺失时会显式报 `ProfileError` 而不自动降级为 Lite。

在仓库外准备两个只读挂载目录，并确保非 root UID `10001` 可读（`chmod -R a+rX`）：

1. **`RETAIL_QWEN_MODEL_DIR`**（容器内挂载至 `/models/qwen:ro`）：
   - `qwen3-embedding-0.6b/`（固定 Revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`，按 [`mcp_tools/qwen_embedding.py`](../mcp_tools/qwen_embedding.py) 校验全部 5 个文件及 SHA-256）
   - `qwen3-reranker-0.6b/`（固定 Revision `e61197ed45024b0ed8a2d74b80b4d909f1255473`，按 [`mcp_tools/qwen_reranker.py`](../mcp_tools/qwen_reranker.py) 校验全部 5 个文件及 SHA-256）
2. **`CHROMA_EMBEDDING_CACHE`**（容器内挂载至 `/models/chroma_cache:ro`）：
   - `onnx_models/all-MiniLM-L6-v2/onnx/`，必须包含 `config.json`、`model.onnx`、`special_tokens_map.json`、`tokenizer.json`、`tokenizer_config.json`、`vocab.txt`。

```bash
# 示例：若本机已有校验过的权重，可在同分区硬链接或复制到 /srv/retailresolve/models
chmod -R a+rX /srv/retailresolve/models
```

Full 后端镜像内已通过 [`evaluation/embedding_requirements.lock`](../evaluation/embedding_requirements.lock) 构建独立 Python 环境 `/opt/qwen-env/bin/python`（`torch==2.14.1+cpu`、`transformers==5.20.2`），由 `RETAIL_QWEN_PYTHON=/opt/qwen-env/bin/python` 显式指向，保持现有 stdio worker 协议与生命周期。

---

## 3. 第一阶段：Lite 启动流程

```bash
cp .env.product.example .env.product
chmod 600 .env.product
# 私密填写 RETAIL_DATA_DIR、RETAIL_POSTGRES_PASSWORD、ANTHROPIC_API_KEY、ANTHROPIC_BASE_URL、LLM_MODEL

docker compose --env-file .env.product -f compose.product.yml config --quiet
docker compose --env-file .env.product -f compose.product.yml build
docker compose --env-file .env.product -f compose.product.yml up -d --wait

# 交互式创建本地演示账号（密码终端输入，重复建号会被唯一约束拒绝）
docker compose --env-file .env.product -f compose.product.yml exec backend \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cn --customer xue_li_9219
docker compose --env-file .env.product -f compose.product.yml exec backend \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cancel --customer junjie_liu_6635
```

- 消费者界面：`http://127.0.0.1:8080`
- 健康探针：`curl http://127.0.0.1:8080/api/web/health`
- 运行模式：`curl http://127.0.0.1:8080/api/web/profiles`（返回 `"profile":"lite"`）

---

## 4. 第二阶段：Full + relevance 启动流程

```bash
cp .env.full.example .env.full
chmod 600 .env.full
# 私密填写 RETAIL_DATA_DIR、RETAIL_QWEN_MODEL_DIR、CHROMA_EMBEDDING_CACHE、
# RETAIL_POSTGRES_PASSWORD、REDIS_PASSWORD、ANTHROPIC_API_KEY、ANTHROPIC_BASE_URL、LLM_MODEL

docker compose --env-file .env.full -f compose.full.yml config --quiet
docker compose --env-file .env.full -f compose.full.yml build
docker compose --env-file .env.full -f compose.full.yml up -d --wait

# 交互式创建本地演示账号
docker compose --env-file .env.full -f compose.full.yml exec backend-full \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cn --customer xue_li_9219
docker compose --env-file .env.full -f compose.full.yml exec backend-full \
  python -m api.postgres_init /data/cn-v1/cn.json --account demo-cancel --customer junjie_liu_6635
```

- 消费者界面：`http://127.0.0.1:8081`
- 健康探针：`curl http://127.0.0.1:8081/api/web/health`
- 运行模式：`curl http://127.0.0.1:8081/api/web/profiles`（返回 `"profile":"full"`）
- **依赖服务内部地址**：`backend-full` 通过内部网络 `retailresolve-full-net` 连接 `postgres:5432`、`redis:6379` 与 `chromadb:8000`（不向宿主机或公网暴露端口）。
- **健康检查区分**：`/api/web/health` 返回 200 仅表示 FastAPI 与 PostgreSQL 启动就绪；Qwen Embedding/Reranker、MiniLM 与 Chroma 公共集合在首个 Full 会话打开时由 `PublicRetailResources` 串行加载并跨会话复用。可通过 `docker compose --env-file .env.full -f compose.full.yml exec -T backend-full python -m evaluation.cn_retrieval` 独立核验全部实组件检索链路（建议在空闲内存充足时执行，避免与已预热的 Web 进程并发占用双倍 Qwen 内存）。

> **冷启动与资源实测（WSL2 32 vCPU / 7.6 GiB RAM）**：
> - 首次冷启动（含 Chroma 首次建索引 + 两份 Qwen 0.6B 加载预热）：约 **57.6 秒**；
> - 重启后冷加载（Chroma 索引已持久化，仅重载两份 Qwen 0.6B）：约 **40.5 秒**；
> - 热请求（复用同一对 Qwen worker）：Support 连续跟进 ~**0.4–0.5 秒**，退货预览/确认 ~**0.9–1.0 秒**，真实 Hybrid RAG（`search_knowledge_base`）~**3.0 秒**；
> - 热运行内存：`backend-full` 约 **5.3–5.5 GiB**（1 个 Embedding + 1 个 Reranker worker 跨会话复用，无 OOM、无重复加载），`postgres` ~40–60 MiB，`chromadb` ~39–54 MiB，`redis` ~6–12 MiB，`frontend` ~9–11 MiB。

---

## 5. 日志查看、停止、重启、数据卷保留与回退

以 Full 为例（Lite 将 `-f compose.full.yml` 和 `--env-file .env.full` 替换为 `compose.product.yml` / `.env.product`）：

```bash
# 查看容器与健康状态
docker compose --env-file .env.full -f compose.full.yml ps -a

# 查看日志
docker compose --env-file .env.full -f compose.full.yml logs -f backend-full frontend

# 优雅停止并移除容器（保留所有命名数据卷）
docker compose --env-file .env.full -f compose.full.yml down

# 重新启动（db-init 幂等复核，保留 PostgreSQL / Redis / Chroma 持久化卷）
docker compose --env-file .env.full -f compose.full.yml up -d --wait
```

> 请勿执行 `docker compose ... down -v` 或 `docker volume prune`，以免删除持久化数据卷：
> - Lite：`retailresolve-product-lite-pgdata`、`retailresolve-product-lite-runtime`
> - Full：`retailresolve-product-full-pgdata`、`retailresolve-product-full-redis`、`retailresolve-product-full-chroma`、`retailresolve-product-full-runtime`

**配置回退**：优雅执行 `down` 让 `backend-full` 回收活跃 Runtime、MCP stdio 与 Qwen worker 子进程 -> 还原已验收的 `.env.full` / `.env.product` 或切回上一个已验证镜像标签 -> 保留原数据卷重新 `up -d --wait`。

---

## 6. 实际验收结果与边界声明

- **第一阶段（Lite · 已验证）**：配置校验、非 root 镜像、PostgreSQL/FastAPI/Nginx 健康、SPA 与静态资源、Cookie/Origin/CSRF、浏览器登录、建会话、订单查询、取消预览、单次确认、HTTP `Idempotency-Key` 与业务防重、退款查询、跨用户隔离、`Wireless Earbuds` 公开配对增量 SSE、完整 `down/up` 重启恢复。
- **第二阶段（Full + relevance · 已验证）**：
  - `evaluation.cn_retrieval` 在 `backend-full` 容器内 12/12 DEV+HELD 正例（`reranked=True, degraded=False`）+ 3/3 负例 + MiniLM 384 维 + Redis ping 全部通过（87.35s）；
  - AirPods 4 完整售后链路（Turn 1 公开流式建议 `M0F0S0/S1` -> Turn 2 仅记录已尝试步骤并给出 `M0F0S2` -> Turn 3 转 Billing 核验 `#W9800000` 并展示 899.00 CNY 退货预览 -> Turn 4 单次确认提交 `return requested` -> Turn 5 退款查询不虚构到账）；
  - Archer AX55 无线掉线在多轮会话中真实触发 `search_knowledge_base`（BM25 + Qwen Embedding + Chroma + RRF + Qwen Reranker，非 `direct_public`），返回 `RRCN.K1.M4F0S2/S1/S0` 及来源定位；
  - Redis 按 `retail:cn-v1:<account_id>:<session_id>` 隔离读写；Chroma 公共集合（`rr-knowledge-v2-*`，35 段）与私有记忆集合（`memory-v2-e/p-*`）严格分离；
  - 完整 `down/up` 重启保留 PostgreSQL/Redis/Chroma 数据卷，未确认预览（`#W8770097`）无自动重放且重启后重载 Qwen worker 并单次确认提交；Chromium 浏览器在 `http://127.0.0.1:8081` 验证界面展示通过；
  - 缺失模型权重时触发 `ProfileError` 明确失败，不自动回退 Lite。
- **零费用声明**：以上两阶段部署验收均使用仓库外独立测试专用离线 HTTP 模型夹具，真实供应商请求次数为 **0**，不代表真实模型自主任务成功率。双 FastAPI 实例负载均衡与公网 TLS 部署留待下一阶段。
