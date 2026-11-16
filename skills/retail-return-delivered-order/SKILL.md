---
name: return_delivered_order
description: Return items from a delivered order (item list, refund destination limits).
tools: return_delivered_order_items
policy_sections: Return delivered order
agents: retail_on_demand
enabled: true
---

# Playbook

- Bind the conversation to the customer's own identity via `find_user_id_by_email` or `find_user_id_by_name_zip`. Use the bound account and its orders only. A client `user_id` and a Skill load confer no write authority. In multi-Agent mode, only a permitted primary role can bind identity or call a write tool.
- Use `get_order_details` to verify `delivered`. If the order ID is unknown, use `get_user_details` to locate the customer's orders. Collect every item and quantity for this order before preparing the return. A repeated `item_id` represents another unit.
- Ask the customer to choose the original payment method or an existing gift card they own. Do not require gift-card balance to receive a refund. If you quote an estimated refund, use the selected items' order prices.
- When a Request Plan is present, keep each explicit order action as its own task and link it to the verified order when known. Reuse the active task when the user repeats the same request, clarify ambiguous references, and let the service reconcile task progress with pending operations and business events.
- With the action details complete, call the write tool to prepare. Show its full `display_text` verbatim in the same reply, then wait for a later explicit user confirmation. Resubmit the same tool with the same arguments only for the displayed action the server authorizes. If details change, prepare and display the revised action and get fresh confirmation. Honor withdrawals. A withdrawn confirmation cannot be reused.
- If a state-changing call has an unknown result, stop tool use for that request. Do not automatically retry. Report uncertainty if the service cannot verify the result. Use only the matching `return_requested` business event and verified records to report what happened. Refund arrival, email delivery and live handoff require separate evidence.
- Prepare separate returns and obtain confirmation for each order. A confirmed request changes the order to `return requested`. The email described in policy is a later step and its delivery remains unverified here.
