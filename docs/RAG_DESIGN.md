# 知识库、Hybrid Retrieval 与 Rerank

## 从语料到可引用证据

公开 [Knowledge V2](../knowledge/retail_v2/README.md) 包含 46 条中文证据，使用稳定的 `RRV2.*` ID。语料清单记录来源、许可、构建输入和哈希。政策为固定 τ² 零售政策，商品信息从限定种子字段提取，排障步骤有明确适用范围。公开商品目录可提供沙箱中的变体可用性，订单状态与成交金额来自业务工具。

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

图示为 Hybrid 路径。Dense 使用 Chroma 和配置的向量编码器，BM25 在固定语料内建立倒排索引。Hybrid 用等权 RRF 融合候选。选用 Qwen 重排时，运行时向独立 Python worker 传入查询与候选，记录排序和降级状态。工具返回证据 ID、适用内容及检索信息。 [知识库](../mcp_tools/knowledge_base.py) · [BM25 和融合](../mcp_tools/hybrid_retrieval.py) · [重排](../mcp_tools/tool_manager.py)

### 运行边界

- 普通零售 API/CLI 可以启用知识检索。公开推荐语料 ID 是 `retail-knowledge-v2`。启动核验集合 ID 与语料，实验应使用独立集合或存储路径。
- 旧语料路径需要历史固定文件。Web Lite 关闭检索与 Support。Full 的公共 V2 集合经过语料、向量身份和证据 ID 校验后供会话查询，每个会话的 ToolManager 继续独占其预算模型客户端。中文语义分类是另一个可选组件，知识库搜索本身不负责决定业务授权。
- 与用户反馈结合的有限 Support 仅覆盖固定 Wireless Earbuds 蓝牙发现、配对与连接步骤。可适用步骤和交接状态由零售支持逻辑管理。未知或不适用时不编造建议。 [证据过滤](../agents/retail_tools.py) · [Support 状态](../agents/retail_support.py)
- 2026-12-01 的历史 L3 观察到 Hybrid、重排、证据引用和反馈，保留当时未完成退货闭环的原判。后续 PR #58 的 S12 三次完成八轮排障、反馈、Billing 交接和合法退货申请。证据限于固定语料、启用配置和这组业务场景。 [后续实测](../evaluation/RESULTS.md#pr-58-定向结果与上下文精简) [证据等级](TESTING.md#当前功能与有效证据) · [配置](GETTING_STARTED.md#配置参考)
