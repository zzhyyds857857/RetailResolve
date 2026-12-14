# MCP、工具权限与交易安全

## 从工具提议到本地执行

[工具表](../agents/retail_tools.py) 定义身份、账户、订单、商品、计算、写操作和模拟交接。按需 Skill 和知识检索由运行时装配。角色先按主辅和公开／私有上下文确定可见工具，Agent Loop 钩子再结合轮次、计划和已加载 Skill 验证提议。stdio [Client](../mcp_tools/retail_client.py) 启动 [Server](../mcp_tools/retail_server.py)，校验工具契约、结构化内容与 JSON 文本是否一致。服务器通过请求上下文、绑定用户和业务数据库 核实实际业务权限。同一沙箱身份不能读取其他用户的订单。

`get_user_details({})` 使用会话绑定身份。没有输入参数是契约的一部分。最终 L3 验证了这次读取，随后发生的另一次订单读取由该固定场景的评测白名单阻断。评测白名单和产品的订单归属校验分别生效。

## 确认、撤回与幂等

1. Store 依据业务状态生成规范化操作、操作 ID、预览文本和状态指纹。服务层确认预览已在用户可见回复中持久化。
2. 后续用户明确确认才记录决定。确认匹配展示过的操作、会话、目标及轮次。模型话术、工具参数和 Skill 加载均不能代替用户确认。
3. 执行前重新检查客户、状态、指纹和确认记录。产品路径通过 [PostgreSQL Store](../mcp_tools/postgres_retail_store.py) 在写事务中保存操作与业务事件，针对已完成的同操作返回已有结果或拒绝再次写入。
4. 定向撤回仅撤销匹配的待确认操作。失效对象不能由旧确认恢复。范围歧义保留澄清，其他已展示操作仍按各自资格处理。

实现集中在 [RetailStore](../mcp_tools/retail_store.py)、[确认解析](../agents/retail_confirmation.py)、[工具钩子](../agents/retail_hooks.py)。 [对应回归](../tests/test_retail_confirmation.py)

## Unknown Result 与 Fail-Closed

连接状态不明、工具返回丢失或协议异常会与明确业务拒绝区分。当一次写可能已经提交，`UnknownResultHook` 阻断本轮后续调用，并保留已有证据。恢复节点按会话、回合和操作在对应业务库核对。无可信证据时回复保留未知。 Request Plan 失效时同样阻止受保护的写准备或提交，后续回合重新核对。 [恢复节点](../agents/retail_workflow.py) · [计划门禁](../agents/retail_tools.py)

## 退款事实发布

`refund_query()` 识别退款事实查询。服务端优先使用本轮用户明确指定的唯一订单；省略订单号的追问只能沿用上一轮、同会话、同绑定用户的可信目标，待办和 Request Plan 可以提示冲突。缺少可信目标时先请求信息。订单归属由业务库核验。模型草稿中的订单号不参与授权。 [请求与发布](../agents/retail_agent.py) · [投影与渲染](../agents/retail_refund_facts.py)

发布层读取订单支付历史中的退款条目，按记录校验、归一登记金额，并解析可验证的支付方式，每条记录单独保留。没有外部回执、独立外部退款流水号或原付款流水关联。本地记录最多证明登记，渠道处理、结算和实际到账始终以当前证据为准。服务端生成的事实段与已验证业务事件及预览按发布流程组装，最终文本写入可见历史，并在启用 Memory 时写入工作记忆。 [退款冒烟](../evaluation/RESULTS.md#pr-59-真实模型退款冒烟)

## Response Guard 与 Publish Revision

发布流程用已校验工具结果、持久化操作和实际可展示预览审核候选回复。金额、订单、交易事件和外部状态都要有对应事实。配置允许时，特定问题可触发一次有预算的模型修订，最终回复继续经过约束。没有外部证据时只陈述退款已登记或到账未核实等可证实状态。 [发布钩子](../agents/retail_hooks.py) · [回复守卫](../agents/retail_response_guard.py) · [回合服务](../agents/retail_agent.py)

实践边界是可信本地沙箱。普通 API 请求体的身份字段用于业务作用域，部署身份认证、授权网关、租户隔离与审计需另行设计和验证。 [运行边界](GETTING_STARTED.md#监听端口与服务暴露)

订单取消、定向撤回、技术交接和未知写入核对见[典型业务流程](ARCHITECTURE.md#典型业务流程)。Technical 上下文隔离见[上下文与记忆](AGENT_DESIGN.md#上下文与记忆)。
