# 知识库、Hybrid Retrieval 与 Rerank

## 从语料到可引用证据

中文产品 cn-v1 启用 Full 时使用 [RR-CN-K2](../mcp_tools/model_knowledge.py) 的六个明确型号、共 **192 条** 100% 原创结构化中文排障文档（每款 32 条、单条 216–299 字；完整向后兼容保留全部 66 条 `RRCN.K1.*` 核心证据 ID，新增 126 条 `RRCN.K2.*` 高相似细分专题与同型号干扰项）和通用配对资料。模拟政策 RR-CN-1 单独加载，见[固定数据与来源](POSTGRES_PRODUCT.md#中文展示环境-cn-v1)。冷建 Chroma 向量索引时，[knowledge_base.py](../mcp_tools/knowledge_base.py) 的 `upsert_evidence` 默认按 **48 条分批编码写入**（消除一次性编码全库触达 180 s 超时的风险，复写保持幂等）。检索层已去除故障关键词正则硬剪枝，改为**单型号粗过滤（保留该型号全部 32 条候选）**交由 `BM25 + Qwen3-Embedding-0.6B + 双通道保底 RRF + Qwen3-Reranker-0.6B` 排序；未收录型号、混合型号或缺失型号在粗过滤层确定性返回空集（零跨型号泄漏）；在多轮排障追问中，仅当当前轮未提未收录/多型号且无跨品类冲突、且历史最近含型号用户轮唯一明确时，`resolve_session_model` 允许安全继承活跃型号并将重排锚点组合为 `f"{active_model} {original_query}"`。生产链路在 [hybrid_retrieval.py](../mcp_tools/hybrid_retrieval.py) 对 `top-8` 重排池施加**双通道保底（`Dense Top-5 + BM25 Top-3`）**以防零词面重合口语下 BM25 噪声挤出 Dense 召回，随后由 [qwen_reranker.py](../mcp_tools/qwen_reranker.py)（`float32 + sdpa + batch=8 + 共享 <Instruct>/<Query> 前缀 KV-Cache + 2 标签投影`，支持 `RETAIL_QWEN_THREADS` / `RETAIL_QWEN_DTYPE` / `RETAIL_QWEN_BATCH_SIZE` / `RETAIL_QWEN_PREFIX_KV` 覆盖）执行精排，并对 `model_support` 启用 `RERANK_MAX_CANDIDATES = 8`、`RERANK_MODEL_SUPPORT_MIN_SCORE = 0.50` 超纲拦截底线，且重排打分始终锚定**原始用户提问 `original_query`**（[tool_manager.py](../mcp_tools/tool_manager.py)），防止模型宽泛二次查询绕过超纲拦截。技术资料不能证明订单成交价或退款进度。

> **历史语料归档**：旧版 USD V2（46 条 `RRV2.*`）语料及相关实验模块已于 `v2.0.0` 从主分支剥离，完整存档保留于 Git Tag `v1.9.0-pre-prune`。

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

图示为 Hybrid 路径。Dense 使用 Chroma 和配置的向量编码器，BM25 在固定语料内建立倒排索引。Hybrid 用等权 RRF 结合 `top-8` 双通道保底融合候选。选用 Qwen 重排时，运行时向独立 Python worker 传入查询与候选，记录排序和降级状态。进程内检索编排由 `RetrievalToolManager`（历史兼容别名 `MCPToolManager`）负责，与承载真实业务工具的 stdio MCP 客户端 `RetailMCPClient` 彼此独立。工具返回证据 ID、适用内容及检索信息。 [知识库](../mcp_tools/knowledge_base.py) · [BM25 和融合](../mcp_tools/hybrid_retrieval.py) · [检索编排](../mcp_tools/tool_manager.py)

### 运行边界

- Web Lite 关闭检索与 Memory；Full 的公开知识使用独立集合（`RR-CN-K2` 192 条，Qwen 1024 维），经语料、向量身份和证据 ID 校验后供会话复用，与私有记忆（Redis 工作记忆 + Chroma 私有情景/画像集合，MiniLM 384 维）严格隔离。每个会话的 ToolManager 继续独占其预算模型客户端，知识库搜索本身不负责决定业务授权。
- **单型号过滤与多轮继承边界**：`cn-v1` Full 覆盖 `RR-CN-K2` 6 个消费电子型号 × 32 条 = 192 条排障文档，经 [model_knowledge.py](../mcp_tools/model_knowledge.py) 与 [retail_tools.py](../agents/retail_tools.py) 执行单型号粗过滤与安全活跃型号继承，未知或不适用时不编造建议。
- **`direct_public` 与真实 `search_knowledge_base` 边界**：`cn-v1` 首轮完全匹配型号与症状的公开问句可走 `agents/public_pairing.py` 受限流式直出（记为 `source="direct_public"`），不调用 `search_knowledge_base`、BM25、Chroma 或 Qwen Reranker，**不计为 Hybrid RAG 检索**；自然语言排障查询（如 `K4`、`C15–C19`）走真实 `search_knowledge_base`（单型号 32 候选粗过滤 + BM25/Dense 保底 RRF + Qwen 重排）。历史 `v1.2.0` 的 `evaluation.cn_retrieval`（12 正例 / 3 负例）对应原 30 条语料；离线 CI 确定性消融入口见 [`evaluation.cn_rag_ablation`](../evaluation/cn_rag_ablation.py)；基于真实本地 `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B`（`--network none` 容器，0 API 费用）的 4 组受控消融入口见 [`evaluation.cn_rag_qwen_ablation`](../evaluation/cn_rag_qwen_ablation.py)，完整报告见 [CN_RAG_ABLATION_RESULTS.md](../evaluation/CN_RAG_ABLATION_RESULTS.md)：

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

- **证据边界与历史实验归档**：早期的 `P3 Adaptive RAG`、`P3.1` 必要证据组、`P5B/P5C` 与 `PR #58` USD 阶段实测脚本和报告已于 `v2.0.0` 从主线剥离，正式 Full 统一采用 `RETAIL_RETRIEVAL_STRATEGY=relevance` 路径；完整历史设计与消融记录保留于 Git Tag `v1.9.0-pre-prune`。更多验证口径见 [TESTING.md](TESTING.md) 与 [GETTING_STARTED.md](GETTING_STARTED.md)。
