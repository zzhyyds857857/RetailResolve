# RetailResolve 最终离线验收

## 冻结版本与环境

本报告记录 2026-11-17（Asia/Shanghai）对 RetailResolve 虚构零售沙箱的离线验收。被测业务代码为 [`70280e45594c68bf84bb15d6cae3ad63d7e475e2`](https://github.com/zzhyyds857857/RetailResolve/commit/70280e45594c68bf84bb15d6cae3ad63d7e475e2)，即 [PR #20](https://github.com/zzhyyds857857/RetailResolve/pull/20) 合入后的 main。后续文档合并 SHA 与被测业务 SHA 分别记录。

| 环境 | 已验收配置 |
| --- | --- |
| 后端与测试 | WSL2 Ubuntu 24.04.5 LTS，Python 3.12.16，pytest 8.3.4 |
| 本地工具与数据 | MCP SDK 1.12.4，经 stdio 调用本地 MCP 子进程。SQLite 3.53.1，每次测试使用独立数据库 |
| Web | Windows 上的 Node.js 24.22.2、npm 11.19.1、TypeScript 5.6.3、Vite 5.4.11，使用 `web/package-lock.json` 构建并在浏览器检查中文页面 |
| 模型侧 | 脚本客户端和确定性输入。检索开关与有限耳机支持使用工具封装及脚本证据 |

## 架构与业务能力

工作台通过 LangGraph 与 SQLite 检查点支持单 Agent 及零售多 Agent。Request Plan 保留任务、订单和证据的对应关系。五个中文按需 Skill 覆盖七个写工具，SkillGate 要求预先加载相应 Skill。会话身份、订单归属、待确认详情及用户的后续明确确认仍由服务端独立核验。Technical 在主角色或辅助角色下均限制在公开商品工具范围，启用有限支持时使用相应检索。

七个写工具分别是取消订单、退货、换货、修改商品、修改订单配送地址、修改支付方式和修改账户默认地址。服务端在准备和执行时都拒绝同规格换货。撤回、参数改变和重复写入按两阶段协议处理。状态工具结果未知时，停止该轮后续工具调用。Response Guard 依据可核验的业务事件与工具结果约束回复。 [架构图](../README.md#系统架构) · [Skill 审查](RETAIL_SKILL_AUDIT.md)

## 全量与专项结果

| 检查 | 验收结果 |
| --- | --- |
| WSL 全量 pytest | **317 项通过，1 项跳过**。跳过项是 `tests/test_public_release.py` 中依赖 Windows 专属内存接口的测试。存在一条既有 Starlette／AnyIO 弃用告警。 |
| 交易与授权 | 七类写操作均通过确定性离线验证，覆盖完整预览、后续确认、撤回、改参数、幂等、同规格换货拒绝和不同规格换货成功。未知结果后禁止盲重试及本轮后续读工具。 |
| 角色和 Skill | 覆盖 single inline/on_demand、多 Agent 四角色、Technical 主辅限制、五个 Skill 与七个写工具绑定、固定英文政策原文、旧通用客服 Skill 热重载及模式隔离。 |
| Web 与独立回放 | Web 锁定依赖构建及浏览器中文回放通过。独立复跑 4 项通过，含界面语言选项、三轮取消、撤回变体和 Task 11 固定回放。 |
| 资产与公开交付 | 官方政策、任务、种子和许可证 SHA-256 均匹配固定版本。README 和演示关键链接通过核对。 |

中文演示使用脚本模型、真实本地 stdio MCP 和隔离 SQLite。第一轮核验身份并展示预览，第二轮经明确确认后取消，第三轮查询已写入的沙箱状态。实际退款到账、邮件送达和真人接手均需独立证据。Task 11 再现两笔退货及其持久化证据。无法唯一对应编号任务的归属仍待核实。 [演示指南](DEMO_ZH.md) · [Task 11 的修复与离线证据](REQUEST_PLAN_RECONCILIATION.md)

## 历史评测与未验证范围

OrderWeave 的 2026-11-04 历史报告记录 114 题 × 3 次，281/342 成功。原报告未提供该次被测代码的精确 SHA。RetailResolve 在 `6ce9153b21326dfeabaae552afba9ce8f3f70786` 上还有两次历史单题真实模型试验，涉及官方题 40 和题 11。历史数字保留各自口径。 [历史评测原报告](https://github.com/zzhyyds857857/RetailResolve/blob/d9fee3964ba4598a6da715c0c5ca1efb65de374c/README.md#L84-L103) · [测试总报告](TEST_REPORT.md) · [README 历史条目](../README.md#历史验证与评测)

冻结版未重新进行完整付费真实模型评测。英文入口通过必要的离线安全回归，真实模型的完整英文表现、生产知识库、真实支付、外部邮件与人工客服系统均未验证。已绑定会话的 Technical 隔离验证覆盖工具调用权限。现有共享会话上下文沿用原实现。

## 复现与本地证据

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

## 最终结论

`70280e4` 满足零售沙箱的离线软件与交付冻结条件。 [历史功能矩阵](TEST_MATRIX.md) · [历史运行手册](TEST_RUNBOOK.md)
