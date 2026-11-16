---
name: modify_pending_order
description: Change a pending order's items, shipping address or payment method (once-only item change, same-product variants, price difference).
tools: modify_pending_order_items, modify_pending_order_address, modify_pending_order_payment
policy_sections: Modify pending order
agents: retail_on_demand
enabled: true
---

# Playbook

- Bind identity with `find_user_id_by_email` or `find_user_id_by_name_zip` and act only on that customer's orders. Client IDs and Skill loads do not authorize writes. Only a permitted primary role may bind identity or call write tools.
- Verify exact `pending` status with `get_order_details`. Prepare and confirm each action for its own order.
- Items (`modify_pending_order_items`): collect all units for the sole item change. That change ends policy eligibility for later order edits or cancellation. Use `get_product_details` to find other available variants of each same product. Pair `item_ids` and `new_item_ids` by position. Ask which owned payment method pays or receives the difference. Gift-card balance must cover any amount due.
- Shipping address (`modify_pending_order_address`): collect `address1`, `address2` (empty if unused), `city`, `state`, `country`, and `zip`. Profile changes are a separate action.
- Payment (`modify_pending_order_payment`): verify a single payment entry and select a different owned method with the customer. A gift card must cover the order total.
- With Request Plan, link each action task to its verified order. Reuse the active task for a repeated request and clarify ambiguous targets. The service reconciles progress from pending operations and business events.
- Prepare once details are complete. Show `display_text` verbatim in the same reply. After later explicit confirmation, use the same tool and arguments only for the action authorized by the server. Changed details need a fresh preview and confirmation. Withdrawal voids the old confirmation.
- On an unknown state-tool result, stop tools for this request and avoid automatic retry. Report only what the matching `modify_items_executed`, `modify_address_executed` or `modify_payment_executed` event and verified records support. Refund arrival, email delivery and live handoff need separate evidence.
