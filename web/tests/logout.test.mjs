import assert from "node:assert/strict";
import test from "node:test";
import { api } from "../src/api.ts";

const logoutPath = "/api/web/auth/logout";
const accountPath = "/api/web/auth/me";
const accountResponse = () => Response.json({ account_id: "test", role: "customer", csrf_token: "test-csrf" });

test("confirmed logout uses the existing CSRF token and skips the probe", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async (path, options) => {
    if (path === accountPath) return accountResponse();
    assert.equal(path, logoutPath);
    assert.equal(options.method, "POST");
    assert.equal(options.headers["X-CSRF-Token"], "test-csrf");
    return new Response(null, { status: 204 });
  });
  await api.currentAccount();
  await api.logout();
  assert.equal(fetch.mock.callCount(), 2);
});

test("a failed send preserves the current credential and retries only on a new action", async (t) => {
  let sent = 0;
  const fetch = t.mock.method(globalThis, "fetch", async (path, options) => {
    if (path === accountPath) return accountResponse();
    assert.equal(path, logoutPath);
    assert.equal(options.headers["X-CSRF-Token"], "test-csrf");
    if (++sent === 1) throw new TypeError("request lost");
    return new Response(null, { status: 204 });
  });
  await api.currentAccount();
  await assert.rejects(api.logout(), /request lost/);
  assert.deepEqual(fetch.mock.calls.map(({ arguments: [path] }) => path), [accountPath, logoutPath, accountPath]);
  await api.logout();
  assert.equal(sent, 2);
});

test("a lost logout response is confirmed only by an uncached authentication rejection", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async (path, options) => {
    if (path === logoutPath) throw new TypeError("response lost");
    assert.equal(path, accountPath);
    assert.equal(options.cache, "no-store");
    return new Response(null, { status: 401 });
  });
  await api.logout();
  assert.deepEqual(fetch.mock.calls.map(({ arguments: [path] }) => path), [logoutPath, accountPath]);
});

test("an unavailable authentication check leaves logout unconfirmed", async (t) => {
  t.mock.method(globalThis, "fetch", async (path) => {
    if (path === logoutPath) throw new TypeError("response lost");
    return new Response(null, { status: 503 });
  });
  await assert.rejects(api.logout(), /response lost/);
});
