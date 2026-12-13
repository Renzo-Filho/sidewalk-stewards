import { test } from "node:test";
import assert from "node:assert/strict";
import { reasons } from "./linesApi.js";

test("refusal reasons are shown as the server gave them", () => {
  const planted = "a starting line was left unchecked: look again at every line";
  assert.deepEqual(reasons({ status: 422, data: { reasons: [planted] } }), [planted]);
  assert.deepEqual(reasons({ status: 400, data: { detail: { reasons: ["a", "b"] } } }), ["a", "b"]);
  assert.deepEqual(reasons({ status: 428, data: { detail: "If-Match is required" } }), ["If-Match is required"]);
  assert.deepEqual(reasons({ status: 422, data: { detail: [{ loc: ["body", "labeller"], msg: "Field required" }] } }),
                   ["body.labeller: Field required"]);
  assert.deepEqual(reasons({ status: 502, data: "Bad Gateway" }), ["Bad Gateway"]);
  assert.deepEqual(reasons({ status: 500, data: null }), ["The server answered 500."]);
});
