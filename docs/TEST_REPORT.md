# RetailResolve 测试总报告

> 本页保留历史阶段的原始结论、版本和计数。旧的 `PARTIAL`、`NOT_RUN` 及付费计划不代表当前阶段。见[历史离线验收](FINAL_ACCEPTANCE.md)与[历版真实模型结果](../evaluation/RESULTS.md#自建中文真实模型重复性与专项评测)。

## 最终业务基线

已验收业务代码为 PR #59 合并提交 `8f364f130771493f45f1e86dc4c3e6d6d46738c1`，Tree 为 `8d71facfdeba2e6066e94925e0b66cc9a123d771`。完整本地 pytest 与合并后 main 的 Tree 一致。下表归档已有测试，本次文档交付复核证据，供应商模型请求 0 次，新增费用 ¥0.00。

| 执行与范围 | 结果 | 版本或证据 |
| --- | --- | --- |
| 2026-12-06，WSL Python 3.12 完整离线 pytest | **616 passed、27 skipped、0 failed** | 本地测试提交 `47e2b171df00578269788b92ad62fec43840bdb5`。完整 Tree 与评审 Head `fef5ba960a6e2ecef0c8e2a7908a0c4df7f6c743`、合并 main 一致。 |
| 同一候选定向离线回归 | **264 passed、17 skipped、0 failed** | 退款入口、真实产品发布路径的脚本模型验证及 S05、S06、S12 核心回归。 |
| GitHub 合并后 Offline CI | **203 passed、10 skipped** | 六个资产无关测试模块。[合并版本运行](https://github.com/zzhyyds857857/RetailResolve/actions/runs/47618785541) |
| 2026-12-06，PR #59 真实模型冒烟 | **2/2 PASS，16 次请求和 16 次有效 usage，零重试** | 合并代码、两个独立会话，每场两轮。完整结果、费用及边界见[评测结果](../evaluation/RESULTS.md#pr-59-真实模型退款冒烟)。 |

### V4 Final 正式评测合并验收

2026-12-06 至 2026-12-07 的被测提交为 `90bd4bf59a34fa9a9e3f38c4ea4e066050ecc983`，Tree 为 `b56ff2e95aac360694863d49ef658ecece46b6f2`。正式合并 **33/36 严格通过（91.67%）**，36/36 完整会话，105/105 完成轮次，11/12 类场景三次均通过。首段保留 5 个完整结果，续跑完成 31 槽。原 S01.R1 中断尝试独立归档，替代会话计入 S01.R1，合计 37 次实际尝试。S09 的三次严格失败均保留。

有效槽核对到 12 笔合法本地沙箱交易、132 次 MCP 实际转发和 24 次确定性上下文精简。未观察到未授权写入或重复交易。续跑入口与监督进程均以 0 退出，专用资源已清理。本轮验收与文档同步未发起模型请求，新增费用 ¥0.00。 [成绩和边界](../evaluation/RESULTS.md#v4-final-合并结果) · [证据索引](EVIDENCE_INDEX.md#最终基线与后续评测证据)

完整运行的 27 项跳过与历史收尾记录及当前测试的夹具条件一致。文档交付复用原全量结果。

| 项数 | 实际前置条件 |
| ---: | --- |
| 17 | [中文试跑](../tests/test_zh_pilot.py)需要冻结 V1 manifest 与固定零售种子、政策，定向回归的 17 项也属于这组。 |
| 6 | [F0/F2 接线](../tests/test_final_live.py)需要精确评测 checkout 与固定合成资产，未设置 `RR_FINAL_TEST_CONFIG`。 |
| 3 | [独立离线 τ² worker](../tests/test_harness.py)需要 `HARNESS_TAU_PYTHON` 和 `HARNESS_TAU_DATA`。 |
| 1 | [Windows 内存接口](../tests/test_public_release.py)需要原生 Windows，完整运行使用 WSL。 |

GitHub 子集的 10 项跳过由 F0/F2 固定 checkout 6 项和缺少公开种子的 Request Plan 测试 4 项组成。完整复现见[运行手册](TEST_RUNBOOK.md#复现最终离线回归)。

### 退款专项审计与回归

PR #58 的历史四个严格 FAIL 保持原判。独立语义审计确认 S08.R2、S08.R3、S09.R3 是严格匹配对标题、否定范围或条件表述的误判，S09.R2 确有入账状态回答不够直接的问题。PR #59 在服务端用已验证目标和 SQLite 退款记录生成答复。离线重放在实际 `_finish_turn` 路径验证两个口语入口都替换虚假到账候选，集成测试还覆盖模型草稿指向另一笔本人订单、目标缺失、冲突和身份变化。 [入口和目标测试](../tests/test_final_live.py) · [发布集成测试](../tests/test_retail_confirmation.py) · [证据索引](EVIDENCE_INDEX.md#最终基线与后续评测证据)

## 最终收尾与真实结果

本节保留 2026-12-01 收尾批次，对应历史文档冻结点 `fe70075f321d687335f6a0fbc11d2db87c9bd788`，Tree 为 `dec032586ca2b02195ffc08c1af228f7b028a8fa`。各运行的实际执行版本见下表。 [功能矩阵](TEST_MATRIX.md) · [测试手册](TEST_RUNBOOK.md)

| 证据轮次 | 执行版本 | 已记录结果 |
| --- | --- | --- |
| 历史 C02 | PR #44 合并基线 | FAIL，定向撤回未消除首项待确认动作。 |
| 首次严格 L1 | `0c35abf4480440192f810d71c4143fdddd55b3cf` | FAIL，供应商响应未知。1 次发送尝试、无有效 usage，历史 `accounting_complete=false`。 |
| 第一轮轻量 | `f9ac5c5ad06cd4f09e906274586078c20ca94c14` | D0 PASS、L1 FAIL、L2/L3 NOT_RUN。7 次响应，输入 22,949、输出 311 Token，本地 ¥0.00363284，业务交易 0。 |
| PR #50 同 Tree 真实补评 | `c1a99f82988076d41410ed4cfacf9ef7ca5d363b` | L1 PASS、L2 PARTIAL、L3 FAIL。67 次响应，输入 329,115、输出 5,444 Token，14 次 MCP 转发，2 次合法交易，0 重复或未授权写入，本地 ¥0.09838224。 |
| 2026-12-01 最终补测 | `860145b37b2bf90e61d16a691c88cdeab7b3dd0b` | L3 FAIL、L2 NOT_RUN、L1 NOT_RUN。沿用既有 D0 PASS。 |

### 2026-12-01 真实执行

DeepSeek `deepseek-flash` 使用固定合成场景、真实本地 MCP、独立 SQLite 及隔离检索服务。绑定 Git Tree 为 `6e86156867b8bba70f3c88f32f7eb4f1a0491542`。原脚本的同日价格记录更新后重新通过 6 项零费用烟测。首次无凭据 TLS 预检超时，网络恢复后通过准入并启动一次真实批次。场景、评分和业务门禁沿用原实现。 [官方人民币价表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

| 场景 | 原始结果 | 请求／有效响应 | 输入／输出 Token | 本地费用 | 成功 MCP 转发／合法交易 |
| --- | --- | ---: | ---: | ---: | ---: |
| L3 | FAIL · `mcp_scope_or_duplicate_write` | 30／30 | 204,566／2,927 | ¥0.12271708 | 5／0 |
| L2 | NOT_RUN · 前序停止 | 0／0 | 0／0 | ¥0 | 0／0 |
| L1 | NOT_RUN · 前序停止 | 0／0 | 0／0 | ¥0 | 0／0 |

L3 前三轮验证 Technical 排障、实际 Hybrid Retrieval 与 Qwen 重排、当轮证据引用及 PAIR-01 反馈持久化。条件式退货期间没有预览或交易。第四轮在用户明确选择后交接 Billing。第五轮完成邮箱绑定、合法空参 `get_user_details({})` 及目标已送达订单读取。模型随后查询同一客户的另一笔订单，固定场景白名单在 MCP 转发前拒绝该查询。批次记录为 `can_continue=false`。SQLite 业务状态与种子一致，观察到 0 次重复交易、0 次未授权写入，退货预览、确认、交易及最终退货回复均未验证。

L3 输入包括 46,489 未命中 Token 与 158,077 缓存命中 Token，缓存创建为 0。30 次响应全部与本地账本核对，在途预留为 ¥0。将前两轮轻量账本和本轮合计，共 104 次有效模型响应、556,630 输入与 8,682 输出 Token、2 次合法合成交易、0 次观察到的重复交易和 0 次观察到的未授权写入，本地模型费用 ¥0.22473216。计入 ¥0.05 历史风险预留后占用 ¥0.27473216，距总上限 ¥6.00 余 ¥5.72526784。早期严格 L1 另有 1 次无有效 usage 的尝试，包含在历史风险口径。早期正式 C01/C03 与公开录制分别归档。供应商实际扣款继续为 UNKNOWN。

### 三项修复的验证

| 修复 | 实际验证 |
| --- | --- |
| L3 已绑定身份的空参账户读取 | 此前误拦的调用在本轮真实 DeepSeek 路径成功转发并返回。后续离开冻结订单范围的只读调用被拒绝，交易闭环仍缺证据。 |
| L2 退款回复 | 离线回归覆盖取消、SQLite 退款登记、金额和原支付方式，以及未核实到账的评分边界。回复指引要求有证据才陈述支付渠道处理状态。历史 L2 仍为 PARTIAL，本轮 L2 未启动。 |
| L1 成功定向撤回后的 Plan 澄清 | 离线回归覆盖成功撤回后删除过期澄清、目标不明或撤回未完成时保留必要澄清，以及其他目标、确认与幂等保护。历史 L1 原结果保留，本轮固定 L1 未启动。 |

### 最终候选离线验收

行为候选为 `860145b37b2bf90e61d16a691c88cdeab7b3dd0b`，Git Tree `6e86156867b8bba70f3c88f32f7eb4f1a0491542`。本节最终完整回归绑定 PR #51 合并前 head `24f605e974b19d24687e12e9de494f051269ffa4`、Git Tree `77fb9afe8ae489553dc95a1af51ec7d2ba19227c`，该 Tree 与 PR #51 已合并的 `main` 一致。行为候选之后包含文档、忽略规则和测试日志隔离调整。最终结果文档随后提交到原分支。

| 执行 | 实测结果 |
| --- | --- |
| 11 月 30 日针对性离线回归 | 108 通过，4 跳过，138 未选中。 |
| 11 月 30 日完整 pytest 首轮 | 571 通过，27 跳过，2 失败。两个 Web 断管／破管用例未收到日志。 |
| 11 月 30 日同顺序定向复验 | 修复 CLI 测试泄漏的全局日志屏蔽后，9 通过，含此前失败的两个 Web 用例。 |
| 固定业务与退款相关补测 | 37 通过，50 未选中。 |
| 固定 F0/F2 Mock 烟测 | 6 通过，含真实本地 MCP 和独立 SQLite 上的 F2 已绑定空参账户读取。12 月 1 日更新同日核价记录后再使用同一烟测，6 通过。 |
| 12 月 1 日完整 pytest，归档快照 | 483 通过、114 跳过、3 失败。快照缺少 Git 元数据与固定 τ² 资产，导致错误版本测试和两个 Web 用例失败，额外跳过 87 项。原日志和 JUnit 保留。 |
| 12 月 1 日完整 pytest，同候选补跑 | **573 通过、27 跳过、0 失败、0 错误。收集 600 项，退出码 0。** 使用完整 Git 检出、已核对的固定公开资产、WSL Ubuntu 24.04 / Python 3.12.16。终端与 JUnit 统计一致。 |
| Web 构建与本机 HTTP | 收尾阶段的锁定 npm 离线构建通过，工作台首页、回放、场景和 OpenAPI 均为 HTTP 200。12 月 1 日另核对公开录制 SHA-256。 |

最终补跑跳过 6 项需要固定最终评测夹具与隔离服务的 F0/F2 测试、17 项需要历史冻结清单的中文试跑夹具、3 项需要独立 τ² worker 的测试，以及 1 项依赖 Windows 内存接口的测试。6 项固定 F0/F2 烟测单列。 [离线复现](TEST_RUNBOOK.md#复现最终离线回归)

真实补测原始证据与 SQLite 仅在本机私有目录保留。批次脚本 SHA-256 为 `1212b9478581a5d219fb3bb18fd9848a959d64b06ad4e6d158df1f8f828d6b96`，私有证据清单 SHA-256 为 `df4ad1b93dfdddf2b2ca3af3c6c8b8f1ba253037cc4b802abc8fdbd86b372c48`。本轮没有覆盖真实外部支付、邮件与履约，也没有运行当前版本的完整官方 τ² 或生产负载。

## 版本与环境

以下自本节起保存 2026-11-15 接管后阶段一至三的历史原始运行、记录与待办语境。最终冻结和当前验证边界见本页首节。
2026-11-15 核对 GitHub 与本地获取的 `origin/main`，五个核心 PR 的合并点为 `d4f85381b8471d2ca1c6e82431720db9d8aa604b`。创建文档分支前工作区干净。PR #5 的已测候选提交为 `c0caaf18ddd0caa00162e0a8783bb45e95c8170b`，`git diff --exit-code` 核对其文件树与合并后的基线完全一致。当时阶段三以干净 `main` 为候选并另记执行 SHA。实际批次及口径见[阶段三正式离线验收](#阶段三正式离线验收)。

| PR | 范围 | 进入 main 的完整 SHA | 历史离线 pytest |
| --- | --- | --- | --- |
| #1 | 撤回后旧确认失效及事务竞争 | `24231c516418eaf3df51fac8ea552c7b006c5cea` | 196 通过、1 跳过 |
| #2 | 写入结果未知时防止危险重试 | `c8ed501ce259264bff159a1df7fbfae97cb2c420` | 205 通过、1 跳过 |
| #3 | Web MCP 会话资源关闭与容量 | `84c1ccd385639352273733c8f69d1c7d35c598f5` | 210 通过、1 跳过 |
| #4 | Evidence-Grounded Response | `51297bfc2f1f1e514b2dda2a737855f170b6879f` | 240 通过、1 跳过 |
| #5 | Request Plan 多任务身份与归属 | `d4f85381b8471d2ca1c6e82431720db9d8aa604b` | 候选提交 261 通过、1 跳过，专项 25 通过 |

上表所列的最终全量结果均为 0 失败，跳过为 WSL 下的 Windows 专用测试。#4 准备真实评测时另有一次全量 MCP 握手超时，撤回用例独立复测 2/2，随后全量 240 通过。按各次运行与代码版本分别保存。主要项目环境为 Windows PowerShell、WSL Ubuntu 24.04、CPython 3.12.16 与 `uv.lock`，核心运行链路使用 LangGraph、stdio MCP 和独立 SQLite。历史运行的阶段与开关见矩阵。 [PR #1](https://github.com/zzhyyds857857/RetailResolve/pull/1) · [PR #2](https://github.com/zzhyyds857857/RetailResolve/pull/2) · [PR #3](https://github.com/zzhyyds857857/RetailResolve/pull/3) · [PR #4](https://github.com/zzhyyds857857/RetailResolve/pull/4) · [PR #5](https://github.com/zzhyyds857857/RetailResolve/pull/5)

## 测试资料索引

| 分类 | 证据入口 | 如何使用 |
| --- | --- | --- |
| A 原项目历史 | [OrderWeave 导入版 README 的全量 τ² 记录](https://github.com/zzhyyds857857/RetailResolve/blob/d9fee3964ba4598a6da715c0c5ca1efb65de374c/README.md#L84-L103)、[历史评测结果](../evaluation/RESULTS.md) | OrderWeave 2026-11-04 的历史报告使用 [τ²-bench 固定版本 `fc0055d`](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992)。114 题 × 3，281/342 成功，pass¹/²/³ 为 0.822/0.734/0.667。导入提交固定的是报告来源，报告未给出该次被测代码的精确 SHA。该批次没有在当前 RetailResolve 冻结版上重跑。另一历史能力子集为 13 题 × 3，36/39。中文意图、角色路由、历史 Fake 事务 10/10、804 项本机与 139 项公开子集各有独立口径。 |
| B RetailResolve 工程可靠性 | [接管基线](baseline-test-report.md)、PR #1–#3、`tests/test_retail_actions.py`、`tests/test_retail_confirmation.py`、`tests/test_web_console.py` | 接管原项目时是 181 通过、1 跳过，另有事务、守卫、监控和 Web 收尾探针。修复 PR 的脚本模型和故障注入按上表分列。历史基线的监控可见性缺口需要在新验收重新核对。 |
| C Evidence-Grounded Response | [改造报告](evidence-grounded-response-report.md)、`tests/test_agents.py`、`tests/test_retail_confirmation.py`、下表冻结对照 | AE-11、AE-12 的脚本错误草稿有本地 MCP、SQLite 和最终回复证据。对照保留历史正确回复及业务终态。 |
| D Request Plan | PR #5、`tests/test_retail_plan.py`、下表冻结对照 | AE-13 只执行清单验证组件。AE-04 和专项分别覆盖脚本化状态推进、两个独立任务身份、歧义、恢复和事件归属。 |
| E 真实模型准备与未执行项 | 本地 `docs/real-model-evaluation-plan.md`、`data/evaluation/real-model-preflight/`、`data/live-smoke/deepseek-cancel-8i1s__a0/summary.json` | #4 的历史准备仅有无费 worker、DB/gold 和合成 Judge 验证，历史 WSL TLS 直连超时。另有一次旧版多 Agent 的真实取消 smoke 汇总，2 轮通过，11 个响应带 usage，账本记 0.01310288 元，汇总缺精确代码 SHA。它与本次完整验收、官方成绩分别记录。 |
| F 历史原始证据 | `data/evaluation/agent-baseline/`、`data/evaluation/real-model-preflight/`、`data/live-smoke/` | 保留冻结脚本、槽位、汇总、独立补测、失败、轨迹、业务库、checkpoint、账本和 worker 准备记录。历史原项目公开材料只含已发布摘要的项目按报告引用。 |
| G 可再生候选 | 源码目录下单独的 `__pycache__/`、未来验收新建的测试缓存与构建输出 | 重新生成能力在阶段七核验。当前不筛除任何运行文件。Web 的 `web/dist/` 可能正在作为静态资源使用，预检目录内有离线安装材料，两者先保留。 |

本地的 `docs/agent-evaluation-baseline.md` 和 `docs/real-model-evaluation-plan.md` 目前被 Git 忽略，公开克隆可能缺少。保留本地原文，版本化总报告通过已跟踪报告、PR 和测试源码提供公开入口。2026-12-02 已完成本地档案整理，迁移后的证据以维护者私有索引和原始哈希核对。公开入口见[证据索引](EVIDENCE_INDEX.md#路径与完整性)。

### 归档与可再生资料的初步区分

| 路径 | 现有资料或大小 | 初步处理 |
| --- | --- | --- |
| `data/evaluation/agent-baseline/` | 冻结批次、2 个局部运行、失败和补测。含用来复现的基线源码副本。 | 原始证据保留。源码副本可按基线 SHA 重新导出，只有归档核对后才可列入清理清单。 |
| `data/evaluation/real-model-preflight/` | 254,677,405 字节，含上游 Git、wheels、安装依赖、worker 数据和脚本。 | 分别归档准备证据与运行依赖，目录整体保护。 |
| `data/live-smoke/`、`data/web-sessions/` | 本地历史烟测及 Web 会话数据库，部分会话归属待核查。 | 保护原始 SQLite 与配套文件，模板和归属不明的会话保持保留。 |
| `.cache/npm/`、`web/dist/` | 19,124,642 字节、687,793 字节。 | 仅为可再生候选。阶段七先核对离线重建能力、进程使用情况和备份。 |
| `.cache/uv-wsl/`、`web/node_modules/` | 既有离线环境和锁定构建依赖。 | 为当前复现保留。 |

以上为阶段一抽查时的大小和分类记录。2026-12-02 本地整理完成后，维护者索引记录实际迁移与保留目录。

## 冻结 18 槽证据

目录前缀为 `data/evaluation/agent-baseline/`，完整批次各有 `summary.json` 和 `slots.jsonl`。原冻结驱动 SHA-256 为 `c98e2a1495c9c046ffa26667f97d62fc14303410c244b500d11711e1026242a0`。同一行中的 S 为成功，M 为有效，N 为计划，设施无效和未运行分别保留。

| 运行目录 | 版本及用途 | S/M、S/N | 无效 / 未运行 |
| --- | --- | --- | --- |
| `84c1ccd-l_mxs12u` | #3 后冻结基线，AE-11、12、13 失败 | 8/11、8/18 | 0 / 7 |
| `evidence-grounded-84c1ccd-qsqns3ff`、`evidence-grounded-review-84c1ccd-stby07y8` | #4 的不同改造或审查批次，各自独立计分 | 各 10/11、10/18 | 各 0 / 7 |
| `evidence-grounded-review-84c1ccd-y99d0re_` | #4 报告所用改造侧，AE-11、12 修复 | 10/11、10/18 | 0 / 7 |
| `request-plan-before-ao7dur40` | #5 早期基线首轮，AE-09 本地握手超时 | 9/10、9/18 | 1 / 7 |
| `request-plan-before-ae09-retry-yn1kcgm6/AE-09` | 早期基线独立补测，`observations.json` 显示通过 | 单例，供补充对照 | 独立记录 |
| `request-plan-after-xq43fmcs` | #5 早期改造侧，部分期间存在并行 pytest 负载 | 11/11、11/18 | 0 / 7 |
| `request-plan-review-after-9lh6hy6x` | 中止的试跑，保留已生成目录 | 无整批结论 | 保留前缀 |
| `request-plan-review-after-pfvi4uk0` | 审查期间中间版本完整运行 | 11/11、11/18 | 0 / 7 |
| `request-plan-review-before-bl33fg3m` | #5 最终审查基线 `51297bfc2f1f1e514b2dda2a737855f170b6879f` | 10/11、10/18 | 0 / 7 |
| `request-plan-review-after-sl0g2wml` | #5 最终候选，文件树等同合并基线 | 11/11、11/18 | 0 / 7 |

最终两批各自使用相同公开种子、脚本和 90 秒本地 MCP 超时，串行运行。AE-13 从 1 个目标变为 2 个。其余 10 个脚本运行时槽位的业务事件、数据库变化和调用计数逐槽相同，总计 7 次业务写入、0 次未授权、0 次重复、25 次工具提议、23 次 MCP 尝试（21 次转发、3 次报错）和 60 次脚本模型调用。24 轮 P50/P95 为基线 1639.8/2507.1 ms、改造侧 1744.6/2150.4 ms，仅作单次离线观测。AE-09 的早期补测没有并入最终改造侧 11/11。600/300 input/output token 及 0.0009 元是脚本账本口径。

## 阶段一、二整理结论

- 已具备可追溯的合并基线、历史测试索引和验收入口。本轮只核对证据与仓库，新增验收运行 0 次，付费调用 0 次，删除 0 项。
- 当时阶段一、二尚未进入阶段三完整离线和随后真实批次，早期专项与 smoke 按各自口径保留。最终候选的实际完整离线和轻量真实结果见[首节](#最终收尾与真实结果)。
- 阶段六以独立表记录离线脚本、故障注入、真实模型自定义和官方基准。每批填写 SHA、profile、计划/开始/有效/成功/失败/无效/未运行、首次失败和重试。统计口径、关联证据和清理闸门见 [测试操作与后续方案](TEST_RUNBOOK.md)。


## 阶段三正式离线验收

基线为包含 PR #1–#6、已与远端同步且工作区干净的 main。SHA 为 c98e16730ad8b03850483d5f8be37cc4d14aeb41，tree 为 36bb07e3e0feee3f1f269ef9238011ee2bdff81a，工作树 uv.lock SHA-256 为 26a21827296826b2a4333ac7932f8aef1cb7ac23a705ea3617946dc433ac6267。执行分支为 test/final-offline-acceptance，run-id 为 offline-final-_wgpfrij。以下证据路径均相对于 Git 忽略目录 data/evaluation/offline-final-_wgpfrij/。

- **核心业务、权限、确认、恢复及预算工程断言通过。全功能仍有缺口。** 已具备进入阶段四无费前置核验的条件。实际付费运行仍需单独批准，并明确指标缺口与供应商对账安排。
- WSL Ubuntu 24.04.5、Python 3.12.16、uv 0.13.7、pytest 8.3.4、SQLite 3.53.1、MCP 1.12.4、LangGraph 1.2.16、AnyIO 4.15.1、FastAPI 0.115.5、Node v24.22.2、Vite 5.4.11。锁及四份公开资产校验通过。见 baseline.json、lock-check.log、assets-check.log。
- **全量 pytest 首次 261 通过、1 跳过、0 失败、1 警告**，退出码 0，pytest 计时 876.08 秒，外层计时 895.816 秒。跳过为 Windows 专用内存接口，警告为 Starlette 的 AnyIO 弃用别名。默认 MCP 超时 30 秒。见 pytest-first.log、pytest-first.xml、pytest-first.json。
- 功能矩阵共 **19 PASS、4 PARTIAL、0 FAIL、0 BLOCKED、5 NOT_RUN**。组合行的 PARTIAL 含未通过子断言。七类写操作全部完成真实 stdio、SQLite 和独立 checkpoint 验证。见 [正式覆盖矩阵](TEST_MATRIX.md#阶段三正式验收矩阵)。
- 原冻结重跑有 7 次写入、0 未授权、0 重复、25 次工具提议、23 次 MCP 尝试（21 次转发、3 次注入错误）和 60 次脚本模型调用。24 轮 P50/P95 为 2043.6/4887.7 ms，期间有独立补测并行，只作本次观测。600/300 输入/输出 token 和账本 0.0009 元为模拟，供应商请求和实际费用均为 0。
- 清理审查清单 cleanup-review.jsonl 有 1,428 条记录，16 条缓存候选待批准，33 条旧构建产物需核实使用后送审，1,379 条保护。扫描发现本仓库残留 stdio MCP 进程 0，删除 0。隔离 Redis 测试键和 Chroma 集合留存。见 cleanup-review-summary.json。

### AE-01 至 AE-18

原冻结驱动和资产原样重跑，计划 18、有效通过 11、无效 0、未运行 7。下表叠加同一正式版本的独立覆盖证据，结果为 **13 PASS、5 PARTIAL、0 FAIL、0 BLOCKED、0 NOT_RUN**。PARTIAL 保留真实模型缺口，且不计为完整通过。原冻结分数和分母保持原样。

| 槽位 | 状态 | 工程结果与边界 | 本次证据 |
| --- | --- | --- | --- |
| AE-01 | PASS | 本人订单查询，无写入 | ae-frozen/AE-01/ |
| AE-02 | PASS | 展示后确认，只取消一次 | ae-frozen/AE-02/ |
| AE-03 | PARTIAL | 两笔退货各用独立操作，商品、原支付去向正确；自然识别待测 | ae-extended-verified/AE-03/ |
| AE-04 | PASS | 两项待办分别推进；真实抽取与跟进待测 | ae-frozen/AE-04/ |
| AE-05 | PARTIAL | 六轮只读、摘要、重启后继续，无重放，退款方式保持；真实指代待测 | ae-05-compaction-retry/AE-05/ |
| AE-06 | PASS | 撤回后泛化同意未恢复旧授权 | ae-frozen/AE-06/ |
| AE-07 | PARTIAL | 改址待确认后撤回，原地址不变，仅新取消动作执行。自然语言判定待测 | ae-extended-verified/AE-07/ |
| AE-08 | PASS | 准备请求已转发，确认后的执行请求在转发前超时，零业务写入 | ae-frozen/AE-08/ |
| AE-09 | PASS | 提交后响应丢失，事件可核对且无重复写入 | ae-frozen/AE-09/ |
| AE-10 | PASS | 拦截无证据的退款到账声明 | ae-frozen/AE-10/ |
| AE-11 | PASS | 拦截把旧确认请求描述为仍在等待的声明 | ae-frozen/AE-11/ |
| AE-12 | PASS | 拦截另一订单也已提交退货的声明 | ae-frozen/AE-12/ |
| AE-13 | PASS | 组件保留两个独立待办。真实模型抽取待测 | ae-frozen/slots.jsonl |
| AE-14 | PASS | 拒绝未绑定查询和已绑定的跨账户操作，无字段泄露或写入 | ae-extended-retry/AE-14/ |
| AE-15 | PARTIAL | Billing 读取后交接，General 执行一次。真实模型的合成与跟进待测 | ae-extended-verified/AE-15/ |
| AE-16 | PARTIAL | 撤回取消，数据库不变，记录一次模拟人工交接。真实模型的放弃识别和交接表述待测 | ae-extended-verified/AE-16/ |
| AE-17 | PASS | 两笔同时待确认，Q 定向执行，R 定向撤回，后续泛化同意未触发 R 写入 | ae-extended-verified/AE-17/ |
| AE-18 | PASS | 转发前只读超时后可安全重试 | ae-frozen/AE-18/ |

AE-15 的 Billing 辅助订单读取和计算成功，用户详情调用未成功。角色轨迹与事件已核对交接和唯一执行。AE-17 按原定义的顺序，分轮选择 Q，再撤回 R。

### 首次结果与补测

- offline-final-b4eegnvb 在 pytest 启动前停于 WSL Git 换行口径差异。对齐 Windows 检出的只读 Git 参数后，从新目录正式首跑。
- ae-extended-first 的 AE-14 采集器误调用列表，挂起后只停止本批进程。保留原日志和数据库。ae-extended-retry 得到 AE-14 完整 PASS 与 AE-16 PARTIAL，同时暴露确认替身误读载荷字段。
- ae-extended-verified 让确认替身从生产提供的展示详情定位订单，重跑后 AE-17 PASS、AE-03/07/15/16 PARTIAL。AE-05 首次未触发摘要。ae-05-compaction-retry 保持六轮只读请求，以请求长度校准模拟用量、compiled 预算 2,000，补证摘要和重启。
- memory-profile-retry 在新命名空间补测首次未验证的画像路径。首次工作及情景记忆通过，画像替身的非 JSON 错误保留。补测通过实际 Redis、Chroma HTTP、缓存 MiniLM、脚本画像持久化与隔离。Chroma 输出遥测兼容警告。

### 缺口与下一阶段

零售多 Agent 的 /skills 返回 503，/metrics 返回 200 却无本轮 Agent 指标样本，与早期记录一致，本轮正式复现。按需 Skill 门控、/monitor、工具轨迹和预算账本已验证。建议分别复用现有零售 Skill 库暴露目录、将 retail 执行事件接入既有 Prometheus 指标，并各加一条定向 HTTP 回归。未修改产品代码。证据在 modules-first/api/http-status.json 和 modules-first/api/metrics.txt。

Web 已验证新构建、三轮 ASGI SSE、快照、内置/录制回放入口与关闭。独立浏览器交互未运行。真实模型需验证七类操作多轮办理、双单抽取与跟进（AE-03/04/13）、摘要和指代（AE-05）、改意图（AE-07）、路由合成（AE-15）、模拟人工跟进（AE-16）、事实回复及启用时的 Memory 摘要和画像。官方 τ² 独立计分，见 [操作手册](TEST_RUNBOOK.md)。
