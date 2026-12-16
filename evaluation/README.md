# 评测方法

当前中文产品主线使用 [PostgreSQL Web 离线演练](../docs/POSTGRES_PRODUCT.md#离线复现)与[冻结矩阵](harness/product_matrix.py)。`v1.2.0` 已完成 `R1 + K4` 两场景受控定向真实模型验证，`v1.2.1` 已完成对应边界修复与离线 CI 回归；整体大规模统计业务成功率仍为 **NOT_MEASURED**，详见[分版本测试与证据](../docs/TESTING.md)。下文按“当前主线 vs 历史阶段归档”清晰分区，保留既有脚本路径以维持测试与历史引用兼容。

## 目录索引：主线入口 vs 历史阶段归档

| 分类 | 代表文件 / 目录 | 用途与当前定位 |
| --- | --- | --- |
| **当前主线 · 中文产品离线验证** | `build_cn.py`、`cn_retrieval.py`、`cn_rag_ablation.py`、`harness/product_matrix.py`、`harness/product_eval.py`、`harness/product_budget.py`、`harness/product_fixture.py`、`harness/product_retest.py`、`postgres_ledger.py` | 构造 `cn-v1` 合成种子、校验 `RR-CN-K1` 语料实组件检索与 66 条离线 RAG 消融、运行 PostgreSQL 中文 Web 离线演练与预算/账本门禁。 |
| **通用基础组件（主线与历史共用）** | `retail_ledger.py`、`retail_budget.py`、`retail_metrics.py`、`score_results.py`、`prepare_assets.py` | 整数金额账本、预算门禁、意图/路由/任务指标汇总与公开上游资产校验下载。 |
| **专项对照 · 上下文 / RAG / 语义路由（默认关闭特性）** | `token_estimation_eval.py`、`context_selection_eval.py`、`build_retail_knowledge_v2.py`、`retail_knowledge_v2_eval.py`、`retail_knowledge_v2_agent.py`、`retail_support_v2_agent.py`、`retail_p3_eval.py`、`retail_p3_agent.py`、`retail_p31_eval.py`、`build_semantic_routing.py`、`retail_semantic_agent.py`、`retail_semantic_experiment.py` | P2（token 估算与上下文裁剪）、P3/P3.1（Adaptive RAG 与证据充分性）、Knowledge V2 与语义路由离线消融脚本；仅用于专项复现，不属于默认产品路径。 |
| **历史归档 · 旧 SQLite / USD / τ² 研究入口** | `evaluator.py`、`tau_bridge.py`、`tau_user_worker.py`、`tau_eval_bridge.py`、`tau_eval_worker.py`、`harness/run.py`、`harness/p5*.py`、`harness/final_live*.py`、`harness/zh_pilot.py`、`harness/build_datasets.py`、`harness/calibrate.py`、`harness/compare.py`、`harness/evolve.py`、`RESULTS.md`、`P3_RESULTS.md`、`P31_RESULTS.md`、`P4_RESULTS.md`、`P5_RESULTS.md` | 历史 USD / SQLite 评测（V1–V4、P5B/P5C、C01/C03 试跑）与官方 τ² worker 适配；保留用于历史报告追溯与离线单测兼容，不再作为新版本主线评测入口。 |

本目录仅发布复用组件、离线汇总入口和[结果摘要](RESULTS.md)。不发布数据集、运行资料、历史冻结计划、逐条预测、用户对话、原始请求、账本或个人开发报告。

冻结业务基线、历版独立成绩及冒烟记录见[结果摘要](RESULTS.md#自建中文真实模型重复性与专项评测)。默认使用离线检查。真实模型执行需要独立的版本、场景和费用授权。

## 无模型检查与离线汇总

```powershell
# 历史资产无关子集，当前 CI 范围见 .github/workflows/offline.yml。先执行 uv sync --locked
uv run --locked --offline python -B -m pytest -q -rs tests/test_task_facts.py tests/test_retail_metrics.py tests/test_retail_ledger.py tests/test_final_live.py tests/test_final_live_recovery.py tests/test_retail_plan.py tests/test_runtime_profiles.py

# 对自行准备的私有记录汇总，不发送模型请求
uv run python -m evaluation.score_results --kind intent --input data/my-run/intents.jsonl --planned 120
uv run python -m evaluation.score_results --kind route --input data/my-run/routes.jsonl --planned 143
uv run python -m evaluation.score_results --kind recovery --input data/my-run/recovery.jsonl --planned 10
uv run python -m evaluation.score_results --kind task --input data/my-run/tasks.jsonl --planned 39
```

这些分母只是历史口径示例。评测自己的数据时使用实际预先冻结的分母；不能为了得到相同数字而删除失败。一个计划槽位必须有一行，id唯一。缺行、多行或重复id会被拒绝。

| 验证方式 | 范围 |
| --- | --- |
| GitHub CI | 20 个资产无关测试模块及 1 项回放校验用例，依赖安装后零模型执行。 [工作流](../.github/workflows/offline.yml) |
| 完整本地 pytest | 收集全部测试，固定公开资产、历史夹具、独立 τ² worker 和平台条件决定跳过。 [复现](https://github.com/zzhyyds857857/RetailResolve/blob/454f3e810e281a5fb6267177e853bcfc12cae17d/docs/TEST_RUNBOOK.md#复现最终离线回归) |
| 固定业务场景、Mock 集成 | 合成输入、脚本或 SDK MockTransport 驱动模型，MCP 与 SQLite 可走真实本地路径。 [示例](../tests/test_final_live.py) |
| 真实模型运行 | 供应商模型、实际 usage、冻结场景和本地账本。按批次、执行 SHA 与停止原因解释。 [实测](RESULTS.md#自建中文真实模型重复性与专项评测) |
| 官方 τ² 组件 | 独立模拟用户和评分 worker，可分别记录 DB／NL 与联合 reward。当前完整官方 τ² 未验证 |

## 输入记录

JSONL每行一个对象。下面是字段规范，不附完整样本或gold。

| 类型 | 必需字段 | 规则 |
| --- | --- | --- |
| intent | `id`、`gold`、`prediction` | gold为order_status／refund／query／human_handoff／greeting／other；错误可用`prediction: null, is_error: true`，仍占分母 |
| route | `id`、`gold`、`prediction` | gold为general／technical／billing／escalation；错误、未知预测和空预测按错计 |
| recovery | `id`、`passed` | passed为布尔值；一行对应一个预先定义的工程场景，不是一个断言或一次重启 |
| task | `id`、`status`、`success` | status为valid／invalid／not_run；success为布尔值，无效和未运行不能成功 |

意图汇总复用`retail_metrics.score_intents`，按固定六类计算Macro-F1，错误／未知输出不映射成正确的other。角色汇总给出固定分母准确率。任务给出S、M、计划N以及S/M、M/N、S/N；M=0时S/M为null。汇总器信任输入中的观察结果，不执行工具、不核验事务、不调用官方Judge，不能凭手写passed=true证明系统通过。

## 建议的执行流程

1. 在本地冻结数据版本、case id、gold、历史／状态夹具、可用范围与排除理由；数据保留在Git之外。
2. 冻结代码、模型、Prompt、政策、温度、thinking、token上限及计分口径；记录哈希。真实调用前明确总预算、当前费率和凭证来源，所有阶段共享账本。
3. 意图／角色评测调用真实共享分类与路由链路，核对历史是否实际进入请求；规则、本地和LLM来源分别记录，不能把无调用分支计成模型成功。
4. 事务恢复检查使用独立SQLite／checkpoint和真实stdio MCP，可用Fake模型；验证最终状态、写入数量、防重、确认与未知结果。按预定义场景计数。
5. 任务评测每会话独立数据库和checkpoint；若每题重复三次，预先锁定题目与顺序。保留失败、无效、未运行及中断前缀，合并时按槽位唯一，不挑最佳结果。
6. 输出只发布汇总结果及限制。原始记录、数据库、私有数据与费用凭证继续留本地。

## 一条命令的评测 harness

`evaluation/harness/` 以项目运行时构造被测系统，复用官方 τ² UserSimulator 与 DB／NL 评分。每个会话在独立子进程中运行，使用独立业务库、checkpoint 与费用账本。同一 run-id 再执行会从已有结果中识别待跑会话。

历史研究入口及前置条件如下。普通运行会调用供应商，需独立授权。`--report-only` 只读取已有记录。公开仓库提供部分组件及固定夹具，完整历史环境及原始运行目录由维护者归档。

1. 独立 τ 环境：`uv venv .venv-tau --python 3.12`，再按固定提交安装 `tau2`（`git+https://github.com/sierra-research/tau2-bench@fc0055dc4e0a316c3f83133267fbd6faaa770992`）。
2. τ 数据目录需含 `tau2/domains/retail/{db.json,policy.md,tasks.json}`，用 `HARNESS_TAU_DATA` 指定；可用 `prepare_assets --download` 获取这三个文件后按此结构放置。
3. `.env` 配置模型凭证；harness 以 `.env` 覆盖外层环境变量，并移除外层 `ANTHROPIC_AUTH_TOKEN`。

```powershell
# τ 能力内 14 题各 3 次，全局预算 5 元
uv run python -m evaluation.harness.run --suite tau-core --trials 3 --run-id my-run --budget-cny 5
# 生成并在官方环境校验英文多轮集与安全集（固定种子，生成后不覆盖）
uv run python -m evaluation.harness.build_datasets
.venv-tau/Scripts/python.exe evaluation/harness/validate_tasks.py evaluation/data/harness/b-multiturn/tasks.json
# 运行数据集子集：数据集名:标签（dev／holdout／compatible／扰动类型）
uv run python -m evaluation.harness.run --suite b-multiturn:holdout --trials 3 --run-id my-b
# 只重新汇总
uv run python -m evaluation.harness.run --run-id my-run --report-only
```

报告给出计划／运行／有效／成功、官方定义的 pass^k、按任务 bootstrap 的 pass^1 95% 区间、写入安全（未展示即写入、重复写入）、按系统／模拟用户／Judge 分列的费用和轮延迟 P50／P95。缺结果的会话计入分母；无效会话不算成功并单列原因。`calibrate.py` 导出断言判定供人工标注并计算 Judge 一致率。

Harness 的 Profile 固定各自的被测配置。legacy-single 与 legacy-multi 都运行零售 LangGraph，使用 window、inline 并关闭 Request Plan 和 Publish Revision。legacy 工作流是独立的零售兼容选项。普通入口的默认值不参与这些 Profile 的装配。Response Guard 由零售服务执行，F0/F1/F2 等专门评测的能力仍以各自快照为准。 [Profile 定义](harness/config.py)

## τ-retail与官方组件

历史任务来源为[τ²-bench固定提交](https://github.com/sierra-research/tau2-bench/tree/fc0055dc4e0a316c3f83133267fbd6faaa770992)。已记录的历史能力子集是 13 道零售题，不是全量 τ² 成绩，也不是上面 `tau-core` 命令示例的 14 题分母。不能用仓库历史数字代替新执行。

保留的`tau_bridge.py`／`tau_user_worker.py`提供独立模拟用户进程接口；`tau_eval_bridge.py`／`tau_eval_worker.py`提供官方DB／NL组件适配。它们需要调用方明确提供本地数据目录、任务、快照、轨迹与模型参数；不是附带历史计划的一键运行器。组件参数可用各worker的`--help`查看。官方DB、NL、联合reward和项目工程安全检查必须分列，模拟人工交接不等于真人接入。

## 历史结果的可复现边界

仓库提供方法、组件、汇总公式及公开固定夹具，也跟踪 [Knowledge V2](../knowledge/retail_v2/README.md) 和 [V1 分类工件](semantic_routing/README.md)。官方完整任务副本、私有批次输入和原始运行证据在仓库外。因此不能仅克隆仓库就复现0.9917或92.31%。维护者的历史完整离线检查与当前公开测试子集也不是同一个分母。新数据上的泛化和最新修复后的真实效果需要重新测量。

真实模型与 Judge 调用可能产生费用。默认测试不会自动启动付费评测。公开资产工具只获取固定上游的零售种子、政策、任务文件和许可证。完整官方环境需独立准备。 [运行指南](../docs/GETTING_STARTED.md#基础实时会话)

## 中文 C01/C03 有限试跑

本阶段正式试跑已结束：[原始评分、人工复核和边界](RESULTS.md#中文真实模型试跑)。保留下列命令是为了说明如何审计已冻结的执行约束，不构成再次试跑或启用可选功能的授权。

默认拒绝付费执行。操作员明确批准 DeepSeek `deepseek-flash`、C01 与 C03 各一次、每例 ¥0.50、合计 ¥1.00 后，才可传入下列授权参数。使用 WSL 或 Linux 原生 Git 检出和私有 Linux 输出目录。配置文件只读取 `LLM_MODEL`、`ANTHROPIC_BASE_URL`、`ANTHROPIC_API_KEY`，需指向 `https://api.deepseek.com/anthropic`。种子、政策和已冻结的本地 `C01-C12-v1.md` 通过 SHA-256 校验。

运行时基线为 `6f2af5227892f435e231de613b12b81e8a7b1a5f`（树 `930d4e7fb590969b1865ad4b870eaa7593845ee9`，与已验收的 PR #31 候选 `093accb018c0e0acc8fad533cce7b8cb7e1fb92f` 一致）。`ad0a0f7e45fee2dfd1ae596530abfd281cee85f5` 仅是历史基线，旧批次证据不变。运行时比较保护整个仓库，仅准入入口、此说明和测试可与基线不同；其中入口仍受完整执行 SHA 和树约束。账本、退款判断、`retail_runtime.py` 和依赖锁均不得偏离基线。

人工审查合并结果后，从**外部审查记录**填写实际执行提交和树的两个完整 SHA；不要从当前 `HEAD` 或最新 `main` 自动生成允许值。如果 squash 产生新提交，重新核对其树与已审候选一致，再固定新提交。在 WSL 原生 Linux 文件系统使用干净的独立 Git 工作树（包括无忽略文件和字节码缓存）；依赖、资产、配置和输出都在树外。用可信 uv 和 Python 3.12、已准备的 uv 离线缓存与私有目录，先执行只读检查（不需要凭证或批准）：

```bash
set -eu
reviewed_sha='<人工审定的完整执行提交 SHA>'
reviewed_tree='<人工审定的完整执行树 SHA>'
cd /private/reviewed-checkout
umask 077
reviewed_git() {
  env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/private/pilot-home \
    git --no-replace-objects -c core.fsmonitor=false -c core.untrackedCache=false "$@"
}
test "$(reviewed_git rev-parse HEAD)" = "$reviewed_sha"
test "$(reviewed_git rev-parse 'HEAD^{tree}')" = "$reviewed_tree"
checkout_status=$(reviewed_git status --porcelain=v1 --untracked-files=all --ignored=matching --ignore-submodules=none)
index_entries=$(reviewed_git ls-files -v)
test -z "$checkout_status"
printf '%s\n' "$index_entries" | awk '!/^H / { exit 1 }'
pilot() {
  env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/private/pilot-home \
    UV_PROJECT_ENVIRONMENT=/private/pilot-venv UV_CACHE_DIR=/private/uv-cache \
    UV_PYTHON=/trusted/bin/python3.12 UV_PYTHON_DOWNLOADS=never \
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
    /trusted/bin/uv run --locked --offline python -I -B -c \
    'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module("evaluation.harness.zh_pilot", run_name="__main__")' \
    "$PWD" --reviewed-sha "$reviewed_sha" --reviewed-tree "$reviewed_tree" "$@"
}
pilot --check-checkout
```

`--offline` 只限制 uv 依赖获取，不会阻止 Python 发出模型请求。只有收到独立付费授权后，才在同一已审工作树中运行：

```bash
pilot --config /private/deepseek.env --manifest /private/C01-C12-v1.md \
  --seed /private/retail-assets/db.json --policy /private/retail-assets/policy.md \
  --output /private/batches/rr-c01-c03-approved \
  --approve-paid 'deepseek-flash:C01,C03:CNY1.00'
```

C01 的状态、交易证据和账本均通过才启动 C03。原始响应、业务库和证据摘要存于批次私有目录。可审查后分享 `summary.json` 及 `summary.sha256`。同一路径已占用时拒绝再次运行，进程中断后用 `--inspect-output /private/batches/rr-c01-c03-approved` 读取槽位。应为同一次授权保留同一个批次路径。供应商最终账单仍需对账。

零费用验收复用真实 SDK 的模拟 HTTP 传输。将 `ZH_PILOT_TEST_MANIFEST`、`HARNESS_SEED_PATH` 和 `HARNESS_POLICY_PATH` 指向原始冻结文件，执行 `uv run --locked --offline python -B -m pytest -q tests/test_zh_pilot.py`。

### C03 独立授权与人工复核

正常 C01/C03 批次仍须 C01 通过后才能启动 C03。若只审查 C03，应在已审版本通过 `pilot --check-checkout` 后，另取一次仅覆盖 C03（每例、整批均为 ¥0.50）的付费授权。用同一个 `pilot` 启动函数和原始冻结资产，但使用**全新且不存在**的批次路径：

```bash
pilot --cases C03 --approve-paid 'deepseek-flash:C03:CNY0.50' \
  --config /private/deepseek.env --manifest /private/C01-C12-v1.md \
  --seed /private/retail-assets/db.json --policy /private/retail-assets/policy.md \
  --output /private/batches/rr-c03-standalone-approved
```

此入口不会创建 C01 槽位，不接续旧批次；C03 的确认、读写权限、幂等、用量对账及中断不重跑规则不变。不能用原 C01/C03 授权替代独立授权。

`NEEDS_REVIEW` 是 `FAIL` 的辅助标记，不是通过状态。明确无证据的到账断言仍失败；对可疑到账小标题仅作保守的二次检查，唯一可疑命中来自该标题时转人工复核，不放行或修改 Guard。人工结论应另存附录，不改写原始批次结果、证据或后续场景准入。

## 可选 Qwen 本地检索（WSL）

Qwen Embedding 和 Reranker 共用独立推理环境。通过 `RETAIL_QWEN_PYTHON` 指向该环境的 `bin/python`，Windows 使用 `Scripts/python.exe`。保留虚拟环境启动器路径可让 Python 加载该环境的依赖。两个变量留空时使用项目内的默认路径。

- 解释器依赖使用 `evaluation/embedding_requirements.lock`，CPU PyTorch 使用官方 CPU wheel 索引。
- `RETAIL_QWEN_MODEL_DIR` 可指向独立缓存，包含 `qwen3-embedding-0.6b` 和 `qwen3-reranker-0.6b` 子目录。版本和逐文件校验规则分别来自两个 worker 的 `MODEL_FILES`。
- Worker 启动检查本地快照并核验握手身份。推理只加载本地文件。WSL 的重排诊断可记录 RSS、峰值 RSS，以及 `/proc/self/smaps_rollup` 可用时的 PSS。

[Embedding 固定快照](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B/tree/97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3) · [Reranker 固定快照](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B/tree/e61197ed45024b0ed8a2d74b80b4d909f1255473) · [PyTorch CPU 索引](https://download.pytorch.org/whl/cpu/torch/)

## Knowledge V2 与有限 Support 工作流

通过显式配置选择公开的 `retail-knowledge-v2@2.0.0` 和有限 Support。沙箱范围为 Wireless Earbuds（9924732112）的蓝牙发现、配对和连接，建议限于 PAIR-01 至 PAIR-03。下列为质量优先的 R6 验收配置，使用已校验的独立 Qwen 解释器与缓存。

```bash
export RETAIL_LANGUAGE=zh RETAIL_AGENT_MODE=multi
export RETAIL_ENABLE_KNOWLEDGE=true RETAIL_KNOWLEDGE_CORPUS=retail-knowledge-v2
export RETAIL_SUPPORT_ENABLED=true RETAIL_SEMANTIC_ROUTING=false
export RETAIL_SUPPORT_COLLECTION=retail-v2-support-sandbox
export RETAIL_EMBEDDING_MODEL=qwen RETAIL_RETRIEVAL_MODE=hybrid
export RETAIL_RERANKER_MODEL=qwen RETAIL_RETRIEVAL_STRATEGY=relevance
export RETAIL_QWEN_PYTHON=/path/to/embedding-env/bin/python
export RETAIL_QWEN_MODEL_DIR=/path/to/models
```

V2 Support 使用同一 46 段冻结语料和独立集合身份，排障证据属于 `RRV2.SUP.*`。留空语料选择时，旧工作流继续检查 29+6 段语料和旧 Support manifest。仅明确商品及问题可以建立 V2 排障范围，省略式续接来自服务端已发布工作记录。排障及手段咨询不授予交易资格。支持建议和可见回复在同一次 SQLite 发布提交中持久化。

验收入口需要独立的 R6 实验目录、公开种子与政策、本机 Redis、HTTP Chroma（8002）及已校验的 Qwen 环境。在阻断外网且仅转发上述本机服务的环境中先运行 `python -B -m evaluation.retail_support_v2_agent prepare --assets /path/to/verified-retail-assets --out /path/to/new-run --namespace support-unique-run`，退出后以同一参数运行独立的 `resume` 进程。通过环境提供本机 Redis URL（`RR_REDIS_URL`）和 Qwen 路径。测试生成使用 SDK MockTransport，按实际工具、记录与交易状态验收。该 R6 历史批次的 C02 定向撤回为 **NOT_TESTED**。当前修复和覆盖见[矩阵](../docs/TESTING.md#当前功能与有效证据)。 [V2 语料与许可](../knowledge/retail_v2/README.md) · [Semantic Routing 归档](semantic_routing/README.md)


## P2 离线对照方法

采用 DeepSeek 官方 V4.1 Flash 文本词表，使用 system、messages、tools 的规范化输入字段近似计算。Anthropic 兼容服务会执行自己的消息渲染。用供应商已返回的未缓存、缓存读和缓存写之和作为输入实际量，输出单列。原 UTF-8 保守上界继续用于账本。

### 冻结评测规则

只接受 SDK 发送轨迹中能以同会话序号明确配对的完整请求对象及有效 Usage。历史轨迹写出时排序了键，无法恢复原始线缆字节顺序。硬上界对照使用排序后的请求对象和原有函数。以场景 ID 分组，把 ID 的 SHA-256 首字节能被 4 整除的场景放入独立测试集，其余放入校准集。场景身份不明的样本从主要评测排除。

T0 为默认 3 字符每 Token，T1 为按会话已结束回合角色请求 Usage 复算的指数移动平均，T2 为原保守字节上界，T3 为本地分词，T4 用校准集的实际输入与 T3 比值的中位数修正，软预算余量使用同组比值的 99 分位。独立测试集目标为 MAPE ≤ 10%，绝对相对误差 P95 ≤ 20%，余量覆盖 ≥ 99%，MAPE 低于 T1。运行前固定 32,000 软预算，检查实际量落在 80% 至 120% 的样本。低样本分组只报告观察值。

上下文使用 4、8、16、32 轮受控的公开商品回执和最新订单事务证据。C0 采用可见窗口，C1 采用未改变的 compiled 视图，C2 单独测 tokenizer 软预算，C3 测选择前后同口径分词。Tokenizer 无法通过准入时，C2 不改决策，C3 另以原字符软预算显式对照。验证当前消息、历史用户表述、待确认和业务回执、工具协议与持久化原件。任何预测降幅均按离线预测报告。

准备本地 UTF-8 JSONL，每行含 `batch`、`session`、`seq`、`task`、`turn`、`stage`、SDK `body` 及配对的返回 `usage`。先在同一 SDK 会话文件内按唯一 `seq` 关联请求与 HTTP 200 响应，检查请求体与 Usage 完整性，保留不同实际发送尝试。对可用的供应商响应标识做重复检查。原始明细保存在受控目录。

```bash
uv run --locked --offline python -B -m evaluation.token_estimation_eval /private/paired.jsonl /local/tokenizer.json
uv run --locked --offline python -B -m evaluation.context_selection_eval /local/tokenizer.json
```

上下文命令使用 2,000 的软预算和合成工具结果。C0 为 Window 可见历史前缀对照，C1 为未改写的 Compiled 视图，C2 加校准软预算触发既有快照去重，C3 再加商品回执投影。压缩模型关闭。这个实验测量模型可见视图及协议保真，真实业务通过情况来自独立脚本回归。 [P2 结果](RESULTS.md#p2-token-估算与上下文专项)

## P3 Adaptive RAG

开发集与独立保留集各 14 题。冻结数据使用 AI-assisted, source-grounded annotation，独立复核只查看原题、语料和业务规则。manifest 保存语料、数据集及原始资产哈希。开发集可用于策略选择，保留集只在候选冻结后执行。 [冻结清单](p3_data/manifest.json)

在禁外网环境准备真实 HTTP Chroma 和已锁定的本地 Qwen 权重后，执行以下入口。把 `--split` 改为 `holdout` 仅用于最终候选。`--caps-only` 仅在开发集比较 0、5、10、20 条候选。

```bash
python -B -m evaluation.retail_p3_eval --split dev --port 8002 \
  --qwen-python /path/to/qwen/venv/bin/python --models /path/to/qwen/models \
  --commit "$(git rev-parse HEAD)" --out /path/to/new-p3-dev
python -B -m evaluation.retail_p3_agent --split dev \
  --retrieval /path/to/new-p3-dev --out /path/to/p3-publication.json
```

P3-R0 使用现行 relevance 和模拟 SDK 改写，P3-R1 使用原始 Hybrid，P3-R2 增加有限子查询，P3-R3 增加条件重排，P3-R4 增加范围路由、覆盖与定向补检。报告分别记录原始候选、可接受工具证据、引用与发布行为。全链路时间包括 SDK 模拟、召回、重排及工具开销。固定模型资源、冷启动和每轮候选数与历史拆分实验分开记录。

## P3.1 Evidence Sufficiency

P3.1 的 4 道开发题和 4 道保留题以冻结 V2 语料、固定政策和当前业务实现为标注来源。另选 P3 已暴露的 H09 做永久回归，包含原始 Billing 工具复查和真实本地两轮服务调用。 [P3.1 manifest](p31_data/manifest.json) · [H09 审计](P31_H09_AUDIT.md)

在禁外网环境启动本地 HTTP Chroma，并准备固定 τ² 资产与锁定本地 Qwen。以下入口记录被覆盖的必要组、实际召回调用、工具范围和经脚本驱动的现行发布文本。保留集只用于冻结后的实现。首次启动与预热独立记录，计时仅统计被评估轮次，不包括用于建立可信 Support 记录的前序轮次。

```bash
python -B -m evaluation.retail_p31_eval --split dev --port 8002 \
  --assets /path/to/retail-assets --models /path/to/qwen/models \
  --qwen-python /path/to/qwen/venv/bin/python --commit "$(git rev-parse HEAD)" \
  --out /path/to/new-p31-dev
```

若提供 `--prior-publication`，入口用 P3 原始检索结果重放发布反例。重放执行当前 Citation Guard，P3 原报告及原始测量继续独立保存。


## P4 专项复现

[P4 专项报告](P4_RESULTS.md) 记录 Memory、Task Facts、Profile、Semantic Routing 与核心架构对照。M/F 资产无关专项见 [test_p4_memory_facts.py](../tests/test_p4_memory_facts.py)，架构切片复用 [业务确认夹具](../tests/test_retail_confirmation.py)。语义路由使用 [现有冻结工件与回退报告](semantic_routing/README.md)。

## P5 最终评测入口

[P5 专项报告](P5_RESULTS.md) 记录 P5B 已执行的 26 槽与独立的 P5C 定向真实回归。中文产品业务和官方英文 τ² 能力子集分别评分。真实入口要求与被测版本、资源、费率及额度绑定的明确授权。
