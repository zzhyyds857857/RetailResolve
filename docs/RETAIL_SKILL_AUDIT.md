# RetailResolve Skill 审查

这份历史审计基于当时的 main `661e8ad6b39ec86ba01576fbf9c4e49d9f07d5ca`。路径以仓库根目录为准。按需项的工具绑定来自 front matter，并以 `WRITE_KINDS`、MCP 工具定义和固定政策小节交叉核对。下文的历史验证结果对应当时版本。

后续版本可查阅[订单地址与支付资格修复](ORDER_STATUS_POLICY_FIX.md)、[Request Plan 订单归属与回复一致性修复](REQUEST_PLAN_RECONCILIATION.md)及[任务目标与澄清范围修复](https://github.com/zzhyyds857857/RetailResolve/pull/14)。现行固定政策及其来源见 [τ²-bench 固定政策](https://github.com/sierra-research/tau2-bench/blob/fc0055dc4e0a316c3f83133267fbd6faaa770992/data/tau2/domains/retail/policy.md)。

表中的通用客服、账单和技术支持规范用于 EchoMind 旧客服兼容路径。当前零售 Agent 的办理范围以固定交易政策和已绑定的工具为准，旧模式里的订阅、发票、会员等说明只适用于旧客服话术。

| Skill | 路径 | 绑定写工具或关联工具 | Agent、启用及加载方式 | 审查结论与改动 |
| --- | --- | --- | --- | --- |
| `cancel_pending_order` | `skills/retail-cancel-pending-order/SKILL.md` | `cancel_pending_order` | 按需，单 Agent／零售多 Agent，见下方权限说明 | 保留整单取消、两种原因、退款政策时效。统一按精确的 `pending` 状态作判断，补齐确认与 `cancel_executed` 核验。 |
| `return_delivered_order` | `skills/retail-return-delivered-order/SKILL.md` | `return_delivered_order_items` | 按需，单 Agent／零售多 Agent | 保留原支付方式／自有礼品卡规则，补齐逐单确认、成交价估算、礼品卡退款无需余额及 `return_requested` 证据。邮件送达和到账不从退货事件推断。 |
| `exchange_delivered_order` | `skills/retail-exchange-delivered-order/SKILL.md` | `exchange_delivered_order_items` | 按需，单 Agent／零售多 Agent | 保留同商品可售规格、清单顺序、差价与单次限制。补齐逐单确认、`exchange_executed` 与实际发货、结算的证据范围。 |
| `modify_pending_order` | `skills/retail-modify-pending-order/SKILL.md` | `modify_pending_order_items`、`modify_pending_order_address`、`modify_pending_order_payment` | 按需，单 Agent／零售多 Agent | 保留固定政策的 `pending` 资格。补齐地址第二行可传空字符串、支付历史条件，以及各写操作各自确认和核验。 |
| `modify_user_address` | `skills/retail-modify-user-address/SKILL.md` | `modify_user_address` | 按需，单 Agent／零售多 Agent | 保留独立账户动作及空 `policy_sections`。资格来自政策序言与通用规则。补齐已绑定用户 ID、无订单关联、地址第二行和执行事件。 |
| 零售售后处理规范 | `skills/retail_support/SKILL.md` | 无绑定。正文使用当前零售查询、写工具、知识和模拟交接工具 | 零售单 Agent inline，`agents: retail` 且无关键词限制，逐轮注入 | 旧正文围绕退货并引用当前工具表不存在的 `prepare_return`，且允许结果未知时继续查询。改成当前七个写工具的共用规则，保留有限耳机支持沙箱。 |
| 通用客服接待规范 | `skills/general_customer_service/SKILL.md` | 无绑定 | 旧客服模式，`GeneralAgent`，合成路径也可按 `general` 匹配。启用，按关键词注入 | EchoMind 旧域有效。其账户、会员、审批和分流说明超出零售工具范围，保留原文供旧模式。 |
| 账单退款处理规范 | `skills/billing_support/SKILL.md` | 无绑定 | 旧客服模式，`BillingAgent`。启用，按关键词注入 | EchoMind 旧域有效。订阅、发票、财务审核等流程与零售沙箱能力不符，保留原文供旧模式。 |
| 技术支持处理规范 | `skills/technical_support/SKILL.md` | 无绑定 | 旧客服模式，`TechnicalAgent`。启用，按关键词注入 | EchoMind 旧域有效。通用登录、API、配置和生产排查超出零售商品资料角色范围，保留原文供旧模式。 |

## 当前按需 Skill 中文化

翻译基线是合并 Technical 工具隔离后的 `c575823a31d30979921012528c4736fefeeba4fa`。[五份英文原稿](https://github.com/zzhyyds857857/RetailResolve/tree/c575823a31d30979921012528c4736fefeeba4fa/skills)和中文稿保持相同条目顺序。下表每项按正文编号对应原英文字段或条件及其中文含义。

| Skill | 原英文条目与中文规则对应 |
| --- | --- |
| `cancel_pending_order` | 1 `Bind the conversation` → 本人身份、归属、主角色及授权边界。2 `exactly pending` → 整单、精确状态及两种固定原因。3 `Request Plan` → 独立任务、核实订单、去重、澄清和服务层对账。4 `display_text` → 完整原样展示、后续明确确认、同工具同参数、修改重确认和撤回。5 `unknown result` → 停止工具、禁止自动重试、不确定性、`cancel_executed` 和外部事实证据。6 `separately for each order` → 逐单准备、展示和核实，确认范围不跨单。7 `fixed policy timing` → 原支付方式、礼品卡即时、其他方式 5 至 7 个工作日，与实际到账分别说明。 |
| `return_delivered_order` | 1 `Bind the conversation` → 本人身份、归属、主角色及授权边界。2 `verify delivered` → 已送达、查本人订单、收齐商品数量及重复 `item_id` 的含义。3 `original payment method or an existing gift card` → 原支付方式或自有礼品卡、接收退款无需余额、按成交价估算。4 `Request Plan` → 独立任务、核实订单、去重、澄清和服务层对账。5 `display_text` → 完整原样展示、后续确认、同工具同参数、修改重确认和撤回。6 `unknown result` → 停止工具、禁止自动重试、不确定性、`return_requested` 和外部事实证据。7 `separate returns` → 逐单确认，状态为 `return requested`，政策邮件属于后续步骤且送达未核实。 |
| `exchange_delivered_order` | 1 `Bind the conversation` → 本人身份、归属、主角色及授权边界。2 `different options` → 已送达、收齐数量、同款其他可售规格、澄清歧义。逐位置拒绝同一 `item_id` 与 [PR #17](https://github.com/zzhyyds857857/RetailResolve/pull/17) 一致。3 `pay or receive the difference` → 选择已有支付方式、补差价礼品卡余额充足、两个列表按位置配对。4 `Request Plan` → 独立任务、核实订单、去重、澄清和服务层对账。5 `display_text` → 完整原样展示、后续确认、同工具同参数、修改重确认和撤回。6 `unknown result` → 停止工具、禁止自动重试、不确定性、`exchange_executed` 和外部事实证据。7 `separate exchanges` → 逐单确认，状态为 `exchange requested`，无需新订单，不推断已发货或外部结算。 |
| `modify_pending_order` | 1 `Bind identity` → 本人身份、归属、主角色及授权边界。2 `exact pending` → 精确状态，按动作和订单准备确认。3 `Items` → 商品只改一次、收齐数量、同款其他规格、位置配对、差价支付和余额、之后不能改单或取消。4 `Shipping address` → 地址字段、空第二行、与账户地址分开。5 `Payment` → 单条付款记录、不同自有支付方式、礼品卡覆盖订单总额。6 `Request Plan` → 核实订单、去重、澄清和服务层对账。7 `display_text` → 原样展示、后续确认、同工具同参数、修改重确认和撤回。8 `unknown state-tool result` → 停止工具、禁止自动重试，按三个对应执行事件及已核实记录报告，外部事实独立取证。 |
| `modify_user_address` | 1 `Bind the conversation` → 本人身份、归属、主角色及授权边界。2 `default profile address` → 地址字段、空第二行、已核实用户 ID、补齐必填项、订单配送地址单独处理及确认。3 `standalone account task` → 独立账户任务无订单 ID、去重、澄清和服务层对账。4 `display_text` → 完整原样展示、后续确认、同工具同参数、修改重确认和撤回。5 `unknown result` → 停止工具、禁止自动重试、不确定性、`modify_user_address_executed` 和外部事实证据。6 `Verify the saved profile address` → 用对应执行证据核对账户地址，订单地址变化需另行核实。 |

五份描述和操作指引使用简体中文。`name`、`tools`、`policy_sections`、`agents`、`enabled`、工具输入 schema 和返回字段沿用原有协议。`policy_text` 保留该动作的英文政策章节原文（含尾部换行），默认地址所用的规则继续在常驻政策中，故该字段为空。中文会话中目录、工具说明和未知 Skill 错误使用中文。英文会话保留英文加载指引，同样读取中文操作正文和英文固定政策。Technical 主辅角色的工具边界见 [PR #18](https://github.com/zzhyyds857857/RetailResolve/pull/18)。旧通用客服及零售单 Agent inline 的加载入口沿用原路径。

## 加载、权限与证据

- `core/retail_skills.py` 只装配 `retail_on_demand` 项。启动时常驻政策序言、未拆分章节和目录。运行中 `load_skill` 返回对应原文章节和 playbook。成功结果由工具钩子记录。默认的 compiled 上下文持久化工具往返，可在后续轮次恢复加载状态。window 上下文不持久化这些工具往返，需要在门控要求时重新加载。 `SkillGateHook` 要求每个绑定写工具先加载对应 Skill。正文未加入固定政策原文的重复副本。
- `core/skill_loader.py` 的旧加载器跳过按需项。零售单 Agent inline 的 `RetailAgent` 按 `retail` 匹配注入零售正文，且带完整政策。单 Agent on_demand 虽建立旧管理器，但 Agent 不使用它。零售多 Agent 角色不接入旧管理器，inline 只使用共享规则和完整政策。旧通用模式的关键词注入仍有效。
- `agents/retail_multi_agent.py` 的 General、Billing 可以在作为主角色时调用业务写工具。Technical 的角色提示限定为公开商品资料，按需时也可读取 Skill。辅助角色的工具集为只读，Escalation 的实际处理路径记录模拟交接。工具权限和确认由运行时执行，Skill 内容或加载状态均不授予身份或写权限。
- Request Plan 在相应配置下跟踪独立请求、订单关联、重复和证据进度。任务 ID 和待确认操作 ID 各有用途。轮次服务展示 `display_text`，SQLite 服务端按真实消息和操作范围核对确认，撤回使旧操作失效。单笔确认仅覆盖该操作，符合现有规则的明确批量确认仍逐项判定。
- MCP 状态工具结果未知时，工具循环停止当前请求中的后续调用。服务层可用同一操作的持久化证据核对是否已执行。不能用同一订单的另一个动作、准备结果或模型回复替代核验。退款到账、邮件送达和真人接手不从沙箱状态推断。
- `mcp_tools/retail_domain.py` 的订单地址和支付实现采用包含 `pending` 的状态判断，固定政策和现有主提示词要求恰为 `pending`。修改商品后实际记录的状态为 `pending (item modified)`，与政策原文的拼写有差异。本次 Skill 审计保留了固定政策的严格条件。后续修复在 RetailStore 的准备和执行阶段都校验状态恰为 `pending`，底层 `apply_write` 继续沿用原参考行为。

## 目录与验证

`GET /skills` 在 on_demand 返回实际策略库，单 Agent inline 返回该零售 Agent 可匹配的候选项，多 Agent inline 返回空 Skill 目录。目录代表可用性，是否在某个请求中已加载或注入以工具日志或 Prompt 为准。旧客服模式仍返回独立管理器目录。

- `tests/test_retail_skills.py` 核对五个 Skill、七个写工具、政策章节原文和加载门控。
- `tests/test_retail_confirmation.py` 用脚本模型、实际 MCP 和隔离 SQLite 验证按需加载与授权分离、展示、撤回、跨轮恢复，以及状态工具结果未知时的重试保护和证据回复。FastAPI 生命周期用例校验两种 Agent 模式的目录，并核对多 Agent 角色权限和 `load_skill` 路由。
- `tests/test_skills.py` 验证旧模式的关键词注入与配置兼容。`tests/test_retail_plan.py` 和 `tests/test_retail_actions.py` 覆盖多单任务、订单关联、去重、独立操作和确认。`tests/test_web_console.py` 回归 Web MCP 生命周期，`tests/test_evolve.py` 回归 Skill 演化校验。

WSL 离线验证结果为 Skill 专项 11 项通过（包含在相关回归内）、相关回归 152 项通过、全量 276 项通过。1 项 Windows 专属内存接口测试按平台条件跳过。全量启用了本地 τ² 用户模拟器与评估 worker，模型交互由脚本响应提供。运行环境产生一条 Starlette／AnyIO 弃用警告。
