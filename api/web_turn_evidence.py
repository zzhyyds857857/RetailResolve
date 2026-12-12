"""Verify a terminal Web turn from the original stores before advancing the Auth anchor."""
from __future__ import annotations

from mcp_tools import retail_market as market
import base64
from contextlib import closing
from dataclasses import dataclass
import json

from langgraph._internal._constants import NULL_TASK_ID, RESUME
from langgraph.checkpoint.base import WRITES_IDX_MAP
from langgraph.pregel._algo import task_path_str

from api.web_recordings import clean_customer_text
from core.retail_web_attempt import fingerprint


class EvidenceError(ValueError):
    """The original turn is not proven safe for another execution."""


@dataclass
class GraphEvidence:
    snapshot: object
    checkpoints: dict
    writes: dict

    @property
    def root(self) -> str | None:
        return self.snapshot.config["configurable"].get("checkpoint_id")


async def read_graph(runtime, actor: str, session_id: str, thread_id: str) -> GraphEvidence:
    graph = runtime.service.workflow
    config = graph.config(actor, session_id)
    if config["configurable"]["thread_id"] != thread_id:
        raise EvidenceError("Original thread does not match the registration")
    for table in ("checkpoints", "writes"):
        async with graph._connection.execute(f"SELECT 1 FROM {table} WHERE thread_id<>? LIMIT 1",
                                             (thread_id,)) as rows:
            if await rows.fetchone():
                raise EvidenceError("Unexpected sibling thread in the original bundle")
    snapshot = await graph._graph.aget_state(config)
    async with graph._connection.execute(
        "SELECT checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata, checkpoint_ns "
        "FROM checkpoints WHERE thread_id=?", (thread_id,),
    ) as rows:
        checkpoints = {}
        for cid, parent, kind, payload, meta, ns in await rows.fetchall():
            if ns != "":
                raise EvidenceError("Unexpected checkpoint namespace")
            checkpoints[cid] = (parent, kind, payload, meta)
    async with graph._connection.execute(
        """SELECT checkpoint_ns,checkpoint_id,task_id,idx,task_path,channel,type,value
           FROM writes WHERE thread_id=?""", (thread_id,),
    ) as rows:
        writes = {}
        for ns, cid, task, index, path, channel, kind, value in await rows.fetchall():
            if ns != "" or cid not in checkpoints:
                raise EvidenceError("Detached graph write")
            writes[(thread_id, ns, cid, task, index)] = (path, channel, kind, value)
    result = GraphEvidence(snapshot, checkpoints, writes)
    if result.root != max(checkpoints, default=None):
        raise EvidenceError("Actual latest checkpoint disagrees with the graph")
    return result


def _certify_resume(web, before, changed, message, serde):
    if before.snapshot.next != ("wait_user",):
        if changed:
            raise EvidenceError("An ordinary turn modified its prior root")
        return
    task, = before.snapshot.tasks
    original = {
        ("", NULL_TASK_ID, RESUME): message,
        (task_path_str(task.path), task.id, RESUME): [message],
        (task_path_str(task.path), task.id, "current_input"): message,
        (task_path_str(task.path), task.id, "node_path"): ["wait_user"],
        (task_path_str(task.path), task.id, "web_attempt"): web.binding.graph(),
        (task_path_str(task.path), task.id, "branch:to:resume_input"): None,
    }
    for key, (path, channel, kind, value) in changed.items():
        expected = (path, key[3], channel)
        if expected not in original or serde.loads_typed((kind, value)) != original.pop(expected):
            raise EvidenceError("A write on the prior root does not belong to this resume")
        if channel == RESUME and key[4] != WRITES_IDX_MAP[RESUME]:
            raise EvidenceError("Invalid RESUME index on the prior root")
    if original:
        raise EvidenceError("The prior root lacks required resume evidence")


def certify_writes(web, before: GraphEvidence, after: GraphEvidence, message, serde) -> None:
    if web.graph_fail or not web.checkpointer_ids:
        raise EvidenceError("Graph persistence did not complete")
    expected = dict(before.writes)
    count = set(before.checkpoints)
    thread = web.binding.thread_id
    for tid, namespace, cid, parent in web.checkpointer_ids:
        if tid != thread or namespace or parent not in ({None} | count) or cid not in after.checkpoints:
            raise EvidenceError("Checkpoint is outside the admitted thread")
        if after.checkpoints[cid][0] != parent:
            raise EvidenceError("Actual checkpoint parent differs from the original receipt")
        count.add(cid)
    if count != set(after.checkpoints) or any(after.checkpoints.get(k) != v for k, v in before.checkpoints.items()):
        raise EvidenceError("Unexplained checkpoint changes")
    for key, value, overwrite in web.graph_writes:
        if key[0] != thread or key[1] != "" or key[2] not in count:
            raise EvidenceError("Unrelated task write")
        if overwrite or key not in expected:
            expected[key] = value
    if expected != after.writes:
        raise EvidenceError("Unexpected task writes in the original thread")
    on_prior = {key: value for key, value in after.writes.items()
                if key[2] == before.root and before.writes.get(key) != value}
    _certify_resume(web, before, on_prior, message, serde)
    new_chain = {row[0] for row in _scope(after, before.root)[0]} - {before.root}
    if new_chain != set(after.checkpoints) - set(before.checkpoints):
        raise EvidenceError("The turn produced a checkpoint outside the admitted ancestry")


def _hex(value):
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    return value


def _scope(graph: GraphEvidence, previous: str | None) -> list:
    current = graph.root
    seen = set()
    while current is not None:
        if current not in graph.checkpoints or current in seen:
            raise EvidenceError("Invalid original checkpoint ancestry")
        seen.add(current)
        if current == previous:
            break
        current = graph.checkpoints[current][0]
    if previous is not None and previous not in seen:
        raise EvidenceError("The previous safe root is outside this ancestry")
    return [
        ([key, *map(_hex, graph.checkpoints[key])] for key in sorted(seen)),
        ((key, tuple(map(_hex, value))) for key, value in sorted(graph.writes.items()) if key[2] in seen),
    ]


def _business(runtime, actor, session_id, attempt_id, turn):
    with closing(runtime.store._connect()) as conn:
        conn.execute("BEGIN")
        row = conn.execute(
            """SELECT actor,session_id,business_turn,attempt_id,attempt_seq,thread_id,request_id,prior_event_id
               FROM web_business_turns WHERE actor=? AND session_id=? AND business_turn=? AND attempt_id=?""",
            (actor, session_id, turn, attempt_id),
        ).fetchone()
        if row is None:
            raise EvidenceError("Missing original business turn binding")
        published = conn.execute(
            "SELECT payload,manifest FROM web_published_turns WHERE actor=? AND session_id=? AND business_turn=?",
            (actor, session_id, turn),
        ).fetchone()
        if published is None or "unknown" in json.loads(published[0]).get("operation_states", ()):
            raise EvidenceError("Missing or unresolved formal publication")
        events = [tuple(event) for event in conn.execute(
            """SELECT event_id,event_type,retail_user_id,order_id,op_id,payload_json FROM retail_events
               WHERE client_user_id=? AND conv_id=? AND event_id>?
               ORDER BY event_id""",
            (actor, session_id, row[-1]),
        )]
        expected_manifest = {"attempt_id": attempt_id, "events": [[e[0], e[1], e[4]] for e in events]}
        if json.loads(published[1]) != expected_manifest:
            raise EvidenceError("The publication does not bind the original business events")
        highwater = conn.execute(
            "SELECT max(event_id) FROM retail_events WHERE client_user_id=? AND conv_id=?", (actor, session_id),
        ).fetchone()[0]
        operations = []
        order_versions = {}
        for event in events:
            if event[4] is None:
                continue
            kind = event[1]
            if kind not in {"cancel_executed", "return_requested", "exchange_executed",
                            "address_executed", "modify_order_address_executed",
                            "modify_user_address_executed", "modify_order_executed"} and not kind.endswith("_executed"):
                continue
            operation = conn.execute(
                """SELECT op_id,retail_user_id,kind,order_id,args_json,created_at
                   FROM action_operations WHERE client_user_id=? AND conv_id=? AND op_id=?""",
                (actor, session_id, event[4]),
            ).fetchone()
            if operation is None or operation["retail_user_id"] != event[2] or operation["order_id"] != event[3]:
                raise EvidenceError("Operation event lacks the original committed action")
            if event[3] is not None:
                key = (event[3], event[2])
                version = json.loads(event[5]).get("order_version")
                if type(version) is not int or (key in order_versions and version != order_versions[key] + 1):
                    raise EvidenceError("An operation lacks a contiguous original order version")
                order_versions[key] = version
            operations.append(tuple(operation))
        for key, version in order_versions.items():
            order = conn.execute("SELECT version FROM orders WHERE order_id=? AND user_id=?", key).fetchone()
            if order is None or order[0] != version:
                raise EvidenceError("The original order version is not committed")
        return [tuple(row), tuple(published), events, operations, highwater]


def _ledger(runtime, attempt_id):
    with closing(runtime.ledger._connect()) as conn:
        conn.execute("BEGIN")
        if conn.execute("SELECT 1 FROM entries WHERE status='reserved' LIMIT 1").fetchone():
            raise EvidenceError("Unresolved original Ledger reservation")
        return [tuple(row) for row in conn.execute(
            """SELECT r.dispatch_seq,e.request_id,e.status,e.actual_cny,e.request_sha256,e.stage,e.usage_present
               FROM web_model_reservations r JOIN entries e ON e.request_id=r.request_id
               WHERE r.attempt_id=? ORDER BY r.dispatch_seq""",
            (attempt_id,),
        )]


def digest(runtime, graph, actor, session_id, attempt_id, seq, thread_id, turn, previous, dispatches):
    if not graph.root or graph.root == previous:
        raise EvidenceError("No new terminal checkpoint")
    snapshot = graph.snapshot
    attempt = snapshot.values.get("web_attempt") or {}
    if (attempt.get("attempt_id"), attempt.get("attempt_seq"), attempt.get("business_turn")) != (
        attempt_id, seq, turn,
    ):
        raise EvidenceError("The graph is not anchored to the same attempt")
    if snapshot.values.get("result", {}).get("unknown"):
        raise EvidenceError("Execution result is unknown")
    business = _business(runtime, actor, session_id, attempt_id, turn)
    if business[0][:-1] != (actor, session_id, turn, attempt_id, seq, thread_id, attempt.get("request_id")):
        raise EvidenceError("Graph and original business request differ")
    pending = runtime.store.active_pending(actor, session_id)
    current = runtime.store.current_turn(actor, session_id)
    if current != turn:
        raise EvidenceError("The original business turn has advanced")
    previews = []
    if snapshot.next:
        if snapshot.next != ("wait_user",) or len(snapshot.tasks) != 1 or not snapshot.tasks[0].interrupts:
            raise EvidenceError("Unstable Graph execution state")
        if len(snapshot.tasks[0].interrupts) != 1 or not pending or any(item["status"] != "displayed" for item in pending):
            raise EvidenceError("Unverified pending state")
        customer = runtime.store.bound_user_id(actor, session_id)
        with closing(runtime.store._connect()) as conn:
            conn.execute("BEGIN")
            for item in pending:
                if item["retail_user_id"] != customer:
                    raise EvidenceError("The original preview belongs to another customer")
                origin = runtime.store.web_publication(actor, session_id, item["displayed_turn"])
                events = conn.execute(
                    """SELECT event_id FROM retail_events WHERE client_user_id=? AND conv_id=?
                       AND op_id=? AND retail_user_id=? AND order_id IS ? AND event_type=?
                       AND json_extract(payload_json, '$.turn')=?""",
                    (actor, session_id, item["op_id"], customer, item["order_id"] or None,
                     runtime.store._EVENT_PREFIX[item["kind"]] + "_displayed", item["displayed_turn"]),
                ).fetchall()
                expected = {"op_id": item["op_id"], "kind": item["kind"], "order_id": item["order_id"] or None,
                            "amount_cents": item["amount_cents"], "currency": market.CURRENCY,
                            "display_text": clean_customer_text(item["display_text"])}
                if (origin is None or expected not in origin["previews"] or len(events) != 1
                        or expected["display_text"] not in origin["reply"]):
                    raise EvidenceError("The original displayed preview lacks publication evidence")
                previews.append([origin, events[0][0]])
        waiting = snapshot.tasks[0].interrupts[0].value
        ids = sorted(item["op_id"] for item in pending)
        if not isinstance(waiting, dict) or sorted(waiting.get("pending_refs", ())) != ids:
            raise EvidenceError("The original displayed previews differ from the stored interrupt")
        if not any(key[2] == graph.root and key[3] == snapshot.tasks[0].id and row[1] == "__interrupt__"
                   for key, row in graph.writes.items()):
            raise EvidenceError("Missing durable interrupt")
    elif pending or snapshot.tasks:
        raise EvidenceError("Incomplete terminal work")
    dispatched = {item[0]: item for item in dispatches}
    if any(item[-1] not in {"executed", "not_executed"} for item in dispatches):
        raise EvidenceError("Original dispatch outcome requires review")
    for event in business[2]:
        payload = json.loads(event[5])
        if payload.get("web_attempt_id") != attempt_id:
            raise EvidenceError("Unexpected business event after the admitted boundary")
        permit_id = payload.get("web_dispatch_id")
        if permit_id is not None and permit_id not in dispatched:
            raise EvidenceError("A business event lacks its original dispatch")
        if (event[1] == "return_requested" or event[1].endswith("_executed")) and (
            permit_id is None or dispatched[permit_id][-1] != "executed"
            or dispatched[permit_id][5] not in (None, event[4])
        ):
            raise EvidenceError("A committed action lacks a successful matching dispatch")
    reservations = _ledger(runtime, attempt_id)
    model_dispatches = {(item[1], item[3]) for item in dispatches
                        if item[3].startswith("model:") and item[-1] == "executed"}
    if (model_dispatches != {(item[0], "model:" + item[5]) for item in reservations}
            or any(item[2] != "success" or not item[6] for item in reservations)):
        raise EvidenceError("The original model dispatches and accounted reservations disagree")
    return fingerprint({"version": 1, "thread": thread_id, "attempt": attempt, "business": business,
                        "pending": pending, "previews": previews, "ledger": reservations, "dispatches": dispatches,
                        "graph": [list(row) for row in _scope(graph, previous)]})
