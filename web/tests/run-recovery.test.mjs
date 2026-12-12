import assert from "node:assert/strict";
import test from "node:test";
import { emptyState, reducer } from "../src/model.ts";

test("a recovered result appears once with or without the original SSE start", () => {
  const snapshot = { state: { pending_actions: { original: { status: "displayed" } } } };
  const publication = { business_turn: 1, user_text: "request", reply: "preview", committed_at: 123000,
    operation_states: ["displayed"] };
  const recovered = { type: "event", event: { type: "turn_end", turn: 1, published_turn: publication, snapshot } };
  const started = reducer(emptyState, { type: "event", event: { type: "turn_start", turn: 1 } });
  for (const state of [emptyState, reducer(started, { type: "interrupted", error: "disconnect" })]) {
    const next = reducer(reducer(state, recovered), recovered);
    assert.equal(next.turns.length, 1);
    assert.equal(next.turns[0].message, "request");
    assert.equal(next.turns[0].response, "preview");
    assert.equal(next.turns[0].interrupted, false);
    assert.equal(next.snapshot, snapshot);
  }
});
