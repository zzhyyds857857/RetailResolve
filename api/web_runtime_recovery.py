"""Assemble a registered original runtime, then verify its durable safety anchor."""
from __future__ import annotations

from dataclasses import replace

from api.web_existing_sqlite import ExistingWebBundle
from api.web_session_storage import recipe_fingerprint
from api.web_turn_evidence import EvidenceError, digest, read_graph


async def safe_anchor(runtime, registration, actor, registry):
    access = registration.access
    prior = registration.anchor
    if access.recovery_state != "clean" or access.init_state != "ready" or registration.recipe_version != 1:
        raise EvidenceError("The original session requires review")
    graph = await read_graph(runtime, actor, access.session_id, registration.thread_id)
    if prior.checkpoint_id is None:
        if (registration.attempt_seq != 0 or prior.attempt_id is not None or graph.root is not None
                or runtime.store.current_turn(actor, access.session_id) != 0
                or runtime.ledger.summary()["requests"] != 0):
            raise EvidenceError("The registered initial session is not empty")
    else:
        if (prior.attempt_id is None or prior.attempt_seq != registration.attempt_seq or prior.evidence_version != 1
                or graph.root != prior.checkpoint_id):
            raise EvidenceError("The original checkpoint differs from the Auth anchor")
        actual = digest(runtime, graph, actor, access.session_id, prior.attempt_id, prior.attempt_seq,
                        registration.thread_id, prior.business_turn, prior.previous_checkpoint_id,
                        registry.dispatch_evidence(access.session_id, prior.attempt_id))
        if actual != prior.evidence_digest:
            raise EvidenceError("Original terminal evidence differs from the Auth anchor")
    return graph


def restore_config(root, registration, config):
    access = registration.access
    if recipe_fingerprint(config) != registration.recipe_fingerprint:
        raise EvidenceError("The original runtime recipe is unavailable")
    return replace(config, existing_web_bundle=ExistingWebBundle(
        root, access.session_id, access.storage_id, registration.thread_id,
    ))
