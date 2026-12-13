import { test } from "node:test";
import assert from "node:assert/strict";
import {
  fromVersion, addPiece, addMark, moveVertex, insertVertex, deleteVertex, splitLine, deleteFeature,
  updateFeature, toBody, newHistory, commit, undo, redo, startInterval, tickInterval, closeInterval,
  foreignLayers,
} from "./linesModel.js";

// Version 0 of a prefilled task: a curb with three points and a crosswalk, all "start".
const v0 = () => ({
  version: 0,
  features: [
    { type: "Feature", geometry: { type: "LineString", coordinates: [[0, 0], [1, 0], [2, 0]] },
      properties: { kind: "curb", piece: "p1", prov: ["start", "start", "start"], note: "" } },
    { type: "Feature", geometry: { type: "Polygon", coordinates: [[[0, 1], [1, 1], [1, 2], [0, 2], [0, 1]]] },
      properties: { kind: "crosswalk", piece: "p2", prov: ["start", "start", "start", "start", "start"], note: "" } },
  ],
});
const byPiece = (fs, piece) => fs.find((f) => f.piece === piece);
const provLengthOk = (f) =>
  f.prov.length === (f.geometry.type === "Polygon" ? f.geometry.coordinates[0] : f.geometry.coordinates).length;

test("a loaded version serialises back to the same features", () => {
  const body = toBody(fromVersion(v0()), "RF", []);
  assert.deepEqual(body.features, v0().features);
  assert.deepEqual(Object.keys(body), ["labeller", "timing", "features"]);
});

test("moving a starting point makes it moved, and leaves new points new", () => {
  let fs = fromVersion(v0());
  const curb = byPiece(fs, "p1");
  fs = moveVertex(fs, curb.id, 1, [1, 0.5]);
  assert.deepEqual(byPiece(fs, "p1").prov, ["start", "moved", "start"]);
  assert.deepEqual(byPiece(fs, "p1").geometry.coordinates[1], [1, 0.5]);
  fs = insertVertex(fs, curb.id, 0, [0.5, 0]);
  assert.deepEqual(byPiece(fs, "p1").prov, ["start", "new", "moved", "start"]);
  fs = moveVertex(fs, curb.id, 1, [0.5, 0.1]);
  assert.deepEqual(byPiece(fs, "p1").prov, ["start", "new", "moved", "start"]);
});

test("the input array is never changed", () => {
  const fs = fromVersion(v0());
  const copy = structuredClone(fs);
  moveVertex(fs, fs[0].id, 0, [9, 9]);
  splitLine(fs, fs[0].id, 1);
  deleteFeature(fs, fs[1].id);
  assert.deepEqual(fs, copy);
});

test("a crosswalk keeps its ring closed and the closing point's prov in step", () => {
  let fs = fromVersion(v0());
  const cw = byPiece(fs, "p2");
  fs = moveVertex(fs, cw.id, 0, [-0.1, 1]);
  let f = byPiece(fs, "p2");
  assert.deepEqual(f.geometry.coordinates[0][0], f.geometry.coordinates[0].at(-1));
  assert.deepEqual(f.prov, ["moved", "start", "start", "start", "moved"]);
  fs = insertVertex(fs, cw.id, 3, [-0.1, 1.5]);   // on the closing side
  f = byPiece(fs, "p2");
  assert.deepEqual(f.geometry.coordinates[0].at(-2), [-0.1, 1.5]);
  assert.deepEqual(f.prov, ["moved", "start", "start", "start", "new", "moved"]);
  fs = deleteVertex(fs, cw.id, 0);
  f = byPiece(fs, "p2");
  assert.deepEqual(f.geometry.coordinates[0][0], [1, 1]);
  assert.deepEqual(f.geometry.coordinates[0].at(-1), [1, 1]);
  assert.deepEqual(f.prov, ["start", "start", "start", "new", "start"]);
  assert.ok(provLengthOk(f));
});

test("deleting a point refuses to leave a line or crosswalk too short", () => {
  let fs = fromVersion(v0());
  const curb = byPiece(fs, "p1");
  fs = deleteVertex(fs, curb.id, 2);
  assert.deepEqual(byPiece(fs, "p1").prov, ["start", "start"]);
  assert.throws(() => deleteVertex(fs, curb.id, 0), /at least two/);
  const cw = byPiece(fs, "p2");
  fs = deleteVertex(fs, cw.id, 1);
  assert.throws(() => deleteVertex(fs, cw.id, 0), /at least three/);
});

test("split keeps the piece, note and prov on both halves", () => {
  let fs = fromVersion(v0());
  const curb = byPiece(fs, "p1");
  fs = updateFeature(fs, curb.id, { note: "faded" });
  fs = moveVertex(fs, curb.id, 1, [1, 0.2]);
  fs = splitLine(fs, curb.id, 1);
  const halves = fs.filter((f) => f.piece === "p1");
  assert.equal(halves.length, 2);
  assert.deepEqual(halves.map((h) => h.geometry.coordinates), [[[0, 0], [1, 0.2]], [[1, 0.2], [2, 0]]]);
  assert.deepEqual(halves.map((h) => h.prov), [["start", "moved"], ["moved", "start"]]);
  assert.deepEqual(halves.map((h) => h.note), ["faded", "faded"]);
  assert.notEqual(halves[0].id, halves[1].id);
  assert.throws(() => splitLine(fs, halves[0].id, 0), /inner points/);
  assert.throws(() => splitLine(fs, byPiece(fs, "p2").id, 1), /Only lines/);
});

test("new pieces are all new and have no piece id", () => {
  let fs = addPiece([], "back", [[0, 0], [1, 1]], "n");
  fs = addPiece(fs, "crosswalk", [[0, 0], [1, 0], [1, 1]]);
  const [back, cw] = toBody(fs, "RF", []).features;
  assert.deepEqual(back.properties, { kind: "back", note: "n", prov: ["new", "new"] });
  assert.deepEqual(cw.geometry.coordinates[0], [[0, 0], [1, 0], [1, 1], [0, 0]]);
  assert.deepEqual(cw.properties.prov, ["new", "new", "new", "new"]);
  assert.throws(() => addPiece([], "curb", [[0, 0]]), /two points/);
  assert.throws(() => addPiece([], "crosswalk", [[0, 0], [1, 1]]), /three corners/);
  assert.throws(() => addPiece([], "kerb", [[0, 0], [1, 1]]), /Unknown kind/);
});

test("marks are boxes with seen and unsure, no prov; visible needs unsure", () => {
  let fs = addMark([], [[2, 3], [0, 1]], "trees", false, "oak");
  const [mark] = toBody(fs, "RF", []).features;
  assert.deepEqual(mark.properties, { kind: "mark", note: "oak", seen: "trees", unsure: false });
  assert.deepEqual(mark.geometry.coordinates[0], [[0, 1], [2, 1], [2, 3], [0, 3], [0, 1]]);
  assert.throws(() => addMark([], [[0, 0], [1, 1]], "visible", false), /tick unsure/);
  assert.throws(() => addMark([], [[0, 0], [1, 1]], "fog", true), /what hides/);
  assert.throws(() => updateFeature(fs, fs[0].id, { seen: "visible" }), /tick unsure/);
  fs = updateFeature(fs, fs[0].id, { seen: "visible", unsure: true });
  assert.equal(fs[0].seen, "visible");
  assert.throws(() => moveVertex(fs, fs[0].id, 0, [5, 5]), /mark is a box/);
  assert.equal(fromVersion(toBody(fs, "RF", []))[0].prov, undefined);
});

test("every operation keeps one prov entry per point", () => {
  let fs = fromVersion(v0());
  const curb = byPiece(fs, "p1"), cw = byPiece(fs, "p2");
  fs = insertVertex(fs, curb.id, 1, [1.5, 0]);
  fs = insertVertex(fs, cw.id, 0, [0.5, 1]);
  fs = deleteVertex(fs, cw.id, 2);
  fs = addPiece(fs, "parkway", [[0, 0], [0, 1], [0, 2]]);
  for (const f of fs) assert.ok(provLengthOk(f), f.kind);
});

test("undo and redo step through the edits; a new edit clears redo", () => {
  const fs0 = fromVersion(v0());
  let h = newHistory(fs0);
  h = commit(h, moveVertex(h.present, fs0[0].id, 0, [9, 9]));
  const fs1 = h.present;
  h = commit(h, deleteFeature(h.present, fs0[1].id));
  assert.equal(h.present.length, 1);
  h = undo(h);
  assert.equal(h.present, fs1);
  h = undo(h);
  assert.equal(h.present, fs0);
  assert.equal(undo(h), h);
  h = redo(h);
  assert.equal(h.present, fs1);
  h = commit(h, addPiece(h.present, "curb", [[0, 0], [1, 1]]));
  assert.equal(h.future.length, 0);
  assert.equal(redo(h), h);
  assert.equal(commit(h, h.present), h);
});

test("timer intervals: start, tick, close; an empty interval is dropped", () => {
  let t = startInterval([], "b1", "2026-12-13T12:00:00.000Z");
  t = tickInterval(t, "2026-12-13T12:00:05.000Z");
  assert.deepEqual(t, [{ task: "b1", start: "2026-12-13T12:00:00.000Z", end: "2026-12-13T12:00:05.000Z" }]);
  t = closeInterval(t, "2026-12-13T12:01:00.000Z");
  assert.equal(t[0].end, "2026-12-13T12:01:00.000Z");
  t = startInterval(t, "b1", "2026-12-13T12:02:00.000Z");
  t = closeInterval(t, "2026-12-13T12:02:00.000Z");
  assert.equal(t.length, 1);
});

test("foreignLayers names every layer that is not the base map, a photo or lines mode's own", () => {
  const ids = ["carto", "myOrthoLayer", "lines-photo", "lines-line", "editor-edges-layer", "heatmap-field-layer"];
  assert.deepEqual(foreignLayers(ids.map((id) => ({ id }))), ["editor-edges-layer", "heatmap-field-layer"]);
});
