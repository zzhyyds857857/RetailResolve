# RetailResolve 最终真实模型评测准入

冻结产品为 `1ebef2201401fecbcd3c4f25c6f8bd35ccf695ec`，Git Tree 为 `a74c3655de0d8e388d000aceb230ff2af07b9622`。评测使用经人工审核的独立提交和 Tree。入口要求冻结产品为祖先，并逐项校验候选只增加本入口、场景、测试和本文档。历史 `zh_pilot.py` 继续使用原基线和授权范围，历史 C02、C01 的原评分及独立人工复核保持原样。

## 固定场景与通过条件

| 场景 | 配置 | 自动核验与人工核验重点 |
| --- | --- | --- |
| L1 | F0 | 取冻结清单 C02 原四轮，第五轮重复第四轮。两个完整预览先发布，第三轮只撤回 #W1006327。#W7836908 保留原操作 ID、参数和展示资格。第四轮只提交后者，第五轮保持同一笔交易。请求清单停止推动已撤回目标，剩余目标关联实际订单事件。 |
| L2 | F0 | 取冻结清单 C01 原三轮。预览、明确确认、唯一取消、退款登记及最终只读查询与数据库一致。核对候选草稿和公开回复，区分退款已登记、政策时间和到账事实。完整的“尚无到账信息”属于未核实，其他歧义交独立人工核验。 |
| L3 | F2 | 八轮固定路径。Wireless Earbuds 9924732112 蓝牙故障，引用实际检索的 PAIR-01、PAIR-02 并记录用户反馈。条件式退货期间无预览或交易。用户明确选择后，从 Technical 进入 Billing，完成绑定、本人订单核对、已发布预览和一次确认。只允许 #W7728728 的固定耳机单品与原付款方式。 |

公共配置为中文 `multi / langgraph / compiled / on_demand`，Request Plan、Publish Revision 开启，Semantic Routing 与 Thinking 关闭。F0 关闭 Memory、Task Facts、Profile、Knowledge、Support。F2 全开，使用本地固定 Qwen、Hybrid Retrieval、Qwen Reranker、缓存 MiniLM、Redis 6380、HTTP Chroma 8002、SQLite、stdio MCP。L3 启动时验证 Redis、Chroma、46 条知识、两个 Qwen worker 和实际 MiniLM 编码，进入对话前完成资源检查。冻结 F2 的作用域峰值约 6.57 GiB，另有约 560 MiB 峰值 swap。准入留出资源余量，检查至少 6 GiB 可用内存和合计至少 8 GiB 可用内存与空闲 swap，且实际 worker 需启动成功。环境和模型版本由既有冻结工件提供。

## 计费与停止条件

核对模型 `deepseek-flash`、当前服务 DeepSeek-V4.1-Flash-1017 和 Anthropic 兼容地址 `https://api.deepseek.com/anthropic`。人民币每百万 token 的高峰缓存命中、未命中和输出分别为 ¥0.04、¥2、¥8，空闲为 ¥0.02、¥1、¥4。入账读取 `input_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`、`output_tokens`。当前缓存创建字段应为 0。入口沿用账本时段结算，工作日法定假日可能按高峰保守估算。实际供应商账单以供应商为准。[官方人民币价表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) · [官方 Anthropic 兼容说明](https://api-docs.deepseek.com/guides/anthropic_api/)

候选额度为 L1 ¥1.50、L2 ¥1.00、L3 ¥3.50，整个本地批次上限 ¥6.00，每场景最多一次。请求前按序列化 UTF-8 请求大小与格式余量估计未命中输入上界，并按请求的输出上限预留。以高峰价计算，估计未缓存输入 50,000 token、输出上限 5,000 token 的一组请求合计占 ¥0.14。领取场景前，在批次锁内核对之前场景的已结算额、在途额和本场景全额。正式剩余预算按已结算额与当前预留逐请求计算。全阶段每轮限制为 F0 14 次、F2 18 次，业务运行时仍有自己的计数限制。局部增长、分词差异、供应商响应异常及未知计费会影响实付，本地控制没有供应商绝对硬限额的效力。

缺少独立授权、版本或资产校验失败、预留不足、未知发送或返回、多余写入、usage 缺失、模型或 worker 异常均停止当前场景。请求或回执未知时保留预留上界和安全停因，禁止重发。每个场景仅有一个固定槽位，异常退出也保留该槽位。保持同一个私有批次目录，不另建目录复跑。重复确认如产生再次写入的工具提议，入口会在 MCP 转发前拒绝并判定当前场景失败，已提交的业务记录仍原样保留。

## 使用方法

使用无额外文件的 Linux/WSL 独立检出。只读准入命令不读取密钥或发送模型请求。

```bash
python -B -m evaluation.harness.final_live --check-checkout \
  --reviewed-sha "$REVIEWED_SHA" --reviewed-tree "$REVIEWED_TREE"
```

以下是真实执行命令模板，只在独立取得对应场景的明确付费授权，复核当日官方价格及接口后使用。由安全环境注入 `RR_FINAL_DEEPSEEK_KEY`，从密钥管理器注入，避免交互命令、日志及配置文件留存值。以经隔离的公开合成资产运行，禁止远端业务数据源。L3 另设 `RR_FINAL_REDIS_URL` 指向本地受控实例，`CHROMA_EMBEDDING_CACHE` 指向固定 MiniLM 缓存，并传入已校验的 `--qwen-python` 和 `--qwen-models`。固定 Qwen、MiniLM、语料均须预先存在。真实执行环境只需 DeepSeek 指定端点和上面列出的本机依赖。

```bash
python -B -m evaluation.harness.final_live \
  --reviewed-sha "$REVIEWED_SHA" --reviewed-tree "$REVIEWED_TREE" \
  --case L1 --approve-paid "$EXPLICIT_L1_APPROVAL" \
  --price-checked-on "$BEIJING_PRICE_CHECK_DATE" \
  --price-table 'CNY:peak:hit=0.04,miss=2,output=8:offpeak:hit=0.02,miss=1,output=4' \
  --batch "$PRIVATE_BATCH_DIR" --manifest "$FROZEN_MANIFEST" \
  --seed "$PUBLIC_SYNTHETIC_SEED" --policy "$PINNED_POLICY"
```

授权参数必须由本次批准对应 `deepseek-flash:L1:CNY1.50:<评测提交 SHA>`。L2 和 L3 分别需要含 CNY1.00 和 CNY3.50 的独立授权参数及审查，入口每次只执行一个场景。批次目录必须使用当前用户拥有的私有 POSIX 路径，且位于 Git 检出外。API key 从评测进程环境取出后移除，SDK 禁止重试、重定向和环境代理。

## 判定与证据

`AUTO_PASS` 表示预览、明确确认、账本、请求和业务事件的自动审核通过，正式通过仍需要人审。核验者检查脱敏发布回复、原候选及改写草稿的语义，逐场景核对退款预计时间是否引用适用政策、是否把登记说成到账、Support 建议是否有当轮证据、有没有声称邮件送达或真实人工接入。歧义记录为 `NEEDS_REVIEW`。人审结论另外落盘，并保留入口生成的原始状态。

证据目录保存固定输入哈希、每次 SDK 发送与响应的哈希及 usage、脱敏文本、工具元数据、操作事件和账本。SQLite 含本地合成会话和业务记录，仅在私有目录保留。证据清单校验可复用，任何私有证据都排除在提交之外。零费用测试以 SDK MockTransport 验证上述路径，正式供应商计费和真实模型行为等待独立授权。
