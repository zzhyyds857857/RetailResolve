---
name: modify_user_address
description: Change the user's default profile address (not an order's shipping address).
tools: modify_user_address
policy_sections:
agents: retail_on_demand
enabled: true
---

# Playbook

- Bind the conversation to the customer's own identity via `find_user_id_by_email` or `find_user_id_by_name_zip`. Use the bound account and its orders only. A client `user_id` and a Skill load confer no write authority. In multi-Agent mode, only a permitted primary role can bind identity or call a write tool.
- Collect the new default profile address, with `address1`, `city`, `state`, `country`, `zip`, and `address2`. Pass an empty string for `address2` when there is no second line. Use the verified user ID for `modify_user_address`. Ask for missing required fields. Changes to existing order shipping addresses use `modify_pending_order_address` and need their own confirmation.
- When a Request Plan is present, keep an explicit profile address change as a standalone account task without an order ID. Reuse the active task when the user repeats the same request, clarify ambiguous references, and let the service reconcile task progress with pending operations and business events.
- With the action details complete, call the write tool to prepare. Show its full `display_text` verbatim in the same reply, then wait for a later explicit user confirmation. Resubmit the same tool with the same arguments only for the displayed action the server authorizes. If details change, prepare and display the revised action and get fresh confirmation. Honor withdrawals. A withdrawn confirmation cannot be reused.
- If a state-changing call has an unknown result, stop tool use for that request. Do not automatically retry. Report uncertainty if the service cannot verify the result. Use only the matching `modify_user_address_executed` business event and verified records to report what happened. Refund arrival, email delivery and live handoff require separate evidence.
- Verify the saved profile address using the matching execution evidence. Describe shipping-address changes only if separately verified.
