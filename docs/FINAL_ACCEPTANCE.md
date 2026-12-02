# RetailResolve 最终离线验收

> 本页保存 `41467fb` 与 `70280e4` 的历史离线验收。2026-12-01 最终候选的完整 pytest 与真实补测见[测试总报告](TEST_REPORT.md)。

本页保留早期离线验收，不代表当前轻量配置的重新验收。最终阶段版本与真实试跑另见[证据索引](EVIDENCE_INDEX.md#最终阶段中文试跑证据)和[评测结果](../evaluation/RESULTS.md#中文真实模型试跑)。

## 历史业务冻结版本 41467fb

本轮离线验收在 Asia/Shanghai 时间 2026-11-17 23:58 至 2026-11-18 00:16 执行。被测业务代码为 [`41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e`](https://github.com/zzhyyds857857/RetailResolve/commit/41467fbef6fcc44aa80a8e30f80464a4ad0cbb2e)，即 [PR #23](https://github.com/zzhyyds857857/RetailResolve/pull/23) 人工合入后的 `main`。其 Git tree 为 `22453549f928394b4d917f73c2e8237b8f640cb5`，与已审查的候选提交 `f4bcef59e7a3c0db66cd7099f66a4049cbd0276e` 一致。文档 PR 的提交 SHA 单独记录。

| 范围 | 合并后实测 |
| --- | --- |
| 运行环境 | WSL2 Ubuntu 24.04.5 LTS，Python 3.12.16，pytest 8.3.4。业务回放使用隔离 SQLite、真实本地 stdio MCP 和脚本模型。 |
| WSL 全量 pytest | **329 项通过，1 项跳过，0 项失败**。跳过项依赖 Windows 专属内存接口。 |
| 专项回归 | **32 项通过**，另有 **1 项退货确认与幂等检查通过**。覆盖三条零售路由入口、旧通用评分与协作、待确认和撤回、人工交接、监控降级、Technical 工具权限与完整模型请求隔离、有限耳机多轮，以及七类交易写入。 |
| 确定性路由 | PR #23 基线与修复的 **162 对**记录来自固定分类响应、受控语义接受／拒绝和脚本支持证据。合并后重跑同一矩阵的 **162 条**，角色、路径和实际工具结果逐条一致。旧通用客服正向用例实际调用 `lookup_error_code`。 |
| 目录补测 | 合并前后各 **48 条**。General 在有目录上下文时实际成功读取目录 54 次、读取本人订单 12 次，政策与订单混合请求无额外角色。缺少目录上下文的 12 条请求先索取编号。问型号或比较两款耳机时由 General 处理属于当前保守路由的非阻塞行为。 |
| 固定回放 | Task 11 六轮 SSE 回放、中文固定演示及撤回变体通过。Task 11 的两笔退货有持久化证据，无法唯一对应编号任务的归属仍待核实。 |
| 完整性 | [四份固定资产及关键证据](#sha-256-证据清单) 已核验。 |

本轮证据覆盖脚本模型驱动的生产工作流、SQLite 状态和本地 MCP 结果。162 对路由对照、合并后路由重跑和目录补测均为确定性脚本测试。真实语义模型接受率、付费模型效果、生产知识库和外部系统待验证。Windows Web 构建与浏览器回放的记录见历史冻结版。

## SHA-256 证据清单

官方 τ² 资产固定在上游提交 `fc0055dc4e0a316c3f83133267fbd6faaa770992`。本地验收目录与实际 WSL worker 使用的数据均按固定版本核对。

| 固定文件 | SHA-256 |
| --- | --- |
| `db.json` | `413a65160adbdb5fde0ffc0015c49b6d70250b10c18128de169b597af7766765` |
| `policy.md` | `2c9652afbce57d6e087768d37cda64d31c53d50b3e3225cfdb791bac66466467` |
| `tasks.json` | `8e03ebce7901bd6218e7a7dc3105faa9324091a68058f7fe61c65262868812e8` |
| `LICENSE` | `e67c5aa0074dfcaefd3c3a1aedb94cb539234aecd15d5a972574e3200e6252fe` |
| `tests/data/retail_task11_replay.json` | `78857ad1afbd3bd93233f451d77e82ebd2a64e04c3c4a9f0932d76d385ecc3ab` |
| `assets/demo-zh.gif` | `b83d571d08646caf0a2f3623263d842ba480cff5491a2d64442b7a1afcbd9d95` |
| `assets/console-demo.gif` | `94d6af119d8f88e1dc013d020480f362afd3295c2f30f9055274ade759e14526` |
| `uv.lock` | `f9a2d6f3396a743076cee391d03e8435c662c9651bf828a6898f9006079ce414` |
| `web/package-lock.json` | `e13b968e4145519b71ab1f91caf0701aa044698d4b1fa71b42e011f858a32b71` |

维护者本地证据目录为 `data/evaluation/final-main-41467fb-pr23/`。其中 `SHA256SUMS` 汇总测试日志、JUnit、探针脚本、路由矩阵、资产摘要及运行元数据，清单自身摘要为 `74723e566229a6734e6274e2708d66190b48965f6795dcae51e736dca909cb99`。可在该目录运行 `sha256sum -c SHA256SUMS`。PR #23 的原始前后矩阵与合并前检查分别保存在 `data/evaluation/retail-role-routing-9af66a4/` 和 `data/evaluation/final-review-pr23-f4bcef5/`。

## 历史冻结版 41467fb 复现入口

在干净的冻结提交上使用锁定依赖。预先准备完整的上游 `data/`，其中用户模拟器指南也是 τ² worker 启动所需的数据。把以下路径替换为本地路径，再执行离线测试。

```bash
uv run --locked --offline python -B -m evaluation.prepare_assets
export HARNESS_TAU_PYTHON="/path/to/tau-venv/bin/python"
export HARNESS_TAU_DATA="/path/to/pinned-tau2-bench/data"
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
unset ANTHROPIC_API_KEY OPENAI_API_KEY DEEPSEEK_API_KEY GOOGLE_API_KEY LANGCHAIN_API_KEY
scratch="$(mktemp -d)"

uv run --locked --offline python -B -m pytest -q -rs -p no:cacheprovider \
  --basetemp "$scratch/full" tests
```

```bash
uv run --locked --offline python -B -m pytest -q -p no:cacheprovider \
  --basetemp "$scratch/focused" \
  tests/test_agents.py::test_retail_role_selection_after_intent \
  tests/test_agents.py::test_legacy_chinese_software_error_runs_technical_tool \
  tests/test_agents.py::test_composite_request_routes_explicit_billing_signal_as_supporting_agent \
  tests/test_agents.py::test_monitor_penalty_falls_back_to_general_agent \
  tests/test_context_engine.py \
  tests/test_retail_confirmation.py::test_technical_tool_isolation_over_real_mcp \
  tests/test_retail_confirmation.py::test_technical_context_isolation_over_real_mcp \
  tests/test_retail_confirmation.py::test_technical_earbuds_progress_over_real_service \
  tests/test_retail_confirmation.py::test_chinese_confirmation_and_scoped_withdrawal \
  tests/test_retail_actions.py::test_each_write_kind_main_path \
  tests/test_retail_actions.py::test_confirmed_execution_happens_once \
  tests/test_retail_task11_replay.py tests/test_demo_zh.py
```

候选提交 `9c92a58` 的离线全量为 **325 项通过，1 项跳过**，候选提交 `f4bcef5` 为 **329 项通过，1 项跳过**。这两次分支成绩分别保留在 [PR #22](https://github.com/zzhyyds857857/RetailResolve/pull/22) 和 [PR #23](https://github.com/zzhyyds857857/RetailResolve/pull/23)。下面保留 PR #20 合入后的历史冻结报告及原有成绩。

## 历史冻结版 70280e4

### 冻结版本与环境

本报告记录 2026-11-17（Asia/Shanghai）对 RetailResolve 虚构零售沙箱的离线验收。被测业务代码为 [`70280e45594c68bf84bb15d6cae3ad63d7e475e2`](https://github.com/zzhyyds857857/RetailResolve/commit/70280e45594c68bf84bb15d6cae3ad63d7e475e2)，即 [PR #20](https://github.com/zzhyyds857857/RetailResolve/pull/20) 合入后的 main。后续文档合并 SHA 与被测业务 SHA 分别记录。

| 环境 | 已验收配置 |
| --- | --- |
| 后端与测试 | WSL2 Ubuntu 24.04.5 LTS，Python 3.12.16，pytest 8.3.4 |
| 本地工具与数据 | MCP SDK 1.12.4，经 stdio 调用本地 MCP 子进程。SQLite 3.53.1，每次测试使用独立数据库 |
| Web | Windows 上的 Node.js 24.22.2、npm 11.19.1、TypeScript 5.6.3、Vite 5.4.11，使用 `web/package-lock.json` 构建并在浏览器检查中文页面 |
| 模型侧 | 脚本客户端和确定性输入。检索开关与有限耳机支持使用工具封装及脚本证据 |

### 架构与业务能力

工作台通过 LangGraph 与 SQLite 检查点支持单 Agent 及零售多 Agent。Request Plan 保留任务、订单和证据的对应关系。五个中文按需 Skill 覆盖七个写工具，SkillGate 要求预先加载相应 Skill。会话身份、订单归属、待确认详情及用户的后续明确确认仍由服务端独立核验。Technical 在主角色或辅助角色下均限制在公开商品工具范围，启用有限支持时使用相应检索。

七个写工具分别是取消订单、退货、换货、修改商品、修改订单配送地址、修改支付方式和修改账户默认地址。服务端在准备和执行时都拒绝同规格换货。撤回、参数改变和重复写入按两阶段协议处理。状态工具结果未知时，停止该轮后续工具调用。Response Guard 依据可核验的业务事件与工具结果约束回复。 [架构图](../README.md#系统架构) · [Skill 审查](RETAIL_SKILL_AUDIT.md)

### 全量与专项结果

| 检查 | 验收结果 |
| --- | --- |
| WSL 全量 pytest | **317 项通过，1 项跳过**。跳过项是 `tests/test_public_release.py` 中依赖 Windows 专属内存接口的测试。存在一条既有 Starlette／AnyIO 弃用告警。 |
| 交易与授权 | 七类写操作均通过确定性离线验证，覆盖完整预览、后续确认、撤回、改参数、幂等、同规格换货拒绝和不同规格换货成功。未知结果后禁止盲重试及本轮后续读工具。 |
| 角色和 Skill | 覆盖 single inline/on_demand、多 Agent 四角色、Technical 主辅限制、五个 Skill 与七个写工具绑定、固定英文政策原文、旧通用客服 Skill 热重载及模式隔离。 |
| Web 与独立回放 | Web 锁定依赖构建及浏览器中文回放通过。独立复跑 4 项通过，含界面语言选项、三轮取消、撤回变体和 Task 11 固定回放。 |
| 资产与公开交付 | 官方政策、任务、种子和许可证 SHA-256 均匹配固定版本。README 和演示关键链接通过核对。 |

中文演示使用脚本模型、真实本地 stdio MCP 和隔离 SQLite。第一轮核验身份并展示预览，第二轮经明确确认后取消，第三轮查询已写入的沙箱状态。实际退款到账、邮件送达和真人接手均需独立证据。Task 11 再现两笔退货及其持久化证据。无法唯一对应编号任务的归属仍待核实。 [演示指南](DEMO_ZH.md) · [Task 11 的修复与离线证据](REQUEST_PLAN_RECONCILIATION.md)

### 历史评测与未验证范围

OrderWeave 的 2026-11-04 历史报告记录 114 题 × 3 次，281/342 成功。原报告未提供该次被测代码的精确 SHA。RetailResolve 在 `6ce9153b21326dfeabaae552afba9ce8f3f70786` 上还有两次历史单题真实模型试验，涉及官方题 40 和题 11。历史数字保留各自口径。 [历史评测原报告](https://github.com/zzhyyds857857/RetailResolve/blob/d9fee3964ba4598a6da715c0c5ca1efb65de374c/README.md#L84-L103) · [测试总报告](TEST_REPORT.md) · [README 历史条目](../README.md#历史验证与评测)

冻结版未重新进行完整付费真实模型评测。英文入口通过必要的离线安全回归，真实模型的完整英文表现、生产知识库、真实支付、外部邮件与人工客服系统均未验证。已绑定会话的 Technical 隔离验证覆盖工具调用权限。现有共享会话上下文沿用原实现。

### 复现与本地证据

使用干净检出，复现时固定到上述被测业务 SHA。在 WSL 工作树中安装锁定依赖并准备固定公开资产。首次下载可给 `evaluation.prepare_assets` 加 `--download`。该工具核对四项 SHA-256。

```bash
uv sync --locked
uv run --locked python -m evaluation.prepare_assets
export HARNESS_SEED_PATH="$PWD/data/retail-assets/db.json"
export HARNESS_POLICY_PATH="$PWD/data/retail-assets/policy.md"
```

完整全量口径还需要独立的 τ² worker 解释器及固定上游提交 `fc0055dc4e0a316c3f83133267fbd6faaa770992` 对应的 `data/`。根据本机路径设定 `HARNESS_TAU_PYTHON` 和 `HARNESS_TAU_DATA`。工作目录保持无真实模型凭证。 [worker 环境和资产目录说明](../evaluation/README.md#一条命令的评测-harness)

```bash
export HARNESS_TAU_PYTHON="/path/to/tau-venv/bin/python"
export HARNESS_TAU_DATA="/path/to/pinned-tau2-bench/data"
export PYTHONDONTWRITEBYTECODE=1 LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
scratch="$(mktemp -d)"
uv run --locked --offline python -B -m pytest -q -rs -p no:cacheprovider --basetemp "$scratch/full" tests
uv run --locked --offline python -B -m pytest -q -rs -p no:cacheprovider --basetemp "$scratch/replays" \
  tests/test_demo_zh.py tests/test_retail_task11_replay.py
```

在 Windows 用 `npm.cmd --prefix web ci` 安装锁定依赖，再执行 `npm.cmd --prefix web run build`。已有完整 npm 缓存时可用 `ci --offline --no-audit --no-fund`。从 WSL 运行 `uv run --locked --offline python -m api.web_console`，在浏览器打开 `http://127.0.0.1:8010`，选择内置中文回放，核对预览、执行和查单三轮。 [启动说明](../README.md#本地运行)

最终原始证据保存在维护者本地 Git 忽略目录 `data/evaluation/final-main-70280e4-JjeVLW/`，包括 pytest 日志与 JUnit、MCP 探针、SQLite 快照、资产摘要和演示录制。历史批次继续保存在 `data/evaluation/` 下。公开仓库只发布本摘要、复现入口与既有固定演示和回归夹具。

### 最终结论

`70280e4` 满足零售沙箱的离线软件与交付冻结条件。 [历史功能矩阵](TEST_MATRIX.md) · [历史运行手册](TEST_RUNBOOK.md)
