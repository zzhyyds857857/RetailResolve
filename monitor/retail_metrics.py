"""Process-local Prometheus metrics for retail turns and invoked tool handlers."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from prometheus_client import Counter, Histogram


_REQUESTS = Counter("retail_agent_requests_total", "Retail requests started", ["mode"])
_OUTCOMES = Counter(
    "retail_agent_request_outcomes_total", "Retail requests finished by outcome", ["mode", "result"]
)
_LATENCY = Histogram(
    "retail_agent_request_duration_seconds", "Retail request duration", ["mode"],
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120),
)
_TOOLS = Counter(
    "retail_agent_tool_calls_total", "Invoked retail tool handlers by outcome", ["mode", "tool", "result"]
)
_mode: ContextVar[str | None] = ContextVar("retail_metrics_mode", default=None)


def _outcome(success: bool) -> str:
    return "success" if success else "failure"


@contextmanager
def observe_request(mode: str):
    token = _mode.set(mode)
    started = monotonic()
    _REQUESTS.labels(mode).inc()
    success = False

    def finish(result: bool) -> None:
        nonlocal success
        success = result

    try:
        yield finish
    finally:
        _mode.reset(token)
        _OUTCOMES.labels(mode, _outcome(success)).inc()
        _LATENCY.labels(mode).observe(monotonic() - started)


def observe_tool(tool: str, success: bool) -> None:
    mode = _mode.get()
    if mode is not None:
        _TOOLS.labels(mode, tool, _outcome(success)).inc()
