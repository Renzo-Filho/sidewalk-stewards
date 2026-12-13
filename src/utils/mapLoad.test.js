import { test } from "node:test";
import assert from "node:assert/strict";
import { markMapLoaded, whenMapLoaded } from "./mapLoad.js";

// The part of a MapLibre map these functions use. isStyleLoaded() stays false,
// as it does while tiles are loading.
function fakeMap() {
  const once = [];
  return {
    isStyleLoaded: () => false,
    once: (type, fn) => once.push([type, fn]),
    fire(type) {
      for (const [t, fn] of once.splice(0)) if (t === type) fn();
    },
  };
}

test("before load, the layer waits for the load event", () => {
  const map = fakeMap();
  let added = 0;
  whenMapLoaded(map, () => added++);
  assert.equal(added, 0);
  markMapLoaded(map);
  map.fire("load");
  assert.equal(added, 1);
});

test("after load, the layer is added at once even while tiles are loading (issue #8)", () => {
  const map = fakeMap();
  markMapLoaded(map);
  map.fire("load");
  let added = 0;
  whenMapLoaded(map, () => added++);
  assert.equal(added, 1);
});
