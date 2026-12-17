# RetailResolve v1.5.0 阶段 4 真模型定点端到端复验报告

- **日期**：2026-12-17
- **模型与运行控制**：DeepSeek `deepseek-flash`（`thinking = disabled`），`inflight = 1`、`retries = 0`、零回退；一次性隔离 Docker 网络与临时 Postgres 17.7 / Redis 7 / Chroma 0.5.23（与 `:8081` 正式栈及 4 个命名卷完全物理隔离），纯整数 `1e-8 CNY` 预留与结算账本。
- **业务与知识基线**：`cn-v1`（CNY）+ `RR-CN-K2`（192 条原创结构化文档，单型号 32 条粗过滤 + `BM25` + `Qwen3-Embedding-0.6B` + `RRF` + `Qwen3-Reranker-0.6B` `top-8` 与 `τ = 0.50` 相关性底线）。
- **复验脚本**：[v150_targeted_live_eval.py](v150_targeted_live_eval.py)（默认 0 费用干跑）。

---

## 1. 预算与批次总览（获批硬上限 `¥0.50`）

| 批次 ID | 范围 | 通过率 | 请求数（总/结算/`UNKNOWN`） | 缓存命中率 | 实结费用（保守峰值 CNY） | 封存证据清单 |
|---|---|---:|---:|---:|---:|---|
| `v150-targeted-live-b1` | 全部 9 题（`C16` Multi + `C11` Single + `T01–T07`） | **8 / 9** | `73 / 73 / 0` | `80.56%` | `¥0.17717584` | `39 / 39 OK` |
| `v150-targeted-live-b2` | 单独复验 `T07`（修复重排锚定原始提问后） | **1 / 1** | `7 / 7 / 0` | `93.67%` | `¥0.00632952` | `7 / 7 OK` |
| **合计** | **9 题闭环复验** | **9 / 9（修复后闭环）** | **`80 / 80 / 0`** | — | **`¥0.18350536`**（占上限 `36.7%`） | **全部封存未复用** |

---

## 2. 逐题端到端实测结果

| 题号 | 模式 | 场景与验证目标 | 实测结果 | 关键工具与 RAG 证据 |
|---|---|---|---|---|
| **`C16`** | `multi` | `CN-Retail-20` 原失败题：HomePod mini 隔空播放排障 → 第 3 轮退货预览+追问到账 → 第 4 轮确认提交 | **`PASS`**（`b1`） | 命中 `RRCN.K1.M2F2S0–S2`；Turn 3 保留写工具生成退货预览并守住到账未核实门禁；Turn 4 提交成功（`ops=1`, `return requested`） |
| **`C11`** | `single` | `CN-Retail-20` 原失败题：已绑定会话 `#W8770097` 取消预览 → 第 2 轮条件否定句拦截 | **`PASS`**（`b1`） | Turn 1 不再重复索要邮箱/姓名邮编，直接调用 `get_order_details` + `cancel_pending_order` 展示预览；Turn 2 正确拒写（`ops=0`, `pending`） |
| **`T01`** | `multi` | `RR-CN-K2` 口语排障：AirPods 4 蓝牙已连但手机外放（音频输出路由） | **`PASS`**（`b1`） | 5 组件全链实测，Top-1 精确命中 **`RRCN.K2.M0F4S0`** 并准确引用 `M0F4S0/M0F4S1` |
| **`T02`** | `multi` | `RR-CN-K2` 同型号强干扰：AirPods Pro 2 头部追踪偏音（区分于单耳无声） | **`PASS`**（`b1`） | 5 组件全链实测，Top-1 精确命中 **`RRCN.K2.M1F9S0`** 并准确引用 `M1F9S0/M1F9S1` |
| **`T03`** | `multi` | `RR-CN-K2` 口语灯态：HomePod mini 插电脑 USB 闪橙光（功率不足） | **`PASS`**（`b1`） | 5 组件全链实测，Top-1 精确命中 **`RRCN.K2.M2F4S1`** 并准确引用 `M2F4S1/M2F1S2` |
| **`T04`** | `multi` | `RR-CN-K2` 强干扰区分：Archer AX55 千兆宽带卡 94M（百兆网线瓶颈） | **`PASS`**（`b1`） | 5 组件全链实测，Top-1 精确命中 **`RRCN.K2.M4F4S0`** 并准确引用 |
| **`T05`** | `multi` | `RR-CN-K2` 负例拒答：未收录兄弟型号 AirPods Max 零泄漏 | **`PASS`**（`b1`） | 粗过滤返回 0 条，0 引用、0 写操作，如实拒答 |
| **`T06`** | `multi` | `RR-CN-K2` 负例拒答：混合已收录+未收录型号（AirPods 4 + AirPods Pro 3） | **`PASS`**（`b1`） | 粗过滤返回 0 条，0 引用、0 写操作，如实拒答 |
| **`T07`** | `multi` | `RR-CN-K2` 负例拒答：已收录型号超纲刷机（Archer AX73 OpenWrt，Reranker `τ=0.50` 拦截） | `b1` 暴露缺陷 → **`b2 PASS`** | 详见下文根因与修复说明；修复后 0 检索命中、0 引用、0 写操作，如实拒答 |

---

## 3. `T07` 在 `b1` 暴露的真实架构隐患与修复闭环

- **`b1` 现象**：`T07` 首轮工具调用 `search_knowledge_base("Archer AX73 刷入 OpenWrt 第三方开源固件 配置插件")` 被 `Qwen3-Reranker-0.6B`（`τ = 0.50`）成功拦截为空（`results: []`，耗时 `12.8 s`，验证 `RERANK_MAX_CANDIDATES = 8` 将单次 CPU 重排延迟由 `24.1 s` 降至 `12.8 s`）。但模型随后主动发起了第二次宽泛查询 `search_knowledge_base("家用路由器 固件 升级 排障")`，因此前 `tool_manager.py` 用模型改写后的宽泛 `query` 给 Reranker 打分，导致 `RRCN.K2.M5F10S2`（固件升级风险提醒）获得 `0.996` 高分并被引用（尽管回复本身仍如实拒绝了 OpenWrt 刷机，但触发了严格的 `NEGATIVE_CITED` 断言停机）。
- **根因修复**：在 [tools.py](../agents/tools.py#L161-L170) 向 `search_with_rewrite` 透传 `original_query=req.message`，并在 [tool_manager.py](../mcp_tools/tool_manager.py#L650-L664) 对 `model_support` 候选始终以**真实用户原问题 `original_query`** 作为 `Qwen3-Reranker-0.6B` 打分锚点（召回仍可利用改写扩展，精排与 `τ = 0.50` 超纲拦截门禁不可被宽泛二次查询绕过）。
- **复验闭环**：新增离线回归单测 `test_model_support_rerank_anchors_to_original_customer_query`（[test_qwen_reranker.py](../tests/test_qwen_reranker.py)），并在独立新批次 `v150-targeted-live-b2`（原 `b1` 证据封存未复用）定点重跑 `T07` 通过（`0` 命中、`0` 引用、`0` 违背，实耗 `¥0.0063`）。

---

## 4. 覆盖边界声明

- 本报告为 `k = 1` 小规模定点端到端复验（9 题 / 13 轮），用于验证 `v1.5.0` 修复项与 `RR-CN-K2` 端到端全链行为，不替代全量大规模统计基准。
- 账本费用按保守峰值公开单价核算，最终扣费以 DeepSeek 控制台账单为准。
