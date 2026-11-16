---
name: exchange_delivered_order
description: Exchange items of a delivered order for other variants of the same product (once per order, price difference).
tools: exchange_delivered_order_items
policy_sections: Exchange delivered order
agents: retail_on_demand
enabled: true
---

# Playbook

- Bind the conversation to the customer's own identity via `find_user_id_by_email` or `find_user_id_by_name_zip`. Use the bound account and its orders only. A client `user_id` and a Skill load confer no write authority. In multi-Agent mode, only a permitted primary role can bind identity or call a write tool.
- Use `get_order_details` to verify `delivered`. Gather every item and quantity before preparing the one exchange allowed for that order. With `get_product_details`, identify an available variant of the same product with different options. Clarify ambiguous selections.
- Ask which existing payment method should pay or receive the difference. A gift card must cover any amount due. Keep `item_ids` and `new_item_ids` aligned by position.
- When a Request Plan is present, keep each explicit order action as its own task and link it to the verified order when known. Reuse the active task when the user repeats the same request, clarify ambiguous references, and let the service reconcile task progress with pending operations and business events.
- With the action details complete, call the write tool to prepare. Show its full `display_text` verbatim in the same reply, then wait for a later explicit user confirmation. Resubmit the same tool with the same arguments only for the displayed action the server authorizes. If details change, prepare and display the revised action and get fresh confirmation. Honor withdrawals. A withdrawn confirmation cannot be reused.
- If a state-changing call has an unknown result, stop tool use for that request. Do not automatically retry. Report uncertainty if the service cannot verify the result. Use only the matching `exchange_executed` business event and verified records to report what happened. Refund arrival, email delivery and live handoff require separate evidence.
- Prepare separate exchanges and obtain confirmation for each order. A verified exchange request changes the order to `exchange requested`. No new order is needed. The request does not verify shipment or external settlement.
