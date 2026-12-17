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

test("a lost response reuses the key, then a known run is queried without another POST", async (t) => {
  const { api } = await import("../src/api.ts");
  const store = Object.create(null);
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    getItem: (k) => store[k], setItem: (k, v) => { store[k] = v; }, removeItem: (k) => { delete store[k]; },
  } });
  t.after(() => { delete globalThis.sessionStorage; });
  const keys = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    if (path.endsWith("/turns")) {
      keys.push(options.headers["Idempotency-Key"]);
      if (keys.length === 1) throw new TypeError("offline");
      return Response.json({ status: "running" }, { headers: { "X-Run-Id": "run-1" } });
    }
    if (path.endsWith("/db")) return Response.json({ state: { pending_actions: {} } });
    assert.equal(path, "/api/web/sessions/a/runs/run-1");
    return Response.json({ status: "completed", published_turn: { business_turn: 1, reply: "original" } });
  });
  const events = [];
  const send = () => api.streamTurn("a", "original", e => events.push(e));
  await assert.rejects(send(), /offline/);
  await assert.rejects(send(), /SESSION_BUSY/);
  await send();
  assert.equal(keys.length, 2);
  assert.equal(keys[0], keys[1]);
  assert.equal(events.length, 1);
  assert.equal(events[0].response, "original");
  assert.equal(Object.keys(store).length, 0);
});

test("provisional text belongs to one running session and is replaced on publication", () => {
  const apply = (state, event) => reducer(state, { type: "event", event });
  const delta = { type: "text_delta", run_id: "a", session_id: "s", turn: 1, seq: 2, text: "one" };
  const start = apply({ ...emptyState, session: { id: "s" } }, { ...delta, seq: 1, type: "turn_start" });
  let s = apply(start, delta);
  for (const change of [{}, { seq: 1 }, { session_id: "t", seq: 3 }, { run_id: "b", seq: 3 }])
    s = apply(s, { ...delta, ...change });
  assert.equal(s.turns[0].partial, "one");
  assert.equal(reducer(s, { type: "interrupted", error: "lost" }).turns[0].partial, undefined);
  const end = apply(s, { type: "turn_end", turn: 1, response: "guarded" });
  assert.equal(apply(end, { ...delta, seq: 4 }).turns[0].partial, undefined);
  assert.equal(end.turns[0].response, "guarded");
});

import { customerText, formatOrderAddress, productName, progressLabelForEvent, STAGE_PROGRESS_LABELS } from "../src/customerText.ts";

test("customer labels keep amounts and masked channel, never promise settlement", () => {
  const raw = "退货申请已提交，订单状态为 return requested（已申请退货）。\n退货商品（item_id × 数量）：5996159312 × 1\n预计申请金额：2895.55 美元\n信用卡尾号 8484（credit_card_8105988）\n到账尚未核实。";
  const text = customerText(raw);
  assert.match(text, /我的订单/);
  assert.match(text, /2895\.55 美元/);
  assert.match(text, /尾号 8484/);
  assert.match(text, /到账尚未核实/);
  assert.doesNotMatch(text, /return requested|item_id|8105988/);
  assert.equal(productName("Office Chair"), "办公椅");
  assert.equal(productName("Unknown Model"), "Unknown Model");
});

test("stage and node events map to customer-safe Chinese progress labels", () => {
  for (const [stage, label] of Object.entries(STAGE_PROGRESS_LABELS)) {
    assert.equal(progressLabelForEvent({ type: "stage", stage }), label);
  }
  assert.equal(progressLabelForEvent({ type: "start", name: "technical" }), STAGE_PROGRESS_LABELS.searching_knowledge);
  assert.equal(progressLabelForEvent({ type: "start", name: "update_result" }), STAGE_PROGRESS_LABELS.verifying_reply);
  assert.equal(progressLabelForEvent({ type: "stage", stage: "response_guard" }), undefined);
  assert.equal(progressLabelForEvent({ type: "stage", stage: "__proto__" }), undefined);
  assert.equal(progressLabelForEvent({ type: "point", name: "get_order_details" }), undefined);
});

test("formatOrderAddress formats Chinese and international addresses cleanly", () => {
  assert.equal(
    formatOrderAddress({
      country: "中国",
      state: "陕西省",
      city: "西安市",
      address1: "长安北路786号",
      address2: "546室",
      zip: "710000",
    }),
    "中国 陕西省 西安市 长安北路786号 546室（邮编 710000）",
  );
  assert.equal(
    formatOrderAddress({
      country: "中国",
      state: "上海市",
      city: "上海市",
      address1: "世纪大道100号",
      address2: "801室",
      zip: "200120",
    }),
    "中国 上海市 世纪大道100号 801室（邮编 200120）",
  );
  assert.equal(
    formatOrderAddress({
      country: "USA",
      state: "NY",
      city: "New York",
      address1: "120 Park Avenue",
      address2: "Apt 5B",
      zip: "10017",
    }),
    "120 Park Avenue, Apt 5B, New York, NY, 10017, USA",
  );
  assert.equal(formatOrderAddress(null), "");
});

test("api.knowledge fetches read-only RR-CN-K1 catalog without caching", async (t) => {
  const { api } = await import("../src/api.ts");
  t.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, "/api/web/knowledge");
    assert.equal(options.cache, "no-store");
    return Response.json({ corpus_id: "RR-CN-K1", total: 66, models: ["AirPods 4"], items: [] });
  });
  const catalog = await api.knowledge();
  assert.equal(catalog.corpus_id, "RR-CN-K1");
  assert.equal(catalog.total, 66);
});
