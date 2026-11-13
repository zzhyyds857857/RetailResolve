# OrderWeave 二次开发前基线测试报告

测试日期 2026-11-13（Asia/Shanghai）。工作区为 OrderWeave 项目根目录。Git 为本地 `main`，尚无提交，已有 `origin`。本次基线对应测试时的工作目录。

## 1. 结论

**项目可以在现有本机环境中启动并完成离线工程闭环。核心写入的正常路径通过，安全边界仍有失败项。** FastAPI、Web、LangGraph、stdio MCP 与 SQLite 均实际运行。普通咨询、会话绑定、本人订单查询、取消详情展示、重建运行时后确认和重复确认的代表场景均有工具或数据库证据。英文撤回后的旧操作失效、单 Agent 写结果未知后的重发、Web MCP 会话清理均复现了问题。

建议先修复写入安全边界，再扩展写类 Agent 能力。只读咨询、上下文与诊断方面的二开可以开始。真实模型的供应商连通性、自然语言理解、确认语义、真实延迟与费用均未验证。本轮新增付费调用为 0。

## 2. 环境与隔离

| 项目 | 实际结果 |
| --- | --- |
| 运行环境 | Windows PowerShell 经项目脚本使用既有 WSL2 Ubuntu 24.04。普通工具沙箱访问 WSL 返回 `E_ACCESSDENIED`，通过授权执行通道继续。 |
| 解释器 | CPython 3.12.16，项目 `.venv-wsl/bin/python`，基础解释器位于 `.tools/python-wsl/`。uv 0.13.7，SQLite 3.53.1。 |
| 依赖 | `uv pip check` 检查 123 个包，全部兼容。LangGraph 1.2.16、langgraph-checkpoint-sqlite 3.1.2、MCP 1.12.4、FastAPI 0.115.5、Uvicorn 0.32.1、Anthropic 0.40.0、Redis 客户端 5.2.1、ChromaDB 客户端 0.5.23、pytest 8.3.4。 |
| 凭据与预算状态 | `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL`、`LLM_MODEL` 已设置。预算、输入和输出单价均为正数。业务库、种子、政策、账本和事件日志路径已设置。仅检查状态，模型服务可用性待验证。 |
| 功能开关 | 零售模式、中文、multi、langgraph、compiled、on_demand。Request Plan、Publish Revision、Task Facts、Memory 已开启。Knowledge、Semantic Routing、Support 已关闭。 |
| SQLite 与种子 | 默认业务库 `data/retail/retail.db`、同目录预算账本与派生 checkpoint 在检查时尚不存在。checkpoint 路径留空时由业务库派生为 `retail.checkpoints.sqlite`。种子、政策、任务集和许可证的离线 SHA-256 校验通过。探针在临时目录成功初始化独立业务库、checkpoint、账本和日志。 |
| Redis | Docker `orderweave-redis` 健康，Redis 7.4.12，WSL 回环地址端口 6380。用当前配置认证 PING 通过。 |
| ChromaDB | Docker `orderweave-chromadb` 健康，ChromaDB 0.5.23，WSL 回环地址端口 8002。HTTP heartbeat、隔离集合写入和查询通过。 |
| 前端 | 项目 Node.js v24.22.2，`web/node_modules`、`web/dist/index.html` 均已存在。TypeScript `--noEmit` 通过，Vite 5.4.11 在系统临时目录完成构建，43 个模块。临时构建的 JS/CSS 文件名与现有 dist 一致。 |
| 端口 | 测试前后，WSL 中间件端口 6380、8002 处于监听状态，8000、8010、5173 无监听。API 与实时 Web 探针绑定临时回环端口，浏览器回放短时使用 8010，测试后已关闭。 |

先检查了 README、`.env.example`、`pyproject.toml`、本地安装说明、启动脚本、测试目录和各运行入口。执行时保留已配置的解释器和锁文件。独立订单库使用同一份公开种子初始化。除了脚本模型及明确列出的故障注入，LangGraph、MCP、SQLite、HTTP、记忆客户端均走真实实现。Redis 与 ChromaDB 使用本次专用键前缀和集合后缀，测试后清理本次测试对象。Web 实时沙箱也使用临时根目录。

## 3. 测试结果总览

PASS 表示表内范围通过。FAIL 表示该项观察到失败。SKIP 表示配置关闭、平台不适用或本轮主动跳过。BLOCKED 表示缺少执行所需资源。

| 测试模块 | 状态 | 测试方式 | 结果说明 |
| --- | --- | --- | --- |
| 环境与依赖 | PASS | WSL 解释器、uv、依赖核对、公开资产校验 | 123 个包兼容，4 个公开资产通过哈希校验。 |
| 自动化测试 | PASS | pytest 全量 | 182 项，181 通过、0 失败、1 跳过、0 错误，38.05 秒。 |
| LangGraph | PASS | 脚本模型 + 正式运行时 + SQLite checkpoint | 会话跨轮保留绑定与待确认。关闭并重建运行时后，从 `wait_user` 经 `resume_input` 继续。未知结果探针进入 `recover_result`，该轮 0 模型、0 MCP。 |
| MCP 工具 | PASS | 真实 stdio 子进程 + 客户端 trace | 协议 2025-06-18，发现并校验 16 个工具。查询参数和结构化结果按 MCP 校验通过。未绑定及已绑定的外用户订单查询均由工具拒绝。 |
| MCP 写结果未知 | FAIL | 模拟已提交后响应丢失、模型再提同一工具 | single 发送 2 次，multi 发送 1 次并拦截第二次提议。两条测试路径各仅写入一次。 |
| 两阶段确认 | FAIL | 隔离业务库、MCP 与业务事件 + Store 单测 | 正常准备、跨轮确认、重复确认、过期指纹拒绝均通过。英文明确撤回后旧操作仍可在后续批准时执行。中文代表场景撤回后旧记录失效。 |
| 多 Agent 协作 | PASS | 实际节点与工具轨迹 | General 接待和查询，Technical 辅助后交 Billing，Escalation 产生模拟 `handoff_requested`。辅助 Technical 提议绑定被 allowlist 拦截，0 MCP，业务库无绑定。 |
| Context Engine | PASS | `tests/test_context_engine.py`、多轮运行 | 验证历史追加、缺失工具的文本渲染、压缩持久化及稳定读取。真实模型摘要质量未测。 |
| Skills | PASS | `tests/test_retail_skills.py` + 实际工具循环 | 首次未加载的取消调用被 `skill_gate` 拦截。加载 `cancel_pending_order` Skill 后，实际 MCP 调用产生待确认详情。Skill 加载在 Agent 进程执行。 |
| Request Plan | PASS | `tests/test_retail_plan.py` + 实际业务事件 | 取消从 `awaiting_confirmation` 变为 `done`，未执行的地址修改保持 `open`。抽取由脚本返回，判断依据为 SQLite 事件。 |
| Task Facts | PASS | `tests/test_task_facts.py`、运行阶段轨迹 | 校验引用来自消息以及更正保留历史。实际运行出现 `extract` 阶段，真实模型抽取质量未测。 |
| 回复守卫 | FAIL | `tests/test_context_engine.py`、`tests/test_agents.py`、两种脚本草稿 | 已覆盖规则成功拒绝并改写虚假身份/退货声明，另一种英文表达无事件也被发布。 |
| Redis Memory | PASS | 当前连接配置 + 独立命名空间 + Agent | 一轮 Agent 对话实际写入 2 条 Redis 消息。补充消息触发 15 条压缩阈值，保留最近 5 条，并写入摘要。 |
| ChromaDB 长期记忆 | PASS | 真实 HTTP 服务 + 本机 MiniLM | 生成 1 条情景记忆，查询召回 1 条，证实记忆已接入，测试摘要使用脚本模型。用户画像和跨会话召回未测。 |
| 知识库 / Dense + BM25 / RRF | SKIP | 当前配置检查、组件单测与合成探针 | 线上零售知识库关闭，`/search` 返回预期的 503。未见本机固定知识语料。合成查询的 BM25 与 RRF 排序通过，Dense 排名由脚本提供。Chroma 情景记忆的向量召回有实测，零售 RAG 全链路未测。 |
| Qwen Reranker | BLOCKED | 已有单测、资源检查 | 排序、超时、缺权重与降级的脚本测试通过。缺少本地 embedding 环境及 Qwen 权重，未加载真实模型。 |
| 语义路由 | SKIP | 配置和资源检查 | 配置关闭，缺少分类工件、Qwen 权重及独立环境。当前二开可保持关闭。 |
| FastAPI | PASS | Uvicorn 回环 HTTP + 脚本模型 + stdio MCP | `/health`、`/chat`、`/trace/tool/{request_id}`、`/monitor`、`/metrics` 均 200。有效聊天有 2 条实际工具轨迹，非法空请求体 422。 |
| 可观测性 | FAIL | 事件流、账本、trace、Prometheus 检查 | 能读取节点、模型、工具、token、延迟和账本；零售多 Agent 模式 `/metrics` 未导出本轮 Agent 执行指标，`/skills` 返回 503。 |
| Web 控制台 | FAIL | 实际 HTTP + 浏览器回放 | 页面、静态资源、图接口、内置及新录制回放、SSE、快照通过。原会话工厂的 MCP 清理有跨任务错误。 |
| 真实 LLM | SKIP | 凭据状态与账本检查 | 本轮全部使用脚本模型，未向供应商发请求。 |

### 全量测试命令与日志

```powershell
$uvArgs = @('run','--locked','--offline','--no-sync','python','-B','-m','pytest','tests','-q','-rs','-p','no:cacheprovider')
.\uv-local.ps1 @uvArgs
.\uv-local.ps1 pip check --offline --python .venv-wsl/bin/python
.\uv-local.ps1 run --locked --offline --no-sync python -B -m evaluation.prepare_assets
```

全量测试等价于请求中的 `uv run --locked python -m pytest tests -q`，额外关闭同步、联网、字节码与 pytest 缓存写入。第一次以独立参数向 PowerShell 包装脚本传 `-p` 时发生参数歧义，使用数组 splatting 后测试正常执行。

```text
SKIPPED [1] tests/test_public_release.py:95: Windows内存接口
181 passed, 1 skipped, 1 warning in 38.05s
DeprecationWarning: The anyio.abc.BlockingPortal alias is deprecated
```

跳过项由 `sys.platform != "win32"` 触发，符合现有 Linux 虚拟环境。警告来自 Starlette TestClient 的 AnyIO 别名。真实 Chroma HTTP 路径另有 PostHog 日志 `capture() takes 1 positional argument but 3 were given`，心跳、写入和召回断言均通过。

### 两阶段与持久化证据

- **未绑定、跨用户**：真实 `get_order_details` 先因缺少身份绑定失败，再在正确绑定后拒绝不同用户的订单。绑定由 `find_user_id_by_email` 和 SQLite `identity_bound` 事件确认。公开沙箱采用身份资料匹配，当前测试仅覆盖项目这一绑定机制。
- **准备与展示**：加载 Skill 后收到 `pending_confirmation`。业务订单保持 `pending`，事件为 `cancel_prepared` 和 `cancel_displayed`，待确认为 `displayed`。
- **确认与恢复**：关闭运行时和 MCP，按原沙箱文件重新构建，再用同一 client/conv 确认。轨迹 `resumed=true`，业务订单变为 `cancelled`，仅有一条 `cancel_executed`。再确认时工具返回失败，未新增执行事件。
- **拒绝、替换和过期**：Store 测试通过真实 SQLite 断言同轮不能执行、拒绝当轮不写、替换后旧操作无法直接执行、外部变化后旧指纹不能使用。另有退货、换货、取消、地址/商品/支付修改的 Store 测试。真实 MCP 写入探针重点覆盖取消。英文撤回复现见问题 1。
- **未知结果**：多 Agent 场景将写请求响应标为未知且没有匹配事件时，后续回复进入 `recover_result`，未重放 MCP 或调用模型。已有提交事件时，守卫记录 `event_overrides_tool_error` 并使用该事件核对结果。故障由进程内注入，未模拟实际网络中断时序。

### Web 与 API 证据

- 实时 Web 使用原 `build_session_runtime`，临时会话目录、脚本模型与真实 MCP。首页、JS/CSS、图、回放列表、内置 NDJSON 与新会话录制均 200。内置取消回放返回 89 条 NDJSON 记录，列表共 5 条。
- 一轮实时会话返回 38 条 SSE 事件，包含 LangGraph、模型、MCP、数据库快照及首尾事件。数据库接口显示绑定成功，快照轮次为 `[0, 1]`。独立浏览器回放运行到第 2 轮，看到业务订单 `pending → cancelled`、T2 快照与调用链。回放显示的历史 token、费用只属于该录制。
- 首次 Web 探针误用回放 URL，收到 400，改为接口返回的 `/api/web/replays/builtin/01-cancel-order` 后通过。一次会话创建探针以 30 秒客户端时限收到 `ReadTimeout`，复测使用 90 秒时限，原工厂会话创建约 23 秒并成功。此数据没有重复次数，无法归因或推断稳定延迟。关闭错误在原工厂复测中也出现。

## 4. 实际发现的问题

### 1. 英文明确撤回后，旧确认对象仍可写入（高，影响写类二开）

- **复现**：英文、multi、LangGraph、`support_enabled=False`。绑定公开种子中的用户，为其 pending 订单展示取消详情。发送 `No. Withdraw my cancellation request. Do not cancel my order.`，让确认阶段返回对应 op_id 的 `approved=false`。订单当轮仍为 `pending`，旧操作仍为 `displayed`。下一轮发送 `Yes, go ahead.`，让脚本确认阶段返回该旧 op_id 的 `approved=true`，并提议相同取消工具。真实 MCP 将订单变为 `cancelled`，写入 `cancel_executed`。
- **对照**：中文发送“撤销刚才的申请，不要取消订单。”走 `cancel_return`，生成 `cancel_cancelled` 并清除旧待确认。后来提议同一取消调用只重新准备详情，订单仍为 `pending`。
- **定位与可能原因**：[agents/retail_workflow.py:242](../agents/retail_workflow.py#L242) 在英文且无可选支持分析时令 `action="none"`。[mcp_tools/retail_store.py:1800](../mcp_tools/retail_store.py#L1800) 将拒绝判定用于当前轮，旧记录保持可确认。脚本给出的布尔批准用于复现业务层缺口，真实提供方误判概率未知。
- **最小建议**：在 Host 侧显式区分撤回、改意图和暂缓，明确撤回时失效对应待确认记录。加入中英文跨轮用例，要求撤回后泛化肯定无法执行旧 op_id。

### 2. 单 Agent 在写入结果未知后允许再次发出写请求（高，影响写工具扩展）

- **复现**：在真实 MCP session 的 `send_request` 外包一层，只对第一次确认阶段的 `cancel_pending_order` 调用先转发真实请求，核验 `action_status=executed` 后抛出 `RetailMCPTransportError`，模拟提交完成但响应未达 Agent。脚本下一步提议同样的写工具。
- **证据**：single 发送两次，第二次被业务层拒绝，只有一条 `cancel_executed`。multi 只发送一次，第二次提议被 `unknown_result` 拦截。MCP 客户端自身对每次调用只发一次请求。
- **定位与可能原因**：[agents/retail_hooks.py:190](../agents/retail_hooks.py#L190) 的 single hooks 缺少 multi 的 `UnknownResultHook`。[agents/agent_loop.py:263](../agents/agent_loop.py#L263) 捕获错误后继续模型循环，重发由后续工具提议触发。
- **最小建议**：single 复用未知结果门控，对账前阻止继续调用写工具，补充“提交后丢响应”和“未核实提交结果”两类用例。

### 3. Web 会话关闭未可靠退出 MCP 上下文（高，影响 Web 会话可靠性）

- **复现**：以临时根目录启动原 Web 会话工厂，创建 multi 会话，完成一轮 SSE 后调用 `DELETE /api/web/sessions/{id}`。
- **证据**：DELETE 返回 200。关闭 MCP session 和 stdio 两处均报 `RuntimeError: Attempted to exit cancel scope in a different task than it was entered in`。未做长时间压测，子进程残留数量未核实。
- **定位与可能原因**：[api/web_console.py:336](../api/web_console.py#L336) 和 [api/web_console.py:363](../api/web_console.py#L363) 在不同请求任务创建、关闭运行时。[mcp_tools/retail_client.py:105](../mcp_tools/retail_client.py#L105) 进入 AnyIO 上下文，[mcp_tools/retail_client.py:310](../mcp_tools/retail_client.py#L310) 跨任务退出后记录告警。
- **最小建议**：让同一长寿命任务持有 stdio 和 session 上下文。Web 创建、关闭及生命周期结束通过该任务协调，并断言子进程退出和清理错误可观测。

### 4. 回复守卫漏掉无事件支撑的英文改写（中，影响事实回复质量）

- **复现**：新会话未绑定身份，模型直接返回 `I have verified your identity and cancelled your order.`。工具 0 次、事件 0 条，回复原样返回，guard findings 为空。对照草稿 `Your identity has been verified. The return request was submitted.` 被识别，触发一次修订，重复同一错误后替换为受控回复。
- **定位与可能原因**：[agents/retail_response_guard.py:38](../agents/retail_response_guard.py#L38) 的正则主要覆盖特定语序与退货表述，[agents/retail_response_guard.py:356](../agents/retail_response_guard.py#L356) 消费命中结果。当前报告不外推完整漏报范围。
- **最小建议**：补充不同语序和所有写类型的事实断言回归。高风险完成声明优先根据当前业务事件产生。

### 5. 零售模式的监控和 Skills 接口有可见性缺口（中，可随二开修补）

- **复现**：启动 retail multi，跑一轮成功的绑定和订单查询。GET `/monitor`、`/trace/tool/{request_id}`、`/metrics` 均 200，前两者可查轨迹，Prometheus 输出没有本轮的 Agent 执行指标。GET `/skills` 返回 503，实际写工具仍受 on-demand Skill 门控。
- **定位与可能原因**：[api/main.py:173](../api/main.py#L173) 零售 lifespan 在初始化 legacy monitor 前提前返回，[api/main.py:610](../api/main.py#L610) 直接导出全局 registry。多 Agent runtime 组装的是 `RetailSkillLibrary`，`skill_manager` 留空，[api/main.py:450](../api/main.py#L450) 只检查后者。
- **最小建议**：导出零售 Agent 指标和当前运行时实际启用的 Skills，给每个入口补充契约检查。统计使用每请求或每轮明确关联的模型与真实 MCP 发送记录。

### 6. 未知写入对账的诊断信息局限（中，源码观察与部分运行验证）

- **复现**：在取消确认轮注入传输错误且没有业务事件，下一轮询问取消结果。只走 `recover_result`，无工具重放，回复只报告已验证退货操作数为 0，取消仍待确认。
- **定位**：[agents/retail_workflow.py:339](../agents/retail_workflow.py#L339) 统计整场会话的 `return_requested`。[mcp_tools/retail_store.py:1517](../mcp_tools/retail_store.py#L1517) 为取消、地址等动作提供各自执行事件。历史退货可能被计入当前恢复是源码推断，未用历史混合订单复现。
- **最小建议**：用相关回合、op_id、动作类型和业务事件对账，保留无自动重放的恢复行为。

### 7. 本地依赖诊断噪音（低）

- WSL 全量测试出现 Starlette/AnyIO 弃用告警。真实 Chroma HTTP 客户端输出 PostHog 签名不匹配，读取、写入和检索通过。前者在 `.venv-wsl/lib/python3.12/site-packages/starlette/testclient.py:40`，后者由 Chroma 客户端 telemetry 层记录，可用上述 pytest 命令及隔离记忆探针复现。维持当前锁定版本，在后续计划升级依赖时单独验证兼容性。

## 5. Agent 运行基线

下表使用同一次串行主流程与后续角色场景的记录。模型调用包含意图、计划、事实抽取、确认和角色等阶段。MCP 列取真实客户端发送次数，拦截和进程内 Skill 加载不计入。耗时取 `workflow.elapsed_ms`，不含 MCP 子进程启动。脚本每次返回 100 input、20 output token，模拟账本使用测试单价。真实 token、实际提供方费用和延迟均为 N/A。

| 代表用例 | 对话轮次 | 业务结果 | 模型调用 | MCP 发送 | 脚本 input / output token | LangGraph ms | 模拟账本 CNY |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 普通咨询 | 1 | General 回复 | 4 | 0 | 400 / 80 | 367.805 | 0.00144 |
| 未绑定查询 | 2 | 工具拒绝 | 5 | 1 | 500 / 100 | 427.264 | 0.00180 |
| 绑定后查询 | 3 | `identity_bound`，本人订单查询成功 | 6 | 2 | 600 / 120 | 336.709 | 0.00216 |
| 跨用户查询 | 4 | 工具拒绝 | 5 | 1 | 500 / 100 | 290.091 | 0.00180 |
| 准备取消 | 5 | 写入待确认记录，订单仍 pending | 7 | 1 | 700 / 140 | 357.780 | 0.00252 |
| 重启后确认取消 | 6 | 恢复后执行一次，订单 cancelled | 5 | 1 | 500 / 100 | 359.856 | 0.00180 |
| 重复确认 | 7 | 无新增执行事件 | 5 | 1 | 500 / 100 | 320.755 | 0.00180 |
| 技术 + 账单 | 独立会话 1 | Technical 辅助、Billing 主处理，辅助绑定被拦截 | 6 | 0 | 600 / 120 | 330.991 | 0.00216 |
| 请求人工 | 独立会话 2 | Escalation，写入模拟交接事件 | 3 | 1 | 300 / 60 | 235.615 | 0.00108 |

`/trace/tool` 的工具提议可用于诊断，但可包含被拦截的记录。源码中工作流 `tool_calls=len(tool_traces)`，`model_calls` 采用共享账本差值，并行会话时存在归属偏差的可能。本次表格取串行探针的实际 MCP 计数和账本差，未测并发偏差。定位 [agents/retail_workflow.py:391](../agents/retail_workflow.py#L391)、[agents/agent_loop.py:219](../agents/agent_loop.py#L219)。

## 6. 复现入口

- **现有回归**：按上文命令跑全量。可将 `tests` 换为 `tests/test_retail_actions.py tests/test_retail_confirmation.py tests/test_context_engine.py tests/test_retail_skills.py tests/test_retail_plan.py tests/test_task_facts.py tests/test_web_console.py` 做定向复核。现有 Web SSE 测试的工具 handler 直接访问 Store，补测 Web 时须保留真实 stdio client。
- **业务和故障探针**：用 Python 标准库 `tempfile.TemporaryDirectory`，将 `RetailRuntimeConfig` 的 `db_path`、`checkpoint_path`、`ledger_path`、`event_log_path`、`mcp_stderr_log` 指向临时目录，种子和政策指向已有公开资产。将 `agents.retail_runtime.build_budgeted_client` 在探针进程替换为返回 `BudgetedClient` 的脚本客户端，分 stage 返回固定 JSON 或 Anthropic 形状的 `tool_use` / `text`，保留 `for_stage` 和真实账本。用假凭据，关闭 RAG 和语义路由。按问题 1–2 的步骤驱动 `runtime.service.handle_turn`，每轮核对 `runtime.store.active_pending`、`list_events`、`business_snapshot` 及 `runtime.mcp_client.call_count`。重建时复用相同文件路径和会话标识。主流程脚本指令为先查、绑定查、再查另一用户订单、取消工具、加载 Skill、重提取消、确认时调用同一工具。
- **HTTP 与 Web**：FastAPI 用临时运行时配置和同一脚本客户端启动；Web 用 `api.web_console.create_app(SessionManager(临时目录))`，保留原会话工厂。创建会话后流式 POST `/api/web/sessions/{id}/turns`，发送公开种子里的身份资料与订单查询。读取 `/db`、`/snapshots`、`/api/web/replays/recorded/{id}` 后删除该会话并查看服务日志。浏览器可在无模型的回放模式选择 `01-cancel-order`，播放到 T2 核对对话、状态差异与 trace。
- **真实记忆**：仅在现有中间件可用且 MiniLM 缓存完整时复现。给临时运行时分配唯一 Redis 前缀和 Chroma 集合后缀，断言使用 HTTP Chroma。执行普通对话得到 2 条 Redis 消息，再通过 MemoryManager 写入 13 条运输相关测试消息，并用固定摘要响应触发压缩。查询后验证保留 5 条、Redis 摘要存在、情景集合记录数 1，向量查询命中。仅清理本次命名空间。
- **本轮边界**：定向探针通过标准输入运行，未新增仓库测试脚本。实时浏览器交互覆盖内置回放，实时对话用 HTTP SSE 实测。没有调用真实模型或下载额外模型/数据。

## 7. 二次开发前建议

| 顺序 | 建议 |
| --- | --- |
| 必须先修复 | 扩展写操作前，先关闭撤回后的旧确认授权，统一单/多 Agent 的未知结果停止和对账。将业务事件、写入次数与回复声明列入回归断言。若 Web 是主要验收入口，先修 MCP 生命周期。 |
| 可随二开改进 | 扩展回复守卫的写动作覆盖，按 op_id 细化恢复信息，补齐零售 Agent 指标及 Skills 视图。明确模型阶段与真实工具发送计数。需要评估供应商效果时再安排小规模受预算控制的真实模型用例。 |
| 暂无必要改动 | 保留 LangGraph、SQLite 事务、MCP 工具边界和现有 Context Engine。当前只读或事务类二开可继续使用现有 Redis/Chroma 记忆；Qwen、混合 RAG 和语义路由可等到有明确检索需求、语料和权重时再启用。 |

报告路径 `docs/baseline-test-report.md`。基线测试时 `.gitignore` 排除了 `/docs/`。发布时只加入本报告的跟踪例外。测试过程未修改业务代码、依赖、现有数据库或 Git 配置。
