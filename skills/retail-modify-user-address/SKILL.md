---
name: modify_user_address
description: 修改用户资料中的默认地址。已有订单的配送地址由订单修改流程单独处理。
tools: modify_user_address
policy_sections:
agents: retail_on_demand
enabled: true
---

# 操作指引

- 通过 `find_user_id_by_email` 或 `find_user_id_by_name_zip` 将会话绑定到客户本人。只使用已绑定的账户和该账户的订单。客户端传入的 `user_id` 和加载 Skill 都不授予写入权限。多 Agent 模式下，只有具备相应权限的主角色才能绑定身份或调用写工具。
- 收集新的账户默认地址，包括 `address1`、`city`、`state`、`country`、`zip` 和 `address2`。没有第二行地址时，`address2` 传空字符串。调用 `modify_user_address` 时使用已核实的用户 ID，并询问缺少的必填项。已有订单的配送地址使用 `modify_pending_order_address` 修改，须单独确认。
- 有 Request Plan 时，将明确提出的默认地址变更记录为独立账户任务，任务不关联订单 ID。用户重复提出同一请求时沿用当前任务，指代不清时先澄清。任务进度由服务层依据待确认操作和业务事件核对。
- 收集完整的操作详情后，调用写工具生成待确认详情。在同一条回复中完整、原样展示 `display_text`，等待用户在后续消息中明确确认。仅对服务端授权的已展示操作，使用完全相同的参数再次调用同一工具执行。详情变更时须重新准备并展示修改后的详情，再取得新的确认。尊重用户撤回，已撤回的确认不得复用。
- 会改变状态的工具调用结果未知时，停止本次请求中的工具调用，禁止自动重试。若服务层无法核实结果，向用户说明结果尚不确定。仅根据与本次操作匹配的 `modify_user_address_executed` 业务事件和已核实的记录说明结果。退款到账、邮件送达和真人接手均需独立证据。
- 使用与本次执行匹配的证据核实已保存的账户默认地址。只有另行核实了订单配送地址变更，才可说明该变更。
