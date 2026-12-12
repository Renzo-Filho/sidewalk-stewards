import { test } from "node:test";
import assert from "node:assert/strict";
import { parseNetwork, splitEdge, joinNodes, deleteNode, exportToGeoJSON } from "./networkModel.js";

// Two sidewalks meeting at (1, 0), and a two-part crosswalk.
const sample = () => ({
  type: "FeatureCollection",
  features: [
    { type: "Feature", properties: { f_type: "sidewalk", width: 2 },
      geometry: { type: "LineString", coordinates: [[0, 0], [1, 0]] } },
    { type: "Feature", properties: { f_type: "sidewalk" },
      geometry: { type: "LineString", coordinates: [[1, 0], [1, 1], [1, 2]] } },
    { type: "Feature", properties: { f_type: "crosswalk" },
      geometry: { type: "MultiLineString", coordinates: [[[2, 0], [3, 0]], [[3, 0], [3, 1]]] } },
  ],
});

const fTypes = (fc) => fc.features.map((f) => f.properties.f_type).sort();

test("parse and export keep every edge's properties", () => {
  const out = exportToGeoJSON(parseNetwork(sample()));
  assert.deepEqual(fTypes(out), ["crosswalk", "crosswalk", "sidewalk", "sidewalk"]);
  assert.equal(out.features.find((f) => f.properties.width === 2).geometry.coordinates.length, 2);
});

test("shared endpoints become one node", () => {
  const net = parseNetwork(sample());
  assert.equal(net.nodes.size, 7);
  const [shared] = [...net.nodes.values()].filter((n) => n.lng === 1 && n.lat === 0);
  assert.equal(net.nodeEdgeIndex.get(shared.id).size, 2);
});

test("split: both halves inherit the parent's properties", () => {
  const net = parseNetwork(sample());
  const [id] = [...net.edges.values()].filter((e) => e.properties.width === 2).map((e) => e.id);
  const { node, edges: [a, b] } = splitEdge(net, id, 0.5, 0, 42);

  assert.equal(net.edges.has(id), false);
  assert.deepEqual(a.properties, { f_type: "sidewalk", width: 2 });
  assert.deepEqual(b.properties, { f_type: "sidewalk", width: 2 });
  assert.notEqual(a.properties, b.properties);
  assert.deepEqual(net.nodeEdgeIndex.get(node.id), new Set([a.id, b.id]));

  const out = exportToGeoJSON(net);
  assert.equal(out.features.length, 5);
  assert.ok(out.features.every((f) => f.properties.f_type));
  assert.deepEqual(a.nodeIds.map((n) => net.nodes.get(n).lng), [0, 0.5]);
});

test("split picks the segment nearest the click", () => {
  const net = parseNetwork(sample());
  const [id] = [...net.edges.values()].filter((e) => e.nodeIds.length === 3).map((e) => e.id);
  const { edges: [a, b] } = splitEdge(net, id, 1, 1.6, 7);
  assert.equal(a.nodeIds.length, 3);
  assert.equal(b.nodeIds.length, 2);
});

test("split of an unknown edge does nothing", () => {
  const net = parseNetwork(sample());
  assert.equal(splitEdge(net, "nope", 0, 0), null);
  assert.equal(net.edges.size, 4);
});

test("join adds a sidewalk_connection edge", () => {
  const net = parseNetwork(sample());
  const ids = [...net.nodes.keys()];
  const edge = joinNodes(net, ids[0], ids[ids.length - 1], "e_conn_1");
  assert.deepEqual(edge.properties, { f_type: "sidewalk_connection" });
  assert.ok(net.nodeEdgeIndex.get(ids[0]).has("e_conn_1"));
  assert.deepEqual(fTypes(exportToGeoJSON(net)),
    ["crosswalk", "crosswalk", "sidewalk", "sidewalk", "sidewalk_connection"]);
});

test("delete removes the node and its edges, and keeps the others' properties", () => {
  const net = parseNetwork(sample());
  const shared = [...net.nodes.values()].find((n) => n.lng === 1 && n.lat === 0);
  const removed = deleteNode(net, shared.id);
  assert.equal(removed.length, 2);
  assert.equal(net.nodes.has(shared.id), false);
  for (const set of net.nodeEdgeIndex.values()) for (const eid of removed) assert.equal(set.has(eid), false);
  assert.deepEqual(fTypes(exportToGeoJSON(net)), ["crosswalk", "crosswalk"]);
});

test("a dragged node moves its edges on export", () => {
  const net = parseNetwork(sample());
  const shared = [...net.nodes.values()].find((n) => n.lng === 1 && n.lat === 0);
  shared.lng = 1.5;
  const out = exportToGeoJSON(net);
  const moved = out.features.filter((f) => f.geometry.coordinates.some(([x, y]) => x === 1.5 && y === 0));
  assert.equal(moved.length, 2);
  assert.ok(moved.every((f) => f.properties.f_type === "sidewalk"));
});
