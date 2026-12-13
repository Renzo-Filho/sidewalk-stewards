import { test } from "node:test";
import assert from "node:assert/strict";
import { isSessionLoss, watchSessions, SESSION_LOST } from "./session.js";

const BASE = "http://localhost:8080/";

test("only a 401 from a data route is a lost session", () => {
  assert.equal(isSessionLoss("/api/config", 401, BASE), true);
  assert.equal(isSessionLoss("/tiles/16/1/2.jpg", 401, BASE), true);
  assert.equal(isSessionLoss("http://localhost:8080/api/lines/task/x", 401, BASE), true);
  assert.equal(isSessionLoss("/api/config", 412, BASE), false);
  assert.equal(isSessionLoss("/api/auth/login", 401, BASE), false);   // a wrong password, not a lost session
  assert.equal(isSessionLoss("https://tiles.example.com/api/x", 401, BASE), false);   // another site
});

test("watchSessions announces a lost session and passes the response through", async () => {
  const events = [];
  const win = {
    location: { href: BASE },
    fetch: async (url) => ({ status: url.includes("config") ? 401 : 200 }),
    dispatchEvent: (e) => events.push(e.type),
  };
  watchSessions(win);
  assert.equal((await win.fetch("/api/data/network")).status, 200);
  assert.deepEqual(events, []);
  assert.equal((await win.fetch("/api/config")).status, 401);
  assert.deepEqual(events, [SESSION_LOST]);
});
