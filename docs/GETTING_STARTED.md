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

访问 `http://127.0.0.1:8010`，选择「录制回放」。简体中文优先选择通过校验的真实录制，录制不可用时回退到固定脚本演示。播放无需 `.env`、供应商密钥、固定业务种子或 Redis/Chroma。后端仅在 `web/dist` 存在时挂载静态前端。Vite 开发时运行 `npm.cmd --prefix web run dev`，并让后端保持在 8010。 [回放与复现](DEMO_ZH.md)

## 基础实时会话

继续操作会向配置的模型供应商发请求并可能产生费用。第一次准备合成资产时，使用以下入口获取固定 τ² 种子、政策、任务和许可证。去掉 `--download` 可复核已有资产：

```bash
uv run --locked python -m evaluation.prepare_assets --download
test -f .env || cp .env.example .env
```

在本机编辑 `.env`，填写 `ANTHROPIC_API_KEY`、`LLM_MODEL` 与兼容提供方所需的 `ANTHROPIC_BASE_URL`。DeepSeek 示例模型为 `deepseek-flash`，Anthropic 兼容地址为 `https://api.deepseek.com/anthropic`。核对使用当天的供应商费率。公开示例中的种子和政策路径可直接指向已准备资产。Web 起服务后选择「实时对话」，可按会话选择单／多 Agent 和语言。Web 固定为轻量配置。 [配置矩阵](CONFIGURATION.md) · [DeepSeek 兼容说明](https://api-docs.deepseek.com/guides/anthropic_api/)

Web 的每会话本地预算默认 0.5 元。需要调整时，在启动前设置进程环境变量 `ORDERWEAVE_WEB_SESSION_BUDGET_CNY`。Web 用 harness 的固定历史费率估算费用，调整普通 API／CLI 的费率变量只会更新普通入口的估算。实际费用请查供应商账单。 [费用估算与结算策略](CONFIGURATION.md#费用估算与结算策略)

## 普通 API 与 CLI

普通 API 和 CLI 通过 `RETAIL_MODE=true` 进入零售流程。使用示例中的显式数据路径，填写正值 `RETAIL_INPUT_CNY_PER_MTOK`、`RETAIL_OUTPUT_CNY_PER_MTOK` 和适用的 `RETAIL_BUDGET_CNY`。本地账本在发送前预留，供应商实际计费独立核对。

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

API 与 CLI 同时运行独立实验时，应使用不同业务库、checkpoint、账本及事件文件。画像启用时还需隔离命名空间。旧通用模式与当前零售能力不同。 [入口源码](../api/main.py) · [数据路径](CONFIGURATION.md#模型资产和数据路径)

## 启用可选 RAG 和 Memory

以下是**普通零售 API 或 CLI** 的可选配置路径。先在受信任的本地环境准备 Redis、HTTP Chroma、MiniLM 缓存和经过校验的 Qwen 快照。Compose 默认端口发布未限制为回环，先按[服务暴露说明](CONFIGURATION.md#监听端口与服务暴露)核对环境。仅当需要服务且具备本地访问边界时启动：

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
RETAIL_MODE=true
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

`RETAIL_QWEN_PYTHON` 指向独立虚拟环境启动器，`RETAIL_QWEN_MODEL_DIR` 包含两个固定模型子目录。Worker 依赖和权重校验见[Qwen 环境](../evaluation/README.md#可选-qwen-本地检索wsl)。`CHROMA_EMBEDDING_CACHE` 用于 MiniLM 缓存，留空时 Memory 使用项目下的默认目录。启用有限 Support 时使用独立集合并依照适用语料约束。 [Knowledge V2](../knowledge/retail_v2/README.md) · [RAG 设计](RAG_DESIGN.md) · [Memory 设计](CONTEXT_MEMORY.md)
