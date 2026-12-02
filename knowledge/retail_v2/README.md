# RetailResolve Knowledge V2

V2 是独立的公开中文零售语料，corpus ID 为 `retail-knowledge-v2`，版本为 `2.0.0`。manifest 绑定 46 段语料、稳定的 `RRV2.*` 证据 ID、条目来源、构建输入、内容哈希和适用许可。原冻结的 29 段、6 段 Support 和第二批合成检索夹具继续使用各自的版本及证据记录。

## 来源与业务核对

| 来源 | 语料范围 | 位置 |
| --- | --- | --- |
| τ² 固定零售政策 | 订单状态、身份核实、取消、改单、退换货、付款与确认 | 每段的 `source_refs` 记录上游章节和标题起始行。 |
| τ² 固定商品种子 | 从 16 个白名单商品提取 ID、名称和规格字段名 | 每段记录具体的 `products` 路径。商品价格、可用性与订单状态由 MCP 查询。 |
| 项目 FAQ 与耳机沙箱资料 | 可由当前业务代码复核的中文问答，以及 Wireless Earbuds（9924732112）蓝牙发现、配对和连接排障 | FAQ 挂接对应政策与实现。耳机资料的来源是项目自编沙箱，范围限定为 PAIR-01 至 PAIR-03。 |

τ² 资产固定在 `fc0055dc4e0a316c3f83133267fbd6faaa770992`，保留 Sierra Research 的 MIT 许可原文。项目自编条目按本仓库 MIT 许可证提供。构建只读取 `policy.md`、`db.json` 和上游 `LICENSE`。从种子提取商品字段时仅访问 `products`。 [固定上游目录](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992/data/tau2/domains/retail) · [上游许可原文](TAU2-LICENSE.txt) · [项目许可](../../LICENSE) · [来源及 SHA-256](manifest.json)

适用业务边界核对自 RetailStore 的订单状态校验与两阶段提交、`retail_domain.apply_write`、stdio MCP 的零售工具定义、对应动作 Skill 和当前发布规则。规格变更后的状态与严格 pending 校验需要一起阅读。退货收款至本人已有礼品卡与礼品卡付款余额规则也分别解释。关于邮件、仓库收货和外部退款到账，词条说明当前沙箱可以核实哪些记录。 [动作实现](../../mcp_tools/retail_domain.py) · [会话与订单校验](../../mcp_tools/retail_store.py) · [MCP 工具定义](../../agents/retail_tools.py)

## 构建与复建检查

在仓库根目录执行。已有公共资产可从该目录读取。需要首次准备时，可用项目现有的 `evaluation.prepare_assets` 获取锁定的 τ² 公共资产。

```bash
python -m evaluation.build_retail_knowledge_v2 --assets data/retail-assets --check
```

修改经人工审核的 `entries.json` 后，使用同一命令去掉 `--check` 生成语料、manifest 和许可证副本。发布新语料时应更新版本与对应评测清单，保持原评测版本可复现。

## 选择 V2

在中文零售 CLI/API 的实验环境中设置以下开关。Web 实时会话使用固定轻量配置，关闭 Knowledge 与 Support。先按项目说明准备真实 HTTP Chroma 和项目兼容的 MiniLM 缓存。

```dotenv
RETAIL_ENABLE_KNOWLEDGE=true
RETAIL_KNOWLEDGE_CORPUS=retail-knowledge-v2
RETAIL_EMBEDDING_MODEL=minilm
RETAIL_RERANKER_MODEL=llm
RETAIL_RETRIEVAL_MODE=hybrid
RETAIL_RETRIEVAL_STRATEGY=relevance
RETAIL_SEMANTIC_ROUTING=false
RETAIL_SUPPORT_ENABLED=false
```

启动读取公开的 V2 manifest，验证语料和证据 ID。Chroma 集合按语料哈希、编码器身份和 `RETAIL_COLLECTION` 命名空间隔离。Technical 的 V2 知识检索只返回公开商品和符合用户原话适用范围的耳机排障。耳机排障要求原话包含目录名称 Wireless Earbuds 或商品 ID 9924732112，并明确提到蓝牙发现、配对或连接问题。该角色的私有上下文和业务工具权限仍由原有机制控制。

## 检索与 Agent 复现

评测 `retail-knowledge-v2-zh-v1` 包含 15 条开发查询、35 条独立保留查询。保留测试集在本次候选锁定后执行，用例和标签的 SHA-256 见评测清单。Recall@5 和前 20 候选 MRR 使用有答案用例，无答案与超范围问题统计实际候选和证据充分性。下列命令在 WSL 中使用真实 HTTP Chroma 与 MiniLM，优先使用每次运行专属的命名空间。输出路径需尚未存在。 [查询与相关性标注](eval) · [评测清单](eval/manifest.json)

```bash
export CHROMA_EMBEDDING_CACHE=/path/to/prevalidated/chroma_cache
python -m evaluation.retail_knowledge_v2_eval --split dev \
  --namespace v2-dev-unique --candidate "$(git rev-parse HEAD)" --out /tmp/v2-dev.json
python -m evaluation.retail_knowledge_v2_eval --split holdout \
  --namespace v2-holdout-unique --candidate "$(git rev-parse HEAD)" --out /tmp/v2-holdout.json
python -m evaluation.retail_knowledge_v2_agent --assets data/retail-assets \
  --namespace v2-agent-unique --candidate "$(git rev-parse HEAD)" --out /tmp/v2-agent
```

检索基线记录重排前的实际候选。Agent 验收使用实际 SDK 的 MockTransport、真实 HTTP Chroma、stdio MCP 与独立 SQLite，按固定脚本提供路由、改写、重排和角色响应。验收结果只说明被执行的流程行为。保留集数据随项目公开供复跑，后续选型用新的独立保留集衡量泛化。
