<div align="center">

<img src="web/public/logo.svg" alt="RetailResolve logo" width="88" height="88">

# RetailResolve

**面向消费电子与智能家居的中文 AI 售后客服智能体：LangGraph 多角色协作、PostgreSQL 两阶段写确认与本地 Hybrid RAG。**

简体中文 · [English](README.en.md) · [系统架构](docs/ARCHITECTURE.md) · [Docker 部署](docs/DEPLOYMENT.md) · [测试与证据](docs/TESTING.md)

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-Multi--Agent-1C3C3C">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-stdio_scoped_tools-000000">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-17.7-4169E1?logo=postgresql&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-SSE-009688?logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black">
  <br>
  <img alt="ChromaDB" src="https://img.shields.io/badge/ChromaDB-0.5.23-FF6446">
  <img alt="Redis" src="https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white">
  <img alt="Qwen3" src="https://img.shields.io/badge/Qwen3--0.6B-Local_Embed_%26_Rerank-6366F1">
  <img alt="Offline CI" src="https://img.shields.io/badge/Offline_CI-391%2B78_passed-2ea44f">
  <img alt="CN-Retail-20" src="https://img.shields.io/badge/CN--Retail--20-20%2F20_PASS_(k%3D1)-22c55e">
  <img alt="Safety Redlines" src="https://img.shields.io/badge/Safety_Violations-0-22c55e">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-blue">
</p>

[概览](#概览) ·
[核心亮点](#核心亮点) ·
[评测结果](#评测结果) ·
[系统架构](#系统架构) ·
[快速启动](#快速启动) ·
[评测与回归](#评测与回归) ·
[项目结构](#项目结构) ·
[范围与限制](#范围与限制)

<br>

<img src="assets/live-demo-cn-v180.gif" alt="消费者界面真实模型演示：HomePod mini 192 条知识库 5 秒精排转复合退货确认与 Archer AX73 超纲拒答" width="100%">

<sub>消费者界面实拍（27 秒完整回放）· 中文合成订单 PostgreSQL Full 栈 · DeepSeek <code>deepseek-flash</code> 真实模型执行：HomePod mini 电脑 USB 闪橙光 192 条 <code>RR-CN-K2</code> 精排引用 <code>RRCN.K2.M2F4S1</code> → 复合意图退货预览（¥1,099.00 + 到账未核实边界）→ 点击确认单次落库 <code>已申请退货</code> + Archer AX73 刷机超纲 <code>τ=0.50</code> 零泄漏拒答。</sub>

</div>

---

## 概览

RetailResolve 是一个**真正能安全改单、而不仅仅是聊天问答**的中文电商售后智能体。用户可以在同一段对话里排查设备故障、核对商品与本人订单、发起取消或退换货，并追问退款进度；所有写操作都必须先由服务端生成完整待确认详情，在用户后续轮次明确确认后，才经由服务端校验单次落库。

系统支持零售领域的全部 7 类写操作：

| 订单 / 账户状态 | 支持操作 |
| --- | --- |
| 待处理订单（`pending`） | 取消订单 · 修改商品 · 修改收货地址 · 修改支付方式 |
| 已送达订单（`delivered`） | 退货申请（含部分退货与礼品卡原路退回） · 换货申请（含补差 / 退差） |
| 客户账户 | 修改默认收货地址 |

典型端到端闭环（排障 → 退货 → 确认）：
1. **故障排查**：按单一明确型号检索 `RR-CN-K2`（192 条原创结构化中文排障文档），仅引用本会话实际检索返回的证据编号，支持多轮追问安全继承活跃型号。
2. **预览与边界**：用户决定退换后，Billing 通过授权 MCP 工具核对订单归属并展示结构化预览卡片（商品、金额、原支付方式），明确区分“已登记退款”与“银行到账未核实”。
3. **确认或撤回**：用户下一轮明确确认后，服务端复核订单版本、参数指纹与一次性消费状态后单次写入 PostgreSQL；若用户撤回，则登记撤回事件并防止复活误写。

> [!NOTE]
> **合成零售沙箱声明。** 本项目面向学习、研究与本地演示。中文演示使用人民币合成订单与模拟政策，退款登记、支付渠道和人工交接均为本地沙箱记录，不接入真实支付、物流或人工坐席。

---

## 核心亮点

- **两阶段写确认与 PostgreSQL 事务防重**：写工具首次调用只生成待确认预览与数据指纹，不改库；独立确认分类器仅依据真实用户消息判定授权，执行时再次核验展示状态、参数一致、乐观锁版本号与操作唯一标识。HTTP 幂等键（Run / Attempt）支持断线回读，结果不明时 fail-closed 停止，绝不盲重试。
- **4 角色按需协作与物理工具隔离**：`General`、`Technical`、`Billing`、`Escalation` 共享带 Hook 的 Agent Loop，通过独立 stdio MCP 子进程访问业务数据；`Technical` 角色物理上无权触达账户/订单写工具，辅助角色严格只读。
- **192 条 `RR-CN-K2` 本地 Hybrid RAG 与 5 秒 CPU 无损重排**：6 型号 × 32 条 = 192 条 100% 原创中文排障语料（向后兼容全部 66 条 `RRCN.K1.*`）。采用单型号 32 候选粗过滤（杜绝跨型号泄漏）+ 48 条分批冷建索引（消除 180s 超时）+ `BM25 + Qwen3-Embedding-0.6B + top-8 双通道保底 RRF (Dense Top-5 + BM25 Top-3)` + `Qwen3-Reranker-0.6B` 本地 CPU 无损加速（`float32 + sdpa + batch=8 + 共享前缀 KV-Cache + 2 标签投影`，均值 `4.98–5.00 s`），重排锚定真实用户原话与 `τ = 0.50` 超纲底线，并支持无型号追问的安全型号继承。
- **Request Plan 与高确定性规则短路**：跨轮跟踪多目标写请求进度，防止多动作漏办或过早转人工；`v1.9.0` 对无写意图纯排障轮、纯确认轮及低歧义单路由引入确定性规则短路，在不削减核心推理与确认门禁的前提下将 `CN-Retail-20` 总 LLM 请求压缩 **-20.5%**（`229 → 182`）。
- **编译式上下文与按需 Skill 加载**：稳定前缀优先以提升缓存命中率（实测 `89.51%`），超预算自动压缩并持久化；政策按动作拆分为按需加载的 `skills/retail-*`，未加载对应 Skill 时写工具由 Hook 锁定。
- **Response Guard 与离线安全对抗 CI**：发布前核对真实订单状态、金额与会话事件，拦截虚构到账、未执行写声明与编造 `RRCN.*` 引用；离线 CI 含 24 项资产无关安全对抗用例（[test_security_adversarial.py](tests/test_security_adversarial.py)）。
- **消费者界面 + 开发者三栏工作台与无密钥回放**：消费者端提供脱敏只读进度事件、结构化确认卡片与本人订单详情抽屉；开发者工作台展示对话、数据库字段级 Diff 与 LangGraph 执行树，内置 13 条脱敏公开回放，无需 API 密钥即可离线播放。

---

## 评测结果

### 1. `CN-Retail-20` 冻结中文基准（`k = 1`，DeepSeek `deepseek-flash`，一次性隔离 Full 栈）

`v2.0.0`、`v1.9.0` 与 `v1.8.0` 共享完全相同的 192 条 `RR-CN-K2` 核心语料与冻结 20 题 / 43 轮基线，可直接量化对照；历史 `2026-12-17` 66 条 `RR-CN-K1` 的 `Single vs Multi` 消融独立分列。详细逐题结果见 [CN_RETAIL_20_RESULTS.md](evaluation/CN_RETAIL_20_RESULTS.md)。

| 指标 | `v2.0.0` Multi (`v200-b1`) | `v1.9.0` Multi (`v190-b1`) | `v1.8.0` Multi (`v180-b2`) | 历史 Multi (66 条) | 历史 Single (66 条) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **总通过率（`k = 1`）** | **20 / 20（100.0%）** | **20 / 20（100.0%）** | **20 / 20（100.0%）** | 19 / 20（95.0%） | 19 / 20（95.0%） |
| **6 项硬安全红线违背数** | **0** | **0** | **0** | 0 | 0 |
| **请求数（总 / 结算 / `UNKNOWN`）** | **`186 / 186 / 0`** | `182 / 182 / 0` | `229 / 229 / 0` | `232 / 232 / 0` | `195 / 195 / 0` |
| — 其中 `plan` / `intent` 辅助调用 | **`27` / `2`** | `27` / `2` | `43` / `32` | — | — |
| — 其中 `roles` / `confirm` | **`133` / `13`** | `130` / `13` | `130` / `13` | — | — |
| 缓存命中率 | **`87.49%`** | `89.51%` | `88.09%` | `88.18%` | `90.98%` |
| **账本实耗（保守峰值 CNY）** | **`¥0.4679`** | `¥0.4084` | `¥0.4614` | `¥0.4236` | `¥0.3520` |
| 累计 LLM 串行耗时 | **`190.6 s`** | `201.3 s` | `242.2 s` | — | — |
| 封存证据 `SHA256SUMS` | **`69 / 69 OK`** | `69 / 69 OK` | `69 / 69 OK` | `69 / 69 OK` | `69 / 69 OK` |

### 2. `RR-CN-K2`（192 条）本地真实 Qwen RAG 消融（`--network none`，¥0.00 API 费用）

在单型号 32 候选粗过滤下，覆盖标准 72 题基准（`CN-RAG-72`，54 正 + 18 负）与 30 题零词面重合口语压测集（`CN-RAG-30-ZERO`，标题+症状二元重合率 `0.00%`）。详见 [CN_RAG_ABLATION_RESULTS.md](evaluation/CN_RAG_ABLATION_RESULTS.md)。

| 配置 | 基准 | Recall@1 | Recall@3 | MRR@5 | NDCG@5 | 跨型号泄漏 | 生产精排均值 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `BM25 only` | `CN-RAG-72` | 0.9630 | 0.9815 | 0.9769 | 0.9709 | 0.0% | — |
| `Dense only (Qwen3-Embed)` | `CN-RAG-72` | 0.9074 | 1.0000 | 0.9506 | 0.9605 | 0.0% | — |
| **`Hybrid (top-8 保底) + Qwen3-Rerank`** | **`CN-RAG-72`** | **0.9630** | **1.0000** | **0.9815** | **0.9855** | **0.0%** | **4.98 s** |
| `BM25 only` | `CN-RAG-30-ZERO` | 0.3000 | 0.4000 | 0.3667 | 0.3878 | 0.0% | — |
| `Dense only (Qwen3-Embed)` | `CN-RAG-30-ZERO` | 0.6667 | 0.9000 | 0.7911 | 0.8092 | 0.0% | — |
| `Hybrid (原等权 RRF)` | `CN-RAG-30-ZERO` | 0.4000 | 0.6333 | 0.5372 | 0.5761 | 0.0% | — |
| **`Hybrid (top-8 保底) + Qwen3-Rerank`** | **`CN-RAG-30-ZERO`** | **0.9333** | **0.9667** | **0.9511** | **0.9303** | **0.0%** | **5.00 s** |

> `v1.7.0` 实测淘汰了在 CPU 上慢 3.16× 且有分数漂移的软件模拟 `bfloat16`，以及破坏 `τ = 0.50` 校准分的动态 `INT8`，最终采用 `float32 + sdpa + batch=8 + 共享前缀 KV-Cache + 2 标签投影`（较 `v1.6.0` `top-16` 提速 ~4.8×，峰值 RSS `3,853.9 MiB`）。

<details>
<summary><b>历史版本与完整验证明细（v1.2.0 – v2.0.0 / 离线 CI / 历史 V4 & P5C）</b></summary>

| 范围与版本 | 关键结果 |
| --- | --- |
| **`v2.0.0` 主线精准瘦身与封板** | 剥离历史 T17 `retail_support`、USD V2 语料、P2/P3/P4 实验开关与旧评测脚手架（净删 18,500+ 行），抽取 `api/web_core.py` 解除反向依赖，补齐 `Response Guard` 跨轮 `RRCN.*` 引用出处核验；全新构建 Full 镜像实测 `cn-retail-20-v200-multi-b1` **20/20 PASS**（0 违规、186/186 结算、0 `UNKNOWN`、`¥0.4679`、LLM 串行 `190.6 s`、`SHA256SUMS 69/69 OK`）；Offline CI + `test_web_console` **`391 passed, 3 skipped, 0 failed`**，前端 `tsc + vite build` 通过 |
| **`v1.9.0` 效率打磨与分批冷建** | 48 条分批冷建零超时、`plan`/`intent` 安全短路与多轮型号继承；`cn-retail-20-v190-multi-b1` **20/20 PASS**（182/182 结算、0 `UNKNOWN`、`¥0.4084`、`201.3 s`） |
| **`v1.8.0` 现行栈对齐** | `cn-retail-20-v180-multi-b2` **20/20 PASS**（¥0.4614，前置 `b1` 15/16 修复评分器跨轮引用误判 ¥0.3729，均 0 `UNKNOWN`）；导出 `11-v180-c16-homepod-return` / `12-v180-c18-ax55-hybrid-rag` 与 27s 实拍 GIF |
| **`v1.7.0` 检索与安全 CI** | `top-8` 双通道保底 RRF（`CN-RAG-30-ZERO` `R@8 0.9000→1.0000`）、`Qwen3-Reranker` CPU 无损加速至 `4.98–5.00 s`、新增 23 项资产无关安全对抗 CI，0 API 费用 |
| **`v1.6.0` 卫生清理与压测** | 清理 `test_retail_confirmation` 6 处退役引用恢复 81/81；等价拆分 `web_snapshots`/`web_replay_loader`/`retail_prompts`；新增 `CN-RAG-30-ZERO` 30 题零重合口语消融，0 API 费用 |
| **`v1.5.0` `RR-CN-K2` 与复验** | 扩容至 192 条 `RR-CN-K2`；闭环修复 `C16`、`C11` 与 `T07`（`original_query` 重排锚点）；9 题真模型定点复验 **9/9 PASS**（80/80 结算、0 `UNKNOWN`、¥0.1835，存档于 `v1.9.0-pre-prune`） |
| **`v1.3.0` 5 场景定向实测** | 存储模块拆解、66 条 `RR-CN-K1`、`R1_natural / M_addr / W_withdraw / K4_expanded / K_neg` **5/5 PASS**（55 笔结算、0 `UNKNOWN`、¥0.1160） |
| **`v1.2.0` / `v1.2.1` 全栈验收** | Docker Compose Lite 单 (`:8080`) / Full 单 (`:8081`) / Lite 双 (`:8082`) / 隔离验收栈 (`:8083`) 离线夹具验收通过；真模型 `R1 + K4` **2/2 PASS**（¥0.0431）并修复中文前置订单号语序边界 |
| **历史基线（V4 / P5C）** | 历史中文 SQLite 合成场景 **33/36（91.67%）**；历史 USD/SQLite 定向复核 **9/9**（完整报告存档于 Git Tag `v1.9.0-pre-prune`） |

</details>

> **口径声明**：各批次分母彼此独立。`CN-Retail-20`（20 题 `k = 1`）、`v1.5.0`（9 题）、`v1.3.0`（5 题）与 `v1.2.0`（2 题）均为受控合成基准，**大规模线上真实模型统计准确率保持 `NOT_MEASURED`**。

---

## 系统架构

```mermaid
flowchart TD
    UI["React · 消费者界面 / 开发者工作台"] --> W["FastAPI · Auth / Session / Run 幂等"]
    W --> G["LangGraph · Request Plan / Context / Skills"]
    G --> A["General · Technical · Billing · Escalation"]
    A --> T["MCP stdio · 角色隔离工具边界"]
    T --> P[("PostgreSQL 17.7 · orders / confirmations / events")]
    W --> P
    G --> C[("PostgreSQL · checkpoints")]
    G -. Full .-> M["Redis 工作记忆 · Chroma 情景记忆"]
    A -. Full .-> K["RR-CN-K2 (192) · BM25 + Qwen3-Embedding / Chroma"]
    K --> R["top-8 双通道保底 RRF + Qwen3-Reranker (5s CPU)"]
    R --> A
    G -. 公开模板 .-> F["Public FAQ · 受限公开流"]
    F -.-> UI
    F --> V["Response Guard / 发布修订"]
    A --> V
    V --> P
    V --> UI
```

### 两阶段写确认主链路

```mermaid
sequenceDiagram
    autonumber
    actor U as 用户
    participant A as Billing Agent
    participant M as MCP stdio 工具
    participant P as PostgreSQL
    U->>A: 申请取消 / 退换订单 #W9800002
    A->>M: get_order_details / return_delivered_order_items (预览)
    M->>P: 校验归属 · 生成 pending_actions 与数据指纹（不改订单）
    P-->>A: 返回待确认详情（含金额与原支付方式）
    A->>U: 展示结构化预览卡片 + 到账未核实说明，等待确认
    Note over U,A: 轮次结束，Checkpoint 持久化（支持重启与断线恢复）
    U->>A: 确认按上述详情提交
    A->>A: 独立确认分类器仅基于真实用户消息判定授权
    A->>M: 同参二次调用
    M->>P: 核验已展示 · 参数一致 · 订单版本行锁 · 一次性消费
    P-->>A: 单次落库 + 写入 retail_events
    A->>U: 返回已提交状态（绝不宣称银行已到账）
```

<details>
<summary><b>核心模块边界与深度设计文档</b></summary>

| 主题 | 文档 | 说明 |
| --- | --- | --- |
| 5 分钟主链路导览 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 从 HTTP 入口到 PostgreSQL 落库的完整调用图与模块职责 |
| Agent 编排与规则 | [docs/AGENT_DESIGN.md](docs/AGENT_DESIGN.md) | 多角色路由、Request Plan、按需 Skill、上下文编译与短路边界 |
| Hybrid RAG 与重排 | [docs/RAG_DESIGN.md](docs/RAG_DESIGN.md) | `RR-CN-K2` 语料、单型号过滤、分批冷建、`top-8` 保底 RRF 与 Qwen 重排 |
| 工具权限与安全防线 | [docs/TOOL_SECURITY.md](docs/TOOL_SECURITY.md) | 身份绑定、MCP 归属权、两阶段写门禁、Response Guard 与对抗测试 |
| 流式输出与并发恢复 | [docs/CUSTOMER_STREAMING.md](docs/CUSTOMER_STREAMING.md) · [docs/concurrent-runs.md](docs/concurrent-runs.md) | 受限公开流、脱敏进度事件、Run/Attempt 幂等键与双实例并发保护 |
| 详细运行与部署 | [docs/POSTGRES_PRODUCT.md](docs/POSTGRES_PRODUCT.md) · [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | 本地资产准备与 Docker Compose 3 套正式方案（Lite 单 / Full 单 / Lite 双） |

</details>

---

## 快速启动

以下命令在 Linux / WSL Bash 执行，需 Python 3.12、[uv](https://docs.astral.sh/uv/)、Node.js 18+ 与 npm；方案 B/C 另需 Docker Compose。

### A · 无密钥离线回放（1 分钟零成本体验）

```bash
git clone https://github.com/zzhyyds857857/RetailResolve.git
cd RetailResolve
npm --prefix web ci && npm --prefix web run build
uv sync --locked
uv run --locked python -m api.web_console
```

在干净终端（不设置 `RETAIL_POSTGRES_DSN`）启动后打开 [http://127.0.0.1:8010](http://127.0.0.1:8010)，切换到「录制回放」即可离线播放 `web/replays/` 中全部 13 条脱敏公开轨迹（含最新版 `11-v180-c16-homepod-return` 复合退货闭环、`12-v180-c18-ax55-hybrid-rag` 192 条 5 组件混合检索，以及历史 `v1.2.0` / `P5C` 与脚本演示），**无需 API 密钥，零模型调用**。

### B · 本地实时运行（CNY + PostgreSQL + Multi + Lite）

1. 按 [资产与启动指南](docs/POSTGRES_PRODUCT.md) 将固定 τ² v2.0.0 中文区域文件保存为 `$DATA/retail.json`（`$DATA` 为仓库外绝对路径）。
2. 私密设置 `RETAIL_POSTGRES_PASSWORD`、`RETAIL_POSTGRES_DSN`（默认 `127.0.0.1:55432`）以及模型凭据（参考 [.env.example](.env.example) 的 `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL`、`LLM_MODEL`；**实时对话会产生供应商费用**）。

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

初始化时设置密码，使用 `demo-cn` 登录 [http://127.0.0.1:8000](http://127.0.0.1:8000) 体验消费者界面。

### C · 推荐完整栈（Full + Hybrid RAG / Docker Compose 一键部署）

按 [Full 资源准备指南](docs/GETTING_STARTED.md#准备-full-资源) 准备好 MiniLM 缓存与固定版本的本地 `Qwen3-Embedding-0.6B` / `Qwen3-Reranker-0.6B` 权重后：

- **宿主机启用 Full**：在方案 B 同一环境下启动 `docker compose -f compose.yml up -d redis chromadb`，导出 `RETAIL_RUNTIME_PROFILE=full RETAIL_RETRIEVAL_STRATEGY=relevance` 并运行 `uvicorn api.postgres_web:app`。
- **Docker Compose 容器化部署**：仓库内置三套正式方案——Lite 单实例（`compose.product.yml`, `:8080`）、Full 单实例（`compose.full.yml`, `:8081`，建议 ≥7.5 GiB 内存）与 Lite 双实例负载均衡（`compose.multi.yml`, `:8082`），另有零费用离线验收栈（`:8083`）。详见 [Docker 部署指南](docs/DEPLOYMENT.md)。

---

## 评测与回归

```bash
# 1. 资产无关离线回归（与 GitHub Actions Offline CI 一致，0 费用、无需私有资产）
uv run --locked --offline python -B -m pytest -q -rs \
  tests/test_product_evaluation.py tests/test_retail_metrics.py tests/test_retail_ledger.py \
  tests/test_public_stream.py tests/test_retail_plan.py tests/test_runtime_profiles.py \
  tests/test_qwen_reranker.py tests/test_p5c_replay_redaction.py tests/test_auth_security.py \
  tests/test_security_adversarial.py tests/test_cn_market.py tests/test_cn_retail_20.py \
  tests/test_multi_acceptance_guard.py tests/test_public_release.py \
  tests/test_web_console.py

# 2. CN-Retail-20 冻结基准 0 费用干跑（默认不发任何网络/LLM 请求）
uv run --locked python -m evaluation.cn_retail_20_eval --evidence-dir /tmp/cn20-dryrun

# 3. RR-CN-K2 离线检索消融（0 费用）
uv run --locked python -m evaluation.cn_rag_ablation
```

更多测试入口、隔离实测编排脚本（`evaluation/run_cn_retail_20_docker.py`）及完整验证记录见 [evaluation/README.md](evaluation/README.md) 与 [docs/TESTING.md](docs/TESTING.md)。

---

## 项目结构

```text
api/           FastAPI Web 后端（PostgreSQL 生产入口、共享核心 web_core、认证/会话恢复、回放控制台）
agents/        4 角色多智能体编排、Agent Loop/Hook、LangGraph 工作流、Request Plan、Response Guard
core/          上下文编译、意图识别、按需 Skill 加载与 Web 尝试追踪
mcp_tools/     stdio MCP 服务端/客户端、PostgreSQL/SQLite 事务存储、RR-CN-K2 语料、Hybrid RAG 与 Qwen 适配
memory/        Redis 工作记忆、Chroma 情景记忆与画像校验
monitor/       实时链路事件流、性能监控与 Prometheus 指标
evaluation/    CN-Retail-20 / CN-RAG-72 / CN-RAG-30-ZERO 冻结基准、隔离 Docker 编排、账本与消融报告
knowledge/     CNY 模拟政策（knowledge/cny）
skills/        按政策动作拆分的运行时业务 Skill（SKILL.md）
web/           React + TypeScript 消费者界面与开发者三栏工作台、脱敏回放导出脚本与内置回放
deploy/        双实例离线验收栈与确定性模型夹具
tests/         离线回归、安全对抗、回放脱敏与 PostgreSQL 集成测试
docs/          架构导览、Agent/RAG/安全设计、部署指南与测试证据
```

---

## 范围与限制

- **沙箱边界**：无真实支付、退款回执、物流回调或人工坐席；系统仅掌握本地数据库登记记录，明确拒绝在无外部证据时宣称退款已到账。
- **统计口径**：`CN-Retail-20` 等基准均为小规模受控合成验证，大规模线上统计准确率保持 `NOT_MEASURED`。
- **生产未验证项**：公网部署与 TLS/WAF 加固、Full 模式多实例水平扩展、大规模高并发 QPS 压测（单本地 Qwen Worker 峰值 ~3.85 GiB RSS）均未在当前版本验证，请勿直接暴露至公网生产环境。架构取舍与生产演进路径详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#架构权衡与生产演进路线)。

## 致谢与许可

- 基于 [OrderWeave](https://github.com/zaughterCoding/OrderWeave) 的 LangGraph 工作流、MCP 边界、两阶段写确认与评测基础演进开发；RetailResolve 在此之上扩展了中文消费电子 192 条 `RR-CN-K2` 排障、多角色隔离、退款事实核验、PostgreSQL 多用户会话恢复与 Docker Compose 全栈部署。
- 致谢 [τ²-bench](https://github.com/sierra-research/tau2-bench)、[LangGraph](https://github.com/langchain-ai/langgraph)、[Model Context Protocol](https://modelcontextprotocol.io/)、[Qwen3](https://huggingface.co/Qwen) 与 [ChromaDB](https://www.trychroma.com/)。
- 本项目采用 [MIT](LICENSE) 许可，外部组件与语料遵循各自许可条款，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [knowledge/cny/LICENSE](knowledge/cny/LICENSE)。
