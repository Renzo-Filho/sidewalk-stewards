// Lines mode's drawing as plain data (docs/lines.md). Every operation returns a
// new array of features and leaves its input unchanged, so undo keeps old arrays.
//
// A feature: { id, kind, geometry, note, piece?, prov?, seen?, unsure? }
//   kind     curb | back | parkway (LineString), crosswalk (Polygon), mark (a box)
//   prov     one entry per point: a LineString's points, a Polygon's outer ring
//            with the closing point. "start": the starting line's point, not
//            moved; "moved": the starting line's point, moved; "new": added.
//            Marks have none.
//   piece    the starting line's id, kept when the line is split.

export const KINDS = {
  curb:      { label: "Curb line",                color: "#e879f9", shape: "LineString" },
  back:      { label: "Back of the paving",       color: "#38bdf8", shape: "LineString" },
  parkway:   { label: "Paving edge at a parkway", color: "#2dd4bf", shape: "LineString" },
  crosswalk: { label: "Painted crosswalk",        color: "#facc15", shape: "Polygon" },
};
export const SEEN = {
  trees:   "Under trees, inferred",
  hidden:  "Behind a vehicle or in shadow, inferred",
  visible: "Visible (with unsure)",
};
export const MARK_COLOR = { trees: "#22c55e", hidden: "#94a3b8", visible: "#f97316" };

let lastId = 0;
const newId = () => `f${++lastId}`;

const isPolygon = (f) => f.geometry.type === "Polygon";

// The points a person edits: a Polygon's outer ring without its closing point.
export function points(f) {
  const c = f.geometry.coordinates;
  return isPolygon(f) ? c[0].slice(0, -1) : c;
}

function provOf(f) {
  return f.prov && (isPolygon(f) ? f.prov.slice(0, -1) : f.prov);
}

function withPoints(f, pts, prov) {
  if (isPolygon(f)) {
    return {
      ...f,
      geometry: { type: "Polygon", coordinates: [[...pts, pts[0]], ...f.geometry.coordinates.slice(1)] },
      ...(prov && { prov: [...prov, prov[0]] }),
    };
  }
  return { ...f, geometry: { type: "LineString", coordinates: pts }, ...(prov && { prov }) };
}

function find(features, id) {
  const f = features.find((x) => x.id === id);
  if (!f) throw new Error("That piece is gone.");
  return f;
}

const replace = (features, id, ...next) => features.flatMap((f) => (f.id === id ? next : [f]));

function checkMark(seen, unsure) {
  if (!SEEN[seen]) throw new Error("Choose what hides the stretch.");
  if (seen === "visible" && !unsure) throw new Error("A visible stretch is marked only when unsure: tick unsure.");
}

// A task version's features (GET /api/lines/task/{id}) as editable features.
export function fromVersion(version) {
  return (version?.features ?? []).map(({ geometry, properties: p = {} }) => {
    const f = { id: newId(), kind: p.kind, geometry, note: p.note ?? "" };
    if (p.piece !== undefined) f.piece = p.piece;
    if (p.kind === "mark") {
      f.seen = p.seen;
      f.unsure = !!p.unsure;
    } else {
      f.prov = p.prov ?? (geometry.type === "Polygon" ? geometry.coordinates[0] : geometry.coordinates).map(() => "new");
    }
    return f;
  });
}

// A new line or crosswalk from the clicked points.
export function addPiece(features, kind, pts, note = "") {
  const shape = KINDS[kind]?.shape;
  if (!shape) throw new Error(`Unknown kind ${kind}.`);
  if (pts.length < (shape === "Polygon" ? 3 : 2)) {
    throw new Error(shape === "Polygon" ? "A crosswalk needs at least three corners." : "A line needs at least two points.");
  }
  const blank = { id: newId(), kind, note, geometry: { type: shape, coordinates: shape === "Polygon" ? [[]] : [] } };
  return [...features, withPoints(blank, pts, pts.map(() => "new"))];
}

// A mark: the box with corners a and b.
export function addMark(features, [a, b], seen, unsure, note = "") {
  checkMark(seen, unsure);
  const [w, e] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [s, n] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  const geometry = { type: "Polygon", coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] };
  return [...features, { id: newId(), kind: "mark", geometry, note, seen, unsure: !!unsure }];
}

function editable(f) {
  if (f.kind === "mark") throw new Error("A mark is a box: delete it and drag a new one.");
  return f;
}

export function moveVertex(features, id, i, coord) {
  const f = editable(find(features, id));
  const pts = points(f).map((p, j) => (j === i ? coord : p));
  const prov = provOf(f).map((p, j) => (j === i && p === "start" ? "moved" : p));
  return replace(features, id, withPoints(f, pts, prov));
}

// A new point between point i and the next (for a crosswalk, after the last point
// means on the closing side).
export function insertVertex(features, id, i, coord) {
  const f = editable(find(features, id));
  const pts = [...points(f)], prov = [...provOf(f)];
  pts.splice(i + 1, 0, coord);
  prov.splice(i + 1, 0, "new");
  return replace(features, id, withPoints(f, pts, prov));
}

export function deleteVertex(features, id, i) {
  const f = editable(find(features, id));
  if (points(f).length <= (isPolygon(f) ? 3 : 2)) {
    throw new Error(isPolygon(f) ? "A crosswalk keeps at least three corners: delete the crosswalk instead."
                                 : "A line keeps at least two points: delete the line instead.");
  }
  const keep = (_, j) => j !== i;
  return replace(features, id, withPoints(f, points(f).filter(keep), provOf(f).filter(keep)));
}

// Cuts a line in two at an inner point; both halves keep the piece and the note.
export function splitLine(features, id, i) {
  const f = editable(find(features, id));
  if (isPolygon(f)) throw new Error("Only lines can be split.");
  const pts = points(f), prov = provOf(f);
  if (i <= 0 || i >= pts.length - 1) throw new Error("Split a line at one of its inner points.");
  const a = withPoints({ ...f, id: newId() }, pts.slice(0, i + 1), prov.slice(0, i + 1));
  const b = withPoints({ ...f, id: newId() }, pts.slice(i), prov.slice(i));
  return replace(features, id, a, b);
}

export function deleteFeature(features, id) {
  find(features, id);
  return replace(features, id);
}

// Changes a note, or a mark's seen and unsure.
export function updateFeature(features, id, patch) {
  const f = { ...find(features, id), ...patch };
  if (f.kind === "mark") checkMark(f.seen, f.unsure);
  return replace(features, id, f);
}

export function toFeature(f) {
  const properties = { kind: f.kind, note: f.note ?? "" };
  if (f.piece !== undefined) properties.piece = f.piece;
  if (f.kind === "mark") Object.assign(properties, { seen: f.seen, unsure: !!f.unsure });
  else properties.prov = f.prov;
  return { type: "Feature", geometry: f.geometry, properties };
}

// The body of PUT /api/lines/task/{id}.
// The labeller is the logged-in account: the server sets it.
export function toBody(features, timing) {
  return { timing, features: features.map(toFeature) };
}

// Undo and redo: the arrays of features before and after the present one.
export const newHistory = (features) => ({ past: [], present: features, future: [] });

export function commit(h, features) {
  if (features === h.present) return h;
  return { past: [...h.past, h.present], present: features, future: [] };
}

export function undo(h) {
  if (!h.past.length) return h;
  return { past: h.past.slice(0, -1), present: h.past.at(-1), future: [h.present, ...h.future] };
}

export function redo(h) {
  if (!h.future.length) return h;
  return { past: [...h.past, h.present], present: h.future[0], future: h.future.slice(1) };
}

// The timer, as trace.html's: intervals { task, start, end } in ISO time.
export const startInterval = (timing, task, now) => [...timing, { task, start: now, end: now }];

// Keeps the open (last) interval's end at `now` while the timer runs.
export const tickInterval = (timing, now) => timing.map((t, i) => (i === timing.length - 1 ? { ...t, end: now } : t));

// Closes the open (last) interval at `now`; drops it when it has no length.
export function closeInterval(timing, now) {
  const last = timing.at(-1);
  if (!last) return timing;
  return now > last.start ? [...timing.slice(0, -1), { ...last, end: now }] : timing.slice(0, -1);
}

// The map layers allowed while lines mode is open: the base map, the photos and
// lines mode's own ("lines-..."). Anything else is a model layer.
const BASE_LAYERS = new Set(["carto", "myOrthoLayer"]);
export const foreignLayers = (layers) =>
  layers.map((l) => l.id).filter((id) => !BASE_LAYERS.has(id) && !id.startsWith("lines-"));
