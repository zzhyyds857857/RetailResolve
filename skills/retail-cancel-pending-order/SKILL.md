---
name: cancel_pending_order
description: Cancel a whole pending order (allowed reasons, status check, refund timing).
tools: cancel_pending_order
policy_sections: Cancel pending order
agents: retail_on_demand
enabled: true
---

# Playbook

- Bind the conversation to the customer's own identity via `find_user_id_by_email` or `find_user_id_by_name_zip`. Use the bound account and its orders only. A client `user_id` and a Skill load confer no write authority. In multi-Agent mode, only a permitted primary role can bind identity or call a write tool.
- Use `get_order_details` to verify that the whole order is exactly `pending`. Ask for the customer's reason and use only `no longer needed` or `ordered by mistake`. Partial cancellation is unavailable.
- When a Request Plan is present, keep each explicit order action as its own task and link it to the verified order when known. Reuse the active task when the user repeats the same request, clarify ambiguous references, and let the service reconcile task progress with pending operations and business events.
- With the action details complete, call the write tool to prepare. Show its full `display_text` verbatim in the same reply, then wait for a later explicit user confirmation. Resubmit the same tool with the same arguments only for the displayed action the server authorizes. If details change, prepare and display the revised action and get fresh confirmation. Honor withdrawals. A withdrawn confirmation cannot be reused.
- If a state-changing call has an unknown result, stop tool use for that request. Do not automatically retry. Report uncertainty if the service cannot verify the result. Use only the matching `cancel_executed` business event and verified records to report what happened. Refund arrival, email delivery and live handoff require separate evidence.
- Prepare, display and verify cancellation separately for each order. Confirmation of one order does not authorize another.
- Once cancellation is verified, describe the fixed policy timing for the original payment method. Gift-card refunds are immediate per policy, and other methods take 5 to 7 business days. Describe timing separately from actual receipt.
