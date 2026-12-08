"""Project only clearly unrelated, historical public product reads."""

from __future__ import annotations

import json
import re
from time import perf_counter

from core.token_estimator import CharacterEstimator

_PRODUCT = re.compile(r"(?<![\w#])\d{10}(?!\w)")
_ACTIVE = {"open", "awaiting_confirmation"}


def selected_product(message, state, role):
    """Require explicit product and a single server-linked, identified order task."""
    if role not in {"general", "billing"} or not state.get("bound_user_id"):
        return None
    plan = state.get("requests") or {}
    goals = [item for item in plan.get("items", []) if item.get("status") in _ACTIVE]
    if (len(goals) != 1 or not goals[0].get("order_id") or plan.get("unmatched_operations")
            or state.get("pending_confirmation")):
        return None
    order = goals[0]["order_id"]
    if not re.search(r"(?<!\w)" + re.escape(order) + r"(?!\w)", message, re.IGNORECASE):
        return None
    if any("unknown" in str(x.get("kind", "")) for x in state.get("recent_events", [])):
        return None
    products = set(_PRODUCT.findall(message))
    return next(iter(products)) if len(products) == 1 else None


def tool_pairs_valid(messages):
    pending = []
    for message in messages:
        content = message.get("content")
        blocks = content if isinstance(content, list) else []
        calls = [block.get("id") for block in blocks if block.get("type") == "tool_use"]
        results = [block.get("tool_use_id") for block in blocks if block.get("type") == "tool_result"]
        if pending:
            leading = [block.get("tool_use_id") for block in blocks[:len(pending)] if block.get("type") == "tool_result"]
            if message.get("role") != "user" or len(results) != len(pending) or set(leading) != set(pending):
                return False
        elif results:
            return False
        if calls and (message.get("role") != "assistant" or None in calls or len(calls) != len(set(calls))):
            return False
        pending = calls
    return not pending


def projection_candidates(call_row, result_row):
    """The storage renderer invokes this before current-turn messages are added."""
    if call_row["turn"] != result_row["turn"]:
        return {}
    calls = {block.get("id"): block for block in call_row["content"]
             if block.get("type") == "tool_use"}
    projections = {}
    for block in result_row["content"]:
        call = calls.get(block.get("tool_use_id"), {})
        product = (call.get("input") or {}).get("product_id")
        if (call.get("name") != "get_product_details" or not isinstance(product, str)
                or not _PRODUCT.fullmatch(product) or block.get("is_error")
                or block.get("type") != "tool_result" or not isinstance(block.get("content"), str)):
            continue
        try:
            result = json.loads(block["content"])
        except ValueError:
            continue
        catalog = result.get("product") if isinstance(result, dict) and result.get("success") is True else None
        if not isinstance(catalog, dict) or str(catalog.get("product_id")) != product:
            continue
        note = {"product_id": product, "name": catalog.get("name"),
                "note": "Historical public catalog snapshot. Details omitted; query again for current catalog facts."}
        projections[id(block)] = (product, {**block, "content": json.dumps(note, ensure_ascii=False)})
    return projections


def select_request(engine, request, state, snapshots, candidates, product, estimator=None):
    start = perf_counter()
    character = CharacterEstimator()
    mode = "characters"
    fallback = None

    def project(body):
        return character.estimate(body).tokens

    if estimator is not None:
        estimated = estimator.estimate(request)
        if estimated.soft_tokens is not None and not estimated.fallback:
            def project(body):
                result = estimator.estimate(body)
                return result.soft_tokens if result.soft_tokens is not None else character.estimate(body).tokens
            mode = estimated.estimator
        else:
            fallback = estimated.fallback or "unqualified_for_soft_budget"

    before = project(request)
    output = request["messages"]
    valid = tool_pairs_valid(output)
    state_change = engine.compact_request(request, state, snapshots, project, engine.budget_tokens) if valid else None
    output = request["messages"]
    selected = 0
    if not valid:
        fallback = "tool_protocol_unverified"
    elif product and candidates and before > engine.budget_tokens:
        proposed = []
        for message in output:
            content = message.get("content")
            if isinstance(content, list):
                final = []
                for block in content:
                    candidate = candidates.get(id(block))
                    if candidate and candidate[0] != product:
                        final.append(candidate[1])
                        selected += 1
                    else:
                        final.append(block)
                proposed.append({**message, "content": final})
            else:
                proposed.append(message)
        if selected:
            if tool_pairs_valid(proposed) and project({**request, "messages": proposed}) < project(request):
                request["messages"] = proposed
            else:
                fallback = "projection_unverified"
                selected = 0
    return {"reason": "task_context_view", "estimator": mode, "fallback": fallback,
            "input_before": before, "input_after": project(request) if selected or state_change else before,
            "ceiling": engine.budget_tokens, "selected": selected,
            "snapshots": (state_change or {}).get("snapshots", 0),
            "elapsed_ms": round((perf_counter() - start) * 1000, 3)}
