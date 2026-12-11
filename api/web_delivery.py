"""Apply one final Auth decision at the downstream ASGI send boundary."""
from __future__ import annotations

from fastapi import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

BODY_LIMIT = 64 * 1024


class _DeliveryStopped(Exception):
    pass


class AuthorizedResponse(Response):
    """Wrap an existing response, checking headers and every protected body unit."""

    def __init__(self, response: Response, verify):
        self.response = response
        self.verify = verify
        self.status_code = response.status_code
        self.raw_headers = response.raw_headers
        self.background = response.background

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = False

        async def checked_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                self.verify()
                started = True
                await send(message)
                return
            body = message.get("body", b"")
            if not body:
                await send(message)
                return
            if self.response.media_type == "text/event-stream":
                self.verify()
                await send(message)
                return
            for i in range(0, len(body), BODY_LIMIT):
                self.verify()
                await send({**message, "body": body[i:i + BODY_LIMIT],
                            "more_body": i + BODY_LIMIT < len(body) or message.get("more_body", False)})

        # Stop the iterator as soon as a unit loses authorization. If headers
        # declared an unfinished Content-Length, abort the response instead
        # of attempting to send a contradictory second status or short body.
        async def guarded_send(message):
            try:
                await checked_send(message)
            except HTTPException as exc:
                if not started:
                    error = JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                                         headers={"Cache-Control": "no-store"})
                    await error(scope, receive, send)
                elif "content-length" not in self.response.headers:
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                else:
                    raise
                raise _DeliveryStopped from exc

        try:
            await self.response(scope, receive, guarded_send)
        except* _DeliveryStopped:
            pass



class DeferredRecordingResponse(Response):
    """The bounded recording slot covers capture through ASGI delivery."""

    def __init__(self, slots, build):
        self.slots = slots
        self.build = build
        super().__init__(status_code=200)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with self.slots:
            response = await self.build()
            await response(scope, receive, send)
