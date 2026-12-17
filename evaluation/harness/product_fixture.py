"""Deterministic SDK wire fixtures, never used as a real-model score."""
import json
import httpx

from .product_budget import MODEL

USAGE = dict(input_tokens=32, output_tokens=4, cache_read_input_tokens=12, cache_creation_input_tokens=0)


class Frames(httpx.AsyncByteStream):
    def __init__(self, parts, fault=None):
        self.parts, self.fault = parts, fault

    async def __aiter__(self):
        def frame(kind, **body):
            return f"event: {kind}\ndata: {json.dumps(dict(type=kind, **body))}\n\n".encode()

        yield frame("message_start", message=dict(id="msg", type="message", role="assistant",
                    content=[], model=MODEL, usage=dict(USAGE, output_tokens=0)))
        yield frame("content_block_start", index=0, content_block=dict(type="text", text=""))
        for text in self.parts:
            yield frame("content_block_delta", index=0, delta=dict(type="text_delta", text=text))
            if self.fault == "partial":
                raise httpx.ReadTimeout("offline")
        yield frame("content_block_stop", index=0)
        yield frame("message_delta", delta=dict(stop_reason="end_turn", stop_sequence=None),
                    usage={} if self.fault == "drop" else dict(USAGE))
        yield frame("message_stop")


class Fixture:
    def __init__(self, fault=None):
        self.calls = []
        self.fault = fault
        self.step = 0

    async def __call__(self, ticket, request):
        self.calls.append(ticket.request_id)
        data = json.loads(request.content)
        if self.fault == "early":
            raise httpx.ReadTimeout("offline")
        if data.get("stream"):
            from mcp_tools.model_knowledge import ROWS
            title = data["messages"][-1]["content"] if ticket.stage == "public_pairing" else "AirPods 4 配对"
            first, second, *_ = [
                r for r in ROWS if r["title"] == title or f"{r['model']} {r['issue']}" == title
            ]
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  stream=Frames([first["content"], "\n" + second["content"]], self.fault))
        text = "请查看订单 #W8770097 的处理结果。"
        stage = ticket.stage
        tool = None
        if stage == "plan":
            msg = json.loads(data["messages"][-1]["content"])["latest_customer_message"]
            add = [dict(kind="cancel", order_id="#W8770097", quote=msg.split("。")[1]+"。",
                        summary="Cancel #W8770097")] if "下错单" in msg else []
            text = json.dumps(dict(add=add, drop=[], link=[]))
        elif stage == "confirm":
            op, = json.loads(data["messages"][-1]["content"])["pending_actions"]
            text = json.dumps(dict(decisions=[dict(op_id=op["op_id"], approved=True, reason="explicit")]))
        elif stage == "intent":
            text = '{"intent":"refund","confidence":1}'
        elif stage == "smoke":
            tool = ("probe", {"value": "ok"})
        elif stage in ("roles", "agent"):
            cancel = ("cancel_pending_order", dict(order_id="#W8770097", reason="ordered by mistake"))
            tools = [("get_order_details", dict(order_id="#W8770097")),
                     ("load_skill", dict(name=cancel[0])), cancel, None, cancel]
            if self.step < len(tools):
                tool = tools[self.step]
            self.step += 1
        block = dict(type="text", text=text)
        if tool:
            block = dict(type="tool_use", id=ticket.request_id, name=tool[0], input=tool[1])
        usage = None if self.fault == "missing" else dict(USAGE)
        if self.fault == "over":
            usage["output_tokens"] = 999999
        if self.fault == "cache":
            del usage["cache_read_input_tokens"]
        return httpx.Response(200, json=dict(id=ticket.request_id, type="message", role="assistant",
                              model=MODEL, content=[block], usage=usage, stop_sequence=None,
                              stop_reason="tool_use" if tool else "end_turn"))
