"""Privacy-preserving shadow estimates at the SDK request boundary."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
import json
import logging

from core.token_estimator import input_usage

logger = logging.getLogger(__name__)
_current = ContextVar("retail_token_observation", default=None)


class WireTokenObserver:
    def __init__(self, estimator):
        self.estimator = estimator

    @contextmanager
    def sample(self):
        record = {}
        token = _current.set((self, record))
        try:
            yield record
        finally:
            _current.reset(token)

    async def request(self, request):
        active = _current.get()
        if active is None or active[0] is not self or request.method != "POST" or not request.url.path.endswith("/messages"):
            return
        record = active[1]
        try:
            body = json.loads(request.content)
            estimate = await asyncio.to_thread(self.estimator.estimate, body)
            record.update(asdict(estimate), wire_bytes=len(request.content))
        except Exception:
            record["fallback"] = "wire_estimation_unavailable"

    def publish(self, record, stage, reservation, usage):
        if not record:
            record["fallback"] = "sdk_wire_not_observed"
        actual = input_usage(usage)
        data = {**record, "stage": stage, "actual_input_tokens": actual,
                "conservative_upper_tokens": reservation.input_tokens_upper}
        if actual is not None and "tokens" in record:
            data["error_tokens"] = record["tokens"] - actual
        logger.info("retail_token_shadow %s", json.dumps(data, ensure_ascii=True))
        return data
