# 中文零售语义分类 V1

项目自编数据依据现有六类零售意图合同、公开 τ² retail 政策与仓库 Skill。文本全为合成场景，不包含私有用户数据。场景及组内不同表达见 `scenarios.txt`，状态专项见 `safety.txt`。标签使用当前用户表达的行为与事实区别，政策咨询归 `query`，已发生的记录归 `order_status`，明确申请办理归 `refund`。训练、校准和保留集按场景整组拆分，分别包含 180、60、90 条。另有 30 条安全边界。 [意图合同](../../core/intent_recognizer.py) · [公开政策来源](../../knowledge/retail_v2/README.md)

```bash
python -B -m evaluation.build_semantic_routing --check
python -B -m evaluation.retail_semantic_experiment train \
  --qwen-python /path/to/qwen/bin/python \
  --model-dir /path/to/models/qwen3-embedding-0.6b --out /tmp/retail-semantic-train
python -B -m evaluation.retail_semantic_experiment test \
  --qwen-python /path/to/qwen/bin/python \
  --model-dir /path/to/models/qwen3-embedding-0.6b --artifact /tmp/retail-semantic-train \
  --out /tmp/retail-semantic-holdout
```

推理进程使用项目固定 Qwen Embedding 快照和锁定依赖。复现时保持 CPU 和浮点配置，主进程以单线程 BLAS 运行线性数值求解。训练仅读取训练和校准集，复用 `retail-intent-message-v2` 文档编码。对偶形式的岭回归在固定种子下拟合 1024 维向量和六类输出。每组取实际训练向量的余弦中心样本做参考。工件记录训练向量对应的样本 ID、数据哈希、求解参数和依赖版本。

阈值先在固定校准集选择。网格只考虑 4 个既有快路径标签，要求至少接受 12 条、覆盖至少 2 类，且接受样本零错。在这些组合中先最大化接受条数，同数选择更严格的阈值。独立评测要求保留集至少接受 12 条、接受样本零错，且应回退的安全专项不被本地接受。规则场景在 Agent 入口核对。线性分数和近邻相似度仅用于选择性接受。

公开工件遵守校准门槛。门槛未达到时 `accepted_labels` 留空，任何输入均走原识别器或更早的规则。诊断验收只在隔离运行时内临时使用校准对照阈值，允许观察实际本地阶段及各拒绝分支。诊断接受结果不计入正式工件的验收。

## V1 固定工件的验收结果

校准集在零误接收的条件下最多接受 4/60 条，低于预设 12 条门槛。发布工件的接受列表为空。独立的 90 条保留集上线性头 Accuracy 为 81.11%，Macro-F1 为 80.41%。正式工件的本地接受为 0/90，Accepted Accuracy 与选择性错误率没有分母。30 条专项也全部保持回退。政策咨询被预测成人工转接是主要错误之一。

工件内的线性分数和参考向量相似度用于打分与拒绝。六类训练与测试数据都是项目自编合成样本。可通过 `artifact/manifest.json` 核对版本、固定编码器、数据、参考向量与模型文件 SHA-256。实际 Agent 路由、缓存和业务安全应由单独的离线验收复现。 [Agent 验收入口](../retail_semantic_agent.py) · [前序检索归档](../RESULTS.md#knowledge-v2-与-qwen-本地检索归档)

真实依赖的开关对照每组 26 轮，各产生 24 次意图阶段 SDK 模拟请求、1 次直接规则处理、1 次缓存命中。本轮正式工件没有减少意图调用。单独的诊断探针验证真实本地接收、分数、Margin、参考相似度和业务状态冲突的回退。Technical 主角色使用实际路由，辅助角色由验收脚本指定，并在真实 SDK 请求中检查工具与上下文。模型生成始终使用 MockTransport。
