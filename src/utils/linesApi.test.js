import { test } from "node:test";
import assert from "node:assert/strict";
import { reasons, refusal, lastLine } from "./linesApi.js";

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

test("polygons mode shows why the model could not run", async () => {
  const res = new Response(JSON.stringify({ detail: "No trained model in the data folder. Train one first." }), { status: 400 });
  assert.equal(await refusal(res), "No trained model in the data folder. Train one first.");
  assert.equal(await refusal(new Response("", { status: 502 })), "The server answered 502.");
  const out = "STDOUT:\nepoch 1/2\n\nSTDERR:\nTraceback (most recent call last):\n  File x\nRuntimeError: CUDA out of memory\n";
  assert.equal(lastLine(out), "RuntimeError: CUDA out of memory");
  assert.equal(lastLine("STDOUT:\n\nSTDERR:\n"), "");
  assert.equal(lastLine(undefined), "");
});
