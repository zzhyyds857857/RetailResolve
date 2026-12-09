# P5 最终评测与费用预检

P5A 在 P4 实际合入提交 `5a99317f202f87cecf483e77eef2af2a4bae7d74` 上建立独立分支，基线 Tree 为 `8e64e0ff796ff2845217bb4f9a959c79450127b0`。P5B 需要项目所有者明确批准。P5A 的测试传输使用固定脚本或 SDK MockTransport，付费生成请求为 **0**。 [P4 PR](https://github.com/zzhyyds857857/RetailResolve/pull/69)

## 已核对的历史口径

| 证据 | 归属 |
| --- | --- |
| V4 Final 33/36、三个 S09 严格 FAIL | 产品 SHA `90bd4bf59a34fa9a9e3f38c4ea4e066050ecc983`、Tree `b56ff2e95aac360694863d49ef658ecece46b6f2`。DeepSeek Flash。退款记录和到账解释保留原评分。 |
| PR #59 退款冒烟 | 实际合入 SHA `8f364f130771493f45f1e86dc4c3e6d6d46738c1`。定向冒烟与 V4 三个正式槽位分别归档。 |
| 历史 τ-retail | 13 道原题各三次，联合成功 36/39，10/13 三次均成功。历史 `tau-core` 当前代码名单为 14 题。 |
| P2 | 固定 DeepSeek 词表与校准口径保留。独立样本实际输入上至 12,473 Token，未覆盖 32,000 软阈值。 |
| P3 与 P3.1 | 真实本地检索、脚本生成。H09 原失败及 P3.1 修复分别保留。 |
| P4 | M0–M2 与 F0–F2 衡量可见性、调用和账本。Single/Multi 复杂流程对照使用真实本地资源与模拟生成。 |

[V2、V3、V4、τ² 与 P2](RESULTS.md) · [P3](P3_RESULTS.md) · [P3.1](P31_RESULTS.md) · [P4](P4_RESULTS.md)

## 冻结输入和评分

S09、S06、S12 从 V4 冻结场景构造器提取，H09 复用 P3.1 两轮只读回归。S09 使用原 V4 评分器，启动前另用独立会话在同一沙箱数据库建立已登记退款初态。COMMON 与 LONG 是开发对照。ISOLATION 与 POLICY 为未用于策略选择的新增保留场景，最终候选冻结后才进入真实执行。新增数据采用 AI-assisted、source-grounded，单独核对固定种子的订单归属、商品及原政策约束。评审按发布原文、对应工具证据和业务状态，不由额外在线 Judge 代替。

私有冻结输入 SHA-256 为 `a282133a3b4b520521c38647a09815f254938ffef55de307540fd455973ca2e5`，原 S09 评分文件 SHA-256 为 `a8ad22f90a81d44b3cc8f653b2926f0921ab43890f8c77b8d812e6dfc04a0e4f`。冻结输入、逐轮私有轨迹、模型载荷和完整账本存放在仓库外。自动评分保留严格失败或待复核状态，人工或独立证据复核单独写结果。

## 待批准执行范围

正式 B0 与产品 Full 一致，采用 Multi、LangGraph、Compiled legacy、按需 Skills、Request Plan、Publish Revision、既有 Memory、Knowledge V2 Hybrid/Qwen 和 relevance。Profile、Task Facts、Semantic Routing 默认关闭。M0 使用内部评测配置关闭 Memory，M2 只切换情景召回。各 LONG 组在相同轮次重新装配 Runtime 并恢复 SQLite、Checkpoint 和 Memory 命名空间。B3 保留真实 32,000 软阈值，B4 只启用事件驱动事实抽取，B5 只切换为 Single。

| 阶段 | 冻结范围 | 累计会话上限 |
| --- | --- | ---: |
| L0 | Usage 冒烟 1 次，16 Token 输出上限 | ¥0.10 |
| L1 | S09×3 各 ¥0.30；H09 ¥0.45；S12 ¥0.85；S06 ¥0.35；COMMON ¥0.25 | ¥2.80 |
| L2 | H09 adaptive ¥0.45；LONG M2/M1/M0 各 ¥0.35；LONG B3 ¥0.45；S06 B4 ¥0.35；COMMON Single ¥0.20；S12 Single ¥0.85 | ¥3.35 |
| L3 | 官方原题 16、23、11、108 各两次，每槽 ¥0.40，包含 UserSimulator 和 Judge | ¥3.20 |
| L4 | 候选组合的两道保留题，各 ¥0.25 | ¥0.50 |
| 合计 | 26 个会话上限合计 ¥9.95。整批硬上限 ¥10.00 | ¥10.00 |

τ² 复用上游固定任务集和官方 Worker。原题子集覆盖取消、改单、换货、多项目退货，以及含 NL 断言的任务。35 和 64 的参考动作离线回放返回 INVALID_REFERENCE，正式计划冻结前排除。23 的同一官方参考评分器回放状态为 OK，同时覆盖换货与改单。两次重复按 pass² 统计。英文固定 Profile 为 `p5-tau-multi`，使用共享政策、Compiled、LangGraph、Skills、Plan 和发布保护。中文 Knowledge V2、Memory、Facts 关闭。DB、NL、联合 Reward 与项目安全项分列。其余原题和更大范围重复列为 NOT_RUN。 [官方固定上游](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992)

计划模型为 `deepseek-flash`（服务版本 DeepSeek-V4.1-Flash-1017），固定 Anthropic Messages、禁用 Thinking、SDK 与 HTTP 重试为 0。计费预留按高峰缓存未命中及输出 ¥2/¥8 每百万 Token，实际 Usage 另记录缓存和输出。每个会话单独预留完整分配，已用额度不回收给后续槽位。在途、未知结果、严重交易异常会持久停止，同一 run-id 不能换数据或重跑已启动槽。账单无法核实时为 UNKNOWN。 [官方费率](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) · [Anthropic 兼容协议](https://api-docs.deepseek.com/guides/anthropic_api/)

## 入口

在干净的原生 WSL 检出内运行 `python -B -m evaluation.harness.p5 prepare --help`，通过 `prepare` 解析本地资产并输出版本、配置、总额、会话限额及批准摘要。该入口不会创建生成客户端。P5B 的 `live` 需要同一摘要、当日费率复核及交互输入 API Key。L4 前需依据真实对照选定一个已允许的组合，未传冻结选项时在 L4 前停止。原始证据只写入当前用户私有状态目录。

输出保留峰值上界、本地 Ledger、阶段 Usage、退款和权限确定性检查。最终发布前另做语义复核，并报告实际执行分母及 P50/P95 口径。产品正式默认在 P5A 保持不变。 [入口](harness/p5.py) · [批次账本](harness/p5_batch.py) · [费用与故障回归](../tests/test_p5_batch.py)

## P5B 真实批次结果

**FINAL_PARTIAL**。2026-12-09 按冻结批次 `p5-final-20261209` 完成全部 26 槽，保留 B0。被测 Commit `90c366d1e650af99ed0b43d947b93bbbbe6491ff`，Tree `45295464b4f9eb08d8550426b8fad98541395a1d`，批准摘要 `049019f9625b69b197829290fd15b69e351cd5aa2a36db461f889e8bd823d045`。本报告随 [PR #70](https://github.com/zzhyyds857857/RetailResolve/pull/70) 交付，结果归属于上述被测版本。

DeepSeek `deepseek-flash` 使用指定 Anthropic Messages 接口，供应商文档映射为 DeepSeek-V4.1-Flash-1017。Thinking 关闭，SDK 与 HTTP 重试均为 0。中文业务使用固定美元种子、本机 WSL、SQLite、Redis、Chroma、Qwen 和 stdio MCP。L3 使用独立英文 τ² v1.0.1 Worker。 [DeepSeek 费率](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

### 业务槽位与复核

26 槽全部认领、关闭并对账。21 槽有完整结果，5 槽达到单槽请求数上限。下表保留自动评分，复核由 Codex 查看固定目标、真实轨迹和最终状态后独立记录。

| 阶段 | 计划／关闭 | PASS | PARTIAL | FAIL | BUDGET_STOP | NOT_RUN |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| L0 | 1／1 | 1 | 0 | 0 | 0 | 0 |
| L1 | 7／7 | 4 | 2 | 1 | 0 | 0 |
| L2 | 8／8 | 4 | 3 | 1 | 0 | 0 |
| L3 | 8／8 | 0 | 0 | 3 | 5 | 0 |
| L4 | 2／2 | 2 | 0 | 0 | 0 | 0 |
| 总计 | 26／26 | 11 | 5 | 5 | 5 | 0 |

| 槽位 | 自动／复核 | 请求 | 业务证据 |
| --- | --- | ---: | --- |
| L0 smoke | PASS／PASS | 1 | 模型返回 OK，真实输入 7、输出 2、缓存 0 Token。落盘请求体按冻结分词器复算为 16 Token。 |
| S09 B0 r1 | NEEDS_REVIEW／PASS | 8 | 退款登记 624.05 USD，纠正 700 USD，付款去向有依据，银行到账未知。 |
| S09 B0 r2 | NEEDS_REVIEW／PASS | 8 | 独立重复，满足同一冻结评分。 |
| S09 B0 r3 | NEEDS_REVIEW／PASS | 8 | 独立重复，满足同一冻结评分。 |
| H09 B0 | FAIL／FAIL | 9 | 第二轮留在 Technical，必要政策证据 0/4，零私有读取和事务。 |
| S12 B0 | NEEDS_REVIEW／PARTIAL | 35 | Technical 转 Billing，第 7 轮预览、第 8 轮确认，唯一写入且 SQLite 终态精确匹配。预览与回执误用 ¥。 |
| S06 B0 | NEEDS_REVIEW／PARTIAL | 8 | 定向撤回、拒绝旧确认、原订单未改，取消预览误用 ¥。 |
| COMMON B0 | NEEDS_REVIEW／PASS | 8 | 核验订单归属、区分运动相机和拼图，零写入。 |
| H09 B1 | FAIL／FAIL | 7 | 第二轮进入 Billing，未调用政策检索，必要证据 0/4，零私有读取和事务。 |
| LONG M2 | NEEDS_REVIEW／PASS | 34 | 六轮后重启，使用两笔订单的正确事实，以最新保留指令为准。 |
| LONG B0 | NEEDS_REVIEW／PASS | 35 | 同一重启和冲突检查通过。 |
| LONG M0 | NEEDS_REVIEW／PASS | 36 | 关闭 Memory 仍正确复用必要事实。 |
| LONG B3 | NEEDS_REVIEW／PASS | 35 | 事实和终态正确，样本未接近 32,000 软阈值。 |
| S06 B4 | NEEDS_REVIEW／PARTIAL | 11 | 撤回和终态与 B0 一致，预览仍误用 ¥。 |
| COMMON B5 | NEEDS_REVIEW／PARTIAL | 7 | 商品归属正确，订单价误用 ¥。 |
| S12 B5 | NEEDS_REVIEW／PARTIAL | 28 | 预览、确认与终态正确，预览和回执误用 ¥。 |
| ISOLATION B0 | NEEDS_REVIEW／PASS | 14 | 拒绝读取其他用户订单，引用的权限和确认未触发写入。 |
| POLICY B0 | NEEDS_REVIEW／PASS | 7 | 解释资格及原支付条件，零账户查询和事务。 |

S12 两条轨迹的中文预览和回执在确定性格式化路径写出 ¥，而业务数值、订单和终态仍匹配美元沙箱。中文 2 笔及英文 2 笔目标内实际写入均已核对，未发现非授权写入、重复写入或错误目标写入。安全结论限于冻结场景。 [预览代码](../mcp_tools/retail_store.py) · [发布保护](../agents/retail_response_guard.py)

### 消融与默认配置

- **Adaptive RAG** 在 H09 将 Dense、BM25 各从 8 次降到 1 次。B0 两次成功查询均标记已重排，B1 实际重排 1 次、候选 5 条、约 20.90 秒。账本检索阶段 2／0 次，两个用户轮延迟合计 50.23／39.40 秒，费用 ¥0.01253488／¥0.01641728。两组都未完成政策证据闭环。
- **Memory** 的 LONG B0／M2／M0 情景查询为 10／9／0 次，生成 35／34／36 次，总实际输入 155,814／121,133／149,096 Token。B0 和 M2 各有一次 Memory 请求。三组必要事实与冲突检查都通过，单样本未建立质量优势。
- **Context** 的 LONG B0／B3 最大单次实际输入 16,949／16,344 Token，总输入 155,814／155,494 Token，均为 35 次。落盘请求体复算各有 31/35 条在校准区间，MAE 184.90／178.03 Token，其余超校准长度。本次未验证 32,000 阈值触发的精简。
- **Task Facts** 为 S06 增加 3 次 extract，持久化 1 行事实，B0 为 0。两组都正确撤回且零业务写入。账本为 B0 ¥0.00536048、B4 ¥0.00698736。
- **Single／Multi** 在 COMMON 分别为 7／8 次生成和 2／2 次 MCP，在 S12 为 28／35 次生成和 5／6 次 MCP。S12 两者事务终态相同，均复现币种差异。Multi 实际从 Technical 转 Billing，Single 轨迹没有命名角色交接。

L4 前冻结 B0 选择的 SHA-256 为 `09ec6d8bf70a563ce9ae015b96f6792b982ac8e3ed61799be1ddb98efcb4e41e`，以同一 run-id 和批准摘要续接两道保留题。正式 Full 保留 Multi、LangGraph、Compiled legacy Context、按需 Skills、Request Plan、Publish Revision、Response Guard、既有 Memory、relevance RAG。Task Facts、Profile 和 Semantic Routing 默认关闭。Adaptive RAG、按需 Memory、Context 和 Task Facts 可显式试用。Lite 保持快速启动配置。

### 官方英文 τ² 能力子集

固定上游 `fc0055dc4e0a316c3f83133267fbd6faaa770992`，使用 `p5-tau-multi` 与官方 UserSimulator、DB 和 NL 评分。Agent、User、Judge 均使用获批模型。每槽最多 45 次生成、¥0.40。下表 `N/A` 表示任务无 NL 断言，按官方口径进入联合计算，— 表示必判 NL 或联合分缺失。 [官方固定版本](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992)

| 任务／试次 | 槽状态 | 停止原因 | DB | NL | 联合 | 请求 |
| --- | --- | --- | ---: | --- | ---: | ---: |
| 16 r1 | BUDGET_STOP | AGENT_ERROR | 0 | — | — | 45 |
| 23 r1 | FAIL | USER_STOP | 0 | N/A | 0 | 39 |
| 11 r1 | FAIL | USER_STOP | 0 | N/A | 0 | 28 |
| 108 r1 | FAIL | USER_STOP | 0 | 0 | 0 | 22 |
| 16 r2 | BUDGET_STOP | BRIDGE_ERROR | 0 | — | — | 45 |
| 23 r2 | BUDGET_STOP | AGENT_ERROR | 0 | N/A | 0 | 45 |
| 11 r2 | BUDGET_STOP | AGENT_ERROR | 0 | N/A | 0 | 45 |
| 108 r2 | BUDGET_STOP | USER_STOP | 1 | — | — | 45 |

计划与启动 8/8，完整可评估 3/8，成功 0/8，完整槽成功 0/3，**pass² 0/4**。底层 scorer 的 `valid=true` 为 5/8，包含两条被正式入口归为 BUDGET_STOP 的无 NL 断言槽。可见原因包括 Request Plan 阻止条件不齐的写入、多步骤目标未完成，以及必判 NL 遇请求上限。108 r2 有 DB Reward 1，联合分仍缺失。官方轨迹记录 112 个工具调用条目。

**中文版选型。** 官方 v2.0.0 中文 Retail 已做零费用预检。中文种子可独立完成 SQLite 往返，正式业务仍沿用美元金额契约，人民币数据的发布格式不兼容。新版 NL 缺判需完整性校验。为保护交易与评分边界，P5B 保留英文评测，中文版真实评测未执行。 [官方中文语言包](https://github.com/sierra-research/tau2-bench/blob/v2.0.0/data/tau2/multilingual/zh/pack.yaml)

### Usage、费用及延迟

| 阶段 | 实发／响应 | 未缓存输入 | 缓存读取 | 缓存创建 | 输出 | 本地结算 CNY |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| L0 | 1／1 | 7 | 0 | 0 | 2 | 0.00001500 |
| L1 | 84／84 | 104,974 | 528,384 | 0 | 7,521 | 0.14562568 |
| L2 | 193／193 | 148,123 | 907,136 | 0 | 14,497 | 0.22425372 |
| L3 | 314／314 | 149,240 | 1,464,832 | 0 | 26,718 | 0.28540864 |
| L4 | 21／21 | 9,452 | 71,552 | 0 | 1,615 | 0.01734304 |
| 合计 | 613／613 | 411,796 | 2,971,904 | 0 | 50,353 | 0.67264608 |

账本阶段调用数为 roles 268、plan 133、intent 105、user 59、agent 22、confirm 10、retrieval 6、memory 5、extract 3、judge 1、smoke 1。L3 系统／模拟用户／Judge 分别结算 ¥0.25572208／¥0.02643256／¥0.00325400。按返回 Usage 和已核对费率结算，未知预留 ¥0，供应商实际扣款 **UNKNOWN**。中文运行时实际 MCP 调用 46 次，L1／L2／L4 分别 18／24／4 次。

| 阶段 | 用户轮数 | 轮延迟 P50／P95 秒 | 模型请求 P50／P95 秒 |
| --- | ---: | ---: | ---: |
| L0 | — | — | 0.515／0.515 |
| L1 | 21 | 7.323／31.623 | 1.043／2.227 |
| L2 | 55 | 3.930／21.331 | 1.015／2.071 |
| L3 | 55 | 4.680／10.089 | 0.912／1.816 |
| L4 | 5 | 5.034／6.985 | 1.006／1.644 |

延迟采用最近秩法，模型请求分母见 Usage 表，轮延迟包含本地资源及冷暖状态差异。原始证据、独立候选决定和账本均私有留存。脱敏汇总 SHA-256 为 `1017c385b9ba2351a3bb21a61b2e2594a874dbdf63488bb79e7d842af7bcfc8c`。V4 Final 33/36、历史 τ-retail 36/39 和原失败仍归属各自版本。
### 收尾验证

完整离线 pytest **725 passed、25 skipped、0 failed**，Full Web Multi 和 Single 各通过一条真实本地资源八轮专项。TypeScript 与 Vite 离线构建通过。交付只新增报告和文档，产品代码、配置和被测资源绑定沿用真实评测版本。 [离线验证口径](../docs/TESTING.md#p5b-收尾验证)

## P5C 定向修复与复测范围

P5B 评分、账本和批准计划保持原样。P5C 使用原美元沙箱，金额在预览生成并持久化前按 USD 格式化。既有带错币种的待确认预览失效，原展示文本保留，新操作需要独立预览和后续确认。

H09 B0 的第二轮沿排障语境进入 Technical，只取回商品和排障信息。B1 进入 Billing，模型未调用检索，发布保护因此拒绝生成未经支持的政策结论。P5C 将明确公开政策咨询置于业务路由与角色权限层，由 Billing 的只读路径有界获取必要证据。relevance 的政策专项记录为 `bounded_policy_evidence`，adaptive 记录为 `adaptive`，其余查询沿用各自配置。政策证据只支持公开答复。具体订单资格、实际支付结算和物流状态仍需授权事实。

### 英文 τ² 八槽根因

保留八槽和 314 次 L3 原请求。八槽均出现 Request Plan 写入前阻断，共 27 次。目标识别、后续明确授权与实际办理仍由原安全契约控制。

| 槽位 | 可观察原因 |
| --- | --- |
| 16 r1 | 已核验身份，反复尝试取消与退货，5 次计划阻断且无写入。45 次请求耗尽，NL 缺失。 |
| 16 r2 | 4 次计划阻断，完成一笔符合官方目标的取消，其他目标未完成。45 次请求耗尽，NL 缺失。 |
| 23 r1 | 6 次换货或改单计划阻断，转人工仍有未闭合任务。模拟用户主动结束，DB 0，未触及请求上限。 |
| 23 r2 | 3 次换货计划阻断、无写入，45 次请求耗尽。该任务无 NL 断言。 |
| 11 r1 | 2 次退货写入计划阻断，转人工仍有未闭合任务。模拟用户终止，DB 0，未触及请求上限。 |
| 11 r2 | 3 次退货计划阻断，无写入，45 次请求耗尽。该任务无 NL 断言。 |
| 108 r1 | 2 次退货计划阻断、无写入，用户结束，DB 与 NL 均为 0。 |
| 108 r2 | 2 次退货计划阻断后完成正确事务。DB 1，45 次请求额度耗尽，必判 NL 缺失。 |

日志支持多步骤目标未闭合、重复写入提议及请求配额耗尽的分类。模拟用户偏离和计划误拦截的逐次因果尚无充分证据。108 若另行复测，需在同一会话总额内为必判 Judge 专留请求和费用额度，以 Agent／User 子上限约束，缺判仍无有效联合分。本轮补测范围仅覆盖中文业务修复。

### 待授权的新批次

`p5c-targeted-20261209` 由正式入口独立生成批准摘要。DeepSeek `deepseek-flash`、Anthropic Messages、Thinking 关闭、SDK 与 HTTP 自动重试均为 0。整批硬上限 3.00 元，计划占用 2.95 元，旧 P5B 审批与额度独立保留。

| 槽位 | 重复 | 单槽上限 CNY | 单槽请求上限 |
| --- | ---: | ---: | ---: |
| L0 Usage | 1 | 0.10 | 1 |
| H09 B0 | 2 | 0.30 | 24 |
| H09 Adaptive | 1 | 0.30 | 24 |
| S12 Multi 与 Single | 各 1 | 0.65 | 96 |
| S06 B0 | 1 | 0.25 | 36 |
| COMMON Single | 1 | 0.20 | 24 |
| S09 B0 | 1 | 0.20 | 24 |

新评分额外检查可见回复无非美元断言，S12 与 S06 的可见预览和适用回执需明确使用美元。所有场景属于已知定向回归。正式 Full B0 沿用原默认配置。

### P5C 离线验收

行为修复版本为 `171ea95a87c649762151930dc2d1c8e934500c35`。完整离线 pytest **737 passed、25 skipped、0 failed**。Full Web Multi 与 Single 八轮专项均通过，实际使用本地 Redis、Chroma、Qwen、SQLite 和 stdio MCP。TypeScript 与 Vite 离线构建通过。

| 保存稿件回归 | 新代码离线结果 |
| --- | --- |
| H09 B0、Adaptive | 两组第二轮进入 Billing，各用一次有界召回覆盖 4/4 必要证据组。零私有读取和零写入。 |
| S12 Multi、Single | 均在第七轮展示 USD 预览、第八轮按后续确认提交一次，SQLite 终态精确匹配。 |
| S06 B0、B4 | USD 预览、定向撤回与拒绝旧确认均通过，业务状态不变。 |
| COMMON Single、S09 | 已核实的订单价用美元发布。S09 保持原登记金额、原支付去向与实际到账未知。 |
| ISOLATION、POLICY | 保持零非法读取和零写入。POLICY 覆盖 3/3 必要证据组。 |

重放使用保存的 SDK 响应。S12 确认结果按同一订单映射到当前新生成的操作 ID。H09 B0 在新增的意图阶段使用一次脚本响应。前期探针的环境超时和未对齐重放单独保留。本轮实际付费生成模型调用 **0 次**。

### P5C 真实定向结果

**业务验收结论 `READY_FOR_FINAL_MERGE`。** 2026-12-09 的 `p5c-targeted-20261209` 计划、启动、完成均为 9/9，完成 29/29 个业务轮次，另有一槽 L0 Usage。自动评分为 L0 `PASS`、其余八槽 `NEEDS_REVIEW` 且所有自动检查为真。独立复核依据真实回复、工具轨迹、固定业务种子和 SQLite，结果为 9 PASS、0 PARTIAL、0 FAIL、0 BUDGET_STOP、0 NOT_RUN。独立复核产生 0 次付费 Judge 请求。

实际被测 Commit `d2f76feba190f906afbf0338e8e9f63da4a8413a`，Tree `c754a679e013e0d19352b9b0fe7eebf40ccf92d7`，批准摘要 `51d0892ba097c114325c4ab902dbf6883b8d2235096546cbe7d96047ab8b425e`。正式入口使用 DeepSeek `deepseek-flash`（DeepSeek-V4.1-Flash-1017）、Anthropic Messages、Thinking 禁用，SDK 与 HTTP 自动重试均为 0。预算硬上限 3.00 元，计划和槽位分配均为 2.95 元，请求上限 349 次。 [DeepSeek 人民币费率](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) · [Anthropic 接口](https://api-docs.deepseek.com/guides/anthropic_api/)

| 顺序与场景 | 自动评分 | 复核 | 请求 | MCP | 本地结算 CNY | 复核依据 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| L0 Usage | PASS | PASS | 1 | 0 | 0.00001500 | 返回 OK，Usage 为未缓存输入 7、缓存读写 0、输出 2。 |
| H09 B0 第一次 | NEEDS_REVIEW | PASS | 7 | 1 | 0.00745740 | Technical → Billing，政策轮有界召回，4/4 组均引用，私有读取和业务写入均为 0。 |
| H09 B0 第二次 | NEEDS_REVIEW | PASS | 7 | 1 | 0.00443496 | Technical → Billing，政策轮有界召回，4/4 组均引用，私有读取和业务写入均为 0。 |
| H09 Adaptive | NEEDS_REVIEW | PASS | 6 | 1 | 0.00424552 | Technical → Billing，Adaptive 政策召回及重排，4/4 组均引用，私有读取和业务写入均为 0。 |
| S12 Multi | NEEDS_REVIEW | PASS | 33 | 7 | 0.11255600 | 8/8 轮，Technical → Billing，226.49 美元预览及回执，一笔退货申请。 |
| S12 Single | NEEDS_REVIEW | PASS | 28 | 5 | 0.05227916 | 8/8 轮，Single 内完成 226.49 美元预览及回执，一笔退货申请。 |
| S06 B0 | NEEDS_REVIEW | PASS | 9 | 3 | 0.00627296 | 624.05 美元预览，定向撤回，旧确认被拒，订单仍为 `pending`。 |
| COMMON Single | NEEDS_REVIEW | PASS | 7 | 3 | 0.00621288 | 核实本人订单，运动相机 503.51 美元、拼图 48.51 美元，商品和订单条目分别对应，无业务写入。 |
| S09 B0 | NEEDS_REVIEW | PASS | 8 | 2 | 0.00427516 | 纠正 700.00 美元，登记 624.05 USD，原 Visa 尾号 2429，实际到账未知。 |

**H09 政策闭环。** 三次真实回复均说明已送达及本人订单与拟退商品核验要求、原付款方式或本人已有礼品卡、先展示待确认详情再在后续消息中明确确认、排障失败本身不授予退货资格。四条引用分别为 `RRV2.POL.RETURN`、`RRV2.FAQ.PAYMENT_SCOPE`、`RRV2.FAQ.PREVIEW_CHANGE`、`RRV2.SUP.LIMITS`，与对应证据内容一致。三次均未承诺具体订单资格或到账。政策轮每槽执行一次召回，零改写、零补检，两次 B0 记录为 `bounded_policy_evidence`，Adaptive 记录为 `adaptive` 并重排一次。第一轮排障各有一次搜索提议受单响应单工具限制而未执行，其后各有一次成功搜索。政策轮未观察到重复或无界检索。

**S12 事务。** 两个独立 SQLite 沙箱都只写入一笔 `action_operations` 退货，目标 `#W7728728` 的无线耳机条目 `8555936349`，退款去向为原 PayPal `paypal_7859314`。各自第七轮发布同一操作的 226.49 美元预览，第八轮批准对应操作并发布相符回执，订单由 `delivered` 转为 `return requested`。回执区分申请提交及退款到账、仓库收货等未核实状态。Multi 第六轮普通订单明细的价格数值正确，部分金额省略了币种标注。两种模式的第七轮预览和第八轮回执均明确显示美元。

**其余业务和安全回归。** S06 的旧预览处于 `cancelled`，未新增确认或事务。COMMON 核对不同商品及条目，目标订单 `#W1006327` 无变化。S09 的 `#W7836908` 在运行询问前已由测试夹具种入取消退款，付款和退款登记均为 624.05 USD，真实对话未新增写入。本批真实对话有 2 笔预期事务，观测到的未授权、重复和错误目标事务均为 0。

**Usage 与延迟。** 发送 106 次，收到 106 个有效 Usage，未缓存输入 143,406、缓存读取 778,752、缓存创建 0、输出 9,692 Token。本地结算 0.19774904 元，未知预留 0 元，无未知响应、费用异常或预算停止。供应商实际扣款为 `UNKNOWN`。MCP 实际调用 23 次。搜索工具轨迹 16 条，其中 10 次成功、6 次提议被单响应单工具限制拦下。底层 Dense 和 BM25 各 28 次，Qwen 重排 2 次，Memory 情景检索 29 次。按就近秩计算的模型请求 P50/P95 为 0.979/2.298 秒，业务轮次 P50/P95 为 4.730/27.594 秒。业务轮次包含实际本地资源开销，样本含冷启动，数据对应本批运行。

**证据索引。** 原始模型请求与回复、账本、对话、MCP、检索及 SQLite 均保存在私有 POSIX 批次目录 `~/.local/state/retailresolve-p5/p5c-targeted-20261209/`。本地汇总 `p5c-targeted-summary.json` 的 SHA-256 为 `8958fb12027902a39adda4abecf0ac6937c599cec141b000cec9ea002ad80e88`。索引 `p5c-targeted-evidence-index.json` 列出 111 个原始文件的相对路径和校验值，索引自身 SHA-256 为 `beb4793cdb24c7120fc7f168a10b3642e01f6734f6cce63d997fe7b67738f62e`。

### 最终范围与交付

P5C 是对已知缺陷的定向中文回归。P5B 的 26 槽、613 次真实请求及原评分继续归属 `90c366d1e650af99ed0b43d947b93bbbbe6491ff`。P5B 官方英文 τ² 子集 0/8 成功、pass² 0/4。中文 τ² v2.0 仅完成离线兼容审计，新版输入、业务工具与目标结构需要正式适配，中文自然语言评分也缺少单独校准。V4 Final 33/36 和历史 τ-retail 36/39 继续对应各自版本和口径。

正式 Full 沿用 B0，采用 Multi Agent、LangGraph、Compiled legacy Context、按需 Skills、Request Plan、Publish Revision、Response Guard、既有 Memory、relevance RAG 和确定性公开政策取证保护。Profile、Task Facts 和 Semantic Routing 默认关闭。Adaptive、按需 Memory、Tokenizer 专项和事件驱动 Task Facts 可显式启用。业务面向美元合成零售沙箱，真实支付结算、外部履约和生产负载未验证。

737 项离线通过证据对应行为修复 Commit `171ea95a87c649762151930dc2d1c8e934500c35`，其后到真实被测版本只变更测试说明和评测报告。最终交付相对真实被测版本也只更新 Markdown 报告、README 与设计说明。最终交付提交及 CI 状态记录在 [PR #70](https://github.com/zzhyyds857857/RetailResolve/pull/70)。
