---
name: modify_pending_order
description: 修改待处理订单的商品规格、配送地址或支付方式。商品规格只能修改一次，需核对同款规格及差价。
tools: modify_pending_order_items, modify_pending_order_address, modify_pending_order_payment
policy_sections: Modify pending order
agents: retail_on_demand
enabled: true
---

# 操作指引

- 通过 `find_user_id_by_email` 或 `find_user_id_by_name_zip` 绑定客户本人身份，只处理该客户的订单。客户端传入的 `user_id` 和加载 Skill 都不授予写入权限。只有具备相应权限的主角色才能绑定身份或调用写工具。
- 使用 `get_order_details` 核实订单状态恰为 `pending`。每个动作都要按其对应订单分别准备并确认。
- 调用 `modify_pending_order_items` 修改商品时，须遵守只能修改一次的限制，须一次收集齐所有要修改的商品及数量。该动作执行后，订单不再符合继续修改或取消的条件。使用 `get_product_details` 为每件商品查找同款的其他可售规格。保持 `item_ids` 和 `new_item_ids` 按位置一一对应。询问用户用哪种本人已有的支付方式支付或接收差价。若需补差价且使用礼品卡，余额须足以支付。
- 调用 `modify_pending_order_address` 修改配送地址时，收集 `address1`、`address2`、`city`、`state`、`country` 和 `zip`。没有第二行地址时，`address2` 传空字符串。修改账户资料属于独立操作。
- 调用 `modify_pending_order_payment` 修改支付方式时，核实订单只有一条付款记录，并与客户确定一种不同的本人已有支付方式。若改用礼品卡，余额必须足以支付订单总额。
- 有 Request Plan 时，将每个动作任务关联到经核实的订单。用户重复提出同一请求时沿用当前任务，目标不明确时先澄清。任务进度由服务层依据待确认操作和业务事件核对。
- 收集完整的操作详情后生成待确认详情，在同一条回复中原样展示 `display_text`。等待用户在后续消息中明确确认后，仅对服务端授权的动作使用同一工具和原参数执行。详情变更时须生成并展示新的待确认详情，重新取得确认。撤回会使原确认失效。
- 状态工具结果未知时，停止本次请求中的工具调用，禁止自动重试。仅根据与本次操作匹配的 `modify_items_executed`、`modify_address_executed` 或 `modify_payment_executed` 事件和已核实的记录说明结果。退款到账、邮件送达和真人接手均需独立证据。
