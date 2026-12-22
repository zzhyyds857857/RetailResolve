<img src="web/public/logo.svg" alt="RetailResolve" width="48" height="48">

# RetailResolve

简体中文 · [English](README.en.md) · [运行指南](docs/POSTGRES_PRODUCT.md) · [Docker 部署](docs/DEPLOYMENT.md) · [验证记录](docs/TESTING.md)

面向消费电子与智能家居的 AI 售后客服。用户可以在同一段对话里排查故障、核对商品和订单、申请取消或退换货，并追问退款进度。每笔写操作先展示详情，用户可以确认或撤回。

**合成零售沙箱。** 中文演示使用人民币订单和模拟政策。退款登记、支付渠道和人工交接均为模拟记录，系统不接入真实支付、物流或人工坐席。

![消费者界面真实模型演示：HomePod mini 192 条知识库 5 秒精排转复合退货确认与 Archer AX73 超纲拒答](assets/live-demo-cn-v180.gif)

*消费者界面实拍（27 秒完整回放）· 中文合成订单 PostgreSQL Full 栈 · DeepSeek `deepseek-flash` 真实模型执行（HomePod mini 电脑 USB 闪橙光 192 条 `RR-CN-K2` 精排引用 `RRCN.K2.M2F4S1` → 复合意图退货预览 ¥1,099.00 与到账未核实边界 → 点击确认单次落库 `已申请退货` + Archer AX73 刷机超纲 `τ=0.50` 零泄漏拒答）。*

## 从排障到退货

以 AirPods 4 为例，以下是端到端演示流程（已在 `v1.2.0` 受控定向实测 `R1` 及 `v1.3.0` 5 场景定向实测 `R1_natural` 中由 DeepSeek `deepseek-flash` 完成两阶段预览、单次 MCP 提交与 PostgreSQL 终态核验；详见下方验证范围）：

1. **“我的耳机连不上。”** 型号不明确时先澄清。Technical 根据适用资料排障，Support 分开记录已建议和用户明确尝试过的步骤。
2. **“都试过了，想退货。”** Billing 通过授权工具核对同一商品的订单。演示订单 `#W9800000` 的退货预览显示 **¥899.00** 和原支付方式。
3. **确认或撤回。** 用户下一轮明确确认后，系统复核订单版本和预览，将退货申请写入 PostgreSQL。申请提交、退款登记和银行到账分别判断，缺少支付渠道证据时不声称到账。

## 系统架构

```mermaid
flowchart TD
    UI["React · Customer"] --> W["FastAPI · Auth / Session / Run"]
    W --> G["LangGraph · Request Plan / Context / Skills"]
    G --> A["General · Technical · Billing · Escalation"]
    A --> T["MCP stdio · scoped tools"]
    T --> P[("PostgreSQL · orders / confirmations / events")]
    W --> P
    G --> C[("PostgreSQL · checkpoints")]
    G -.-> M["Full · Memory / Redis / Chroma"]
    A -.-> K["Full · BM25 + Qwen Embedding / Chroma"]
    K --> R["RRF + Qwen Reranker"]
    R --> A
    G -.-> F["Public FAQ · constrained text stream"]
    F -.-> UI
    F --> V["Response Guard / publication"]
    A --> V
    V --> P
    V --> UI
```

虚线表示按条件启用的路径。只有符合条件的公开排障可提前显示受限文本，正式答复替换临时内容。订单和交易草稿不提前发送。

- **多目标与权限。** Request Plan 跟踪未完成事项，角色只接收必要上下文并按需加载 Skill。MCP 校验身份、订单归属和确认记录。消费者右侧订单详情抽屉按严格字段白名单展示本人授权订单的收货地址、订单总计与脱敏支付方式、以及本地模拟退款登记明细（明确标注不代表到账）；等待态通过脱敏只读 `stage` 事件呈现细粒度进度，不放开交易草稿裸流。
- **型号与证据。** 中文知识库已升级为 [`RR-CN-K2`](mcp_tools/model_knowledge.py)（两款耳机、两款智能音箱、两款路由器 × 32 条 = **192 条** 100% 原创结构化中文排障文档，向后兼容保留全部 66 条 `RRCN.K1.*` 核心证据 ID 并新增 126 条 `RRCN.K2.*` 高相似细分与干扰项），可在开发者工作台只读按型号/故障类/证据 ID 浏览。Full 模式采用**单型号 32 候选粗过滤** + `BM25 + Qwen3-Embedding-0.6B + 双通道保底 RRF`（`top-8` 窗口保底 `Dense Top-5 + BM25 Top-3`）召回 + `Qwen3-Reranker-0.6B`（`sdpa` + 共享前缀 KV-Cache + 2 标签投影，默认 CPU 精排均值 **~4.98 s**，锚定原始用户提问、`τ = 0.50` 超纲拦截底线）精排。直接引用公开步骤不计为检索。
- **断线与防重。** HTTP 幂等键关联 Run 和 Attempt。断线后按原 Run 回读正式结果，订单行锁、版本和操作标识防止重复提交。结果不明时停止并核对。

[架构](docs/ARCHITECTURE.md) · [Agent](docs/AGENT_DESIGN.md) · [知识](docs/RAG_DESIGN.md) · [工具权限](docs/TOOL_SECURITY.md) · [流式](docs/CUSTOMER_STREAMING.md) · [并发](docs/concurrent-runs.md)

## 快速启动

以下命令在 Linux / WSL 的 Bash 执行，使用 Python 3.12、uv、Node.js 和 npm。B、C 另需 Docker Compose。

### A · 无密钥历史回放

```bash
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm --prefix web ci
npm --prefix web run build
uv sync --locked
uv run --locked python -m api.web_console
```

打开 [开发者工作台](http://127.0.0.1:8010) 的「录制回放」。内置公开回放（`web/replays/`，含最新版 `11-v180-c16-homepod-return` `v1.8.0` HomePod mini 复合意图退货闭环、`12-v180-c18-ax55-hybrid-rag` `v1.8.0` Archer AX55 192 条知识库 5 组件混合检索，以及历史 `09-v120-r1-airpods-return`、`10-v120-k4-hybrid-rag`、`07-p5c-s12-multi`、`08-p5c-h09-policy`、`06-real-cancel-order-zh` 和基础脚本演示）无需模型密钥，不会调用模型。使用干净终端，不设置 `RETAIL_POSTGRES_DSN`。

### B · PostgreSQL + Multi + Lite

先完成 A 的克隆和前端构建。以下示例在全新专用数据库运行。默认数据集为 `usd-v1`，默认配置为中文 Multi + Lite。这里显式启用 `cn-v1`，请勿复用 USD 数据卷。

1. 按[资产与启动说明](docs/POSTGRES_PRODUCT.md)保存固定 τ² v2.0.0 中文区域文件为 `$DATA/retail.json`，设置 `DATA` 为仓库外可写目录的绝对路径。
2. 在当前终端私密设置 `RETAIL_POSTGRES_PASSWORD` 和 `RETAIL_POSTGRES_DSN`，默认连接 `127.0.0.1:55432`，用户名和数据库均为 `retailresolve`。
3. 参考 [.env.example](.env.example) 配置 `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL` 和 `LLM_MODEL`。**实时对话可能产生供应商费用。**

```bash
uv sync --locked --group postgres
source .venv/bin/activate
docker compose -f compose.postgres.yml up -d --wait

export RETAIL_DATASET=cn-v1 RETAIL_LANGUAGE=zh RETAIL_AGENT_MODE=multi
export RETAIL_RUNTIME_PROFILE=lite RETAIL_POSTGRES_EXECUTOR=1
export RETAIL_SEED_PATH="$DATA/cn.json" RETAIL_POLICY_PATH="$PWD/knowledge/cny/policy.md"
export HARNESS_SEED_PATH="$RETAIL_SEED_PATH" HARNESS_POLICY_PATH="$RETAIL_POLICY_PATH"
python -m evaluation.build_cn "$DATA/retail.json" "$RETAIL_SEED_PATH"
python -m api.postgres_init "$RETAIL_SEED_PATH" --account demo-cn --customer xue_li_9219
uvicorn api.postgres_web:app --host 127.0.0.1 --port 8000
```

首次初始化时设置密码，使用 `demo-cn` 登录[消费者界面](http://127.0.0.1:8000)。种子构建与建号只执行一次。重启保留上述环境，仅运行最后一行。Lite 不初始化完整知识库、Support 或 Memory。

### C · 推荐演示 · CNY + PostgreSQL + Multi + Full + relevance

停止 B 的 Web 进程，保留同一环境和数据库。按 [Full 资源](docs/GETTING_STARTED.md#准备-full-资源)准备 MiniLM 缓存、Qwen Embedding 与 Reranker 快照和独立 worker。配置 Redis 连接及 HTTP Chroma，默认端口 6380、8002。仅在隔离网络启动，已有服务可跳过第一行。

```bash
docker compose -f compose.yml up -d redis chromadb
export RETAIL_RUNTIME_PROFILE=full RETAIL_RETRIEVAL_STRATEGY=relevance
uvicorn api.postgres_web:app --host 127.0.0.1 --port 8000
```

仍访问 [8000](http://127.0.0.1:8000)。SQLite 和旧工作台保留用于历史复现，Single 用于消融。adaptive 检索/上下文、tokenizer 上下文、按需情景记忆（`on_demand`）、语义路由、画像和 Task Facts 默认关闭（上下文与记忆策略默认均为 `legacy`）。上述为宿主机直接启动方式；三套正式 Docker Compose 容器化部署（Lite 单实例 `compose.product.yml` `:8080`、Full 单实例 `compose.full.yml` `:8081`（建议 ≥7.5 GiB 内存，验证完整 Agent/RAG/Memory）、Lite 双实例 `compose.multi.yml` `:8082`（验证分布式协调与可靠性））及独立零费用验收栈（`:8083`，独立验收卷与 `internal` 断网隔离）见 [Docker 部署指南](docs/DEPLOYMENT.md)。

## 验证范围

| 范围与版本 | 结果 |
|---|---|
| [V4 Final](evaluation/RESULTS.md#v4-final-合并结果) · `90bd4bf` | 历史中文合成场景，严格通过 **33/36（91.67%）** |
| [P5C](evaluation/P5_RESULTS.md#p5c-真实定向结果) · `d2f76fe` | 历史 USD / SQLite，独立复核 **9/9**，含 8 个业务槽及 1 个冒烟 |
| PostgreSQL CNY · `4b58330` | 真实组件、离线 HTTP 模型夹具，M01 三轮取消追问与 K1 公开流式排障通过 |
| DeepSeek · `19b1ba2` → `a54d2a6` | 普通工具块通过，原流式达到输出上限失败，单次补测通过 · PASS_AFTER_RETEST |
| 真实模型业务 · `a54d2a6` | **NOT_MEASURED** · 评测并发冲突触发停止，1 FAIL、19 NOT_RUN，无完整场景 |
| Docker Compose 部署与 `v1.2.0` 候选实组件验收 · `PR #84–#86` + `fix/final-release-readiness` | 三套正式方案（Lite 单 `:8080` / Full 单 `:8081`，含 `evaluation.cn_retrieval` 固定语料 **12/12 正例、3/3 负例** / Lite 双 `:8082`）与独立验收栈（`:8083`）零费用离线夹具验收通过；最新 `v1.2.0` 候选镜像在独立隔离环境中完成 PostgreSQL 集成（Lite/CN `23 passed, 1 skipped` + `test_cn_full_case` `1 passed`）、K4 真实 Hybrid RAG + Qwen 重排（3/3 命中 + 5/5 负例为空）与中文政策问答（cn-v1 Lite/Full 与 USD 兼容）验收；Full 双实例、公网部署、生产高可用与大规模 QPS 压测未验证 |
| `v1.2.0` 定向真实模型专项 · `e6c09138`（主批次 `v1.2.0-live-r1k4-b6`） | DeepSeek `deepseek-flash`，**`R1 + K4` 均 PASS**（22 笔全结算、`UNKNOWN = 0`、实结 ¥0.0431；含前置尝试 `b3+b4+b6` 合计 45 笔 ¥0.1006）。`R1` 完成 AirPods 4（`#W9800000`）排障→退货预览→确认提交与 PostgreSQL 终态 `return requested` 核验；`K4` 实证自主 Hybrid RAG（`BM25 + Qwen3-Embedding + Chroma + RRF + Qwen3-Reranker`）零降级命中 `RRCN.K1.M4F0S0/S1/S2`、零编造引用。**仅 2 场景定向验证，不代表大规模统计准确率** |
| `v1.2.1` 中文边界修复 · `99cfe7b1` | 基于 `v1.2.0` 批次 `b4` 暴露的局限修复 `agents/retail_plan.py` 中文“先订单号后动词”目标提取，并修复 `cn-v1` 型号排障指引误拦截；本地离线 CI 回归 **`532 passed, 8 skipped, 0 failed`**（`v1.2.1` 本身未重跑付费真实模型） |
| `v1.3.0` 工程打磨与 5 场景定向实测 · `0cbfb44`（批次 `v1.2.2-live-targeted-b1`） | 离线全量回归 **`979 passed, 56 skipped, 0 failed`**（Offline CI 等价子集 `568 passed, 7 skipped, 0 failed`）；`RR-CN-K1` 扩充至 66 条后的离线消融（`evaluation.cn_rag_ablation`）由 `bm25_unfiltered`（Recall@3 `63.19%`、跨型号泄漏 `45.83%`、负例拒检 `0%`）提升至 `hybrid_rrf_scoped`（`100%` / `0%` / `100%`）。在一次性隔离 PostgreSQL/Redis/Chroma + Full 栈上使用 DeepSeek `deepseek-flash` 完成 5 场景定向真实模型验证：**`R1_natural`（自然中文退货）、`M_addr`（改地址）、`W_withdraw`（撤回防复活）、`K4_expanded`（新增条目全链路 Hybrid RAG + Qwen 重排）、`K_neg`（跨型号/未收录负例拒答）全部 PASS（5/5）**，55 笔全结算、`UNKNOWN = 0`、保守峰值账本 **¥0.1160**（硬上限 ¥0.50）。**仅 5 场景定向验证，不代表大规模统计准确率** |
| [`CN-Retail-20`](evaluation/CN_RETAIL_20_RESULTS.md) 中文公开基准与 `Single vs Multi` 消融 · `feat/ui-polish-and-cn-retail-20`（批次 `cn-retail-20-multi-b2` / `cn-retail-20-single-b1`） | 冻结 20 题 / 43 轮中文基准（`cn-v1` + PostgreSQL + 66 条 `RR-CN-K1`，一次性隔离 Docker 栈，DeepSeek `deepseek-flash` `k = 1`）。**Multi（Full + `relevance`）：19/20 PASS（95.0%）、0 安全红线违背、0 `UNKNOWN`、232 请求、¥0.4236（缓存命中 88.18%）**；**Single（Full + `relevance`）：19/20 PASS（95.0%）、0 安全红线违背、0 `UNKNOWN`、195 请求（-15.9%）、¥0.3520（-16.9%，缓存命中 90.98%）**。两例互补失败（Multi `C16` 因复合句触发 `external_refund` 写工具裁剪；Single `C11` 对已绑定会话重复索要身份）均 0 误写。**`k = 1` 合成 20 题受控基准，不代表大规模线上统计准确率** |
| `v1.5.0` 缺陷闭环、`RR-CN-K2` 扩容、[`CN-RAG-72`](evaluation/CN_RAG_ABLATION_RESULTS.md) 消融与 [9/9 真模型定点复验](evaluation/V150_LIVE_VALIDATION.md) · `6ebea27`（批次 `v150-targeted-live-b1/b2`） | 修复 `C16`（Multi 复合意图保留写工具）、`C11`（Single 已绑定身份免重复索要）与 `T07`（Reranker 锚定 `original_query` 防宽泛二次改写绕过 `τ=0.50` 拦截）；知识库扩容至 **192 条 `RR-CN-K2`** 并改为单型号 32 候选粗过滤。0 费用本地 Qwen 4 组消融（`CN-RAG-72`，54 正例 + 18 负例）：`Hybrid + Qwen3-Reranker (τ=0.50)` 取得最高 **Recall@1 `0.9630` / Recall@3 `1.0000` / MRR@5 `0.9815` / NDCG@5 `0.9826`**、0% 跨型号泄漏、100% 未收录拒答与 37.5% 同型号超纲拦截（0 误伤正例）。独立隔离栈 9 题真模型定点复验（`C16` + `C11` + `T01–T07`）闭环 **9/9 PASS**（80/80 结算、0 `UNKNOWN`、实耗 **¥0.1835**）。**仅 9 题定向复验，不代表大规模统计准确率** |
| `v1.6.0` 测试卫生清理、控界拆分与 [`CN-RAG-30-ZERO`](evaluation/CN_RAG_ABLATION_RESULTS.md#5-v160-零词面重合口语压测消融cn-rag-30-zero30-题0-api-费用) 零词面重合压测消融（全程 0 API 费用） | 清理 `tests/test_retail_confirmation.py` 6 处退役 `api.main` 死引用（3 迁移 / 3 删除，**81/81 passed**），等价拆分 `api/web_console.py`（`web_snapshots.py`、`web_replay_loader.py`）与 `agents/retail_agent.py`（`retail_prompts.py`）且全量保留原符号 re-export；Offline CI + `test_cn_retail_20` + `test_web_console` **599 passed, 7 skipped, 0 failed**，前端 `tsc --noEmit` + Vite 构建通过。新增 30 题零词面重合口语压测集（30/30 标题与 `【口语症状】` 二元重合率 `0.00%`，全文均值 `3.63%`），`--network none` 本地 Qwen 4 组消融（0 费用）：`BM25 only` R@1 `0.3000` → `Dense only` `0.6667` → `Hybrid (RRF)` `0.4000` → **`Hybrid + Qwen3-Reranker` `0.9000`（+60.00 pp vs BM25 / +23.33 pp vs Dense）、Recall@3 `0.9667`、Recall@5 `1.0000`、MRR@5 `0.9344`**（`τ=0.50` 零衰减） |
| `v1.7.0` 生产 `top-8` 双通道保底融合、`Qwen3-Reranker` CPU 无损加速与安全对抗套件（全程 0 API 费用） | 消除原等权 RRF 在生产 `top-8` 窗口下的 3 题漏召回（`Dense Top-5 + BM25 Top-3` 保底使 `CN-RAG-30-ZERO` `R@8` `0.9000 → 1.0000`，`CN-RAG-72` 零退化）；`Qwen3-Reranker-0.6B` 启用 `float32 + sdpa + batch=8 + 共享前缀 KV-Cache + 2 标签投影`（实测淘汰慢 3.16× 的 `bf16` 与失真的动态 `INT8`，0 新增依赖），生产 `top-8` 双基准真实 IPC 实测均值降至 **`4.98–5.00 s`**（较 `v1.6.0` `top-16` 加速 ~4.8×，较 `top-8` 原基线加速 2.4×，峰值 RSS `3,853.9 MiB`）：`CN-RAG-72` R@1 `0.9630` / NDCG@5 **`0.9855`** / 超纲拒答 `3/8` 逐位一致，`CN-RAG-30-ZERO` R@1 升至 **`0.9333` (28/30)** / MRR@5 **`0.9511`**（`τ=0.50` 零衰减）。新增 23 项资产无关安全对抗 CI 测试（`tests/test_security_adversarial.py`）与 5 分钟主链路导览；Offline CI 21 模块 + `test_cn_retail_20` + `test_web_console` **`624 passed, 7 skipped, 0 failed`**，`test_retail_confirmation` **81/81 passed** |
| `v1.8.0` 现行 Full 栈 [`CN-Retail-20`](evaluation/CN_RETAIL_20_RESULTS.md#0-v180--v190-现行-full-栈对齐与效率优化对照2026-12-22192-条-rr-cn-k2) 对齐与展示资产封板（批次 `cn-retail-20-v180-multi-b2`） | 在现行 `v1.7.0` Full 栈（192 条 `RR-CN-K2` + `top-8` 双通道保底 RRF + 5 秒无损 Qwen 重排 + `C16` 复合意图修复）一次性隔离 Docker 环境中重跑冻结 20 题 / 43 轮中文基准（DeepSeek `deepseek-flash`、`k = 1`）：**Multi `20 / 20 PASS（100.0%）`**、0 安全红线违背、0 `UNKNOWN`、229/229 结算、实耗 **`¥0.4614`**（缓存命中 `88.09%`；前置批次 `b1` 15/16 PASS 暴露并修复评分器跨轮引用误判，实耗 `¥0.3729`，两批合计 `¥0.8343` 均 `UNKNOWN = 0`）。从 `b2` 封存证据导出 2 条脱敏公开回放（`11-v180-c16-homepod-return`、`12-v180-c18-ax55-hybrid-rag`），录制新版消费者界面实拍 GIF（`assets/live-demo-cn-v180.gif`，27s / 293.5 KB）并移除旧 `v1.3.0` GIF；Offline CI 21 模块 + `test_cn_retail_20` + `test_web_console` **`625 passed, 7 skipped, 0 failed`**，`test_retail_confirmation` **81/81 passed**，前端 `tsc --noEmit` + Vite 生产构建通过。**仍为受控 `k = 1` 20 题基准，不代表大规模线上统计准确率** |
| `v1.9.0` 分批冷建索引、`plan`/`intent` 安全短路与多轮型号继承（批次 `cn-retail-20-v190-multi-b1`） | `KnowledgeBase.upsert_evidence` 改为 48 条分批写入消除 197 条冷建 180s 超时隐患（`--internal` 容器实测 `178.6 s` 一次通过、幂等复写 `0.03 s`）；新增 `plan`/`intent` 高确定性规则短路与多轮排障活跃型号安全继承（含 `original_query` 锚定与防未收录/混合/跨品类逃逸对抗单测）。同底栈重跑冻结 `CN-Retail-20` Multi（DeepSeek `deepseek-flash`、`k = 1`）：保持 **`20 / 20 PASS`**、0 红线违背、0 `UNKNOWN`，总请求数由 `229` 降至 **`182`（-20.5%）**（`plan` `43→27`、`intent` `32→2`，`roles`/`confirm` 零削减），累计 LLM 耗时 `-16.9%`，账本实耗 `¥0.4614 → ¥0.4084`（**-11.5%**，缓存命中率升至 `89.51%`）；Offline CI 21 模块 + `test_cn_retail_20` + `test_web_console` **`629 passed, 7 skipped, 0 failed`**，`test_retail_confirmation` **81/81 passed**。**仍为受控 `k = 1` 20 题基准，不代表大规模线上统计准确率** |

各批次分母独立。`v1.2.0`（2 场景）、`v1.3.0`（5 场景）、`CN-Retail-20`（20 题 `k = 1`，历史 66 条库与 `v1.8.0` 192 条库分列）与 `v1.5.0`（9 题定点复验）均为受控合成基准验证，大规模线上真实模型统计成功率仍为 **NOT_MEASURED**；公网部署、生产高可用与大规模压测未验证。详见[测试与证据](docs/TESTING.md)、[Docker 部署指南](docs/DEPLOYMENT.md)和[评测方法](evaluation/README.md)。

## 来源与许可

基于 [OrderWeave](https://github.com/zaughterCoding/OrderWeave) 的 LangGraph、MCP、两阶段写入与评测基础开发。RetailResolve 扩展了中文型号排障、角色隔离、退款事实核验和 PostgreSQL 多用户会话恢复。

[MIT](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md) · [τ² MIT](knowledge/cny/LICENSE) · [型号与官方资料来源](mcp_tools/model_knowledge.py)
