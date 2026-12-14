"""Zero-cost local Anthropic-compatible HTTP fixture for multi-instance deployment acceptance.

Test-only fixture separated from production deployment configuration.
Supports deterministic cn-v1 Lite flows, public pairing SSE streaming, and
optional synchronization barriers for concurrency and unknown-fault tests.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="RetailResolve Multi-Instance Offline HTTP Model Fixture")

EARBUDS_TIPS = (
    "请先确认耳机已通电，目标设备已开启蓝牙。",
    "如果耳机已连接其他设备，请先断开，再尝试连接目标设备。",
    "如果仍有旧配对记录，请在蓝牙设置中忽略该记录，再重新搜索并配对。",
)

USAGE = {
    "input_tokens": 120,
    "output_tokens": 36,
    "cache_read_input_tokens": 24,
    "cache_creation_input_tokens": 0,
}

ORDER_RE = re.compile(r"#W\d+")


class ControlState:
    def __init__(self) -> None:
        self.hold_enabled: bool = False
        self.hold_match: str = ""
        self.release_event: asyncio.Event = asyncio.Event()
        self.release_event.set()
        self.in_flight: int = 0
        self.held: int = 0
        self.total_requests: int = 0
        self.stream_chunk_delay: float = 0.12
        self.lock = asyncio.Lock()


STATE = ControlState()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/control/stats")
async def control_stats():
    return {
        "hold_enabled": STATE.hold_enabled,
        "hold_match": STATE.hold_match,
        "in_flight": STATE.in_flight,
        "held": STATE.held,
        "total_requests": STATE.total_requests,
    }


@app.post("/control/reset")
async def control_reset():
    STATE.hold_enabled = False
    STATE.hold_match = ""
    STATE.stream_chunk_delay = 0.12
    STATE.release_event.set()
    STATE.total_requests = 0
    return {"ok": True}


@app.post("/control/hold")
async def control_hold(request: Request):
    body = await request.json()
    STATE.hold_enabled = bool(body.get("enabled", True))
    STATE.hold_match = str(body.get("match", ""))
    if STATE.hold_enabled:
        STATE.release_event.clear()
    else:
        STATE.release_event.set()
    return {"hold_enabled": STATE.hold_enabled, "hold_match": STATE.hold_match}


@app.post("/control/release")
async def control_release():
    STATE.hold_enabled = False
    STATE.hold_match = ""
    STATE.release_event.set()
    return {"released": True}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                elif item.get("type") == "tool_result":
                    parts.append(_text_of(item.get("content", "")))
        return "\n".join(parts)
    return str(content or "")


def _current_turn_tool_calls(messages: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any], dict[str, Any] | None]]:
    last_user_idx = -1
    for idx, msg in enumerate(messages):
        if msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, str):
                last_user_idx = idx
            elif isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "text" for b in content
            ) and not all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                last_user_idx = idx
    tail = messages[last_user_idx + 1 :] if last_user_idx >= 0 else messages
    calls: dict[str, tuple[str, dict[str, Any]]] = {}
    ordered: list[str] = []
    results: dict[str, dict[str, Any] | None] = {}
    for msg in tail:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "tool_use":
                tid = str(block.get("id", ""))
                calls[tid] = (str(block.get("name", "")), dict(block.get("input") or {}))
                ordered.append(tid)
            elif btype == "tool_result":
                tid = str(block.get("tool_use_id", ""))
                raw = _text_of(block.get("content", ""))
                try:
                    results[tid] = json.loads(raw)
                except Exception:
                    results[tid] = {"raw": raw}
    return [(calls[tid][0], calls[tid][1], results.get(tid)) for tid in ordered]


def _latest_customer_text(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts = [str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text"]
            if texts:
                return "\n".join(texts)
    return ""


async def _stream_public_pairing(model: str):
    def frame(event: str, **payload: Any) -> bytes:
        return f"event: {event}\ndata: {json.dumps({'type': event, **payload}, ensure_ascii=False)}\n\n".encode("utf-8")

    yield frame(
        "message_start",
        message={
            "id": f"msg-{uuid.uuid4().hex[:12]}",
            "type": "message",
            "role": "assistant",
            "content": [],
            "model": model,
            "usage": {**USAGE, "output_tokens": 0},
        },
    )
    yield frame("content_block_start", index=0, content_block={"type": "text", "text": ""})
    for idx, tip in enumerate(EARBUDS_TIPS):
        prefix = "" if idx == 0 else "\n"
        for chunk in (prefix + tip[:6], tip[6:]):
            yield frame("content_block_delta", index=0, delta={"type": "text_delta", "text": chunk})
            await asyncio.sleep(STATE.stream_chunk_delay)
    yield frame("content_block_stop", index=0)
    yield frame(
        "message_delta",
        delta={"stop_reason": "end_turn", "stop_sequence": None},
        usage=dict(USAGE),
    )
    yield frame("message_stop")


def _make_response(model: str, block: dict[str, Any]) -> JSONResponse:
    stop_reason = "tool_use" if block.get("type") == "tool_use" else "end_turn"
    return JSONResponse(
        {
            "id": f"msg-{uuid.uuid4().hex[:12]}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [block],
            "usage": dict(USAGE),
            "stop_sequence": None,
            "stop_reason": stop_reason,
        }
    )


def _tool_block(name: str, inp: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:12]}", "name": name, "input": inp}


async def _maybe_hold(raw_text: str) -> None:
    if not STATE.hold_enabled:
        return
    if STATE.hold_match and STATE.hold_match not in raw_text:
        return
    STATE.held += 1
    try:
        await asyncio.wait_for(STATE.release_event.wait(), timeout=120.0)
    finally:
        STATE.held -= 1


@app.post("/v1/messages")
async def messages_endpoint(request: Request):
    data = await request.json()
    STATE.total_requests += 1
    STATE.in_flight += 1
    try:
        model = str(data.get("model") or "deepseek-flash")
        messages = list(data.get("messages") or [])
        tools = list(data.get("tools") or [])
        tool_names = {str(t.get("name")) for t in tools if isinstance(t, dict)}
        system_text = _text_of(data.get("system", ""))
        last_raw = _text_of(messages[-1].get("content", "")) if messages else ""

        if data.get("stream"):
            await _maybe_hold(last_raw)
            return StreamingResponse(_stream_public_pairing(model), media_type="text/event-stream")

        parsed_last = None
        if last_raw.strip().startswith("{"):
            try:
                parsed_last = json.loads(last_raw)
            except Exception:
                parsed_last = None

        # Hold only on the initial structured plan/confirm stage (or matching text) so concurrency tests synchronize cleanly.
        if isinstance(parsed_last, dict) and "latest_customer_message" in parsed_last:
            await _maybe_hold(str(parsed_last.get("latest_customer_message") or ""))

        if isinstance(parsed_last, dict) and "pending_actions" in parsed_last and "latest_customer_message" in parsed_last:
            latest = str(parsed_last.get("latest_customer_message") or "")
            decisions = []
            for item in parsed_last.get("pending_actions") or []:
                op_id = item.get("op_id")
                if not op_id:
                    continue
                if "确认" in latest and "撤回" not in latest and "不取消" not in latest:
                    decisions.append({"op_id": op_id, "approved": True, "reason": "Explicit confirmation"})
                elif "撤回" in latest or "不要取消" in latest:
                    decisions.append({"op_id": op_id, "approved": False, "reason": "User withdrawal"})
            return _make_response(model, {"type": "text", "text": json.dumps({"decisions": decisions}, ensure_ascii=False)})

        if isinstance(parsed_last, dict) and "latest_customer_message" in parsed_last:
            latest = str(parsed_last.get("latest_customer_message") or "")
            match = ORDER_RE.search(latest)
            add = []
            if match and "取消" in latest and "确认" not in latest and "撤回" not in latest and "退款" not in latest:
                oid = match.group(0)
                add.append({"kind": "cancel", "order_id": oid, "quote": latest, "summary": f"Cancel {oid}"})
            return _make_response(
                model,
                {"type": "text", "text": json.dumps({"add": add, "drop": [], "link": []}, ensure_ascii=False)},
            )

        if not tools and ("intent" in system_text.lower() or "意图" in system_text) and "confidence" in system_text.lower():
            latest = _latest_customer_text(messages)
            if any(k in latest for k in ("取消", "退款", "退货", "换货", "确认", "撤回")):
                intent = "refund"
            elif any(k in latest for k in ("查询", "订单", "状态", "#W")):
                intent = "order_query"
            else:
                intent = "general_inquiry"
            return _make_response(model, {"type": "text", "text": json.dumps({"intent": intent, "confidence": 1.0})})

        latest = _latest_customer_text(messages)
        calls = _current_turn_tool_calls(messages)
        called_names = [name for name, _, _ in calls]
        order_match = ORDER_RE.search(latest)
        target_order = order_match.group(0) if order_match else "#W8770097"

        if tools:
            if "确认取消订单" in latest and "撤回" not in latest:
                if "cancel_pending_order" in tool_names and "cancel_pending_order" not in called_names:
                    await _maybe_hold(f"EXEC:{target_order}")
                    return _make_response(
                        model,
                        _tool_block("cancel_pending_order", {"order_id": target_order, "reason": "ordered by mistake"}),
                    )
                cancel_res = next((res for name, _, res in reversed(calls) if name == "cancel_pending_order"), None)
                if isinstance(cancel_res, dict) and cancel_res.get("success") and cancel_res.get("status") != "pending_confirmation":
                    return _make_response(
                        model,
                        {"type": "text", "text": f"订单 {target_order} 已完成取消，系统已登记原支付方式退款，实际到账时间请以支付渠道为准。"},
                    )
                return _make_response(
                    model,
                    {"type": "text", "text": f"订单 {target_order} 当前没有待执行的取消申请，未重复提交操作。"},
                )

            if "取消订单" in latest and "确认取消订单" not in latest and "撤回" not in latest and "退款" not in latest:
                if "get_order_details" in tool_names and "get_order_details" not in called_names:
                    return _make_response(model, _tool_block("get_order_details", {"order_id": target_order}))
                order_res = next((res for name, _, res in calls if name == "get_order_details"), None)
                if isinstance(order_res, dict) and order_res.get("success") is False:
                    return _make_response(
                        model,
                        {"type": "text", "text": f"无法查询或取消订单 {target_order}，该订单不属于当前授权账号。"},
                    )
                if "load_skill" in tool_names and "load_skill" not in called_names:
                    return _make_response(model, _tool_block("load_skill", {"name": "cancel_pending_order"}))
                if "cancel_pending_order" in tool_names and "cancel_pending_order" not in called_names:
                    return _make_response(
                        model,
                        _tool_block("cancel_pending_order", {"order_id": target_order, "reason": "ordered by mistake"}),
                    )
                cancel_res = next((res for name, _, res in reversed(calls) if name == "cancel_pending_order"), None)
                display = str((cancel_res or {}).get("display_text") or "") if isinstance(cancel_res, dict) else ""
                return _make_response(
                    model,
                    {"type": "text", "text": display or f"已为您准备取消订单 {target_order} 的预览，请核对详情后确认。"},
                )

            if any(k in latest for k in ("查询", "订单", "状态", "退款", "钱退回")) or order_match:
                if "get_order_details" in tool_names and "get_order_details" not in called_names:
                    return _make_response(model, _tool_block("get_order_details", {"order_id": target_order}))
                order_res = next((res for name, _, res in reversed(calls) if name == "get_order_details"), None)
                if isinstance(order_res, dict) and order_res.get("success") is False:
                    return _make_response(
                        model,
                        {"type": "text", "text": f"无法访问订单 {target_order}，请确认该订单归属当前账号。"},
                    )
                order = (order_res or {}).get("order") if isinstance(order_res, dict) else None
                if isinstance(order, dict):
                    status = order.get("status", "unknown")
                    items = order.get("items") or []
                    item_desc = "、".join(f"{i.get('name', '商品')}（型号编号 {i.get('item_id', '')}）" for i in items)
                    return _make_response(
                        model,
                        {"type": "text", "text": f"订单 {order.get('order_id', target_order)} 当前状态为 {status}，包含商品：{item_desc}。"},
                    )

        return _make_response(
            model,
            {"type": "text", "text": f"已收到您的请求，请查看订单 {target_order} 的最新状态。"},
        )
    finally:
        STATE.in_flight -= 1
