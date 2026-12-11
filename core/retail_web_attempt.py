"""Process-local context for one admitted Web attempt and its single-use dispatches."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from functools import wraps
import json
import uuid


def fingerprint(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Binding:
    attempt_id: str
    attempt_seq: int
    actor: str
    session_id: str
    thread_id: str
    request_id: str
    business_turn: int

    def graph(self) -> dict:
        return {"attempt_id": self.attempt_id, "attempt_seq": self.attempt_seq,
                "business_turn": self.business_turn, "request_id": self.request_id}


@dataclass
class WebAttempt:
    registry: object
    principal: object
    attempt: object
    generation: str
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    original_ops: tuple[dict, ...] = ()
    binding: Binding | None = None
    dispatch_seq: int = 0
    closed: bool = False
    graph_fail: bool = False
    mcp_uncertain: bool = False
    graph_writes: list = field(default_factory=list)
    checkpointer_ids: list = field(default_factory=list)

    def issue(self, action: str, payload, *, op_id: str | None = None):
        if self.closed:
            self.registry.require(self.principal, self.attempt.session_id)
            raise RuntimeError("The current Web attempt cannot dispatch")
        if self.binding is None:
            raise RuntimeError("Web dispatch requires a bound business turn")
        self.dispatch_seq += 1
        seq = self.dispatch_seq
        signature = fingerprint(payload)
        dispatch_id = self.registry.issue_dispatch(self.principal, self.attempt, self.generation, seq, action,
                                                  signature, op_id)
        return {
            "dispatch_id": dispatch_id, "dispatch_seq": seq, "generation": self.generation,
            "attempt_id": self.attempt.attempt_id, "attempt_seq": self.attempt.attempt_seq,
            "fingerprint": signature, "action": action, "op_id": op_id,
        }

    def complete(self, dispatch: dict, status: str) -> None:
        self.registry.complete_dispatch(self.attempt, dispatch["dispatch_id"], status)

    @contextmanager
    def protection(self, action: str, payload):
        ticket = self.issue(action, payload, op_id=payload.get("op_id"))
        token = current_dispatch.set(ticket)
        try:
            yield ticket
        except BaseException:
            self.complete(ticket, "unknown")
            raise
        finally:
            current_dispatch.reset(token)


current_attempt: ContextVar[WebAttempt | None] = ContextVar("retail_web_attempt", default=None)
current_dispatch: ContextVar[dict | None] = ContextVar("retail_web_dispatch", default=None)

def protected_operation(operation):
    """Authorize equivalent local operations at the same boundary as tools."""
    @wraps(operation)
    def authorized(store, client_user_id, conv_id, *args, **kwargs):
        web = current_attempt.get()
        if web is None or current_dispatch.get() is not None:
            return operation(store, client_user_id, conv_id, *args, **kwargs)
        binding = web.binding
        if binding is None or (binding.actor, binding.session_id) != (client_user_id, conv_id):
            raise RuntimeError("Web business operation does not match the admitted attempt")
        payload = {"actor": client_user_id, "session_id": conv_id, "args": args, "kwargs": kwargs}
        if operation.__name__ == "cancel_pending":
            ids = kwargs.get("op_ids")
            if ids and len(ids) == 1:
                payload["op_id"] = ids[0]
        with web.protection(operation.__name__, payload) as ticket:
            result = operation(store, client_user_id, conv_id, *args, **kwargs)
            status = "not_executed" if isinstance(result, dict) and result.get("success") is False else "executed"
        web.complete(ticket, status)
        return result
    return authorized
