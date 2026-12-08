"""Measure model-visible context length with deterministic public synthetic receipts."""
from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path

from core.context_engine import ContextEngine
from core.context_selection import select_request, selected_product, tool_pairs_valid
from core.token_estimator import MODEL, ModelTokenizerEstimator, qualified_estimator

ORDER = "#W1234567"
CURRENT = "1111111111"
OLD = "2222222222"
PROMPT = f"请查看 {ORDER} 的退货目标和商品 {CURRENT}"
PUBLIC = "无线耳机 catalog specification " * 12
CLAIM = "trusted_refund_registration_fixture"
POLICY = "Verify ownership. The preview requires explicit confirmation."
TOOLS = [
    {"name": name, "input_schema": {"type": "object"}}
    for name in ("get_product_details", "get_order_details")
]
STATE = {
    "bound_user_id": "synthetic_verified",
    "requests": {"items": [{"id": "task1", "status": "open", "kind": "return", "order_id": ORDER}]},
    "recent_events": [{"kind": "refund_registered", "order_id": ORDER, "op_id": "op_fixture"}],
}


class History:
    def __init__(self, rows):
        self.rows = rows

    def conversation_log(self, *_):
        return deepcopy(self.rows)

    def context_state(self, *_):
        return {}


def text(value):
    return {"type": "text", "text": value}


def row(turn, role, kind, *content):
    return {"turn": turn, "role": role, "kind": kind, "content": list(content)}


def script(turns):
    history, visible = [], []
    engine = ContextEngine(History([]), language="en")
    for turn in range(1, turns + 1):
        product = CURRENT if turn == turns - 1 else OLD
        user = f"第 {turn} 轮，查看商品 {product}。"
        assistant = f"第 {turn} 轮，已完成商品查询。"
        call_id = f"toolu_{turn}"
        tool, args = "get_product_details", {"product_id": product}
        result = {"success": True, "product": {"product_id": product, "name": "catalog", "variants": PUBLIC}}
        if turn == turns:
            tool, args = "get_order_details", {"order_id": ORDER}
            result = {"status": CLAIM, "order_id": ORDER, "amount": "14.20"}
        history.extend((
            row(turn, "user", "user", text(engine.state_block(turn, STATE)), text(user)),
            row(turn, "assistant", "tool_call", {"type": "tool_use", "id": call_id, "name": tool, "input": args}),
            row(turn, "user", "tool_result",
                {"type": "tool_result", "tool_use_id": call_id, "content": json.dumps(result, ensure_ascii=False)}),
            row(turn, "assistant", "assistant", text(assistant)),
        ))
        visible.extend(({"role": "user", "content": user}, {"role": "assistant", "content": assistant}))
    return history, visible


def measure(tokenizer_path, budget=2000):
    tokenizer = ModelTokenizerEstimator(tokenizer_path)
    calibrated = qualified_estimator(tokenizer)
    records = []
    for turns in (4, 8, 16, 32):
        history, visible = script(turns)
        before = deepcopy(history)
        for mode in ("C0", "C1", "C2", "C3"):
            snapshots, candidates = [], {}
            engine = ContextEngine(History(history), budget_tokens=budget, language="en", preserve_history=mode != "C1")
            current = engine.user_blocks(turns + 1, STATE, PROMPT)
            if mode == "C0":
                # Mirror the visible-dialogue reference prefix used by the Window path.
                prefix = "[Recent visible conversation; reference only, not authorization]\n"
                messages = [{"role": "user",
                             "content": [text((prefix + json.dumps(visible[-4:], ensure_ascii=False))[:4000]), *current]}]
            else:
                messages = engine.view(
                    "user", "conversation", current, (tool["name"] for tool in TOOLS),
                    historical_states=snapshots, public_candidates=candidates, before_turn=turns - 1,
                )
            request = {"model": MODEL, "system": POLICY, "messages": messages, "tools": TOOLS}
            choice = {}
            if mode in {"C2", "C3"}:
                product = selected_product(PROMPT, STATE, "billing") if mode == "C3" else None
                choice = select_request(engine, request, STATE, snapshots, candidates, product, calibrated)
            blocks = json.dumps(request["messages"], ensure_ascii=False)
            facts = (PROMPT in blocks, ORDER in blocks, "op_fixture" in blocks,
                     POLICY == request["system"], CLAIM in blocks, PUBLIC in blocks)
            records.append({
                "turns": turns, "mode": mode, "predicted_input_tokens": tokenizer.estimate(request).tokens,
                "context_ms": choice.get("elapsed_ms"), "selection": choice.get("selected", 0),
                "snapshot_changes": choice.get("snapshots", 0), "fallback": choice.get("fallback"),
                "protected_checks": sum(facts), "total_checks": len(facts),
                "valid_tool_pairs": tool_pairs_valid(request["messages"]), "history_unchanged": history == before,
            })
    return records


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("tokenizer_json", type=Path)
    cli.add_argument("--budget", type=int, default=2000)
    args = cli.parse_args()
    print(json.dumps(measure(args.tokenizer_json, args.budget), indent=2))


if __name__ == "__main__":
    main()
