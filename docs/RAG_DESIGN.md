# 知识库、Hybrid Retrieval 与 Rerank

## 从语料到可引用证据

中文产品 cn-v1 启用 Full 时使用 [RR-CN-K2](../mcp_tools/model_knowledge.py) 的六个明确型号、共 **192 条** 100% 原创结构化中文排障文档（每款 32 条、单条 216–299 字；完整向后兼容保留全部 66 条 `RRCN.K1.*` 核心证据 ID，新增 126 条 `RRCN.K2.*` 高相似细分专题与同型号干扰项）和通用配对资料。模拟政策 RR-CN-1 单独加载，见[固定数据与来源](POSTGRES_PRODUCT.md#中文展示环境-cn-v1)。冷建 Chroma 向量索引时，[knowledge_base.py](../mcp_tools/knowledge_base.py) 的 `upsert_evidence` 默认按 **48 条分批编码写入**（消除一次性编码全库触达 180 s 超时的风险，复写保持幂等）。检索层已去除故障关键词正则硬剪枝，改为**单型号粗过滤（保留该型号全部 32 条候选）**交由 `BM25 + Qwen3-Embedding-0.6B + 双通道保底 RRF + Qwen3-Reranker-0.6B` 排序；未收录型号、混合型号或缺失型号在粗过滤层确定性返回空集（零跨型号泄漏）；在多轮排障追问中，仅当当前轮未提未收录/多型号且无跨品类冲突、且历史最近含型号用户轮唯一明确时，`resolve_session_model` 允许安全继承活跃型号并将重排锚点组合为 `f"{active_model} {original_query}"`。生产链路在 [hybrid_retrieval.py](../mcp_tools/hybrid_retrieval.py) 对 `top-8` 重排池施加**双通道保底（`Dense Top-5 + BM25 Top-3`）**以防零词面重合口语下 BM25 噪声挤出 Dense 召回，随后由 [qwen_reranker.py](../mcp_tools/qwen_reranker.py)（`float32 + sdpa + batch=8 + 共享 <Instruct>/<Query> 前缀 KV-Cache + 2 标签投影`，支持 `RETAIL_QWEN_THREADS` / `RETAIL_QWEN_DTYPE` / `RETAIL_QWEN_BATCH_SIZE` / `RETAIL_QWEN_PREFIX_KV` 覆盖）执行精排，并对 `model_support` 启用 `RERANK_MAX_CANDIDATES = 8`、`RERANK_MODEL_SUPPORT_MIN_SCORE = 0.50` 超纲拦截底线，且重排打分始终锚定**原始用户提问 `original_query`**（[tool_manager.py](../mcp_tools/tool_manager.py)），防止模型宽泛二次查询绕过超纲拦截。技术资料不能证明订单成交价或退款进度。

下述 46 条统计属于旧 USD 语料。公开 [Knowledge V2](../knowledge/retail_v2/README.md) 包含 46 条中文证据，使用稳定的 `RRV2.*` ID。语料清单记录来源、许可、构建输入和哈希。政策为固定 τ² 零售政策，商品信息从限定种子字段提取，排障步骤有明确适用范围。公开商品目录可提供沙箱中的变体可用性，订单状态与成交金额来自业务工具。

```mermaid
flowchart LR
    Q["查询和商品范围"] --> F["适用性过滤"]
    F --> D["Dense 向量候选"]
    F --> B["BM25 词项候选"]
    D --> H["Hybrid RRF 合并"]
    B --> H
    H --> R["可选 Qwen 重排"]
    R --> E["带证据 ID 的结果"]
    E --> A["适用的建议与引用"]
```

图示为 Hybrid 路径。Dense 使用 Chroma 和配置的向量编码器，BM25 在固定语料内建立倒排索引。Hybrid 用等权 RRF 融合候选。选用 Qwen 重排时，运行时向独立 Python worker 传入查询与候选，记录排序和降级状态。进程内检索编排由 `RetrievalToolManager`（历史兼容别名 `MCPToolManager`）负责，与承载真实业务工具的 stdio MCP 客户端 `RetailMCPClient` 彼此独立。工具返回证据 ID、适用内容及检索信息。 [知识库](../mcp_tools/knowledge_base.py) · [BM25 和融合](../mcp_tools/hybrid_retrieval.py) · [检索编排](../mcp_tools/tool_manager.py)

### 运行边界

- 普通零售 API/CLI 可以启用知识检索。公开推荐语料 ID 是 `retail-knowledge-v2`。启动核验集合 ID 与语料，实验应使用独立集合或存储路径。
- 旧语料路径需要历史固定文件。Web Lite 关闭检索与 Support。Full 的公共 V2 集合经过语料、向量身份和证据 ID 校验后供会话查询，每个会话的 ToolManager 继续独占其预算模型客户端。中文语义分类是另一个可选组件，知识库搜索本身不负责决定业务授权。
- 旧版 USD V2 Support 仅覆盖固定 Wireless Earbuds 蓝牙发现、配对与连接步骤；`cn-v1` Full 另通过受限公开排障（`source="direct_public"`）跟踪 6 型号 30 段摘要的建议与尝试状态。未知或不适用时不编造建议。 [证据过滤](../agents/retail_tools.py) · [Support 状态](../agents/retail_support.py)
- **`direct_public` 与真实 `search_knowledge_base` 边界**：`cn-v1` 首轮完全匹配型号与症状的公开问句可走 `agents/public_pairing.py` 受限流式直出（记为 `source="direct_public"`），不调用 `search_knowledge_base`、BM25、Chroma 或 Qwen Reranker，**不计为 Hybrid RAG 检索**；自然语言排障查询（如 `K4`、`T01–T04`）走真实 `search_knowledge_base`（单型号 32 候选粗过滤 + BM25/Dense RRF + Qwen 重排）。历史 `v1.2.0` 的 `evaluation.cn_retrieval`（12 正例 / 3 负例）对应原 30 条语料；离线 CI 确定性消融入口见 [`evaluation.cn_rag_ablation`](../evaluation/cn_rag_ablation.py)；基于真实本地 `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B`（`--network none` 容器，0 API 费用）的 4 组受控消融入口见 [`evaluation.cn_rag_qwen_ablation`](../evaluation/cn_rag_qwen_ablation.py)，完整报告见 [CN_RAG_ABLATION_RESULTS.md](../evaluation/CN_RAG_ABLATION_RESULTS.md)：

| 真实本地 Qwen 4 组消融（`RR-CN-K2` 192 条，单型号 32 候选，0 API 费用） | 基准 | Recall@1 | Recall@3 | Recall@5 | MRR@5 | NDCG@5 | 跨型号泄漏 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `BM25 only` | `CN-RAG-72` (54 正 + 18 负) | 0.9630 | 0.9815 | 1.0000 | 0.9769 | 0.9709 | 0.0% |
| `Dense only (Qwen3-Embedding-0.6B)` | `CN-RAG-72` | 0.9074 | 1.0000 | 1.0000 | 0.9506 | 0.9605 | 0.0% |
| `Hybrid (BM25 + Dense RRF)` | `CN-RAG-72` | 0.9259 | 1.0000 | 1.0000 | 0.9630 | 0.9704 | 0.0% |
| `Hybrid + Qwen3-Reranker-0.6B (τ=0.50)` | `CN-RAG-72`（同型号超纲拒答 37.5%） | **0.9630** | **1.0000** | **1.0000** | **0.9815** | **0.9826** | 0.0% |
| `BM25 only` | `CN-RAG-30-ZERO` (30 题零重合口语) | 0.3000 | 0.4000 | 0.4667 | 0.3667 | 0.3878 | 0.0% |
| `Dense only (Qwen3-Embedding-0.6B)` | `CN-RAG-30-ZERO` | 0.6667 | 0.9000 | 0.9667 | 0.7911 | 0.8092 | 0.0% |
| `Hybrid (BM25 + Dense 等权 RRF)` | `CN-RAG-30-ZERO` | 0.4000 | 0.6333 | 0.7667 | 0.5372 | 0.5761 | 0.0% |
| `Hybrid + Qwen3-Reranker-0.6B (τ=0.50)` | `CN-RAG-30-ZERO`（`v1.6.0` `top-16`，`τ=0.50` 零衰减） | 0.9000 | 0.9667 | 1.0000 | 0.9344 | 0.9216 | 0.0% |
| `Hybrid (双通道保底 top-8) + Qwen3-Reranker (v1.7.0)` | `CN-RAG-72`（`top-8` 均值 **4.98 s**，超纲拒答 37.5%） | **0.9630** | **1.0000** | **1.0000** | **0.9815** | **0.9855** | 0.0% |
| `Hybrid (双通道保底 top-8) + Qwen3-Reranker (v1.7.0)` | `CN-RAG-30-ZERO`（`top-8` 覆盖 **30/30**，均值 **5.00 s**） | **0.9333** | **0.9667** | **1.0000** | **0.9511** | **0.9303** | 0.0% |
- **Memory 与知识库存储边界**：Lite 不初始化 Redis 或 Chroma；Full 的公开知识使用独立集合（Qwen 1024 维），与私有记忆（Redis 工作记忆 + Chroma 私有情景/画像集合，MiniLM 384 维）严格隔离。
- 2026-12-01 的历史 L3 观察到 Hybrid、重排、证据引用和反馈，保留当时未完成退货闭环的原判。后续 PR #58 的 S12 三次完成八轮排障、反馈、Billing 交接和合法退货申请。证据限于固定语料、启用配置和这组业务场景。 [后续实测](../evaluation/RESULTS.md#pr-58-定向结果与上下文精简) [证据等级](TESTING.md#当前功能与有效证据) · [配置](GETTING_STARTED.md#配置参考)

## P3 Adaptive RAG

Full 的 API、CLI 和 Web 共用 `RETAIL_RETRIEVAL_STRATEGY=adaptive` 配置，默认仍为 `relevance`。服务端使用原始用户请求和适用的 Support Packet 约束商品与角色。明确商品的目录检索范围取自冻结商品 ID，RAG 不用工具参数猜商品。实时业务信息仍由已有身份、归属和业务工具校验。

初次使用等权 Hybrid RRF，最多召回 20 条。允许最多一轮补检、两条补检查询，各取至多五条，整体最多 30 条。补检沿用原过滤条件，保留已有有效候选。重排依据条件数、候选通道排序是否一致及需求数量决定。采用本地 Qwen，最多重排前五条候选。失败时使用有效候选的原排序，记录降级。请求级设置不改共享 Chroma 或模型配置。Adaptive 按需启动本地重排 Worker，管道依靠原 Worker 超时，将故障进程清理后可用新队列重启。已开始的推理线程按 Worker 自身超时完成清理，取消调用不会让另一个会话复用其评分或关闭共享资源。

覆盖状态是规则与词法代理。`complete` 表示未发现代理缺口，`partial` 表示有代理缺口或需要业务工具续答，`insufficient` 表示当前缺少可接受的静态证据。候选排序、代理状态与结论的真实语义支持分别评估。引用守卫核对当前有效结果、来源和适用范围，只在适用的服务端 Support 记录中续用已展示证据。模型草稿有无效引用时，发布安全替代回复，再由原 Response Guard 依据业务事实组装确认预览和回执。 [评测口径](../evaluation/README.md#p3-adaptive-rag)

## P3.1 必要证据与高风险解释

Adaptive 的条件性咨询可转到允许读取通用政策的 Billing。咨询请求不开放写工具，Technical 仍只接触对应的商品和排障资料。已取得的 Support 记录可以提供商品与故障边界，具体订单状态继续由业务工具核实。

必要组依据当前问题、已核实产品和适用范围确定。同一组可以由任一满足该结论的已检索证据覆盖，排障资料不能充当通用退货资格证据。候选选取先保证必要组，再按既有排序补齐。只有整池缺少必需组才使用该组的定向补检，最多两次。全部必要组可核实为 complete，只有部分组可核实为 partial，只有辅助证据为 insufficient，无法从公开资料确定的组为 unknown。词法覆盖保留为诊断。

发布守卫核对引用后，根据实际检索到的公开政策给出退货和取消条件、退款去向与预览要求。不根据引用判断具体订单够不够资格、交易是否成功或银行是否到账。未纳入规则的普通语义错误仍需离线审查。 [H09 根因审计](../evaluation/P31_H09_AUDIT.md)

## P5B 真实检索对照

Adaptive 在冻结 H09 减少 Dense 和 BM25 调用，两组真实对话均未覆盖退货政策的四组必要证据。正式 Full 保留 relevance，Adaptive 继续显式试用。 [P5 消融](../evaluation/P5_RESULTS.md#消融与默认配置)

### P5C 公开政策取证

Full 的 `relevance` 在识别到受保护的通用政策咨询时，由 Billing 在只读工具范围内执行有限的必要组取证，记录为 `bounded_policy_evidence`。显式启用 Adaptive 时仍走 `adaptive`，使用同一公开政策证据边界。两次 relevance 和一次 Adaptive 的 H09 真实政策轮各召回一次，四个必要组均有对应引用，未访问私有订单或执行事务。证据支持通用政策说明，具体订单适用性仍由授权业务工具核实。 [P5C 轨迹与独立复核](../evaluation/P5_RESULTS.md#p5c-真实定向结果)
