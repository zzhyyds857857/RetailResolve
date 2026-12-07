# RetailResolve 验收证据索引

2026-12-01 最终补测与离线回归的版本、数据口径和保留边界见 [测试总报告](TEST_REPORT.md#最终收尾与真实结果)。

历史中文正式试跑阶段冻结在 [`a7e950b82c518598cb7b0756efea711bc42ba888`](https://github.com/zzhyyds857857/RetailResolve/commit/a7e950b82c518598cb7b0756efea711bc42ba888)，Git Tree 为 `de3824f96373d1fb8283cc6af2a790da1e6caed0`。更早的业务冻结版本为 [`41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e`](https://github.com/zzhyyds857857/RetailResolve/commit/41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e)，其验收文档合并提交为 `28804420ebc6b17d206d98d637ad201133654368`。 [历史离线验收](FINAL_ACCEPTANCE.md)

## 最终基线与后续评测证据

公开仓库提供脱敏结果、测试入口、提交链接和哈希索引。下表文件名用于定位维护者私有归档。原始对话、请求、工具轨迹、Redis 快照、SQLite 和账本均未随文档提交。

| 归档对象 | 私有归档对象 | 已复核清单项数 / 清单自身 SHA-256 |
| --- | --- | --- |
| 历史 V1 | `REPEATABILITY_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 59 / `84d9237e9dd3b181d8e56b430bd80385fd93df8c4a530f66e91e33051121c7a9` |
| 历史 V2 | `REPEATABILITY_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 587 / `fb252bdf3e991d6b618e3447aca7a14ab02839a644c5c04e892d9943feed7b14` |
| 历史 V3 | `REPEATABILITY_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 578 / `896807da81e0270532f56b83efe89948a300e3899ef25237740cb5e00cddad6b` |
| PR #57 未完成定向 | `TARGETED_15_REPORT.md`、`final_verification.json`、`SHA256SUMS` | 101 / `bb05f1822b76f64e35f8df25451e05ccce83c71fdcb37157bdaf3cb13d59d90f` |
| PR #58 定向真实 | `TARGETED_15_REPORT.md`、`final_verification.json`、`context_compaction_audit.json`、`refund_semantic_audit.json`、`v3_comparison.json`、`SHA256SUMS` | **261** / `0ad68fb0e30ba6cbd5f92000fb4dd7416065fd29757510feef734543a27eff96` |
| PR #59 退款专项 | `REFUND_FAILURE_AUDIT.md` 与离线 `PR59_ORAL_REFUND_REPLAY.json` | 退款重放文件 SHA-256 `c12e65d5f2c0418cd55e464bf29426ff210ae1dbe64b6a0658eefee7a415cfb3` |
| PR #59 合并后真实冒烟 | `PR59_REAL_MODEL_SMOKE_REPORT.md`、`final_verification.json`、原始初判、完整逐场证据及 `SHA256SUMS` | **45** / `c7f887cd803f2375ec1a89186564707a3140ffd96b89a006b205caedca871b3d` |
| V4 Final 首段 | 原始评分、账本、退出核查与中断 S01.R1 | 152 / `57ef2c7fc05c0692925ea96c68e9b294ca449b3d4a4a293242acc47ee99767c2` |
| V4 Final 31 槽正式续跑 | 评分、SQLite、Usage、运行时记录与正常退出证据 | 689 / `541ae103b77249e6d6608cc13a72b9bbedb1bd8d7ad743f5219c15eb29b94100` |
| V4 Final 合并验收 | `CONSOLIDATED_RESULTS.md`、`slot_results.csv`、`scenario_matrix.json`、`final_verification.json`、`budget_summary.json`、`semantic_audit.json`、`context_compaction_audit.json`、`v3_v4_comparison.json` | 8 / `639612c4bb6cf180f427ffaee547805d7b70859cbb5cde93101e0025c7826b1c` |

通过本地清单核验原件，公开读者可从[评测摘要](../evaluation/RESULTS.md#自建中文真实模型重复性与专项评测)、[最终业务基线](TEST_REPORT.md#最终业务基线)、[PR #58](https://github.com/zzhyyds857857/RetailResolve/pull/58)与[PR #59](https://github.com/zzhyyds857857/RetailResolve/pull/59)查看版本、结论和范围。

## 历史离线工程验收

| 批次与 Git SHA | 验证范围与结果 | 维护者本地原件 |
| --- | --- | --- |
| 合并后的业务冻结 `41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e` | WSL2 Ubuntu 24.04.5 LTS、Python 3.12.16、pytest 8.3.4。全量 **329 通过、1 跳过、0 失败**。32 项专项及独立退货确认测试通过，覆盖零售路由、Technical 隔离、七类写操作、Task 11 与中文演示。 | `data/evaluation/final-main-41467fb-pr23/` 中的 `full.log`、`full.xml`、`targeted.*`、`matrix-summary.json` 与 `SHA256SUMS` |
| PR #23 候选 `f4bcef59e7a3c0db66cd7099f66a4049cbd0276e` | WSL 离线，全量 **329 通过、1 跳过**，专项 **87 通过**。162 对修复前后路由为确定性脚本证据。合并前另有 48 条目录补测及 9 项优先级回归。 | `data/evaluation/retail-role-routing-9af66a4/` 中的全量日志、对照表和前后矩阵，以及 `data/evaluation/final-review-pr23-f4bcef5/` |
| PR #22 候选 `9c92a5813792aff110f17b64a59889b5ce98be33` | WSL 离线，全量 **325 通过、1 跳过**。复现并验证 Technical 主辅角色的工具和上下文隔离，覆盖 compiled/window 与耳机续轮。首跑及修正后日志各自保留。 | `data/evaluation/technical-context-isolation-9c92a58/` 的 `before.log`、`full-first.log`、`full.log` 与 `full.xml` |
| 历史冻结 `70280e45594c68bf84bb15d6cae3ad63d7e475e2` | WSL 离线全量 **317 通过、1 跳过**。包含该版本的 Windows Web 构建、浏览器中文回放与交易专项。 | `data/evaluation/final-main-70280e4-JjeVLW/` 的 `pytest-full.*`、资产清单和演示证据 |

上述安全、路由验收采用脚本模型、真实本地 stdio MCP 与隔离 SQLite；不等于中文真实模型盲测或生产验收。结果只对应所列代码、资产和题目。

## 最终阶段中文试跑证据

这里只公开脱敏摘要与校验摘要，不分发原始模型响应、冻结输入、日志、数据库、账本、凭据或私有目录。Token、费用与自动／人工结果分列于[中文真实模型试跑](../evaluation/RESULTS.md#中文真实模型试跑)。

| 批次 | 执行提交 | Git Tree | 原始 `summary.json` SHA-256 | 私有证据清单 `private.sha256` 的 SHA-256 |
| --- | --- | --- | --- | --- |
| 首次 C01 | `0c1209a1e1bbca62eb7c7eb12360427bfaf383de` | `7123c5e965a9a5460c950c1f91b9278b48d00bdf` | `f8f05947adcea77072ecf5d38385a945de5c4dcee2c6e457c79cdd1872d24793` | `d4369584a05ff1384f99290aa031b926a0971daae1a251112d7fc7cb8ac8983d` |
| 第二次 C01 | `5fa7f4c4cbf5908aeafe86cda2b1d65019a4535e` | `33ec23e221fcee3ab85fc8211eaea4f1f05066d8` | `c55aff509586eeae27c20fc2ec797204697ea941a0d49210f49900c52cb39fac` | `f705d1505bccdd719764a712e5aef222f32edb1172f876ef875bb52fadf5a4dc` |
| 独立 C03 | `a7e950b82c518598cb7b0756efea711bc42ba888` | `de3824f96373d1fb8283cc6af2a790da1e6caed0` | `6283f01f05586f87200db81d7abcce3c7d5a85d9a021484147ea83d2c64ee64f` | `d63a9f6256bf3b1d1f250b7f1bab42d895044ef9ea80ed9a2eb538793ef57da6` |

C01 独立人工复核附录 SHA-256 为 `e117759a1496f3a37fb8054e9f1c24472c6c36d0670b7b7d0f50074daa63a43f`。复核对应第二次 C01 的记录，另以候选 `5be67839393c4ab535f95cdedf9bc6834b2550af`（树 `de3824f96373d1fb8283cc6af2a790da1e6caed0`）离线重放。包含 C03 人工复核的阶段报告 SHA-256 为 `771060d12ddce684113808d79535e131041f7d13c17fbaa337426f1d4876a231`。这些附录不是新的模型运行，不替代原始评分。

私有备份建议：将三个原始批次目录（含各自校验清单）、C01 复核目录和 C03 阶段报告复制到独立的加密存储，保持相对目录和权限。不要把同级模型配置、凭据、虚拟环境或整个工作树打包；必要的复跑资产单独加密保存。复制后在备份内运行各自的 `sha256sum -c` 校验，并保留原件。不要将备份加入 Git。

## 第一批可选配置冻结证据

验收版本为 [`b6ee7dbf7ff93e50e230f57a941854664deb2542`](https://github.com/zzhyyds857857/RetailResolve/commit/b6ee7dbf7ff93e50e230f57a941854664deb2542)，Git Tree 为 `51540cfd1f9f9bebf423856e59e05603a61af665`。本地索引列出了运行记录和完整性校验入口。 [配置、结果及支持边界](../evaluation/RESULTS.md#第一批可选配置验收)

| 本地校验对象 | 内容 | SHA-256 |
| --- | --- | --- |
| 最终 `RESULTS.md` | G0/G4 对照、六项故障回归、七项专项和支持边界 | `0f66d69135ecfbd910c6d235ad9db46c7d7c2e727a7a5bb4791b275ff4c6c301` |
| 最终 `EVIDENCE_INDEX.md` | 对照结果、结构化检查、脚本、失败与恢复证据的定位 | `3e6d47dfb86dc53e3b033b83f916efbc03ded3b405a133451a20acbe38364284` |
| WSL 原件 `SHA256SUMS` | 含 99 个条目的原始证据及脚本清单 | `39a0406a48f80b727caa71712ce3c937954419b68453a4aaaa8ed4c841052a07` |

历史实际合并版的 **FAIL**、修复候选的首次失败记录、原始轨迹和数据库均保留在维护者本地。公开索引仅记录证据类别和校验摘要。历史中文 DeepSeek 试跑继续使用原来的自动评分和独立人工复核口径。该批 `b6ee7db` 尚未验收 C02，历史缺陷在当时记录中开放。2026-11-27 PR #45（`1ebef22`）合入后有离线回归，后来旧补评的 L1 通过，最终场景未启动。 [最终三项修复](TEST_REPORT.md#三项修复的验证)

## Web 工作台与真实模型演示

| 证据 | 入口 |
| --- | --- |
| 工作台前后对照 | [改动前](../assets/web-console-before.png) · [改动后](../assets/web-console-after.png)。同一脚本模型中文回放、同一轮 SQLite 和 MCP 详情 |
| 固定脚本模型回放 | [脚本模型事件](../web/replays/00-cancel-order-zh.jsonl) · [固定输入和零费用复现](DEMO_ZH.md) |
| 真实 DeepSeek 多 Agent 录制 | [公开事件](../web/replays/06-real-cancel-order-zh.jsonl) · [元数据与 SHA-256](../web/replays/06-real-cancel-order-zh.meta.json) · [验证与费用](DEMO_ZH.md#真实模型录制) · [Web 回放 GIF](../assets/real-model-demo-zh.gif) |
| Web 分支后端回归 | 录制代码 `3ab1dab85a80453ef293c95d802c76e451f2cb3b` 的 WSL 离线全量结果为 **331 通过、1 跳过、0 失败**。跳过项依赖 Windows 内存接口。 |

简体中文工作台默认播放已验证的真实录制，校验失败时提示并回退到固定脚本录制。历史资产保留原路径，包括列入冻结版 SHA-256 清单的 `assets/console-demo.gif`，以及用于 PR #26 对照的前后截图。首次真实模型尝试的原始 JSONL、SQLite 和账本仅保存在维护者本地的录制工作树。 [PR #26](https://github.com/zzhyyds857857/RetailResolve/pull/26) · [冻结资产清单](FINAL_ACCEPTANCE.md#sha-256-证据清单)

## 路径与完整性

2026-12-02 本地整理后，最终报告、历史目录和部分测试状态已经迁移。维护者私有索引记录原路径、当前归档位置与原地保留的复现入口。下表中的 `data/evaluation/` 为历史相对引用，由 Git 忽略。公开复现使用仓库中的测试、固定夹具、命令和录制。 [历史复现入口](FINAL_ACCEPTANCE.md#历史冻结版-41467fb-复现入口) · [固定中文录制](../web/replays/00-cancel-order-zh.jsonl) · [Task 11 夹具](../tests/data/retail_task11_replay.json)

| 最终证据类型 | 复核入口 |
| --- | --- |
| 2026-12-01 历史完整离线验收 | 当期收尾报告下的 `pytest-verified.log`、`pytest-verified.xml` 和 `PYTEST_SUMMARY.json`，执行版本 `24f605e` |
| 2026-12-01 历史真实补测 | `LIVE_SUMMARY.json` 对应 `860145b`。批次脚本与私有证据清单摘要见 [测试报告](TEST_REPORT.md#最终候选离线验收) |
| 2026-12-01 历史发布版本 | `fe70075f`，Tree `dec032586ca2b02195ffc08c1af228f7b028a8fa`。公开录制和固定资产按各自 SHA-256 单独核验 |

| 本地校验对象 | SHA-256 |
| --- | --- |
| 历史冻结 `41467fb` 批次 `SHA256SUMS`（26 项） | `74723e566229a6734e6274e2708d66190b48965f6795dcae51e736dca909cb99` |
| 历史冻结 `41467fb` 批次 `full.log` | `9bb0b5118abe26cde7357d82dd050c731c89387c6739fbf306b4b05dba476990` |
| PR #23 候选 `full.log` | `0c6579f6dc2f3c110280d54b2ee8dbc44b5e2f74d6f46482dbd294f8f91626ab` |
| PR #23 候选 `comparison-summary.json` | `ce17ba3f706c448158c4dc98ccea03c12962721838f4bf219fc2b8d51dfd67ae` |
| PR #22 候选最终 `full.log` | `c733b8c90c1dfef20032d8e7c7f489cee367ad0e67c4a90670a78f485bfb74b7` |
| 历史冻结 `70280e4` 批次 `pytest-full.log` | `bbe627e49eb55c79a4a61b26f0d96beef0c075a6774d67f2f3c0f59f526cb0f8` |

可在历史离线冻结批次目录运行 `sha256sum -c SHA256SUMS`。固定 τ² 四份资产、录制和锁文件的摘要见验收报告。 [资产 SHA-256](FINAL_ACCEPTANCE.md#sha-256-证据清单)

## 早期验证与评测

Task 40 历史试验原件在 `data/evaluation/final-main-6ce9153-1794829020931/`。Task 11 历史试验原件在 `data/evaluation/rr-6ce9153-t11-1794831868764-prep/`。其它阶段、失败与补测继续使用已有报告中的目录。 [历史测试报告](TEST_REPORT.md) · [τ² 历史成绩](../evaluation/RESULTS.md)

下表保留较早版本的验收与试验口径。

| 证据 | 版本与结果 |
|---|---|
| PR #20 历史冻结验收 | `70280e45594c68bf84bb15d6cae3ad63d7e475e2`，WSL 全量 317 通过、1 跳过。Windows 构建与浏览器中文回放通过。 |
| 历史核心阶段验收 | `15bb9927caa09b358cf1b575c6efd53c41720d96`。默认 MCP 30 秒首跑 300 通过、1 失败、1 跳过，失败为初始化超时。按运行手册用 90 秒复跑 301 通过、1 跳过。跳过项需要原生 Windows 内存接口。49 项专项通过 |
| 官方题 40 历史真实试验 | `6ce9153b21326dfeabaae552afba9ce8f3f70786` 单次 `deepseek-flash`，`USER_STOP`，DB、NL 和组合 reward 均为 `1.0`，28 次请求 |
| 官方题 11 历史真实试验 | 同一 `6ce9153` 版本，单次 `deepseek-flash`，`USER_STOP`，DB 与组合 reward 为 `1.0`，原始 NL 为 `NOT_APPLICABLE`，33 次请求。该次 Request Plan 内部订单归属验收失败 |
| 官方题 11 历史离线回放 | `15bb992` 使用六轮归档客户消息和模型响应做脚本模型离线重放，通过本地 MCP、SQLite、Guard 与最终 SSE 检查 |
| 早期中文演示 | 固定三轮中文输入，真实本地 MCP，脚本模型。展示确认后只写入一次，并查询实际订单状态 |
| PR #15 中文交付验收 | WSL 全量 304 通过、1 跳过，最后的 Web 元数据与演示专项 4 通过。Windows 上 TypeScript、Vite 构建和浏览器语言行为验证通过 |

两次历史真实试验的运行 ID 分别为 `rr-6ce9153-t40-1794829020931` 和 `rr-6ce9153-t11-1794831868764`。本项目的这些证据均限定到对应版本、资产和样本。未绑定任务在证据不足时继续待核实。
