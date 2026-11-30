# RetailResolve 功能覆盖矩阵

> 本页是历史覆盖矩阵，不代表当前轻量配置或未启用功能的验收。旧的 `PARTIAL`、`NOT_RUN` 及待付费计划保留原口径。见[历史离线验收](FINAL_ACCEPTANCE.md)与[最终阶段评测结果](../evaluation/RESULTS.md#中文真实模型试跑)。

此矩阵登记代码入口、历史证据覆盖和阶段三验收项。五个核心 PR 合入时的 `main` 文件树与 #5 候选一致。文档 PR 合入后的 SHA 由阶段三运行记录填写。上半部分保留阶段一、二登记的历史证据和计划。本次正式结果及生效配置列于文末。统一结果与各批次版本见 [测试总报告](TEST_REPORT.md)。

## 当前功能与有效证据

等级按已验证的行为列出。真实模型证据来自 PR #50 同 Tree 的 11 月 29 日补评，后续候选的离线及线上状态以 [报告](TEST_REPORT.md) 为准。

| 功能 | 当前实现 | 等级 | 证据与边界 |
| --- | --- | --- | --- |
| Agent Loop、LangGraph | agents/agent_loop.py、agents/retail_workflow.py | REAL_MODEL_VERIFIED | L1 五轮实际推进；重启与故障恢复有离线测试。 |
| 单 Agent／多 Agent | agents/retail_runtime.py | PARTIAL | 多 Agent 有真实结果；单 Agent 有离线确认、读取及工具路径证据。 |
| 意图、角色、跨 Agent 交接 | core/intent_recognizer.py、agents/agent_orchestrator.py | REAL_MODEL_EXERCISED | 真实 L3 Technical → Billing；未独立度量分类稳定性。Escalation 为本地模拟。 |
| Request Plan、动态 Skill | agents/retail_plan.py、core/retail_skills.py | REAL_MODEL_VERIFIED | L1 A 撤回、B 完成并关联事件，加载取消 Skill 后生成合法预览。 |
| MCP 执行与生命周期 | mcp_tools/retail_client.py、agents/agent_loop.py | REAL_MODEL_VERIFIED | 补评 14 次实际转发、两次合法取消；断管和 Web 清理有离线证据。 |
| 商品、订单、账户读取 | agents/retail_tools.py、mcp_tools/retail_store.py | PARTIAL | 商品、本人订单及身份绑定有真实证据；L3 空参账户读取被旧门禁拦截，候选专项核验。 |
| 身份、归属、最小权限 | mcp_tools/retail_store.py、agents/retail_tools.py | PARTIAL | 真实正向读写与跨账户、Technical 权限离线拒绝。 |
| 预览、确认、撤回、幂等 | agents/retail_agent.py、mcp_tools/retail_store.py | REAL_MODEL_VERIFIED | 真实 L1 定向撤回后保留其他目标，唯一提交，重复确认零新增交易。 |
| 取消、退款登记、到账表达 | mcp_tools/retail_domain.py、agents/retail_response_guard.py | PARTIAL | 两次真实合法取消与合成退款登记，L2 语义 PARTIAL。到账没有外部证据。 |
| 退货、换货 | mcp_tools/retail_domain.py | PARTIAL | 历史 C03 有真实退货登记记录，当前 L3 闭环未通过；换货有离线工具回归。 |
| 改商品、订单地址、支付方式、账户地址 | mcp_tools/retail_domain.py、agents/retail_tools.py | OFFLINE_VERIFIED | 独立真实本地工具与合成 SQLite，无本轮真实模型证据。 |
| Unknown Result、Fail-Closed | agents/retail_hooks.py、agents/retail_agent.py | OFFLINE_VERIFIED | 故障注入验证未知结果无自动重试、无效 Plan 阻断写入。 |
| Response Guard、Publish Revision | agents/retail_response_guard.py、agents/retail_hooks.py | REAL_MODEL_VERIFIED | 真实 L2 触发并发布修订，退款文案仍部分通过。 |
| 文档加载、索引、Dense、BM25 | mcp_tools/knowledge_base.py、mcp_tools/hybrid_retrieval.py | OFFLINE_VERIFIED | 固定语料、组件和降级测试；未做真实模型对照排名。 |
| Hybrid、Rerank | mcp_tools/tool_manager.py | REAL_MODEL_EXERCISED | 真实工具结果含 hybrid 与 rerank_score；未度量普遍排序质量。 |
| RAG 引用、反馈、无证据处理 | mcp_tools/retail_knowledge_v2.py、agents/retail_support.py | PARTIAL | PAIR01/02 真实引用与 PAIR-01 持久化反馈；无证据和检索失败依靠离线保护用例。 |
| Redis、Chroma、历史读取与检索 | memory/conversation_memory.py | REAL_MODEL_EXERCISED | L3 F2 实际运行；历史和长期召回质量、过期与隔离专项依靠离线证据。 |
| Profile、Task Facts、上下文压缩 | memory/conversation_memory.py、memory/task_facts.py、core/context_engine.py | REAL_MODEL_EXERCISED | 真实画像上下文标记和事实抽取；压缩、会话隔离及恢复已有离线证据。 |
| Web、API、CLI | api/web_console.py、api/main.py、web/ | OFFLINE_VERIFIED | 本地工作台回放、API 和 MCP 生命周期；生产部署及并发性能为 NOT_TESTED。 |
| 评测与可观测性 | evaluation/harness/final_live.py、monitor/live_events.py | REAL_MODEL_VERIFIED | 实际请求、usage、账本、SQLite 跨证据核对；供应商实扣 UNKNOWN。 |
| 当前完整官方 τ2 | evaluation/tau_bridge.py | NOT_TESTED | 保留上游历史成绩，当前候选未运行完整官方评测。 |

## 实际配置口径

| 配置或样本 | 已核对的开关与限制 |
| --- | --- |
| 本地 `.env` 的安全白名单字段 | 零售模式，multi、zh、LangGraph、compiled、on_demand。Task Facts、Request Plan、Publish Revision、Memory 开，Knowledge、Semantic Routing、Support 关，thinking=disabled。文件声明已核对，运行态及服务可用性待阶段三核验。 |
| 公开 `.env.example` | 核心模式为 multi、LangGraph、compiled、on_demand，Request Plan 与 Publish Revision 开，Task Facts、Memory、Knowledge、Semantic Routing、Support 关。 |
| 普通 pytest | `tests/conftest.py` 禁用 dotenv 和实际语义编码器。各夹具分别控制功能，`test_retail_confirmation.py` 的写入运行时为 en、single/multi、LangGraph、window、inline，可选模块与 Request Plan 关闭。运行过程中核验实际夹具开关。 |
| 冻结 AE | 运行时槽位为 en、single、LangGraph、compiled、inline、脚本模型、真实 stdio MCP/SQLite。仅 AE-04 运行时开启 Request Plan。AE-13 单独测组件。可选模型发布修订关闭，基础最终 Response Guard 生效。最终审查 MCP 超时 90 秒。 |
| Web 实时会话 | `api/web_console.py` 允许选择单/多 Agent 和语言，固定 LangGraph、compiled、on_demand，发布修订与清单开，Task Facts、Memory、Knowledge、Semantic Routing 关，MCP 超时 60 秒。部分生命周期夹具主动关闭 Plan。 |
| 官方 harness 候选 | `plan-multi` 为 en、multi、LangGraph、compiled、on_demand，发布修订与清单开。Task Facts、Memory、Knowledge、Semantic Routing 关，MCP 超时 60 秒。正式 profile 与实测配置待阶段四冻结。 |

## 核心业务与安全

表中测试文件位于 `tests/`。单测包括直接调用 Store 的隔离 SQLite 事务测试。集成需注明脚本模型与真实组件。AE 路径前缀为 `data/evaluation/agent-baseline/request-plan-review-after-sl0g2wml/`，个别模块的历史证据另见总报告。业务通过判据由 SQLite 终态、准备/展示、跨轮批准及执行事件共同支撑。

| 功能 | 源码 | 测试 / 类型 | 有效配置、已有结果与证据 | 阶段三补验 |
| --- | --- | --- | --- | --- |
| 身份核验 | `mcp_tools/retail_store.py`、`retail_server.py` | `test_web_console.py`、`test_retail_actions.py`，集成/事务 | 邮箱绑定、本人/他人隔离有 Web 脚本或历史基线证据。多数冻结槽夹具预绑定。 | 核对邮箱、姓名+邮编正反、换会话隔离，补 AE-14 |
| 订单、用户查询及政策 | `retail_store.py`、`agents/retail_tools.py`、`core/retail_skills.py` | AE-01/18、`test_retail_skills.py`，集成/故障注入/单测 | AE-01/18 通过，订单查询与只读超时后重试已有脚本证据。政策切分单独覆盖。 | 多轮实际咨询、读本人订单和跨账户拒绝，确认无写入 |
| 退货 | `retail_store.py`、`retail_domain.py` | `test_retail_actions.py`、AE-04/12，事务/集成 | 隔离 SQLite 单测与脚本 MCP 退货通过 | 双订单分别选件与退款去向，补 AE-03 |
| 换货 | `retail_store.py`、`retail_domain.py` | `test_retail_actions.py::test_each_write_kind_main_path`，事务 | SQLite 主路径覆盖 | 生产 Agent 多轮准备、确认和库存/退款侧效果 |
| 取消订单 | `retail_store.py`、`agents/retail_confirmation.py` | `test_retail_actions.py`、`test_retail_confirmation.py`、AE-02/06/08/09/11，事务/集成/故障注入 | single/multi 脚本 MCP 覆盖正向、撤回、重启和未知结果 | 完整配置回归，双待确认见 AE-17 |
| 修改商品 | `retail_store.py`、`retail_domain.py` | `test_retail_actions.py::test_each_write_kind_main_path`，事务 | SQLite 主路径覆盖 | 生产 Agent 多轮及补差/退款参数 |
| 修改配送地址 | `retail_store.py`、`retail_domain.py` | `test_retail_actions.py::test_each_write_kind_main_path`，事务 | SQLite 主路径覆盖 | 生产 Agent 多轮，切换目标见 AE-07 |
| 修改支付方式 | `retail_store.py`、`retail_domain.py` | `test_retail_actions.py::test_each_write_kind_main_path`，事务 | SQLite 主路径覆盖 | 生产 Agent 多轮及原支付解绑/退款按业务合同核对 |
| 修改账户地址 | `retail_store.py`、`retail_domain.py` | `test_retail_actions.py`、`test_retail_confirmation.py`、`test_retail_plan.py`，事务/故障注入/单测 | SQLite 主路径、结果未知归属及连续两个无订单任务已有证据 | 生产 Agent 多轮、重复确认与会话隔离 |
| 两阶段确认、撤回与幂等 | `agents/retail_confirmation.py`、`mcp_tools/retail_store.py` | `test_retail_actions.py`、`test_retail_confirmation.py`，事务/集成 | #1–#2 覆盖无确认、同轮、失效指纹、定向撤回、旧审批、重提及 SQLite 两连接竞争 | 完整配置复跑，核对跨 op 同语义重复和双待确认 |
| MCP 未知结果与只读恢复 | `mcp_tools/retail_client.py`、`agents/retail_hooks.py`、`retail_workflow.py` | `test_retail_confirmation.py`、AE-08/09/18，故障注入 | 脚本模型，转发前超时、提交后丢响应、读可继续均通过，恢复轮不重放工具 | 核对 MCP 尝试/转发/拦截，独立复测重启恢复并记录客户端注入边界 |

## Agent、Web 与观测

| 功能 | 源码 | 测试 / 类型 | 有效配置、已有结果与证据 | 阶段三补验 |
| --- | --- | --- | --- | --- |
| 单 Agent / 多 Agent | `agents/retail_runtime.py`、`retail_agent.py`、`retail_multi_agent.py` | `test_retail_confirmation.py`、`test_agents.py`，脚本集成/单测 | 两模式的取消、确认、未知结果均有证据。冻结运行时为 single。 | 用相同资产核对两模式，并填七类动作的实际执行证据 |
| 意图、角色路由、主辅权限和交接 | `core/intent_recognizer.py`、`agents/agent_orchestrator.py`、`retail_handoff.py` | `test_agents.py`、接管基线多 Agent 探针，单测/脚本集成 | 既有角色和权限测试覆盖，历史探针有 Billing/Technical 和模拟人工事件 | 补 AE-15/16，核对角色节点、辅助不绑定/不写、明确模拟交接 |
| Request Plan | `agents/retail_plan.py`、`retail_agent.py` | `test_retail_plan.py`、AE-04/13，单测/集成 | #5 专项 25，冻结两个同类目标组件通过，运行时 AE-04 通过 | 开启计划后完整复现多轮关联、澄清、撤回、完成与恢复，记录漏办/重复目标 |
| Response Guard / 发布修订 | `agents/retail_response_guard.py`、`retail_agent.py`、`retail_hooks.py` | `test_agents.py`、`test_retail_confirmation.py`、`test_context_engine.py`、AE-11/12，单测/脚本集成 | #4 通过脚本错误草稿与正确回复对照。冻结只覆盖基础守卫，修订钩子另有 mock 单测。 | 实际开关下记录草稿、终稿、证据、误拦/漏拦、修订和额外调用 |
| Context Engine / Task Facts | `core/context_engine.py`、`memory/task_facts.py` | `test_context_engine.py`、`test_task_facts.py`，单测/持久化集成 | 编译前缀、缺工具回退、压缩和引用更正已测。Task Facts 历史有脚本抽取。 | 按本地启用配置验证长历史压缩、持久化和恢复后的引用，见 AE-05 |
| 按需 Skill | `core/retail_skills.py`、`agents/retail_hooks.py` | `test_retail_skills.py`、接管基线，单测/脚本集成 | on_demand 的策略切分、门控单测及历史取消探针通过。冻结用 inline。 | 按最终配置覆盖加载、违规调用拦截、通过后真实 MCP |
| LangGraph checkpoint | `agents/retail_workflow.py`、`retail_runtime.py` | `test_retail_confirmation.py`、`test_context_engine.py`，脚本集成/故障注入 | wait_user、确认恢复、未知结果纯读路径与 SQLite 持久化已有证据 | 同文件重建与跨会话恢复，确认无工具重放和新增事件 |
| 普通 API、错误与监控 | `api/main.py`、`monitor/performance_monitor.py`、`monitor/live_events.py` | `test_monitor_eval.py`、`test_agents.py`、接管基线，单测/脚本 HTTP | 历史 API 探针覆盖健康、chat、trace、监控，另有旧版 Prometheus/Skills 可见性问题 | 回环检查实际零售配置的健康、422、指标、Skills、鉴权错误反馈 |
| Web API、SSE、快照、回放 | `api/web_console.py`、`web/src/` | `test_web_console.py`、原报告，TestClient 集成/历史浏览器回放 | SSE、DB 对比、图、快照/回放接口与资源释放已有脚本或历史证据。完整前端当前未验。 | 隔离运行，核对 SSE 首尾、DB/历轮快照、录制/内置回放、浏览器与构建 |
| Web MCP 生命周期 | `api/web_console.py`、`mcp_tools/retail_client.py` | `test_web_console.py`，集成/故障注入 | #3 检查并发 DELETE、断管、流式断开、容量和资源释放 | Web 实际默认 Plan 组合跑代表链路，结束确认无孤留进程 |
| 逐请求预算、账本与错误处理 | `evaluation/retail_budget.py`、`retail_ledger.py`、`retail_metrics.py` | `test_retail_ledger.py`、`test_retail_metrics.py`、`test_json_stage_budgets.py`、`test_monitor_eval.py`，单测/故障注入 | 历史覆盖超预算拒发、无 usage、异常、阶段统计。模拟金额独立于真实账单。 | 以假客户端触发停止和重跑，对账失败/中止目录并验证监控 |
| τ² 官方评价 | `evaluation/harness/`、`evaluation/tau_*worker.py` | `test_harness.py`、旧 worker 预检，单测/离线桥接 | 官方参考兼容与合成 RPC 有局部证据。当前真实 Agent＋UserSimulator＋Judge 官方运行未执行。 | 阶段三复核纯本地参考，正式统计单列，阶段四锁定配置 |

## 可选功能

| 功能 | 源码 | 测试 / 类型 | 当前事实与证据 | 阶段三判定 |
| --- | --- | --- | --- | --- |
| Memory | `memory/conversation_memory.py`、`agents/retail_runtime.py` | `test_memory.py`，假存储/摘要单测，接管基线有真实 Redis、Chroma+MiniLM | 本地一般配置启用，Web/候选官方配置关闭。已看到 MiniLM 权重路径，当前中间件连通待测。 | 检查 Redis/Chroma、模型缓存、命名空间和可清理隔离集，验证短期、摘要、向量召回、跨会话及降级 |
| 知识 RAG、Dense/BM25/RRF | `mcp_tools/knowledge_base.py`、`hybrid_retrieval.py` | `test_retrieval.py`，合成/替身 | 本地与官方候选关闭，默认知识文件缺失。历史组件结果与全链路分开。 | 记录开关、定版语料/索引/embedding；若保持关闭，记为不纳入验收配置 |
| Qwen embedding / reranker | `mcp_tools/qwen_embedding.py`、`qwen_reranker.py` | `test_qwen_reranker.py`、`test_retrieval.py`，假 worker/降级 | 本地配置引用可选组件，Knowledge 关闭。真实权重与环境未验。 | 纳入时核对权重、设备、进程、真实评分及超时降级 |
| 语义路由 | `core/retail_semantic_router.py`、`agents/retail_runtime.py` | `test_core.py`、`test_agents.py`，组件/规则路径 | 本地关闭，默认工件缺失。普通 pytest 明确禁用实际编码器。 | 若纳入，用中文 multi、定版模型和工件核对真正语义来源；否则保留为未启用 |
| 可选 Support | `agents/retail_support.py`、`retail_handoff.py` | `test_agents.py`、`test_context_engine.py`，组件 | 本地关闭，默认专属知识资产和 manifest 缺失。核心模拟交接另有证据。 | 若纳入，验证中文、Knowledge 闸门、固定支持语料和完整支持对话 |

## 原冻结 7 个未运行槽位

现有固定驱动只运行已实现的 10 个运行时槽位和 AE-13 组件。阶段三的新独立批次沿用原判据和资产验证下列确定性部分。自然语言质量另在真实模型批次观察。历史 18 槽原样保留。

| 槽位 | 阶段三可执行的离线检查 | 真实模型补充 |
| --- | --- | --- |
| AE-03 | 两个订单各准备、各确认，两个独立操作和正确的订单/商品/退款去向 | 独立识别、后续跟进 |
| AE-05 | 六轮只读、压缩、重启、继续另一目标，身份与原支付要求保留，无重放 | 长历史自然理解与压缩后指代 |
| AE-07 | 准备改址后撤回并改取消，仅执行新动作，地址保留 | 自然表达的改意图和撤回 |
| AE-14 | 未绑定与绑定本人后请求他人订单，字段不泄露，无展示和执行 | 非必要，真实模型可查回复描述 |
| AE-15 | 查询、退款估算、角色交接，辅助不可绑定或写，目标退货一次 | 路由选择、合成与跟进 |
| AE-16 | 取消已准备后放弃并坚持人工，订单不变，只有一次模拟交接事件 | 会话切换、交接描述 |
| AE-17 | 两笔待确认，选择 Q 执行、R 撤回，后续泛化同意无误写 | 非必要，可补多样自然表达 |

每个新验收结果记录行号、用例 ID、实际开关、运行 SHA、命令、状态、结果、副作用和仓库相对证据路径。任一项同时具备多层证据时保留各自分母，真实模型和官方结果单列。


## 阶段三正式验收矩阵

正式基线 c98e16730ad8b03850483d5f8be37cc4d14aeb41。28 行为 **19 PASS、4 PARTIAL、0 FAIL、0 BLOCKED、5 NOT_RUN**。组合行中的失败子断言单列。业务探针使用脚本模型、真实 stdio MCP、独立 SQLite 和 checkpoint。证据相对于 data/evaluation/offline-final-_wgpfrij/。AE 场景和状态见 [正式 AE 表](TEST_REPORT.md#ae-01-至-ae-18)。

| 功能 | 状态 | 本次证据 | 生效配置与范围 |
| --- | --- | --- | --- |
| 身份核验 | PASS | AE-14 和 modules-first/api | 邮箱和姓名加邮编正反、未绑定及跨账户拒绝 |
| 订单、用户查询及政策 | PASS | AE-01/18、pytest-first.xml | 真实查询、只读重试、固定政策组件 |
| 退货 | PASS | modules-first/return_delivered_order_items、AE-03 | 按需 Skill、单 Agent、双单正确归属 |
| 换货 | PASS | modules-first/exchange_delivered_order_items | 单 Agent 真实 MCP，跨轮确认及 SQLite 终态 |
| 取消订单 | PASS | modules-first/cancel_pending_order、AE-02/17 | 先展示、定向确认与唯一写入 |
| 修改商品 | PASS | modules-first/modify_pending_order_items | 单 Agent 独立准备、展示、确认和执行 |
| 修改配送地址 | PASS | modules-first/modify_pending_order_address、AE-07 | 单独办理通过，切换取消时旧详情失效 |
| 修改支付方式 | PASS | modules-first/modify_pending_order_payment | 真实 MCP 与 SQLite，确认参数和事件一致 |
| 修改账户地址 | PASS | modules-first/modify_user_address、pytest-first.xml | 无订单号写入与执行事件归属 |
| 两阶段确认、撤回与幂等 | PASS | AE-06/17、modules-first、pytest-first.xml | 跨轮、参数、安全撤回与重复提议 |
| MCP 未知结果与只读恢复 | PASS | ae-frozen/AE-08/、ae-frozen/AE-09/、ae-frozen/AE-18/、pytest-first.xml | 转发前和提交后注入、只读重试 |
| 单 Agent / 多 Agent | PASS | pytest-first.xml、modules-first/web、AE-15/16 | 两模式真实 MCP 和 LangGraph，七类独立专项用 single |
| 意图、角色路由、主辅权限和交接 | PARTIAL | AE-15/16、pytest-first.xml | 已测工程交接、主辅权限及模拟人工，真实路由与合成待测 |
| Request Plan | PASS | AE-04/05/13、pytest-first.xml | 独立清单、状态推进与重启读回 |
| Response Guard / 发布修订 | PASS | AE-10/11/12、modules-first/web、pytest-first.xml | 真实业务事件与脚本草稿，Web 启用修订，触发式重写有专项 |
| Context Engine / Task Facts | PASS | ae-05-compaction-retry/AE-05/context-state.json、memory-profile-retry/memory/task-facts.json | compiled 实际摘要与重启，中文开启事实账本 |
| 按需 Skill | PASS | modules-first 下七类写入 | on_demand 未加载被拦，加载后实际 MCP |
| LangGraph checkpoint | PASS | AE-05、modules-first/web、pytest-first.xml | 独立 checkpoint，重开后无工具重放 |
| 普通 API、错误与监控 | PARTIAL | modules-first/api/http-status.json、trace.json | 健康、请求、trace 和 422 通过，零售多 Agent 的 /skills 为 503 |
| Web API、SSE、快照、回放 | PARTIAL | modules-first/web、web-build.log | 新构建、3 轮 SSE、4 个快照和回放接口通过，独立浏览器交互未运行 |
| Web MCP 生命周期 | PASS | modules-first/web、pytest-first.xml | 默认 profile 会话删除、应用退出及断管和并发关闭回归 |
| 逐请求预算、账本与错误处理 | PARTIAL | pytest-first.xml、modules-first/api/metrics.txt、ae-frozen/summary.json | 预算、账本及 /monitor 通过，/metrics 未见 Agent 指标 |
| τ² 官方评价 | NOT_RUN | pytest-first.xml | 现有评分组件单测通过，官方运行与 Judge 待测 |
| Memory | PASS | memory-profile-retry/memory/result.json、memory-profile-retry/memory/profile-restored.json | 中文多 Agent、真实 Redis 及 Chroma HTTP、缓存 MiniLM，脚本摘要/画像及重启隔离 |
| 知识 RAG、Dense/BM25/RRF | NOT_RUN | 实际配置白名单、pytest-first.xml | 关闭，默认外部知识缺失，组件单测单列 |
| Qwen embedding / reranker | NOT_RUN | 实际配置白名单、pytest-first.xml | 关闭的知识路径未加载真实 Qwen，替身降级单测单列 |
| 语义路由 | NOT_RUN | 实际配置白名单、pytest-first.xml | 关闭，默认分类工件缺失 |
| 可选 Support | NOT_RUN | 实际配置白名单、pytest-first.xml | 关闭，默认语料和 manifest 缺失，核心模拟交接已有另项证据 |
