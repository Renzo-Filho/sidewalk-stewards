import { useEffect, useLayoutEffect, useRef } from "react";
import { whenMapLoaded } from "../utils/mapLoad";
import {
  KINDS, MARK_COLOR, points, addPiece, addMark, moveVertex, insertVertex, deleteFeature,
} from "../utils/linesModel";

// The County's 2025 photo, live from its image server: each 256 px tile asks for
// its own box in Web Mercator, as trace.html does (docs/lines.md).
const PHOTO_TILES =
  "https://img.cookcountyil.gov/imagery/rest/services/CookOrtho2025/ImageServer/exportImage" +
  "?bbox={bbox-epsg-3857}&bboxSR=3857&imageSR=3857&size=256,256&format=jpgpng&f=image";

// Every source and layer is "lines-...": linesModel.foreignLayers counts on it.
export const PHOTO_LAYER = "lines-photo";
const LOCAL_PHOTO = "myOrthoLayer";   // useMap's photo tiles
const SRC = { photo: "lines-photo", outline: "lines-outline", features: "lines-features", handles: "lines-handles", draft: "lines-draft" };
const is = (key, value) => ["==", ["get", key], value];
const KIND_COLOR = ["match", ["get", "kind"], ...Object.entries(KINDS).flatMap(([k, v]) => [k, v.color]), "#ffffff"];
const SEEN_COLOR = ["match", ["get", "seen"], ...Object.entries(MARK_COLOR).flat(), "#ffffff"];
const LAYERS = [
  { id: PHOTO_LAYER, type: "raster", source: SRC.photo },
  { id: "lines-outline", type: "line", source: SRC.outline,
    paint: { "line-color": "#ffffff", "line-width": 2, "line-dasharray": [3, 2] } },
  { id: "lines-mark-fill", type: "fill", source: SRC.features, filter: is("kind", "mark"),
    paint: { "fill-color": SEEN_COLOR, "fill-opacity": 0.15 } },
  { id: "lines-mark-line", type: "line", source: SRC.features, filter: ["all", is("kind", "mark"), is("unsure", false)],
    paint: { "line-color": SEEN_COLOR, "line-width": 1.5 } },
  { id: "lines-mark-unsure", type: "line", source: SRC.features, filter: ["all", is("kind", "mark"), is("unsure", true)],
    paint: { "line-color": SEEN_COLOR, "line-width": 1.5, "line-dasharray": [2, 2] } },
  { id: "lines-crosswalk-fill", type: "fill", source: SRC.features, filter: is("kind", "crosswalk"),
    paint: { "fill-color": KINDS.crosswalk.color, "fill-opacity": 0.25 } },
  { id: "lines-line", type: "line", source: SRC.features, filter: ["!=", ["get", "kind"], "mark"],
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": KIND_COLOR, "line-width": ["case", ["boolean", ["get", "selected"], false], 5, 3] } },
  { id: "lines-hit", type: "line", source: SRC.features, filter: ["!=", ["get", "kind"], "mark"],
    paint: { "line-width": 14, "line-opacity": 0 } },
  { id: "lines-mid", type: "circle", source: SRC.handles, filter: is("h", "mid"),
    paint: { "circle-radius": 4, "circle-color": "rgba(255,255,255,0.5)", "circle-stroke-width": 1, "circle-stroke-color": "#111" } },
  // A point's colour says where it came from: white start, orange moved, green new.
  { id: "lines-vertex", type: "circle", source: SRC.handles, filter: is("h", "vertex"),
    paint: { "circle-radius": 5, "circle-stroke-width": 1.5, "circle-stroke-color": "#111",
             "circle-color": ["match", ["get", "prov"], "moved", "#f97316", "new", "#22c55e", "#ffffff"] } },
  { id: "lines-draft-fill", type: "fill", source: SRC.draft, filter: ["==", ["geometry-type"], "Polygon"],
    paint: { "fill-color": "#ffffff", "fill-opacity": 0.15 } },
  { id: "lines-draft-line", type: "line", source: SRC.draft, filter: ["!=", ["geometry-type"], "Point"],
    paint: { "line-color": "#ffffff", "line-width": 2, "line-dasharray": [2, 2] } },
  { id: "lines-draft-point", type: "circle", source: SRC.draft, filter: ["==", ["geometry-type"], "Point"],
    paint: { "circle-radius": 4, "circle-color": "#ffffff", "circle-stroke-width": 1, "circle-stroke-color": "#111" } },
];
const HIT_LAYERS = ["lines-hit", "lines-crosswalk-fill", "lines-mark-fill"];
const HANDLE_LAYERS = ["lines-vertex", "lines-mid"];
const CLOSE_PX = 12;   // a click this close to a crosswalk's first corner closes it
const BOX_PX = 8;      // a mark smaller than this (its diagonal) is taken as a slip

const fc = (features) => ({ type: "FeatureCollection", features });
const point = (coordinates, properties = {}) => ({ type: "Feature", geometry: { type: "Point", coordinates }, properties });

function featuresFC(features, selectedId) {
  return fc(features.map((f) => ({
    type: "Feature",
    geometry: f.geometry,
    properties: { id: f.id, kind: f.kind, seen: f.seen ?? "", unsure: !!f.unsure, selected: f.id === selectedId },
  })));
}

function handlesFC(feature) {
  if (!feature || feature.kind === "mark") return fc([]);
  const pts = points(feature);
  const closed = feature.geometry.type === "Polygon";
  const out = pts.map((p, i) => point(p, { h: "vertex", id: feature.id, i, prov: feature.prov?.[i] ?? "new" }));
  for (let i = 0; i < pts.length - (closed ? 0 : 1); i++) {
    const a = pts[i], b = pts[(i + 1) % pts.length];
    out.push(point([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], { h: "mid", id: feature.id, i }));
  }
  return out.length ? fc(out) : fc([]);
}

function box(a, b) {
  return { type: "Feature", properties: {}, geometry: { type: "Polygon",
    coordinates: [[a, [b[0], a[1]], b, [a[0], b[1]], a]] } };
}

// Lines mode's map: the County photo, the task outline, the task's pieces, and the
// pointer for the open tool. A tool is a kind (draw), "mark", "edit" or "delete";
// it is null while drawing is blocked. Every change goes through onEdit(fn), with
// fn(features) -> features from linesModel, so the caller keeps one undo stack.
export function useLinesMap(mapRef, { outline, features, selectedId, tool, options, onEdit, onSelect, onMenu, onError, onPhotoError }) {
  const addedRef = useRef(false);
  const latest = useRef({});
  useLayoutEffect(() => {
    latest.current = { outline, features, selectedId, tool, options, onEdit, onSelect, onMenu, onError, onPhotoError };
  });
  const draftRef = useRef({ pts: [], cursor: null, box: null, drag: null });

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const draft = draftRef.current;

    const setData = (id, data) => map.getSource(id)?.setData(data);
    const showDraft = () => {
      const { pts, cursor, box: b, drag } = draft;
      const out = pts.map((p) => point(p));
      if (pts.length && cursor) {
        out.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: [...pts, cursor] } });
      }
      if (b?.to) out.push(box(b.from, b.to));
      setData(SRC.draft, fc(drag ? [] : out));
    };
    const showFeatures = (features) => {
      const { selectedId } = latest.current;
      setData(SRC.features, featuresFC(features, selectedId));
      setData(SRC.handles, handlesFC(features.find((f) => f.id === selectedId)));
    };
    const edit = (fn, added = false) => {
      try { fn(latest.current.features); } catch (err) { latest.current.onError(err.message); return; }
      latest.current.onEdit(fn, added);
    };
    const finish = () => {
      const { tool, options } = latest.current;
      const pts = draft.pts;
      draft.pts = []; draft.cursor = null;
      showDraft();
      edit((fs) => addPiece(fs, tool, pts, options.note), true);
    };
    const pick = (e, layers) => map.queryRenderedFeatures(e.point, { layers })[0];
    const px = (lngLat) => map.project(lngLat);
    const near = (a, b, d) => { const p = px(a), q = px(b); return Math.hypot(p.x - q.x, p.y - q.y) < d; };
    const lngLat = (e) => [e.lngLat.lng, e.lngLat.lat];

    const h = {
      click(e) {
        const { tool } = latest.current;
        if (!tool || tool === "mark") return;
        if (KINDS[tool]) {
          const here = lngLat(e);
          if (KINDS[tool].shape === "Polygon" && draft.pts.length >= 3 && near(draft.pts[0], here, CLOSE_PX)) finish();
          else { draft.pts.push(here); showDraft(); }
          return;
        }
        if (tool === "edit" && pick(e, HANDLE_LAYERS)) return;
        const hit = pick(e, HIT_LAYERS)?.properties;
        if (tool === "delete") { if (hit) edit((fs) => deleteFeature(fs, hit.id)); return; }
        latest.current.onSelect(hit?.id ?? null);
      },
      dblclick(e) {
        if (!KINDS[latest.current.tool]) return;
        e.preventDefault();
        draft.pts.pop();   // the second click of the double click added a point
        finish();
      },
      mousedown(e) {
        const { tool } = latest.current;
        if (e.originalEvent.button !== 0) return;
        if (tool === "mark") { draft.box = { from: lngLat(e), to: null }; return; }
        if (tool !== "edit") return;
        const handle = pick(e, HANDLE_LAYERS);
        if (!handle) return;
        e.preventDefault();
        map.dragPan.disable();
        draft.drag = { ...handle.properties, at: handle.geometry.coordinates, start: e.point };
      },
      mousemove(e) {
        const here = lngLat(e);
        if (draft.box) { draft.box.to = here; showDraft(); return; }
        if (draft.drag) {
          const { features } = latest.current;
          const { h: kind, id, i } = draft.drag;
          showFeatures(kind === "vertex" ? moveVertex(features, id, i, here) : insertVertex(features, id, i, here));
          return;
        }
        if (draft.pts.length) { draft.cursor = here; showDraft(); }
      },
      mouseup(e) {
        if (draft.box) {
          const { from, to } = draft.box;
          draft.box = null;
          showDraft();
          if (!to || near(from, to, BOX_PX)) return;
          const { seen, unsure, note } = latest.current.options;
          edit((fs) => addMark(fs, [from, to], seen, unsure, note), true);
          return;
        }
        const drag = draft.drag;
        if (!drag) return;
        draft.drag = null;
        map.dragPan.enable();
        const moved = Math.hypot(e.point.x - drag.start.x, e.point.y - drag.start.y) > 2;
        const { h: kind, id, i } = drag;
        if (kind === "vertex" && moved) edit((fs) => moveVertex(fs, id, i, lngLat(e)));
        else if (kind === "mid") {
          const at = moved ? lngLat(e) : drag.at;   // a click on a middle point adds it where it is
          edit((fs) => insertVertex(fs, id, i, at));
        } else showFeatures(latest.current.features);
      },
      contextmenu(e) {
        if (latest.current.tool !== "edit") return;
        const handle = pick(e, ["lines-vertex"])?.properties;
        if (!handle) return;
        e.preventDefault();
        latest.current.onMenu({ id: handle.id, i: handle.i, x: e.point.x, y: e.point.y });
      },
      keydown(e) {
        if (!draft.pts.length || ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
        if (e.key === "Enter") finish();
        else if (e.key === "Backspace") { e.preventDefault(); draft.pts.pop(); showDraft(); }
      },
    };
    // The photo comes from the County's server: say so when it does not answer.
    h.error = (e) => {
      if (e.sourceId === SRC.photo) latest.current.onPhotoError();
    };
    const events = ["click", "dblclick", "mousedown", "mousemove", "mouseup", "contextmenu", "error"];

    let cancelled = false;
    const setup = () => {
      if (cancelled || addedRef.current) return;
      map.addSource(SRC.photo, { type: "raster", tiles: [PHOTO_TILES], tileSize: 256, maxzoom: 21,
                                 attribution: "Cook County 2025 orthophoto" });
      for (const id of [SRC.outline, SRC.features, SRC.handles, SRC.draft]) map.addSource(id, { type: "geojson", data: fc([]) });
      for (const layer of LAYERS) map.addLayer(layer);
      // Lines are drawn in the County photo's frame (docs/lines.md), so the local
      // photo tiles, which may sit in another, are hidden while lines mode is open.
      if (map.getLayer(LOCAL_PHOTO)) map.setLayoutProperty(LOCAL_PHOTO, "visibility", "none");
      addedRef.current = true;
      setData(SRC.outline, latest.current.outline ?? fc([]));
      showFeatures(latest.current.features);
      for (const name of events) map.on(name, h[name]);
      document.addEventListener("keydown", h.keydown);
    };
    whenMapLoaded(map, setup);

    return () => {
      cancelled = true;
      map.off("load", setup);
      for (const name of events) map.off(name, h[name]);
      document.removeEventListener("keydown", h.keydown);
      Object.assign(draft, { pts: [], cursor: null, box: null, drag: null });
      try {
        map.dragPan.enable();
        map.doubleClickZoom.enable();
        map.getCanvas().style.cursor = "";
        for (const { id } of [...LAYERS].reverse()) if (map.getLayer(id)) map.removeLayer(id);
        for (const id of Object.values(SRC)) if (map.getSource(id)) map.removeSource(id);
        if (map.getLayer(LOCAL_PHOTO)) map.setLayoutProperty(LOCAL_PHOTO, "visibility", "visible");
      } catch { /* map may be gone */ }
      addedRef.current = false;
    };
  }, [mapRef]);

  // The pieces, the selection and the outline.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !addedRef.current) return;
    map.getSource(SRC.features)?.setData(featuresFC(features, selectedId));
    map.getSource(SRC.handles)?.setData(handlesFC(features.find((f) => f.id === selectedId)));
    map.getSource(SRC.outline)?.setData(outline ?? fc([]));
  }, [mapRef, features, selectedId, outline]);

  // A new tool drops the unfinished drawing and sets the pointer.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    Object.assign(draftRef.current, { pts: [], cursor: null, box: null });
    map.getSource(SRC.draft)?.setData(fc([]));
    const drawing = !!KINDS[tool] || tool === "mark";
    if (tool === "mark") map.dragPan.disable(); else map.dragPan.enable();
    if (drawing) map.doubleClickZoom.disable(); else map.doubleClickZoom.enable();
    map.getCanvas().style.cursor = drawing ? "crosshair" : "";
  }, [mapRef, tool]);
}
