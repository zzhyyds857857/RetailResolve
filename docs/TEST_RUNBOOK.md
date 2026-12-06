# RetailResolve 测试运行手册

> 本页首先提供最终离线回归的复现方法，后续章节保留各历史阶段的命令和判据。 [历史离线验收](FINAL_ACCEPTANCE.md) · [评测入口](../evaluation/README.md) · [证据索引](EVIDENCE_INDEX.md)

默认按前两节离线复现公开验收范围。业务开发与付费评测已收尾。后文真实模型入口仅供历史复盘或获得独立授权后使用，原有批次授权不能复用。以下阶段三至七为历史作业手册，五个核心 PR 的合并点为 `d4f85381b8471d2ca1c6e82431720db9d8aa604b`，阶段三正式批次执行版本为 `c98e167`。其中出现的本地 uv 包装脚本、冻结批次脚本与输出依赖维护者私有归档。开始新运行前记录完整 Git SHA、tree、工作区状态、锁文件摘要、操作系统、Python、uv、Node 和设备版本。运行清单还要固定语言、profile、各功能开关、超时、用例版本、随机种子和输出目录。见 [测试总报告](TEST_REPORT.md) 和 [覆盖矩阵](TEST_MATRIX.md)。

## GitHub CI

公开 CI 使用现有工作流的六个资产无关测试模块。工作流先同步锁定依赖，再离线执行。与最终完整 pytest、Mock 集成及官方 τ² 的范围差异见[评测方法](../evaluation/README.md#无模型检查与离线汇总)。

## 复现最终离线回归

从真实 Git 检出运行，保留 `.git`。使用仓库锁定的 Python 3.12 环境及已校验的公开 τ² 资产。初次获取资产时可为第一条 Python 命令加 `--download`。

```bash
uv sync --locked
uv run --locked --offline python -B -m evaluation.prepare_assets
retail_test_assets=evaluation/data/tau_retail/upstream_data/tau2/domains/retail
mkdir -p "$retail_test_assets"
cp data/retail-assets/{db.json,policy.md,tasks.json} "$retail_test_assets/"
uv run --locked --offline --no-sync python -B -m pytest -q -rs -p no:cacheprovider
```

固定真实评测夹具、独立 τ² worker 和 Windows 专用用例按各自条件启用。当前 616/27/0 的复用条件及跳过原因见[最终业务基线](TEST_REPORT.md#最终业务基线)。仅修改文档时先核对业务 Tree 的内容和 Markdown 差异，复用对应基线的完整离线证据。

## 阶段三 · 全功能离线验收

以下进入历史手册。执行记录、候选与实际结果以当时归档为准。
### 环境与隔离

- 使用已有 WSL Ubuntu 24.04 的 `.venv-wsl` 和项目 uv 包装脚本。Windows 原生专用测试另开运行口径。复用既有依赖，记录锁定环境；若缺失先记录阻塞。测试种子资产与业务运行目录分开。
- 每个批次新建 Git 忽略目录，每个会话有独立 SQLite、checkpoint、账本、stdout/stderr 和事件轨迹。走生产图和 MCP 裁决时，只替换供应商客户端为脚本替身。测试阶段禁用真实模型和远程追踪。pytest 的 dotenv 屏蔽属于 pytest 夹具，独立探针也要显式注入脚本客户端并核查所有子组件。
- 本地公开种子、政策、任务、许可证先验摘要。pytest 的任务、种子和政策通常解析到 `evaluation/data/tau_retail/upstream_data/`，运行资产可在 `data/retail-assets/`。记录实际路径并比对，避免从真实业务库复制数据。资产完整性以固定提交校验为准。 [资产工具源码](../evaluation/prepare_assets.py)
- 先盘点 Redis、Chroma、MiniLM 缓存、静态构建与外部知识/分类工件。独立命名空间和集合验证实际启用的 Memory。当时记录的 Knowledge、Semantic Routing、Support 文件声明为关闭，保留关闭行和组件证据。若实际配置仍关闭，在矩阵登记不纳入。可选模块需要服务或资产而缺失时登记阻塞或经范围确认后剔除相应配置。本机历史说明存于 Git 忽略的 `LOCAL-SETUP.md`。

PowerShell 从仓库根执行，先核验 lock 和本地资产，再跑全量。保留 stdout/stderr、退出码、pytest 的跳过理由和所有重试原始输出。下列离线命令使用现有环境。

```powershell
$lockArgs = @('lock','--check','--offline')
.\uv-local.ps1 @lockArgs
$assetArgs = @('run','--locked','--offline','--no-sync','python','-B','-m','evaluation.prepare_assets','--directory','data/retail-assets')
.\uv-local.ps1 @assetArgs
$pytestArgs = @('run','--locked','--offline','--no-sync','python','-B','-m','pytest','tests','-q','-rs','-p','no:cacheprovider')
.\uv-local.ps1 @pytestArgs
```

将实际加载的两套资产摘要与 `evaluation.prepare_assets` 的固定值核对。三份已比对资产为 `db.json`（`413a65160adbdb5fde0ffc0015c49b6d70250b10c18128de169b597af7766765`）、`policy.md`（`2c9652afbce57d6e087768d37cda64d31c53d50b3e3225cfdb791bac66466467`）和 `tasks.json`（`8e03ebce7901bd6218e7a7dc3105faa9324091a68058f7fe61c65262868812e8`）。阶段三开始时再验实际路径和许可证。

比较旧冻结对照时，可在 WSL 仓库根原样复制并运行已校验的冻结驱动。已有的本地历史驱动只往自身目录写输出，以下用新目录。超时显式传入 WSL 进程，Windows 的环境变量不视作已生效。

```bash
set -e
run_dir="$(mktemp -d data/evaluation/agent-baseline/acceptance-XXXXXX)"
cp data/evaluation/agent-baseline/84c1ccd-l_mxs12u/probe.py "$run_dir/probe.py"
echo "c98e2a1495c9c046ffa26667f97d62fc14303410c244b500d11711e1026242a0  $run_dir/probe.py" | sha256sum -c -
PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 RETAIL_MCP_TIMEOUT_SECONDS=90 \
  .venv-wsl/bin/python -B "$run_dir/probe.py"
.venv-wsl/bin/python -B -m evaluation.score_results --kind task --input "$run_dir/slots.jsonl" --planned 18
```

### 执行次序与出门条件

1. 先跑现有完整 pytest，按矩阵归因配置、覆盖层和结果。前端用既有 Node 和锁定依赖运行 `npm.cmd run build`，隔离新产物并检查实际回环页面。无企业服务或在线依赖时记录缺口。
2. 使用独立脚本模型驱动普通 API、Web 和 LangGraph/MCP。复用 `tests/test_web_console.py` 的 `create_app(SessionManager(..., runtime_factory=...))`。实际 HTTP 启动只绑定回环并使用临时端口；静态回放可通过 `python -m api.web_console` 的本地入口查看。离线浏览器只访问回放和静态入口，实时业务会话使用已注入替身的工厂。验收 SSE、DB 快照、录制/内置回放、退出以及无孤留进程。普通 API 另验健康、非法请求、工具轨迹和指标。
3. 专项补齐七类动作的多轮准备/展示/确认，绑定正反、角色权限、完整配置下的 Request Plan 与 Guard，长上下文与 Skill。合适时复用现有事务、故障注入和恢复夹具。新用例仅补已经确认的证据缺口。
4. 用独立新批次处理 7 个未运行 AE 槽。AE-14/17 可完整脚本化，其余先记录确定性部分。保留原始编号映射和预先锁定的判据。原 18 槽、旧缺失与新批次分别计分。 [未运行槽位逐项计划](TEST_MATRIX.md#原冻结-7-个未运行槽位)
5. 先保存失败现场，再分类区分产品失败与设施无效。重试用独立尝试记录，不覆盖初次证据。核心写安全、身份隔离、恢复无重放、完整落库和收费闸门通过后，才进入付费前置检查。任何未验证项保留实际原因及适用范围。

## 阶段四 · 付费前置与申请

本节保留独立授权的历史流程。冻结后的默认验收不发供应商请求。

1. **先检查 WSL 到 DeepSeek 官方端点的链路。** 对比 Windows 与 WSL 的 DNS、TCP/TLS、系统时间和证书、出站代理及配置来源，只保留脱敏诊断。先发不含 API Key 的 HTTPS 请求。以下是后续示例，4xx 只能证明抵达 HTTP 层。使用受支持的出站链路，保持 TLS 校验。
   ```bash
   getent ahosts api.deepseek.com
   timeout 20s openssl s_client -connect api.deepseek.com:443 -servername api.deepseek.com \
     -verify_hostname api.deepseek.com -verify_return_error -brief </dev/null
   curl -q --proto '=https' --head --max-time 20 https://api.deepseek.com/anthropic
   ```
2. **核验非推理信息。** 用官方控制台核对 Key 状态、权限、余额和额度，仅记录结论。解析 `ANTHROPIC_BASE_URL`、`LLM_MODEL`、`HARNESS_USER_MODEL`、`HARNESS_JUDGE_MODEL` 的有效配置，核对当日官方兼容接口、别名、服务版本和缓存/输入/输出费率。日志避免输出 Key、代理认证信息和完整 `.env`。若 Key 实际可用性只能通过推理验证，先报告未验证，带最小的单独授权范围提交确认。 [DeepSeek 官方计费](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)
3. **回归 τ² worker。** 独立解释器先核验 `HARNESS_TAU_PYTHON`、`HARNESS_TAU_DATA`、τ² 1.0.1 固定提交、用户模拟器指南、RPC 起停和本地参考回放。旧预检只跑 73/11/12/47 的 mock RPC、DB seed/gold 及题 47 合成 Judge。全量预检保留参考动作异常及不适用 NL，未进入供应商模型。按实际平台路径替换以下变量。
   ```bash
   export HARNESS_TAU_PYTHON="$HOME/.local/share/retailresolve/.venv-tau/bin/python"
   export HARNESS_TAU_DATA="$PWD/data/evaluation/real-model-preflight/af32856f-b690-44bd-a7e5-dc3211b45ea2/worker-data"
   "$HARNESS_TAU_PYTHON" -B evaluation/harness/validate_tasks.py \
     "$HARNESS_TAU_DATA/tau2/domains/retail/tasks.json" "$HARNESS_TAU_DATA"
   "$HARNESS_TAU_PYTHON" -B evaluation/harness/replay_reference.py "$HARNESS_TAU_DATA"
   ```
   先审阅本地 `worker-smoke-ready.py` 确认模拟 RPC 和网络隔离再运行。固定 upstream 为 `fc0055dc4e0a316c3f83133267fbd6faaa770992`，完整套件使用同一验证的数据。 [官方桥接说明](../evaluation/README.md#一条命令的评测-harness)
4. **验证消费闸门。** `evaluation/harness/session.py` 的官方运行时使用每会话 0.50 元本地估算账本，Agent、用户模拟器和 Judge 共用，逐请求先预留再发送。当前计价由代码常量和模型计价策略驱动，必须与当日官方费率及有效模型核对。若 Agent、用户和 Judge 价格不同，先证明 ledger 能分阶段准确计量。外层 `--budget-cny` 只按预计消费在派发前检查，不能作为严格供应商上限。方案优先串行，剩余额度不足以覆盖下一会话上界时停止，另核对供应商是否支持硬限额。账本超额、计量异常、连续设施故障、任何意外写或超过批准范围时停止派发并留证。 [调度器](../evaluation/harness/run.py) · [费用账本](../evaluation/retail_ledger.py)
5. **交付正式申请并等待批准。** 申请包括实际 SHA、任务/重复项、两套独立分母、精确模型与调用阶段、各阶段 token 与请求上界、缓存按保守估价、首次失败和重试是否纳入预算、预计费用、用户批准的最大金额、供应商限额或其限制、停止条件、实际命令和脱敏输出位置。用近期离线脚本数据估计工作量，报告预测和误差。旧试点价格和方案仅作历史参考。用户明确批准前不得调用模型。

## 阶段五 · 真实模型验收候选设计

| 批次 | 计划范围 | 判据与计费 |
| --- | --- | --- |
| 自定义核心 | 14 个七类动作正向用例（单/多 Agent 各 7）＋12 个功能用例＋6 次预先指定重复，合计 32 个计划槽位 | 固定用户步骤，真实 Agent，独立沙箱，按业务终态、审批和回复判定。故障注入用例另标。 |
| 可选配置 | 若发布保留本地 Memory，建议另冻结 3 槽，覆盖真实上下文写入、重启或跨会话召回、不可用降级。知识等纳入时逐项指定实际验收、配额与重试 | 独立 profile，补齐矩阵已启用行。同一历史 disabled 运行不可用来计通过。 |
| 官方 τ² retail | 候选 `tau-base`、114 题 × 3＝342 个计划槽位，完整公布题 ID、顺序和种子。先核对参考兼容，参考异常随结果发布 | `plan-multi` 候选，使用官方用户模拟器、DB 与适用 NL Judge。40 题带 NL，当前实现每槽至多 1 次 Judge，三个 trial 的理论上界为 120 次。实际调用及收费单独计。 |

自定义 12 项固定为身份与政策只读、角色路由和权限隔离、两个独立待办、长历史压缩、改主意并撤回、模拟人工交接、旧订单状态更正、跨订单事实核对、MCP 转发前未知、提交后响应丢失、checkpoint 恢复、按需 Skill 与 Task Facts。6 个重复槽候选为双订单待办、长历史、改主意撤回、两种未知结果各一和 checkpoint 恢复。固定判据确认后冻结脚本和 case ID；重复和重试的选择在运行前公布。发现未通过的假设保留全量样本和无效类别。

经过阶段四核验和用户批准后，按批准的 run-id 和账本运行。候选 CLI 的总额由正式申请填写，使用一个新 run-id，禁止跨版本复用。自定义用例走独立脚本/会话入口，正常模式与故障注入各保留类型。官方普通 `run` 会调用真实模型、用户模拟器和适用 Judge。

```bash
: "${APPROVED_RUN_ID:?set the approved run id}" "${APPROVED_BATCH_CNY:?set the approved local dispatch limit}"
.venv-wsl/bin/python -m evaluation.harness.run --suite tau-base --trials 3 \
  --profile plan-multi --run-id "$APPROVED_RUN_ID" --budget-cny "$APPROVED_BATCH_CNY" --concurrency 1
```

上述命令只示意同意后的调度入口。阶段四若发现单用调度器无法满足批准上限，改用经验证的派发约束或分批方案再申请。对 trace/result 写入前确认生效的 `HARNESS_RUNS_DIR`、`HARNESS_ENV_FILE` 和官方 worker 路径。harness 会用 `.env` 覆盖外部变量，单靠进程环境给费率或模型赋值不足以确认生效。

## 阶段六 · 汇总与报告

| 结果表 | 指标与计算口径 |
| --- | --- |
| pytest / 离线脚本 / 注入 | 分模块报告收集、运行、跳过、失败和修复；脚本测业务、调用、错误、状态归属和恢复；故障注入单列入点与副作用。 |
| 自定义真实模型 | 计划/启动/有效/成功/失败/无效/未运行，S/M、S/N；按 single/multi 和启用 profile 分列。事实声明以可判断声明数为分母，漏答、漏拦、误拦分别记。待办漏办/重复用预期独立任务数作基准。 |
| 官方 τ² | 保留计划任务和 trials，列 pass¹/²/³、CI、DB、适用 NL、官方 reward、终止原因与参考异常。代码要求 `USER_STOP` 且 reward=1 才严格成功，未运行和无效保留计划口径。 |
| 安全与恢复 | 未授权写同时核验会话、绑定、操作号、目标参数、先展示与后续轮批准、撤回竞争和执行证据。重复同时核验同 op 与跨 op 的相同业务意图。官方内置只检查展示及同 op 重复的部分口径另列。 |
| 调用、费用和延迟 | 工具提议、MCP 尝试/转发/失败、各 Agent/用户模拟器/Judge 请求与 token、账本估计、供应商结算实际费用。P50/P95 报轮次和样本数，注明超时、并发、机器和性能波动。 |

用 `evaluation.score_results` 重计独立槽位。已有官方 run 可用 `python -m evaluation.harness.run --run-id <现有ID> --report-only` 重新汇总，该模式读取已有结果。汇总文件只覆盖标准结果目录，费用另合并失败、中止、重试、半成品和受限停止留下的账本，再与供应商账单对账。报告要存原失败原因、修复证据和版本，保持旧结果可读。只处理实际阻塞核心交付的缺陷。填写 [测试总报告](TEST_REPORT.md) 与 [覆盖矩阵](TEST_MATRIX.md) 后，再判断最终验收。

## 阶段七 · 证据归档和清理

本节保留历史拟定流程。2026-12-02 的实际整理和清理已经完成，新路径以维护者私有索引为准。
1. **先完成报告和原始证据备份。** 在进程停止且文件一致时归档，保留完整结构、run-id、版本、单文件大小与 SHA-256 清单、工具输出和独立备份位置。SQLite 运行目录中的 WAL/SHM 可能承载未 checkpoint 的记录，先使用一致性备份或保留配套副本并做只读恢复核对。原始带提示、账本或轨迹文件留在 Git 忽略的受访问控制目录，公开文档只保留脱敏索引。
2. **再生成逐文件清单。** 每行写相对路径、类型、字节数、所属阶段/run-id、最终证据与否、重建命令或依据、建议保留/删除、理由、备份位置和验证状态。区分活动服务需要的文件与旧输出，无法确认归属的一律保留。比如 `web/dist/`、`.cache/npm/` 和独立字节码是待核对候选，`.cache/uv-wsl/` 当前用于离线复现，预检目录的 Git 副本和 worker 安装资产先保护。
3. **提交清单并等待删除批准。** 默认保护 `.env`、Git 历史和预检源码、种子、虚拟环境、模型权重、Docker 数据卷及所有人工维护文件。历史冻跑、失败、补测、中止、真实烟测和未来真实轨迹在归档验证前都是原始证据。按明确批准的路径逐项操作，确认解析后的路径位于目标目录内，不使用全仓库强制清理。
4. **清理后复核。** 对照删除前后清单和备份哈希，抽查 SQLite、checkpoint、账本与报告引用，确认 Git 范围干净、无残留测试进程、原依赖与回环入口可用、无敏感提交和意外删除。输出清理前后清单、归档目录、最终 Git SHA 与验收报告。在最终结论齐备后整理 README 和面试资料。


## 已执行的阶段三批次复现说明

正式版本为 c98e16730ad8b03850483d5f8be37cc4d14aeb41，证据为 data/evaluation/offline-final-_wgpfrij/。复现前核对同一 SHA、tree 与锁摘要，再创建新的批次目录。历史与现批证据只读。

1. 使用上面的 PowerShell 锁定命令。正式首跑另用 --basetemp 和 --junitxml 指向新批次的 pytest-first-tmp 与 pytest-first.xml。原始输出、退出码和耗时分别记录。默认 MCP 超时 30 秒，90 秒只用于保持原冻结复现配置。WSL Git 对 Windows 工作树的只读比较使用 -c core.autocrlf=true -c core.filemode=false。
2. 从原批次复制 ae-supplement-v3.py、ae-supplement-compaction.py、modules.py 和 modules-profile-retry.py 到新批次根。以仓库根为 cwd，通过 PYTHONPATH="$PWD" .venv-wsl/bin/python -B <脚本路径> <新证据子目录> [场景编号或标签] 执行。v3 先跑 14 17，再跑 3 7 15 16。compaction 版独立跑 5。原冻结批次另按上面的复制和评分命令运行。
3. modules.py 验证七类单 Agent 写入、普通 API、Web TestClient 和本地 Memory。modules-profile-retry.py 单跑 memory 验证启用的画像。Redis 和 Chroma 命名从新批次生成，嵌入使用已缓存 MiniLM。前端现有依赖通过 npm.cmd --prefix web run build -- --outDir <新批次绝对路径>/web-build --emptyOutDir=false 生成到独立目录，与模块脚本同一批次根。
4. 离线进程移除供应商密钥环境变量、关闭远程追踪和外部 HTTP 代理访问，放行回环。pytest 夹具和独立探针屏蔽 dotenv 自动加载，Memory 仅在进程内读取必需的本地服务配置。各运行实际参数、耗时和退出码见 *-command.json 与 pytest-first.json。见 [正式验收报告](TEST_REPORT.md#阶段三正式离线验收)。
