# RetailResolve 最终真实模型评测准入

> 下文是历史准入协议。2026-12-01 收尾批次复用同一套固定场景与评分，采用一次整批授权，额度和实测状态见 [最终收尾报告](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/TEST_REPORT.md#最终收尾与真实结果)。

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

以下付费命令保留供阅读首次评测协议。历史入口仅用于归档、离线回放和历史结果复现。恢复活动使用本文末尾的独立对账、D0 和补充批次入口。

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

## PR #46 之后的补充评测

首次 L1 结果保持为 **FAIL / provider_timeout_or_unknown_response**。原始执行提交为 0c35abf4480440192f810d71c4143fdddd55b3cf，Tree 为 bdde1937264215da8b118c6d5640282be167a3c0，PR #46 合并到 762465e3c6f8175f1740bdabcde32a1b87ebad98。首轮 L1 已占用原槽位。本地在失败时按 ¥0.010034 上界入账，供应商实扣未知，原始 accounting_complete=false。L2 与 L3 在该批次没有启动。历史 C02 原始评分继续保留。

恢复候选以 PR #46 合并提交为祖先，新增了产品写入保护和独立评测恢复入口。审核绑定候选提交及 Tree。旧冻结产品和首轮评测成果继续归属于原版本。

合成 L1 曾因第 1 轮 Plan 返回不可解析的文本而继续完成一次取消提交，直到评分阶段才失败。产品现于本地工具处理器和 stdio MCP 客户端发送前校验本轮计划的结构、处理轮次、会话、当前持久版本和目标。规则拦截待确认预览和正式提交。交易确认仍由业务层核验。只读查询、身份核对和明确撤回仍走原授权范围。撤回可在 Plan 失败时取消已有授权。下一回合重新校验，不保存永久阻断。 旧 Task 11 归档输入保留。旧版在退货目标关联不明确时已记录的交易仍按旧版证据解释，候选回放验证该输入在相同歧义下不会触达写入层。评测遇到当前计划扩展失败会停止，最终回复仍由现有 Response Guard 按数据库和工具事实约束。

### 供应商诊断记录

provider-diagnostics.jsonl 保存 SDK 异常类型、底层类型链、阶段、本地耗时、HTTP 状态码、可安全记录的供应商请求 ID、响应头和正文读取状态、usage 是否可用与本地入账方式。按原有停止原因提供独立的诊断分类，覆盖 DNS、TCP、TLS、连接、读取或写入超时、认证、权限、限流、服务错误、响应读取、JSON、结构及 usage。底层未暴露时保留 unknown。重试与重定向关闭，无环境代理，TLS 验证开启。失败保守入账。调用记录只证明 SDK 已进入本地 HTTP transport，供应商收单、生成和扣款仍需相应证据。

### 方案 B 的受控活动和对账

在审核确认的 Linux/WSL 环境，由同一专用操作账户使用固定系统状态目录，路径为系统状态根 var/lib 下的 retailresolve-final-live-recovery-v1。目录权限 0700，两个付费入口均按同一个固定路径取锁，且不接受自定义批次目录。新活动仅在精确授权候选核对通过后初始化。持排他锁重新核验历史证据、前序结果、对账、预算、槽位和授权绑定，通过后才可领取当前正式槽位。锁持有至本次完成或异常退出。D0 和补充 L1、L2、L3 各有持久化的唯一槽位，退出后及重启后不能复用。槽位记录缺失终态时视为账务未完成。活动与候选版本绑定，跨机器迁移或替换候选须由人工审查并移交该活动状态。该机制依赖管理员保护本机文件、账号和专用状态目录。

首轮私有目录由 --history 指向包含 L1-SHA256SUMS 和 formal-batch 的父目录。入口检查确定的清单摘要、清单覆盖项和历史结果。对账由人工读取官方账户账单或官方支持确认，保存于独立的 0700 目录，用 --reconciliations 提供。每个已完成的必要前序项使用 <subject>.json 和 <subject>.provider。subject 依次是 historical-L1、D0、L1、L2。供应商证据文件保留原有来源和可供独立审查的关联信息，目录及文件保持私有。

| 对账记录字段 | 约定 |
| --- | --- |
| activity、subject | 固定活动标识和对账对象 |
| batch_id、execution_sha、local_evidence_sha256 | 历史批次使用 first-L1-0c35abf、原执行 SHA、原私有清单的 SHA-256。后续使用活动标识、候选 SHA 和该槽位 outcome.json 的 SHA-256 |
| reviewed_at、timezone | 带 UTC 偏移的 ISO 时间及一致的 IANA 时区 |
| account_alias、reviewer、provider_reference | 账号脱敏标识、审核人账号标识、可唯一复核的供应商请求或结算引用 |
| source、provider_evidence_sha256 | official_usage_export 或 official_support_confirmation，以及供应商证据文件的 SHA-256 |
| currency、actual_cny、conclusion | CNY、十进制金额字符串、charged 或 confirmed_not_charged。未核实一律阻断 |
| scenario_review | 前序 L1、L2 的人工评分确认，需为 approved |

审核人从官方渠道核对账号、请求或账单引用、金额和时间，再核对文件哈希。程序校验本地关联、金额、文件完整性和审核批准绑定。它无法独立鉴别供应商文件真伪。前序对账文件变动、金额异常、重复供应商引用、账号不一致，或未取得官方证据时停止。approve-paid 绑定候选 SHA、当前单次额度和已审查的对账文件摘要集合。两个入口的 check-recovery 只读检查本地审批材料。活动未初始化时不建目录、锁或槽位。活动已存在时用只读文件描述符取得现有锁，并拒绝并发、不完整或无法核验的状态。该命令不读取密钥、不占用槽位。付费启动始终重新核验。

总体上限继续为 ¥6.00。候选额度为 D0 ¥0.05、L1 ¥1.50、L2 ¥1.00、L3 ¥3.40。L3 候选额度比首轮协议低 ¥0.10，实际执行必须另行同意该额度。按历史上界计入满额预留合计 ¥5.960034，余量 ¥0.039966。每次启动检查各前序已对账的实扣与本地金额两者取高，再加当前场景全额度。在途请求由活动锁覆盖，进程异常退出后由持久槽位阻断。费用上界是本地准入限额，供应商实际费用以其账单为准。固定场景及评分步骤保持原设计。

### 首次历史 L1 未知费用的风险接受

仅适用于 first-L1-0c35abf，即 2026-11-28 北京时间 14:13 附近的首次正式 L1。首次 L1 FAIL、原账本 accounting_complete=false 和已使用槽位保持。若已有充分官方证据，优先走正常对账。已经使用历史风险例外后，新取得的正式对账材料须由人工核验后另行加入。此时预算使用历史实扣、本地金额和风险预留三者的最大值。任何后续试验仍须按原规则核对费用。

项目负责人使用独立 Ed25519 签名密钥签署这项决定。受控 WSL 管理员先核对负责人公钥指纹，再将其放入 /etc/retailresolve-final-live-recovery-v1/allowed_signers。目录和文件均须由 root 拥有，组和其他用户不可写，禁止符号链接。采用 OpenSSH allowed-signers 格式，单行以 `retailresolve-project-owner` 开头，后接负责人公钥。该签名密钥与供应商凭据分别保管。评测入口信任受控主机的管理员配置。

在原 0700 对账目录内创建独立的 0700 子目录 historical-L1-risk。两份官方原始 CSV 分别保存在 usage.csv 和 cost.csv，仅供本机核验。approval.json 应当包含以下字段。

| 字段 | 值 |
| --- | --- |
| decision、conclusion、supplier_actual_cny | HISTORICAL_UNKNOWN_CHARGE_RISK_ACCEPTED、NO_USAGE_OBSERVED、UNKNOWN |
| activity、subject、batch_id | retailresolve-final-live-recovery-v1、historical-L1、first-L1-0c35abf |
| execution_sha、local_evidence_sha256 | 首次历史 L1 执行 SHA、原 L1-SHA256SUMS 文件哈希 |
| reviewed_sha、reviewed_tree | 计划用于 D0 和补评的精确审查候选 SHA 和 Tree |
| currency、local_cny、risk_reserve_cny | CNY、`"0.010034"`、`"0.05"` |
| usage_sha256、cost_sha256 | 两份原始 CSV 各自的 SHA-256 |
| approved_by、approved_at、timezone | retailresolve-project-owner、带 +08:00 偏移的实际批准时间、Asia/Shanghai |
| account_link、api_key_coverage、settlement_coverage | UNVERIFIED、UNVERIFIED、UNVERIFIED |
| coverage | 记录导出窗口、实际最后的用量和费用区间，以及账户关联、历史密钥筛选、结算完整性方面的局限 |
| risk_limit、stop_condition | LOCAL_RESERVE_NOT_A_PROVIDER_CAP、STOP_ON_UNREVIEWED_EVIDENCE_OR_BUDGET_EXCEEDED |

在签名环境中执行以下命令，随后将 approval.json 与生成的 approval.json.sig 放入上述私有子目录。

```bash
ssh-keygen -Y sign -f "$OWNER_SIGNING_KEY" -n retailresolve-historical-l1-risk approval.json
```

预检及持锁准入均核验签名、两份 CSV 哈希、候选版本及历史批次。授权绑定审批记录及其证据摘要。若取得后续历史证据，先人工核对，再更新准入判断。预算不足或证据未获复核时停止。¥0.05 风险预留已包含历史本地金额 ¥0.010034，与 D0 ¥0.05、L1 ¥1.50、L2 ¥1.00、L3 ¥3.40 的满额候选合计 ¥6.00。供应商实际扣款可能超过本地风险预留。

### 恢复活动凭据与启动

由人工在 DeepSeek 平台管理恢复活动专用 API Key。正式运行之前，确认专用账户及密钥发放范围，历史入口与通用启动命令保持离线使用，历史凭据按审批流程另行处理。保留归档检出和证据。关闭全局历史凭据注入，并核验启动 shell 没有遗留供应商凭据变量。

D0 和 L1/L2/L3 均使用名为 RR_FINAL_RECOVERY_DEEPSEEK_KEY 的专用凭据，名称出现在无回显提示中。它是凭据标签。已审入口拒绝同名或历史供应商环境变量，不存在环境变量或配置文件回退。使用已复核的 WSL 解释器和干净检出，传入审查 SHA、Tree、场景、对账路径、当日价格及人工明确批准的授权回执，并显式加 --prompt-recovery-key。D0 使用 final_live_d0 入口。补评使用 final_live 入口及 --case、--manifest、--seed、--policy，按场景使用其既有资源参数。补评的 --check-recovery 也需要 --case。版本、证据、预算及授权均经持锁复核后，受控入口才在终端请求无回显输入。凭据留在入口进程内传给 SDK。它无需出现在命令行、全局环境、配置文件、日志、证据或 Shell 历史中。

代码级预算和槽位只约束受控入口。管理员、可运行任意代码或持有有效原始 API Key 的人员仍可直接调用供应商。模拟回归验证受控入口行为，实际凭据发放边界须由人工确认。正式运行仍须核验实际凭据隔离、TLS 和历史准入材料。历史准入使用正式官方对账，或本节规定的首次 L1 独立风险接受。

### D0 独立验证

候选命令入口为 python -B -m evaluation.harness.final_live_d0。使用 --reviewed-sha、--reviewed-tree、--history、--reconciliations，先配合 --check-recovery 检查材料。实际启动须分别提供人工确认的 --approve-paid、--price-checked-on、--price-table 和 --prompt-recovery-key。无法完成无认证 TLS 校验、无法确认正式 WSL 解释器或同日价格时，不申请执行。

D0 只加载 Anthropic SDK 与 HTTPX，在本地保留一次性预留和结果。固定输入 Reply exactly OK.，max_tokens=8、Thinking disabled、同一模型与端点。最多一次 SDK 传输尝试。开始前用同一 CA 验证无认证 TLS。仅把符合固定预期的文本 OK 写入证据，其他回复保留判定和脱敏元数据。完整通过要求有效 usage、可复核的本地记录和供应商对账。响应通过但账单未核实会阻挡 L1。该历史准入阶段仅验证 D0 模拟入口。后续 D0 在第一轮轻量批次实际 PASS，2026-12-01 最终批次沿用原结果。 [真实批次](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/TEST_REPORT.md#最终收尾与真实结果)

[DeepSeek Anthropic 兼容接口](https://api-docs.deepseek.com/guides/anthropic_api/) · [DeepSeek 人民币价表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)
