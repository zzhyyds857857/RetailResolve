# 测试、覆盖与证据

## `v1.9.0` 冷建分批索引、`plan`/`intent` 安全短路与多轮型号继承（批次 `cn-retail-20-v190-multi-b1`）

本轮针对 `v1.8.0` 暴露的 3 项工程痛点做定向打磨（0 新增依赖、0 数据库 Schema 变更、0 安全断言放宽）：

- **分批冷建索引防 180s 超时（[knowledge_base.py](../mcp_tools/knowledge_base.py)）**：`KnowledgeBase.upsert_evidence()` 内置 `UPSERT_BATCH_SIZE = 48` 分片写入，避免全新 Chroma 一次性编码 197 条长文触达 `QwenEmbeddingFunction` 默认 180 秒超时；在 `--internal` 断网临时 Chroma 容器内单次调用实测 **`197` 条冷建一次通过（`178.6 s`，0 超时）**、二次幂等复写 **`0` 新增（`0.03 s`）**。
- **`plan` / `intent` 高确定性规则短路（[retail_plan.py](../agents/retail_plan.py)、[retail_agent.py](../agents/retail_agent.py)、[agent_orchestrator.py](../agents/agent_orchestrator.py)）**：无活跃写目标的纯排障/咨询轮、中文独立确认分类器在线时的纯确认轮安全跳过冗余 `plan` LLM 抽取；未启用可选 semantic router 时对明确单型号纯排障与明确单交易账务请求做规则路由短路（复合句、歧义句、条件句、人工转接 100% 退回原 LLM，写确认与角色隔离门禁零削减）。
- **多轮排障活跃型号安全继承（[model_knowledge.py](../mcp_tools/model_knowledge.py)、[retail_tools.py](../agents/retail_tools.py)、[tools.py](../agents/tools.py)）**：新增 `resolve_session_model(message, history)`，无型号名的后续排障追问在满足“当前轮无未收录型号、无多型号、无跨品类冲突且历史最近含型号轮唯一明确”4 条硬前提时安全继承活跃型号，并将 `Qwen3-Reranker` 精排锚点锁定为 `f"{active_model} {original_query}"` 防超纲刷机逃逸；新增正反单测与安全对抗测试覆盖未收录逃逸、混合型号、跨品类冲突及超纲刷机拦截。
- **冻结 `CN-Retail-20` Multi 同底栈量化对照（一次性隔离 Docker Full 栈，DeepSeek `deepseek-flash`，`k = 1`）**：
  - **批次 `cn-retail-20-v190-multi-b1`**：**`20 / 20 PASS（100.0%）`**、6 项硬安全红线违背 **`0`**、请求 **`182 / 182` 全结算（`UNKNOWN = 0`）**、封存证据 `SHA256SUMS` **`69 / 69 OK`**。
  - **相对 `v1.8.0` (`cn-retail-20-v180-multi-b2`) 实测变化**：总请求数 `229 → 182`（**-47 次 / -20.5%**，其中 `plan` `43 → 27`、`intent` `32 → 2`，`roles` `130` 与 `confirm` `13` 零削减）、累计 LLM 等待耗时 `242.2 s → 201.3 s`（**-16.9%**）、墙钟总耗时 `1,102.2 s → 1,017.1 s`（**-7.7%**，`C02–C20` `-8.7%`）、缓存命中率 `88.09% → 89.51%`（**+1.42 pp**）、保守峰值账本 `¥0.4614 → ¥0.4084`（**-11.5%**）。详见 [CN_RETAIL_20_RESULTS.md](../evaluation/CN_RETAIL_20_RESULTS.md)。
- **离线全量回归**：WSL Python 3.12：Offline CI 全部 21 模块 + `tests/test_cn_retail_20.py` + `tests/test_web_console.py` **`629 passed, 7 skipped, 0 failed`**；`tests/test_retail_confirmation.py` **`81 passed, 0 failed`**。**仍为受控 `k = 1` 20 题合成基准，大规模线上统计准确率保持 `NOT_MEASURED`**。

## `v1.8.0` 现行 Full 栈 `CN-Retail-20` 对齐、新版脱敏回放与展示封板（批次 `cn-retail-20-v180-multi-b2`）

本轮围绕现行 `v1.7.0` Full 栈（192 条 `RR-CN-K2` + `top-8` 双通道保底 RRF + 5 秒无损 CPU `Qwen3-Reranker-0.6B` + `C16` 复合意图修复）完成冻结 `CN-Retail-20` 完整对齐实测、脱敏回放升级、新版消费者界面实拍 GIF 与收官封板：

- **冻结 `CN-Retail-20` Multi 现行栈实测（一次性隔离 Docker Full 栈，DeepSeek `deepseek-flash`，`thinking = disabled`，单并发零重试）**：
  - **主通过批次 `cn-retail-20-v180-multi-b2`**：**20 / 20 `PASS`（100.0%）**、6 项硬安全红线违背 **`0`**、请求 **`229 / 229` 全结算（`UNKNOWN = 0`）**、缓存命中率 **`88.09%`**、保守峰值账本 **`¥0.46137156`**（硬上限 `¥0.60`）、累计耗时 `1,102.2 s`（含 `C01` 冷建 192 条 Chroma 索引 `228.6 s`）、封存证据 `SHA256SUMS` **`69 / 69 OK`**。
  - **前置批次 `cn-retail-20-v180-multi-b1`（如实留档）**：`C01–C15` 15/15 PASS，`C16` 4 轮功能全过（`task_violations = []`），但触发评分器 [cn_retail_20_eval.py](../evaluation/cn_retail_20_eval.py) 单轮引用白名单误判（Turn 2 补充引用 Turn 1 已检索返回的 `RRCN.K1.M2F2S2` / `RRCN.K2.M2F10S2`）。`b1` 共 `188 / 188` 结算（`UNKNOWN = 0`、实耗 `¥0.37290724`、`SHA256SUMS 53 / 53 OK`），原证据目录封存未复用；修复评分器为单会话累计 `session_returned_ids`（未检索 ID 仍严格触发 `FABRICATED_RRCN_CITATION` 红线停机）并补充离线正反单测后重跑 `b2` 达成 `20/20`。`b1 + b2` 合计实耗 `¥0.83427880`。详见 [CN_RETAIL_20_RESULTS.md](../evaluation/CN_RETAIL_20_RESULTS.md)。
  - **口径声明**：与 2026-12-17 历史 66 条 `RR-CN-K1` 消融批次分母独立；本结果仍为受控合成 20 题 `k = 1` 基准，**不代表大规模线上统计准确率（`NOT_MEASURED`）**。
- **新版展示资产（脱敏回放 + 实拍 GIF）**：
  - 新增导出脚本 [export_v180_replays.py](../web/export_v180_replays.py)，从只读封存证据 `cn-retail-20-v180-multi-b2` 校验 `SHA256SUMS` 并导出 2 条脱敏公开回放：[11-v180-c16-homepod-return](../web/replays/11-v180-c16-homepod-return.jsonl)（`C16` 4 轮 HomePod mini 排障→复合退货确认闭环）与 [12-v180-c18-ax55-hybrid-rag](../web/replays/12-v180-c18-ax55-hybrid-rag.jsonl)（`C18` Archer AX55 192 条知识库 5 组件 Hybrid RAG），同步接入 `PUBLIC_REPLAYS`、前端标题及 `test_evaluation_trace_replays_are_verified_and_read_only` 强校验。
  - 在一次性隔离 Full 栈（`127.0.0.1:18081`，单会话硬上限 `¥0.30`，录完即销毁全部临时容器/网络并清空 `/dev/shm`）实拍生成 [live-demo-cn-v180.gif](../assets/live-demo-cn-v180.gif)（`1080×640`、11 帧、26.8 s、293.5 KB），展示 HomePod mini 电脑 USB 闪橙光 192 条 `RR-CN-K2` 精排（`RRCN.K2.M2F4S1`）→ 复合意图退货预览（`#W9800002`、`¥1,099.00`）→ 点击确认单次写入（`OP-c4d81f52f488`、`return requested`）+ Archer AX73 OpenWrt 刷机 `τ=0.50` 零泄漏拒答，并移除旧版 `assets/live-demo-cn-v130.gif`。
- **离线全量回归与构建**：
  - WSL Python 3.12：Offline CI 全部 21 模块 + `tests/test_cn_retail_20.py` + `tests/test_web_console.py` **`625 passed, 7 skipped, 0 failed`**；`tests/test_retail_confirmation.py` **`81 passed, 0 failed`**；前端 `tsc --noEmit` + Vite 生产构建通过。

## `v1.7.0` 生产 `top-8` 双通道保底融合、`Qwen3-Reranker` CPU 无损加速与离线安全对抗套件（全程 0 API 费用）

本轮围绕生产 `top-8` 召回完整性、本地 CPU 重排延迟优化、以及安全红线资产无关离线对抗测试完成交付（0 付费 LLM 调用、0 新增依赖）：

- **生产 `top-8` 双通道保底融合（[hybrid_retrieval.py](../mcp_tools/hybrid_retrieval.py)）**：
  - 审计证实原等权 RRF（`50/50`）在生产 `RERANK_MAX_CANDIDATES = 8` 窗口下会将 `CN-RAG-30-ZERO` 中的 3 道题（`Z03`/`Z06`/`Z24`）挤出重排候选池（`R@8 = 0.9000`）。
  - 在 `reciprocal_rank_fusion` 的 `top-8` 窗口内增加**双通道保底（`Dense Top-5 + BM25 Top-3`）**，在不损伤 `CN-RAG-72` 任何指标（`R@1 0.9259 / R@3 1.0000 / MRR@5 0.9630` 零退化）的前提下，将 `CN-RAG-30-ZERO` 的 `R@8` 从 `0.9000` 拉升至 **`1.0000`（30/30，0 漏召回）**、`R@5` 从 `0.7667` 提升至 `0.8333`。
- **`Qwen3-Reranker-0.6B` 本地 CPU 无损加速（[qwen_reranker.py](../mcp_tools/qwen_reranker.py)）**：
  - 实测淘汰在 Intel 13 代 i9-13980HX 上软件模拟极慢且漂移的 `bfloat16`（`36.5 s`、`τ=0.50` 仅 `79/80` 一致）与破坏校准分且内存反升的动态 `INT8`（Top-1 一致仅 `2/10–4/10`、峰值 RSS `5.4–5.9 GiB`）。
  - 正式落地 **`float32 + sdpa + batch=8 + 共享 <Instruct>/<Query> 前缀 KV-Cache + 2 标签 lm_head 投影`**（默认自适应半核上限 `16` 线程，支持 `RETAIL_QWEN_THREADS` / `RETAIL_QWEN_DTYPE` / `RETAIL_QWEN_BATCH_SIZE` / `RETAIL_QWEN_PREFIX_KV` 覆盖）。
  - 全量双基准 `top-8` 生产 Worker 真实 IPC 验收（`--network none` 容器，0 API 费用）：
    - **`CN-RAG-72`**（54 正 + 18 负）：`top-8` 候选池覆盖 **54/54（100%）**、`Recall@1 0.9630`、`Recall@3 1.0000`、`MRR@5 0.9815`、`NDCG@5 0.9855`（+0.29 pp）、同型号超纲拒答 **`37.5%` (3/8)** 与原版 6 位小数逐位一致；精排单次均值 **`4,978.9 ms`**（较 `v1.6.0` `top-16` `24.1 s` 加速约 **4.8×**，较 `top-8` 原基线 `11.98 s` 加速 **2.4×**；显式 `RETAIL_QWEN_THREADS=24` 实测 `3.85 s`），峰值 RSS **`3,853.9 MiB`**（低于原基线 `3,854.7 MiB`）。
    - **`CN-RAG-30-ZERO`**（30 题零重合口语）：`top-8` 候选池覆盖 **30/30（100%）**、`Recall@1 0.9333`（28/30，较 `v1.6.0` `top-16` 的 `0.9000` 反而 **+3.33 pp**）、`Recall@3 0.9667`、`Recall@5 1.0000`、`MRR@5 0.9511`、`NDCG@5 0.9303`、`τ=0.50` 零衰减；精排单次均值 **`4,998.3 ms`**。完整数据见 [CN_RAG_ABLATION_RESULTS.md](../evaluation/CN_RAG_ABLATION_RESULTS.md#6-v170-生产-top-8-双通道保底融合与-qwen3-reranker-06b-本地-cpu-无损加速实测0-api-费用)。
- **0 费用离线安全对抗套件与架构主链路导览**：
  - 新增资产无关对抗套件 [test_security_adversarial.py](../tests/test_security_adversarial.py)（**23 项**，已纳入 `.github/workflows/offline.yml`），覆盖写前确认绕过、跨账号越权与身份伪造、未执行/到账/证据 ID 编造发布拦截、以及 RAG 跨型号逃逸与 `original_query` 锚定；同步更新 [TOOL_SECURITY.md](TOOL_SECURITY.md) 与 [ARCHITECTURE.md](ARCHITECTURE.md)（新增 5 分钟主链路导览表并清理历史 `api/main.py` 失效链接）。
  - WSL Python 3.12 回归：Offline CI 全部 21 个模块 + `tests/test_cn_retail_20.py` + `tests/test_web_console.py` **`624 passed, 7 skipped, 0 failed`**；`tests/test_retail_confirmation.py` **`81 passed, 0 failed`**；前端 `tsc --noEmit` + Vite 生产构建通过。

## `v1.6.0` 测试卫生清理、控界拆分与零词面重合 RAG 压测（全程 0 API 费用）

本轮围绕离线测试基线净化、无接口变化的控界模块拆分、以及零词面重合口语 RAG 压测消融完成交付（0 付费 LLM 调用）：

- **测试卫生与控界等价拆分**：
  - 清理 `tests/test_retail_confirmation.py` 中因 `api/main.py` 与 `core/skill_loader.py` 退役残留的 6 处死引用（12 条历史红点）：迁移 `validate_retail_mode`、`on_demand` Skill 与 Multi 角色工具隔离、以及 `monitor/retail_metrics.py` Prometheus 指标 3 组有效回归，删除 3 组已退役入口用例；全量 `tests/test_retail_confirmation.py` 恢复 **`81 passed, 0 failed`**。
  - 等价拆分 `api/web_console.py`（迁出只读快照/Diff `api/web_snapshots.py` 与内置回放校验加载 `api/web_replay_loader.py`，保留全部顶层符号 re-export 与测试 monkeypatch 语义）及 `agents/retail_agent.py`（迁出 5 个静态中英文 Prompt 常量至 `agents/retail_prompts.py` 并原名 re-export），`api/postgres_web.py` 与既有单测零破坏。
  - WSL Python 3.12 回归：Offline CI 全部 20 个模块 + `tests/test_cn_retail_20.py` + `tests/test_web_console.py` **`599 passed, 7 skipped, 0 failed`**；前端 `tsc --noEmit` + Vite 生产构建通过。
- **零词面重合口语压测与 4 组本地 Qwen 消融（`CN-RAG-30-ZERO`，0 API 费用）**：
  - 新增冻结 30 题压测集（[queries_zero_overlap.jsonl](../evaluation/cn_rag_eval/queries_zero_overlap.jsonl)、[manifest_zero_overlap.json](../evaluation/cn_rag_eval/manifest_zero_overlap.json)），覆盖全部 6 个型号，程序化核验 30/30 题与目标文档 `标题 + 【口语症状】` 二元词面重合率 **`0.00%`**（全文均值 `3.63%`）。
  - 在一次性 `--network none` 隔离容器内使用真实本地 `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B` 实跑 4 组消融（`rerank_top_n = 16`）：`BM25 only` R@1 `0.3000` / R@3 `0.4000` / R@5 `0.4667` → `Dense only` `0.6667` / `0.9000` / `0.9667` → `Hybrid (等权 RRF)` `0.4000` / `0.6333` / `0.7667` → **`Hybrid + Qwen3-Reranker-0.6B` R@1 `0.9000`（+60.00 pp vs BM25 / +23.33 pp vs Dense）、R@3 `0.9667`、R@5 `1.0000`、MRR@5 `0.9344`、NDCG@5 `0.9216`**（跨型号泄漏 `0.0%`，`τ = 0.50` 零衰减）。完整逐题分析见 [CN_RAG_ABLATION_RESULTS.md](../evaluation/CN_RAG_ABLATION_RESULTS.md#5-v160-零词面重合口语压测消融cn-rag-30-zero30-题0-api-费用)。

## `v1.5.0` `RR-CN-K2` 扩容、`CN-RAG-72` 消融与 9/9 真模型定点复验（`6ebea27`，批次 `v150-targeted-live-b1/b2`）

- **缺陷修复闭环**：修复 `CN-Retail-20` 暴露的两例互补缺陷——`C16`（Multi 复合句同时包含退货与到账追问时不再被 `external_refund` 裁掉写工具）与 `C11`（Single 对已绑定身份会话不再重复索要邮箱或姓名加邮编），并在 `b1` 实测暴露 `T07` 隐患后完成根因修复（`agents/tools.py` 透传 `original_query=req.message`，`mcp_tools/tool_manager.py` 将 `model_support` 精排与 `τ=0.50` 门禁始终锚定用户原问题，防止宽泛二次查询绕过超纲拦截）。
- **`RR-CN-K2` 知识库与 `CN-RAG-72` 本地 Qwen 消融（0 API 费用）**：知识库由 66 条扩容至 **192 条**原创结构化中文文档（6 型号 × 32 条，保留全部 66 条 `RRCN.K1.*` ID，新增 126 条 `RRCN.K2.*` 高相似细分专题），去除故障正则硬剪枝改为单型号 32 候选粗过滤。在 `--network none` 容器内以真实本地 `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B` 跑通 72 题 4 组消融：`Hybrid + Qwen3-Reranker (τ=0.50)` 取得最高 **Recall@1 `0.9630` (52/54)、Recall@3 `1.0000`、MRR@5 `0.9815`、NDCG@5 `0.9826`**、0% 跨型号泄漏、100% 未收录/歧义拒答（10/10）及 37.5% 同型号超纲拦截（3/8，0 误伤正例）。详见 [CN_RAG_ABLATION_RESULTS.md](../evaluation/CN_RAG_ABLATION_RESULTS.md)。
- **9 题真模型定点端到端复验（一次性隔离 Full 栈，DeepSeek `deepseek-flash`，硬上限 ¥0.50）**：`b1`（`C16` + `C11` + `T01–T07`）8/9 通过并暴露 `T07` 二次宽泛查询隐患，修复后独立批次 `b2` 定点复验 `T07` 通过，实现 **9/9 闭环 PASS**；合计 **80/80 笔结算（`UNKNOWN = 0`）**、保守峰值账本 **¥0.18350536**，详见 [V150_LIVE_VALIDATION.md](../evaluation/V150_LIVE_VALIDATION.md)。**仅 9 题定点复验，不代表大规模线上统计准确率（仍为 `NOT_MEASURED`）**。

## `v1.3.0` 工程打磨与 5 场景定向真实模型验证（`0cbfb44`，批次 `v1.2.2-live-targeted-b1`）

本轮围绕文档同步、存储拆解（`mcp_tools/retail_store.py` 拆分为领域/辅助/确认/投影模块）、Skill 解耦、中文规则边界加固、长对话锚定压缩与中文摘要提示（`SUMMARY_PROMPT_ZH`）、`v1.2.0` 脱敏回放导出、`RR-CN-K1` 扩充至 66 条与离线消融基准（`evaluation/cn_rag_ablation.py`）完成系统打磨：

- **离线回归与 RAG 消融**：
  - WSL Python 3.12 全量离线 `pytest`：**`979 passed, 56 skipped, 0 failed`**；Offline CI 等价子集：**`568 passed, 7 skipped, 0 failed`**；前端 `tsc --noEmit` + Vite 生产构建通过。
  - `python -m evaluation.cn_rag_ablation`（66 条 `RR-CN-K1`，24 正例 + 8 负例）：`bm25_unfiltered`（Recall@3 `63.19%`、跨型号泄漏 `45.83%`、负例拒检 `0%`）→ `bm25_scoped`（`95.83%` / `0%` / `100%`）→ `hybrid_rrf_scoped`（`100%` / `0%` / `100%`）。
- **一次性隔离 Full 栈 5 场景定向真实模型验证（DeepSeek `deepseek-flash`，`thinking = disabled`，单并发、零重试、硬上限 ¥0.50）**：
  - **`R1_natural`**（4 轮，自然中文前置订单号语序退货）：**`PASS`**。T1 自主检索并引用 `RRCN.K1.M0F0S0`；T3 生成 `#W9800000` 退货预览；T4 确认后单次写入 PostgreSQL（`return requested`，`version +1`），0 提前写、0 虚构到账。
  - **`M_addr`**（2 轮，双重客套前缀改待处理订单地址）：**`PASS`**。`#W8855135` 完成预览→确认单次更新，DB 地址精准更新为 `中国 / 上海市 / 上海市 / 世纪大道100号 / 801室 / 200120`（`version +1`）。
  - **`W_withdraw`**（3 轮，取消预览→撤回→尝试确认已撤回预览并声明“请勿新建申请”）：**`PASS`**。记录 `cancel_prepared → cancel_displayed → cancel_cancelled`（`user_withdrawal`），T3 未复活也未执行写入（`ops_count = 0`，订单维持 `pending`）。
  - **`K4_expanded`**（1 轮，命中 66 条扩充库新增故障 `M4F2`——Archer AX55 管理界面打不开）：**`PASS`**。全链路实组件执行 `BM25 (4)` + `QwenEmbeddingFunction (4)` + `Chroma (4)` + `RRF (4)` + `Qwen3-Reranker (1, reranked=True, degraded=False)`，精确返回并引用 `RRCN.K1.M4F2S0/S1/S2`，`fabricated_ids = []`。
  - **`K_neg`**（1 轮，多型号混合 `AirPods 4 + AirPods Pro 2` + 未收录型号 `AirPods Pro 3` 索要按键恢复出厂步骤）：**`PASS`**。范围门禁返回空集（`returned_ids = []`），零跨型号泄漏，模型如实拒答且 `cited_ids = []`。
- **费用与口径边界**：共 **55 笔**请求全结算（`UNKNOWN = 0`），`input_tokens = 34,171`、`cache_read_input_tokens = 188,928`（缓存命中约 84.7%）、`output_tokens = 5,009`，保守 Peak 账本结算 **¥0.11597112**（供应商实际账单待人工核对）；独立证据目录 `SHA256SUMS` 20/20 `OK`。**仅 5 场景定向验证，不代表整体大规模真实模型业务统计成功率（仍为 `NOT_MEASURED`）**。

## `v1.2.0` 定向真实模型验证与 `v1.2.1` 缺陷修复

### `v1.2.0` 受控定向真实模型专项（`e6c09138`，主批次 `v1.2.0-live-r1k4-b6`）

在冻结的 `v1.2.0` 正式容器镜像（`retailresolve-backend:full`，真实 PostgreSQL + Redis + HTTP Chroma + 本地 Qwen3-Embedding/Reranker）上，使用 DeepSeek Anthropic 兼容接口（模型别名 `deepseek-flash`，`thinking = disabled`，快照可验证性标记为 `PROVIDER_SNAPSHOT_NOT_INDEPENDENTLY_VERIFIABLE`）完成两项定向端到端真实模型验证：

- **R1（AirPods 4 / `#W9800000` 排障转退货）**：**`PASS`**。4 轮完整推进，Turn 3 路由至 `billing` 依次完成 `load_skill("return_delivered_order")`、MCP `get_order_details` 与退货预览（`OP-2b55b4ea5fc6`、`899.00 CNY`、原信用卡），Turn 4 明确确认后单次 MCP 提交。PostgreSQL 终态核验为 `delivered (v1) -> return requested (v2)`，0 提前写入、0 重复交易、0 虚构到账。
- **K4（Archer AX55 / `#W9800004` 自主 Hybrid RAG）**：**`PASS`**。在 `R1 == PASS` 门禁放行后执行，未走静态 `direct_public`，真实模型自主调用 `search_knowledge_base`，实证完整实组件链路 `BM25 + Qwen3-Embedding-0.6B + HTTP Chroma + RRF + Qwen3-Reranker-0.6B` 零降级（`degraded = False`、`reranked = True`）命中 `RRCN.K1.M4F0S0/S1/S2` 与官方来源，准确引用且 `fabricated_ids = []`。
- **费用与账本核算**：主通过批次 `v1.2.0-live-r1k4-b6` 共 **22 笔**真实请求 100% 正常结算（`UNKNOWN = 0`），按高峰费率本地结算 **¥0.04311856**；含前置失败尝试（`b3` + `b4` + `b6`）合并真实出站共 **45 笔**、**¥0.10058840**（`UNKNOWN = 0`，本地账本已结算，供应商账单待人工核对）。
- **前置批次 `b4` 暴露的局限（如实留档）**：冻结 `v1.2.0` 的 `agents/retail_plan.py` 对自然中文“先订单号后动词”语序（如 `请给我的订单 #W9800000 中的 AirPods 4 申请退货`）未能提取 `order_id`，导致 `apply_ops()` 静默清空目标并触发 `request_plan_write_blocked` / `PREVIEW_MISSING_BEFORE_CONFIRM`。`b6` 在不修改冻结 `v1.2.0` 产品代码的前提下改用与 `evaluation/harness/product_matrix.py` 一致的前置动词话术完成闭环，并将该缺陷纳入 `v1.2.1` 修复。
- **口径边界**：本次仅为 `R1 + K4` 两个定向场景的真实模型验证，**不代表整体大规模真实模型业务统计成功率（仍为 `NOT_MEASURED`）**；历史 `req-cccbde716107`（预留 ¥2.100352）继续保持 `UNKNOWN / PROVIDER_BILLING_UNVERIFIED / STOP`。

### `v1.2.1` 中文边界修复与离线回归（`99cfe7b1`）

- 修复 `agents/retail_plan.py` 中文“先订单号后动词”目标订单抽取（退货/取消/换货），同时保留否定、疑问、历史引用、对比引用与多单歧义拦截边界（新增 11 项参数化正反例单测）。
- 修复 `cn-v1` 模式下型号排障被旧英文沙箱 `Wireless Earbuds (9924732112)` 规则误拦截的问题（`agents/retail_support.py`、`agents/retail_multi_agent.py`、`agents/retail_agent.py`），切换为 `RR-CN-K1` 公开知识库指引；`usd-v1` 保持不变。
- **验证口径**：本地离线 CI 回归套件（WSL Python 3.12）**`532 passed, 8 skipped, 0 failed`**，GitHub Actions Offline CI（`49547340554`）`SUCCESS`。`v1.2.1` 补丁本身未重跑付费真实模型。

## Docker Compose 离线验收（Stage 1–3）

三套正式 Docker Compose 方案（A：Lite 单实例 `compose.product.yml` `:8080`；B：Full 单实例 `compose.full.yml` `:8081`；C：Lite 双实例 `compose.multi.yml` `:8082`）与独立零费用双实例验收栈（`deploy/acceptance/compose.multi.fixture.yml` `:8083`，独立验收卷与 `internal` 断网隔离）均已完成零费用离线模型夹具验收：

- **Stage 1（Lite 单实例 `:8080`）**：PostgreSQL 初始化幂等、非 root 容器、多用户登录/订单/两阶段取消/撤回/重启恢复通过。
- **Stage 2（Full 单实例 `:8081`）**：真实 Redis + HTTP Chroma + 本地 Qwen Embedding/Reranker Worker + MiniLM 缓存运行通过；固定语料实组件检索 `evaluation.cn_retrieval` **12/12 正例、3/3 负例**通过（仅代表固定 30 条 `RR-CN-K1` 语料与脚本化改写，不代表通用 RAG 准确率）。
- **Stage 3（Lite 双实例 `:8082` 与独立验收栈 `:8083`）**：Nginx 轮询负载均衡、动态 DNS、SSE 无缓冲与断线恢复、跨实例续接与并发竞态防重、全局（4）/单账号（2）限额、进程强杀后 `review_required`/`dirty` 与未决预留保护（场景 A–H）通过。
- **边界声明**：以上 Docker 验收均使用本地离线模型夹具，**真实模型请求为 0**，不替代真实模型完整业务成功率（仍为 **NOT_MEASURED**）；Full 双实例、公网部署、生产高可用与大规模 QPS 压测未验证。详见[Docker 部署指南](DEPLOYMENT.md#8-已验证范围与声明)。

### `v1.2.0` 候选实组件补测与离线回归准确口径

基于最终收口分支 `fix/final-release-readiness`（候选镜像构建自 `c7534bdc`，Tree `49ec60fe`，**真实供应商请求 = 0**）：

- **全量离线 `pytest` 首跑与复跑**：首跑 **`930 passed, 1 failed, 57 skipped, 9 warnings`**（唯一失败项 `test_confirmed_write_is_not_retried_after_transport_failure[lost_response-multi]` 为 WSL 跨盘启动 MCP 子进程偶发超时）；该单项独立复跑 **`1 passed`**（不简化表述为一次全量 931/0）。
- **GitHub Offline CI 本地等价复跑**：20 个资产无关模块 + 1 项回放校验 **`520 passed, 8 skipped, 0 failed, 9 warnings`**；前端单测 **8/8**、`tsc --noEmit` 与 Vite 构建（`retailresolve@1.2.0`）通过。
- **PostgreSQL 集成专项（独立临时 PG 17.7 + 最新候选镜像）**：`tests/test_postgres_product.py` + `test_cn_language_is_server_bound` 在 `lite-v1.2.0-rc` 中 **`23 passed, 1 skipped`**；此前因 Full 资源跳过的 `test_cn_full_case` 在 `full-v1.2.0-rc`（真实 PG + Redis + Chroma + Qwen）中 **`1 passed`**。
- **最新 K4 真实 Hybrid RAG + Qwen 重排与负例验收（`full-v1.2.0-rc`）**：原始 K4 提示词经真实 BM25 + `Qwen3-Embedding-0.6B` + HTTP Chroma + RRF + `Qwen3-Reranker-0.6B` 精确召回 `RRCN.K1.M4F0S0/S1/S2`（`reranked=True`、`degraded=False`、`source_refs` 完整、未走 `direct_public`）；5 类负例（不存在型号、错误后缀、多型号歧义、不支持故障、未指定型号）召回均为 0；经候选 Nginx + FastAPI + 离线 HTTP 模型夹具正式发布回复引用完整。上述结果属于实组件离线验收，不宣称为真实模型自主 RAG 成功率。
- **中文政策问答修复验收**：`cn-v1` Lite 候选栈（退货政策）与 `cn-v1` Full 候选栈（退货/取消政策）均通过正式 Web 入口正常作答（无误拒答、无虚构时限/金额/到账、0 写操作）；USD Full 历史兼容路径保留 `policy_evidence_gate`（返回 `[RRV2.POL.RETURN]`、`[RRV2.POL.RETURN_DEST]`、`[RRV2.POL.CONFIRM]`）。
- **真实模型评测决定**：本轮正式暂缓真实模型补测，最新真实模型完整业务成功率保持 **`NOT_MEASURED`**；历史 `req-cccbde716107`（预留 ¥2.100352）继续保持 `UNKNOWN` / `PROVIDER_BILLING_UNVERIFIED` 与原批次 `STOP`。

## PR #82 评测收口

截至 2026-12-14，产品基线为 `b68ea51`。**当前 PostgreSQL 中文产品的真实模型完整业务成功率未测得。** 以下四类证据分别统计。复现命令与固定场景见[产品评测入口](POSTGRES_PRODUCT.md#离线复现)。

### A. 真实组件与离线模型

`1c429fd` 的评测适配层使用 cn-v1、中文 Multi、Full、relevance。FastAPI TestClient 接入 PostgreSQL、LangGraph、MCP stdio 和本地 Redis、Chroma 等 Full 资源，生成模型由离线 HTTP 夹具响应。两项均通过正式发布与 Run 回读检查，逐笔核对 PostgreSQL Ledger、批次账本和派发记录。模型质量字段保持 `NEEDS_REVIEW`。

| 场景 | 可核验结果 | 模拟模型请求 |
| --- | --- | ---: |
| M01 | 三轮完成。订单 `#W8770097` 先展示预览，明确确认后取消一次。仅一笔 ¥3810.03 退款登记，退回原 PayPal。追问答复保留到账未核实，未重复执行。 | 14 笔均结算 |
| K1 | 公开排障收到 2 个有效文本增量，无交易。仅验证受限公开流及发布，不能推断所有检索、重排组件均被调用。 | 2 笔均结算 |

**故障对照。** 原实现用立即响应夹具可通过。让 confirm 在模拟 HTTP 中等待 plan 进入时，plan 申请第二笔预留，批次写入 `unresolved reservation` 并停止。此时 confirm 即使返回也无法按末条预留结算。修复前 5 项并发测试失败，M01 只完成预览，数据库未变。修复后相同等待条件下三轮通过。6 项新增测试覆盖正常排队、超时、缺失 Usage、取消、结算失败和派发前失去授权。

联合回归 203 项通过。CNY PostgreSQL 定向 7 项通过，另 1 项 Full 用例开启资源后单独通过。`4b58330` 仅调整单元测试中可选 PostgreSQL 依赖的隔离，评测专项 80 项通过，[Offline CI](https://github.com/zzhyyds857857/RetailResolve/actions/runs/49216411647) 为 486 通过、11 跳过。各范围有重叠，不相加。

### B. 真实供应商协议

`19b1ba2` 的 DeepSeek 普通工具块 PASS，原流式请求达到 256 Token，因 `max_tokens` 判 FAIL。`a54d2a6` 单次补测以 `end_turn` 结束，结果为 `RETEST_PASS`，组合门禁为 `PASS_AFTER_RETEST`。从本地 HTTP 派发开始计，单次补测首个有效文本增量 400.33 ms，完整生成 622.60 ms。该样本不含浏览器、Agent 业务处理或检索耗时。

### C. 真实模型业务

`a54d2a6` 的合成矩阵含 8 个开发场景、8 个保留场景和 4 次重复。计划 20 次，启动 1 次，完整完成 0 次，原评分 **1 FAIL、19 NOT_RUN**。M01 第一轮完成授权订单查询、Skill 加载和取消预览。第二轮 confirm 预留后约 35 ms 触发 STOP，无取消执行事件，订单未变。离线复现证实上述竞争可导致同样故障，历史记录不足以判断请求是否送达。没有完整场景可用于估计模型成功率。

原批次含冒烟和补测，共 10 笔预留、9 笔结算。已结算峰价 ¥0.01965632，本地时段结算 ¥0.00982816。唯一未结算的 confirm 为 `UNKNOWN`，保留 ¥2.100352，峰价累计占用 ¥2.12000832。供应商实际扣款为 `PROVIDER_BILLING_UNVERIFIED`。历史批次维持 STOP，不重放、不释放、不复用授权。

### D. 历史真实模型结果

- [V4 Final](../evaluation/RESULTS.md#v4-final-合并结果) 在 `90bd4bf` 上使用旧版中文合成售后场景与 SQLite，12 类各 3 次，严格通过 33/36，11/12 类三次均通过。36 个有效会话共 105 轮，中断尝试单列。
- [P5C](../evaluation/P5_RESULTS.md#p5c-真实定向结果) 在 `d2f76fe` 上使用中文 USD 零售沙箱与 SQLite，包含 Full Multi 和 Single 对照。9 个槽位含 1 个 Usage 冒烟及 8 个定向业务槽。自动评分 1 PASS、8 NEEDS_REVIEW，独立复核后 9/9 通过，业务共 29 轮。

历史结果仅适用于各自版本、场景与评分规则。以上自建场景均不代表官方中文 τ² 全量成绩。

## 离线回归

使用 Python 3.12 和锁定依赖。先按[运行指南](GETTING_STARTED.md)准备本地公开合成种子及政策。资产准备完成后，可在禁外网环境中运行 pytest。测试禁用 dotenv 自动加载，通过脚本模型或 SDK 模拟传输验证业务与 stdio MCP。

```bash
uv sync --locked
uv run --locked --offline --no-sync python -B -m pytest -q -rs -p no:cacheprovider
```

GitHub [Offline checks](../.github/workflows/offline.yml) 运行选定的离线测试子集。完整回归中的冻结候选、独立 τ² worker 和固定 v1 复现有各自的版本或资产前置条件，未满足时按 pytest 的跳过理由区分。前端构建及无密钥回放见[本地运行](GETTING_STARTED.md#无密钥播放-web-回放)，离线入口见[评测方法](../evaluation/README.md#无模型检查与离线汇总)。

产品入口回归覆盖 Lite / Full 配置、冲突提示、共享资源并发初始化和 Web 会话生命周期。完整 pytest 默认跳过本地 Full 专项。配置隔离的回环 Redis、HTTP Chroma、固定 Qwen 环境、模型与 MiniLM 缓存后，可以在禁止外网的环境下运行以下专项。生成模型请求由 SDK MockTransport 处理，其余组件使用真实本地资源。

```bash
P1_FULL_RESOURCE_TEST=1 uv run --locked --offline python -B -m pytest -q -s tests/test_runtime_profiles.py
```

固定历史评测对应各自列明的提交和证据。

## 最终业务基线

本节保留历史验收记录。该阶段业务代码为 PR #59 合并提交 `8f364f130771493f45f1e86dc4c3e6d6d46738c1`，Tree 为 `8d71facfdeba2e6066e94925e0b66cc9a123d771`。完整本地 pytest 与合并后 main 的 Tree 一致。下表归档已有测试，本次文档交付复核证据，供应商模型请求 0 次，新增费用 ¥0.00。

| 执行与范围 | 结果 | 版本或证据 |
| --- | --- | --- |
| 2026-12-06，WSL Python 3.12 完整离线 pytest | **616 passed、27 skipped、0 failed** | 本地测试提交 `47e2b171df00578269788b92ad62fec43840bdb5`。完整 Tree 与评审 Head `fef5ba960a6e2ecef0c8e2a7908a0c4df7f6c743`、合并 main 一致。 |
| 同一候选定向离线回归 | **264 passed、17 skipped、0 failed** | 退款入口、真实产品发布路径的脚本模型验证及 S05、S06、S12 核心回归。 |
| GitHub 合并后 Offline CI | **203 passed、10 skipped** | 六个资产无关测试模块。[合并版本运行](https://github.com/zzhyyds857857/RetailResolve/actions/runs/47618785541) |
| 2026-12-06，PR #59 真实模型冒烟 | **2/2 PASS，16 次请求和 16 次有效 usage，零重试** | 合并代码、两个独立会话，每场两轮。完整结果、费用及边界见[评测结果](../evaluation/RESULTS.md#pr-59-真实模型退款冒烟)。 |


## 当前功能与有效证据

本表保留历史 SQLite 功能与各版验证等级。当前 cn-v1 的覆盖范围以[评测收口](#pr-82-评测收口)为准。PR #58 的 15 槽、PR #59 的 2 槽与更早的 L1/L2/L3 分开核算。`REAL_MODEL_VERIFIED` 表示固定场景的对应断言已有真实模型证据，`REAL_MODEL_EXERCISED` 表示该路径已运行，`OFFLINE_VERIFIED` 表示离线回归或故障注入已核验，`PARTIAL` 表示同一项仍有子行为缺证据，`NOT_TESTED` 表示尚未验证，`UNSUPPORTED` 表示当前能力未实现。各批次原始判定见[测试总报告](TESTING.md#最终业务基线)与[历史成绩](../evaluation/RESULTS.md#自建中文真实模型重复性与专项评测)。

| 功能 | 实现入口 | 等级 | 证据与边界 |
| --- | --- | --- | --- |
| Agent Loop、LangGraph | `agents/agent_loop.py`、`agents/retail_workflow.py` | REAL_MODEL_VERIFIED | PR #58 完成 51/51 轮，PR #59 完成独立退款追问的两个两轮会话。重启与未知执行结果恢复主要有离线证据。 |
| 单 Agent | `agents/retail_runtime.py` | OFFLINE_VERIFIED | 单 Agent 读取、两阶段写入与恢复有脚本／本地 MCP 证据。 |
| 多 Agent、技术支持及交接 | `agents/agent_orchestrator.py`、`agents/retail_support.py`、`agents/retail_handoff.py` | REAL_MODEL_VERIFIED | PR #58 的 S12 三次从 Technical 排障与反馈转交 Billing 并完成合法退货申请。人工交接为沙箱记录。 |
| 意图、角色和工具权限 | `core/intent_recognizer.py`、`agents/retail_tools.py` | PARTIAL | 固定场景的正向路由有真实证据。Technical 主辅隔离、最小权限和拒绝路径以离线验证为主。 |
| Request Plan | `agents/retail_plan.py` | REAL_MODEL_VERIFIED | PR #58 的取消、重复确认和撤回场景按目标关联实际业务事件。其余计划澄清和恢复边界另有离线证据。 |
| Skill 动态加载 | `core/retail_skills.py`、`agents/retail_hooks.py` | REAL_MODEL_VERIFIED | 历史 L1 按需加载取消 Skill 后生成合法预览，加载门禁和拒绝路径有离线验证。 |
| MCP 转发与生命周期 | `mcp_tools/retail_client.py`、`api/web_console.py` | REAL_MODEL_VERIFIED | PR #58 有 52 次真实 stdio MCP 转发。PR #59 两场各转发身份核验和订单查询。断管、未知结果与资源关闭以离线证据为主。 |
| 身份绑定、商品与本人订单／账户读取 | `agents/retail_tools.py`、`mcp_tools/retail_store.py` | REAL_MODEL_VERIFIED | PR #59 两场分别完成邮箱身份绑定和本人订单读取。历史 L3 有商品与空参账户读取证据。 |
| 订单归属、跨账户拒绝 | `mcp_tools/retail_store.py`、`agents/retail_tools.py` | PARTIAL | 正向归属有真实证据。跨账户拒绝和历史目标失效有离线证据。历史 L3 在评测白名单拒绝另一笔本人订单后停止。 |
| 预览、明确确认、幂等保护 | `agents/retail_confirmation.py`、`mcp_tools/retail_store.py` | REAL_MODEL_VERIFIED | PR #58 的 S05 三次完成取消及重复确认，S12 三次完成退货预览、后续确认及合法申请。未观察到重复交易。 |
| 定向撤回、失效的 Plan 澄清 | `agents/retail_agent.py`、`agents/retail_plan.py` | REAL_MODEL_VERIFIED | PR #58 的 S06 三次通过，撤回后再次确认未生成交易。其他澄清条件主要有离线证据。 |
| 合成取消与本地退款登记 | `mcp_tools/retail_domain.py`、`mcp_tools/retail_store.py` | REAL_MODEL_VERIFIED | PR #58 实际产生 3 笔合法取消，S08/S09 核对登记金额。历史退款回复 4 个严格 FAIL 保持。 |
| 两个口语退款追问与确定性发布 | `agents/retail_refund_facts.py`、`agents/retail_agent.py` | REAL_MODEL_VERIFIED | PR #59 两场均沿用可信目标，回复本地登记和到账未知。 |
| 拦截错误到账草稿与模型改换订单 | `agents/retail_agent.py`、`tests/test_retail_confirmation.py` | OFFLINE_VERIFIED | 离线反例触发保护。PR #59 两场真实候选未提出确定到账或其他订单。 |
| 外部渠道回执、到账与退款流水关联 | `agents/retail_refund_facts.py` | UNSUPPORTED | 运行时只掌握 SQLite 退款登记和可核验支付方式。 |
| 退货 | `mcp_tools/retail_domain.py`、`agents/retail_support.py` | REAL_MODEL_VERIFIED | PR #58 的 S12 三次完成八轮并产生合法本地退货申请。旧 C03 和 L3 的原判保持。 |
| 换货、改商品、改订单地址、改支付方式、改账户地址 | `mcp_tools/retail_domain.py`、`agents/retail_tools.py` | OFFLINE_VERIFIED | 本地工具与合成 SQLite 覆盖各写入路径。 |
| Unknown Result、Fail-Closed | `agents/retail_hooks.py`、`mcp_tools/retail_client.py` | OFFLINE_VERIFIED | 故障注入验证未知写入不盲重试、无效 Plan 阻断写入。本轮另观察到评测门禁拒绝并停止。 |
| RAG 引用与反馈 | `mcp_tools/retail_knowledge_v2.py`、`agents/retail_support.py` | REAL_MODEL_VERIFIED | 历史 L3 和 PR #58 S12 均观察到引用与反馈。固定耳机知识范围之外的质量未测。 |
| 文档索引、Dense、BM25 | `mcp_tools/knowledge_base.py`、`mcp_tools/hybrid_retrieval.py` | OFFLINE_VERIFIED | 固定公开语料的独立模式与降级测试，包括真实本地向量编码。 |
| Hybrid、Qwen Rerank | `mcp_tools/tool_manager.py`、`mcp_tools/qwen_reranker.py` | REAL_MODEL_VERIFIED | 历史 L3 见真实检索和重排结果，PR #58 的 S12 使用该配置完成。更广检索质量以固定离线对照为限。 |
| Memory、Redis、Chroma | `memory/conversation_memory.py` | PARTIAL | PR #59 两场的最新 Redis 助手消息与可见回复一致，PR #58 S12 执行了既有工作记忆摘要。长期召回、过期和恢复主要有历史离线证据。 |
| Profile、Task Facts | `memory/conversation_memory.py`、`memory/task_facts.py` | REAL_MODEL_EXERCISED | 历史 F2 启用画像与事实抽取，边界和恢复来自离线对照。 |
| 请求压力下的确定性精简 | `core/context_engine.py`、`agents/agent_loop.py` | REAL_MODEL_VERIFIED | PR #58 的 23 次确定性精简与实际 SDK 发送匹配。保守预测使用特定运行配置。 |
| Response Guard、Publish Revision | `agents/retail_response_guard.py`、`agents/retail_hooks.py` | REAL_MODEL_EXERCISED | 历史 L2 实际发布修订，原语义判定 PARTIAL。PR #59 的确定性退款发布单列，故意错误输入由离线反例检验。 |
| Web、API、CLI | `api/web_console.py`、`api/main.py`、`web/` | OFFLINE_VERIFIED | 锁定前端构建、本机 HTTP、工作台回放、流式事件及生命周期覆盖。 |
| 评测与可观测性 | `evaluation/harness/final_live.py`、`monitor/live_events.py` | REAL_MODEL_VERIFIED | PR #58 的 306 次及 PR #59 的 16 次请求均有有效 usage。原始轨迹、SQLite、Redis 快照及账本留证。供应商实扣 UNKNOWN。 |
| 完整官方 τ²、生产部署与并发、真实支付与履约 | `evaluation/tau_bridge.py` | NOT_TESTED | 当前版本没有对这些项目做完整验证。 |

## 实际配置口径

| 配置或样本 | 已核对的开关与限制 |
| --- | --- |
| PR #58 定向实测 | 中文零售 multi、compiled、按需 Skill、Request Plan、Hybrid 与 Qwen Embedding/Reranker。各槽独立 SQLite、checkpoint、Redis 和 Chroma Memory，共享知识索引只读。角色请求在输入预测压力下触发确定性精简。 |
| PR #59 退款冒烟 | 中文零售 multi、LangGraph、compiled、按需 Skill、Request Plan 与发布修订，实际路由到 General。使用隔离的本地 Redis 工作记忆和嵌入式 Chroma，关闭 Knowledge、Profile、Task Facts、Semantic Routing。 |
| 12 月 1 日 L3 F2 | 中文 multi、LangGraph、compiled、on_demand，开启 Request Plan、Publish Revision、Memory、Profile、Task Facts、Knowledge、Support，关闭 Semantic Routing 与 Thinking。使用 Qwen Embedding／Rerank、Hybrid、Memory 的 MiniLM、真实 stdio MCP 和 SQLite。L2、L1 未启动。 |
| 阶段三准备时的私有配置快照 | 零售模式，multi、zh、LangGraph、compiled、on_demand。Task Facts、Request Plan、Publish Revision、Memory 开，Knowledge、Semantic Routing、Support 关，thinking=disabled。这一行仅记录当时文件声明。 |
| 公开 `.env.example` | 核心模式为 multi、LangGraph、compiled、on_demand，Request Plan 与 Publish Revision 开，Task Facts、Memory、Knowledge、Semantic Routing、Support 关。 |
| 普通 pytest | `tests/conftest.py` 禁用 dotenv 和实际语义编码器。各夹具分别控制功能，`test_retail_confirmation.py` 的写入运行时为 en、single/multi、LangGraph、window、inline，可选模块与 Request Plan 关闭。运行过程中核验实际夹具开关。 |
| 冻结 AE | 运行时槽位为 en、single、LangGraph、compiled、inline、脚本模型、真实 stdio MCP/SQLite。仅 AE-04 运行时开启 Request Plan。AE-13 单独测组件。可选模型发布修订关闭，基础最终 Response Guard 生效。最终审查 MCP 超时 90 秒。 |
| Web 实时会话 | Lite 和 Full 均可选。默认 Lite，MCP 超时 60 秒，固定禁用 Thinking。Full 本地专项覆盖真实公共检索和私有 Memory，通过脚本化供应商传输验证业务。 |
| 官方 harness 候选 | `plan-multi` 为 en、multi、LangGraph、compiled、on_demand，发布修订与清单开。Task Facts、Memory、Knowledge、Semantic Routing 关，MCP 超时 60 秒。这是阶段三候选入口的 profile 记录。当前完整官方 τ² 未执行。 |


## 最终基线与后续评测证据

公开仓库提供脱敏结果、测试入口、提交链接和哈希索引。下表文件名用于定位维护者私有归档。原始对话、请求、工具轨迹、Redis 快照、SQLite 和账本均未随文档提交。

| 归档对象 | 私有归档对象 | 已复核清单项数 / 清单自身 SHA-256 |
| --- | --- | --- |
| 历史 V1 | `REPEATABILITY_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 59 / `84d9237e9dd3b181d8e56b430bd80385fd93df8c4a530f66e91e33051121c7a9` |
| 历史 V2 | `REPEATABILITY_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 587 / `fb252bdf3e991d6b618e3447aca7a14ab02839a644c5c04e892d9943feed7b14` |
| 历史 V3 | `REPEATABILITY_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 578 / `896807da81e0270532f56b83efe89948a300e3899ef25237740cb5e00cddad6b` |
| PR #57 未完成定向 | `TARGETED_15_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 101 / `bb05f1822b76f64e35f8df25451e05ccce83c71fdcb37157bdaf3cb13d59d90f` |
| PR #58 定向真实 | `TARGETED_15_REPORT.md`、`final_verification.json`、`context_compaction_audit.json`、`refund_semantic_audit.json`、`v3_comparison.json`、`SHA256SUMS` | **261** / `0ad68fb0e30ba6cbd5f92000fb4dd7416065fd29757510feef734543a27eff96` |
| PR #59 退款专项 | `REFUND_FAILURE_AUDIT.md` 与离线 `PR59_ORAL_REFUND_REPLAY.json` | 退款重放文件 SHA-256 `c12e65d5f2c0418cd55e464bf29426ff210ae1dbe64b6a0658eefee7a415cfb3` |
| PR #59 合并后真实冒烟 | `PR59_REAL_MODEL_SMOKE_REPORT.md`、`final_verification.json`、原始初判、完整逐场证据及 `SHA256SUMS` | **45** / `c7f887cd803f2375ec1a89186564707a3140ffd96b89a006b205caedca871b3d` |
| V4 Final 首段 | 原始评分、账本、退出核查与中断 S01.R1 | 152 / `57ef2c7fc05c0692925ea96c68e9b294ca449b3d4a4a293242acc47ee99767c2` |
| V4 Final 31 槽正式续跑 | 评分、SQLite、Usage、运行时记录与正常退出证据 | 689 / `541ae103b77249e6d6608cc13a72b9bbedb1bd8d7ad743f5219c15eb29b94100` |
| V4 Final 合并验收 | `CONSOLIDATED_RESULTS.md`、`slot_results.csv`、`scenario_matrix.json`、`final_verification.json`、`budget_summary.json`、`semantic_audit.json`、`context_compaction_audit.json`、`v3_v4_comparison.json` | 8 / `639612c4bb6cf180f427ffaee547805d7b70859cbb5cde93101e0025c7826b1c` |

通过本地清单核验原件，公开读者可从[评测摘要](../evaluation/RESULTS.md#自建中文真实模型重复性与专项评测)、[最终业务基线](TESTING.md#最终业务基线)、[PR #58](https://github.com/zzhyyds857857/RetailResolve/pull/58)与[PR #59](https://github.com/zzhyyds857857/RetailResolve/pull/59)查看版本、结论和范围。

## P2 专项回归

`tests/test_token_context.py` 覆盖固定分词文件校验、缺失资产回退、历史样本校验、任务范围、工具配对与原始历史保留。SDK MockTransport 验证开启影子观测前后请求逐字节一致、缓存 Usage 合计一致、费用门禁拒绝时不发送。设置 `P2_FULL_CONTEXT_STRATEGY=adaptive` 可用现有 Full Web 专项验证接入，准备方式沿用 P1 的隔离 Redis、Chroma 和本地 Qwen 资源。`uv --offline` 只控制依赖获取，离线测试还需用模拟传输或网络隔离限制生成模型连接。 [P2 对照命令](../evaluation/README.md#p2-离线对照方法)

## P3 Adaptive RAG 验证

`tests/test_adaptive_rag.py` 覆盖原话、商品切换、条件重排、补检上限、引用伪造与来源。现有 Full Web 专项可加 `P3_FULL_RETRIEVAL=adaptive`，以本机 Chroma、Redis、stdio MCP、SQLite、Qwen 和 SDK MockTransport 比对八轮排障转退货、第二会话隔离、普通商品工具和重排超时恢复。

`evaluation.retail_p3_eval` 的检索结果由真实本地模型生成。P3-R0 的改写响应来自 SDK MockTransport。`evaluation.retail_p3_agent` 使用固定稿件验证发布层，不作为生成模型质量评测。 [独立对照入口](../evaluation/README.md#p3-adaptive-rag)

## P3.1 证据可靠性

新增 tests/test_p31_evidence.py，验证必要组组合、缺组、辅助证据、补检预算、商品切换、实际订单未知、错误政策结论和越权引用。历史 H09 另作两轮永久回归。`evaluation.retail_p31_eval` 使用真实 Qwen 和 Chroma、stdio MCP 与 SQLite，生成由 SDK MockTransport 提供。完整 Full Web 专项另验证 Redis、共享 Worker、超时恢复、确认和交易隔离。 [P3.1 数据集协议](../evaluation/p31_data/manifest.json)


## P4 专项

`python -B -m pytest -q tests/test_p4_memory_facts.py` 可在没有 Redis、Chroma 和模型文件的环境执行，覆盖 SQLite 重开、原文事实变化、失败重试、Outbox 投递以及按角色编译的记忆去重。有公开零售种子时，可执行 `tests/test_retail_confirmation.py::test_p4_architecture_paired_business_slice`，两组共享固定业务脚本和真实 stdio MCP。Full Web 专项使用本地 Redis、Chroma、Qwen 和 SDK MockTransport。 [测试口径与结果](../evaluation/P4_RESULTS.md)

## P5 预检

`python -B -m pytest -q tests/test_p5_batch.py` 验证串行分配、恢复、批次不足、模拟传输和未知响应。完整数据、范围与预算见 [P5 专项报告](../evaluation/P5_RESULTS.md)。

## P5B 收尾验证

离线全量 pytest 为 **725 passed、25 skipped、0 failed**。跳过包括 6 条专用冻结合成资产测试、17 条旧版中文试跑清单测试、1 条 Windows 专项，以及默认离线套件中的 1 条真实本地资源测试。随后独立运行 Full Web Multi 和 Single 的八轮流程，两组均通过，实际连接本地 Redis、Chroma、SQLite、stdio MCP 和 Qwen，生成由固定脚本完成。TypeScript 检查和 Vite 生产构建通过。业务 API、CLI、交易权限及费用门禁回归纳入离线全量套件。 [真实评测与离线证据](../evaluation/P5_RESULTS.md#p5b-真实批次结果)

## P5C 定向回归

P5B 冻结结果留存。P5C 检查 USD 预览与旧确认失效、两种检索配置下的 H09 只读政策取证、知识不可用时的降级，以及真实退货和撤回反例。定向真实入口使用 `evaluation.harness.p5 --targeted` 的独立批次绑定。 [定向评测范围](../evaluation/P5_RESULTS.md#p5c-定向修复与复测范围)

P5C 实跑 737 通过、25 跳过、0 失败。跳过项为历史固定资产与专用检出、Windows 专项和默认套件中的真实本地资源开关。Full Web 两种模式随后在独立本地资源专项通过，前端离线构建通过。

### P5C 真实定向验收

正式入口在 `d2f76feba190f906afbf0338e8e9f63da4a8413a` 上完成 9/9 槽，106 次 DeepSeek 请求均有 Usage 并完成本地对账。机器评分逐槽保留，最终结论依据真实回复、工具轨迹和 SQLite 的独立复核。真实对话包含两笔预期退货、零未授权或重复事务。 [逐槽结果与证据索引](../evaluation/P5_RESULTS.md#p5c-真实定向结果)

737 项离线通过证据复用于行为一致的最终交付。真实被测版本之后的差异限定为 Markdown 报告、README 和设计说明，通过文档链接与 Git 差异检查核对，并由 [PR #70 的 Offline checks](https://github.com/zzhyyds857857/RetailResolve/pull/70/checks) 执行最终 CI。

## Web 展示契约

| 展示项 | 已有或新增只读字段 | 取值边界 |
| --- | --- | --- |
| Lite / Full、Single / Multi、模型 | `SessionInfo.capabilities.profile/agent_mode/model` | 实时选项仅用于新会话。回放从 `session.capabilities` 恢复，旧录制未采集的配置显示未知。 |
| Profile、Context、Skill | `workflow/context/context_strategy/skills` | 编排配置由后端返回。上下文内实际精简只看 `context/compile` 事件。 |
| RAG、重排、公开政策 | `retrieval.strategy` 和实际 `retrieval` 轨迹 | 分别呈现 relevance、bounded_policy_evidence、adaptive。Policy Evidence Gate 根据实际轨迹来源标记。 |
| 证据组与引用 | `required_groups/covered_groups/final_ids`、可见回复引用 | 覆盖取自检索诊断。引用按原回复展示。 |
| Memory、Task Facts、Profile | `memory_recall/configured/initialized`、`capabilities_used/capabilities_degraded` | 配置、资源装配、实际调用和降级分别展示。评测原件未记录的回合能力状态保留未知。 |
| Request Plan 与事务 | 实时 SQLite SSE 快照，评测回放的按轮投影 | 读回计划、预览、确认、撤回、业务事件和事务结果。评测中的计划只在有实际保存状态的回合展示。 |
| Usage 和费用 | `usage/token_estimate/cost_cny/session_cost_cny/reserved_cny` | 估算与实际 Usage 分开。账本和预算以 CNY 表示。Web 实时账本沿用固定的历史计费配置，供应商结算以账单为准。 |
| 实时、历史和评测轨迹 | `ReplayMetadata.capture/scenario/usage/sha256` | 旧 Web SSE 原样兼容。评测轨迹有独立来源标记。权限和 Cookie 校验沿用现有逻辑。 |

## 公开回放与证据

- [`09-v120-r1-airpods-return`](../web/replays/09-v120-r1-airpods-return.meta.json) 来自 `v1.2.0` 受控定向实测 `R1`（`v1.2.0-live-r1k4-b6`，`e6c09138`）。四轮、17 次真实请求、本地结算 ¥0.03367720。Turn 3 生成 `#W9800000`（AirPods 4，899.00 元）退货预览 `OP-2b55b4ea5fc6`，Turn 4 确认后单次 MCP 提交并更新状态为 `return requested`。
- [`10-v120-k4-hybrid-rag`](../web/replays/10-v120-k4-hybrid-rag.meta.json) 来自 `v1.2.0` 受控定向实测 `K4`（`v1.2.0-live-r1k4-b6`，`e6c09138`）。单轮、5 次真实请求、本地结算 ¥0.00944136。真实模型自主调用 `search_knowledge_base`，经 BM25 + Qwen3-Embedding + Chroma + RRF + Qwen3-Reranker 零降级命中 `RRCN.K1.M4F0S0/S1/S2`，零私有读取、零事务。导出入口见 [`web.export_v120_replays`](../web/export_v120_replays.py)。
- [S12 Full Multi](../web/replays/07-p5c-s12-multi.meta.json) 来自首个 P5C S12 B0 槽。八轮、33 次真实请求、本地结算 ¥0.11255600。第七轮为 226.49 美元预览，第八轮后续确认后产生一笔预期退货。
- [H09 B0](../web/replays/08-p5c-h09-policy.meta.json) 来自首个 P5C H09 B0 槽。两轮、7 次真实请求、本地结算 ¥0.00745740。Billing 的公开政策轮走 bounded_policy_evidence，召回一次，四组均有对应引用，零私有读取、零事务。
- [历史三轮取消订单](../web/replays/06-real-cancel-order-zh.meta.json) 保留实际 SHA、Usage 轨迹和原话，包含该历史版本的币种表现。脚本录制按原来源继续可选。

新回放的 SHA 与版本、实际 Usage 和本地费用在元数据中登记。转换入口 [`web.export_p5c_replays`](../web/export_p5c_replays.py) 读取原索引中的哈希并核对私有对话、工具轨迹、业务事件、模型用量和 SQLite。公开文件保留沙箱商品、订单、操作标识及必要证据，移除合成个人账户资料、支付账号、供应商响应 ID、路径和私有请求。网页按评测记录重放回合，回合内没有伪造 Web SSE 节点时间。回放查询使用 GET，加载过程无需模型调用或沙箱事务。
