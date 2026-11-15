# RetailResolve 测试总报告

此页登记阶段一与二核对的已有证据和待验收范围，阶段三结束后补写当前版本的实测结果。配套文档为 [功能覆盖矩阵](TEST_MATRIX.md) 和 [测试操作与后续方案](TEST_RUNBOOK.md)。

## 版本与环境

2026-11-15 核对 GitHub 与本地获取的 `origin/main`，五个核心 PR 的合并点为 `d4f85381b8471d2ca1c6e82431720db9d8aa604b`。创建文档分支前工作区干净。PR #5 的已测候选提交为 `c0caaf18ddd0caa00162e0a8783bb45e95c8170b`，`git diff --exit-code` 核对其文件树与合并后的基线完全一致。阶段三使用文档 PR 合入后同步的干净 `main`，另记实际验收 SHA 和有效配置。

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
| A 原项目历史 | [README 的全量 τ²](../README.md#full-τ²-bench-retail-2026-11-04)、[历史评测结果](../evaluation/RESULTS.md) | README 记载 114 题 × 3，281/342 成功，pass¹/²/³ 为 0.822/0.734/0.667。另一历史能力子集为 13 题 × 3，36/39。中文意图、角色路由、历史 Fake 事务 10/10、804 项本机与 139 项公开子集各有独立口径。保留版本与资产限制。 |
| B RetailResolve 工程可靠性 | [接管基线](baseline-test-report.md)、PR #1–#3、`tests/test_retail_actions.py`、`tests/test_retail_confirmation.py`、`tests/test_web_console.py` | 接管原项目时是 181 通过、1 跳过，另有事务、守卫、监控和 Web 收尾探针。修复 PR 的脚本模型和故障注入按上表分列。历史基线的监控可见性缺口需要在新验收重新核对。 |
| C Evidence-Grounded Response | [改造报告](evidence-grounded-response-report.md)、`tests/test_agents.py`、`tests/test_retail_confirmation.py`、下表冻结对照 | AE-11、AE-12 的脚本错误草稿有本地 MCP、SQLite 和最终回复证据。对照保留历史正确回复及业务终态。 |
| D Request Plan | PR #5、`tests/test_retail_plan.py`、下表冻结对照 | AE-13 只执行清单验证组件。AE-04 和专项分别覆盖脚本化状态推进、两个独立任务身份、歧义、恢复和事件归属。 |
| E 真实模型准备与未执行项 | 本地 `docs/real-model-evaluation-plan.md`、`data/evaluation/real-model-preflight/`、`data/live-smoke/deepseek-cancel-8i1s__a0/summary.json` | #4 的历史准备仅有无费 worker、DB/gold 和合成 Judge 验证，历史 WSL TLS 直连超时。另有一次旧版多 Agent 的真实取消 smoke 汇总，2 轮通过，11 个响应带 usage，账本记 0.01310288 元，汇总缺精确代码 SHA。它与本次完整验收、官方成绩分别记录。 |
| F 待归档原始证据 | `data/evaluation/agent-baseline/`、`data/evaluation/real-model-preflight/`、`data/live-smoke/` | 保留冻结脚本、槽位、汇总、独立补测、失败、轨迹、业务库、checkpoint、账本和 worker 准备记录。历史原项目公开材料只含已发布摘要的项目按报告引用。 |
| G 可再生候选 | 源码目录下单独的 `__pycache__/`、未来验收新建的测试缓存与构建输出 | 重新生成能力在阶段七核验。当前不筛除任何运行文件。Web 的 `web/dist/` 可能正在作为静态资源使用，预检目录内有离线安装材料，两者先保留。 |

本地的 `docs/agent-evaluation-baseline.md` 和 `docs/real-model-evaluation-plan.md` 目前被 Git 忽略，公开克隆可能缺少。保留本地原文，版本化总报告通过已跟踪报告、PR 和测试源码提供公开入口。仓库中的历史 README 叙述留待最终结果齐备后整理。

### 归档与可再生资料的初步区分

| 路径 | 现有资料或大小 | 初步处理 |
| --- | --- | --- |
| `data/evaluation/agent-baseline/` | 冻结批次、2 个局部运行、失败和补测。含用来复现的基线源码副本。 | 原始证据保留。源码副本可按基线 SHA 重新导出，只有归档核对后才可列入清理清单。 |
| `data/evaluation/real-model-preflight/` | 254,677,405 字节，含上游 Git、wheels、安装依赖、worker 数据和脚本。 | 分别归档准备证据与运行依赖，目录整体保护。 |
| `data/live-smoke/`、`data/web-sessions/` | 本地历史烟测及 Web 会话数据库，部分会话归属待核查。 | 保护原始 SQLite 与配套文件，模板和归属不明的会话保持保留。 |
| `.cache/npm/`、`web/dist/` | 19,124,642 字节、687,793 字节。 | 仅为可再生候选。阶段七先核对离线重建能力、进程使用情况和备份。 |
| `.cache/uv-wsl/`、`web/node_modules/` | 既有离线环境和锁定构建依赖。 | 为当前复现保留。 |

以上为阶段一抽查大小和分类。阶段七在最终备份之后重新生成逐文件清单并申请删除批准。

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

## 当前验收结论

- 已具备可追溯的合并基线、历史测试索引和验收入口。本轮只核对证据与仓库，新增验收运行 0 次，付费调用 0 次，删除 0 项。
- 当前主线全功能离线验收待阶段三。真实模型功能测试和官方 τ² 测试都是未运行，当前成功率、Token、实际费用和延迟为待测。历史专项或真实 smoke 的口径见上表。
- 阶段六以独立表记录离线脚本、故障注入、真实模型自定义和官方基准。每批填写 SHA、profile、计划/开始/有效/成功/失败/无效/未运行、首次失败和重试。统计口径、关联证据和清理闸门见 [测试操作与后续方案](TEST_RUNBOOK.md)。
