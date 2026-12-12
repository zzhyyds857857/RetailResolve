"""Use the locked SDK parser over an offline HTTP body, including partial failures."""
import asyncio
import json
import os

import httpx
import pytest

from agents.public_pairing import TIPS


async def scripted_stream(kwargs, root, phase):
    from anthropic import AsyncAnthropic

    tips = TIPS
    if phase == "cn-demo":
        from mcp_tools.model_knowledge import match
        tips = [row["content"] for row in match("AirPods 4 连不上")][:2]

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            def event(kind, **data):
                return f"event: {kind}\ndata: {json.dumps(dict(type=kind, **data))}\n\n".encode()

            if phase == "early":
                raise TimeoutError
            yield event("message_start", message=dict(id="msg", type="message", role="assistant",
                        content=[], model="test", usage=dict(input_tokens=10, output_tokens=0)))
            yield event("content_block_start", index=0, content_block=dict(type="text", text=""))
            yield event("content_block_delta", index=0, delta=dict(type="thinking_delta", thinking="private"))
            for i, tip in enumerate(tips):
                for piece in (("" if not i else "\n") + tip[:4], tip[4:]):
                    yield event("content_block_delta", index=0, delta=dict(type="text_delta", text=piece))
                if phase == "partial":
                    raise TimeoutError
                if phase == "stream":
                    for _ in range(400):
                        if (root / "resume").exists():
                            break
                        await asyncio.sleep(.05)
                await asyncio.sleep(.22 if phase == "browser" else .01)
            yield event("content_block_stop", index=0)
            if phase != "missing":
                yield event("message_delta", delta=dict(stop_reason="end_turn"), usage=dict(output_tokens=42))
            yield event("message_stop")

    def transport(request):
        payload = json.loads(request.content)
        assert payload["stream"] and set(payload) <= {"model", "max_tokens", "system", "messages", "stream"}
        if phase == "cn-demo":
            assert payload["messages"] == [{"role": "user", "content": "AirPods 4 配对"}]
            assert "#W" not in payload["system"]
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=Body())
        assert payload["messages"] in [[{"role": "user", "content": "Wireless Earbuds：" + topic}]
                                       for topic in ("蓝牙无法连接", "重新配对")]
        assert payload["system"].endswith("\n".join(TIPS))
        with (root / f"stream-{os.getpid()}").open("a") as log:
            print("sent", file=log)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=Body())

    async with AsyncAnthropic(api_key="offline", max_retries=0,
                              http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport))) as sdk:
        return await sdk.messages.create(**kwargs)


@pytest.mark.parametrize("phase", ["early", "partial", "missing", "normal"])
def test_stream_transport(tmp_path, phase):
    from evaluation.retail_ledger import BudgetedClient
    from unittest.mock import Mock

    async def run():
        ledger = Mock()
        inner = Mock()

        async def create(**kwargs):
            ledger.reserve.assert_called_once()
            return await scripted_stream(kwargs, tmp_path, phase)

        inner.messages.create = create
        client = BudgetedClient(inner, ledger, "public_pairing", True)
        from agents.public_pairing import answer, delivery
        seen = []
        token = delivery.set(seen.append)
        try:
            if phase == "normal":
                assert await answer(client, "test", "Wireless Earbuds 蓝牙连接失败怎么办？") == "".join(seen) == "\n".join(TIPS)
                assert len(seen) == 6
                assert ledger.settle_success.call_args.args[1].output_tokens == 42
            else:
                with pytest.raises((TimeoutError, RuntimeError)):
                    await answer(client, "test", "Wireless Earbuds 蓝牙连接失败怎么办？")
                ledger.settle_success.assert_not_called()
                assert bool(seen) == (phase != "early")
            ledger.consume_turn_request.assert_called_once()
        finally:
            delivery.reset(token)
    asyncio.run(run())


def test_unapproved_text_never_reaches_delivery():
    from types import SimpleNamespace
    from agents.public_pairing import answer, delivery, eligible

    async def stream_text(emit, **kwargs):
        emit(TIPS[0][:4])
        emit("private diagnostic")
        emit(TIPS[1])

    request = SimpleNamespace(message="Wireless Earbuds 蓝牙连接失败怎么办？", retail_citation_guard=None)
    context = dict(request=request, turn=1, pending_before=[])
    seen = []
    token = delivery.set(seen.append)
    try:
        assert eligible(context, "zh")
        assert not eligible(dict(context, turn=2), "zh")
        assert not eligible(dict(context, pending_before=["op"]), "zh")
        client = SimpleNamespace(messages=SimpleNamespace(stream_text=stream_text))
        assert asyncio.run(answer(client, "test", request.message)) == "\n".join(TIPS)
        assert seen == [TIPS[0][:4]]
        request.message += " 帮我取消订单"
        assert not eligible(context, "zh")
    finally:
        delivery.reset(token)


@pytest.mark.parametrize("index", [0, 2])
def test_direct_public_evidence_only_tracks_displayed_steps(index):
    from agents.public_pairing import QUESTIONS
    from agents.retail_support import analyze_v2_support_turn, update_support_record, technical_support_view, build_support_packet

    question = list(QUESTIONS)[int(index == 2)]
    analysis = analyze_v2_support_turn(question, None, "owner", has_pending=False)
    record = update_support_record(None, analysis, question, 1, TIPS[index], [], public_pairing=True)
    suggestion, = record["suggestions"]
    assert suggestion["source"] == "public_pairing"
    assert suggestion["evidence_id"] == f"RRV2.SUP.PAIR0{index + 1}"
    assert not record["retrieved_evidence"] and not record["taken_steps"]
    assert not update_support_record(None, analysis, question, 1, TIPS[index], [])["suggestions"]
    for text in ("没试过", "还是连不上", "都试过了吗？"):
        assert not analyze_v2_support_turn(text, record, "owner", has_pending=False).tried_steps
    text = "都试过了，还是连不上。"
    next_turn = analyze_v2_support_turn(text, record, "owner", has_pending=False)
    view = technical_support_view(build_support_packet(record, next_turn, text, 2, "owner", []))
    assert view["suggested_step_ids"] == view["tried_step_ids"] == [suggestion["step_id"]]
