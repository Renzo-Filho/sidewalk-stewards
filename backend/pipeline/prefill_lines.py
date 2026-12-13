"""Write lines mode's tasks (tasks.geojson) and starting lines (lines_prefill.geojson) into a prepared data folder.

    python backend/pipeline/prefill_lines.py --data data/mycity --tasks tasks.geojson --roads osm.json \\
        [--polygons TILE2NET_POLYGONS] [--drop-outside]

The starting lines come from Tile2Net's polygons (docs/lines.md, "Data folder"); the rules are in
backend/pipeline/README.md ("Starting lines for lines mode").
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import LineString, Polygon, box, mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_city import tile_bounds  # noqa: E402

FACING_DEG = 45.0    # a boundary segment faces the street when its outward normal is this close to the centre line
PARKWAY_M = 1.0      # a street-facing edge farther than this from every road polygon is a parkway edge
MIN_M = 2.0          # shorter pieces are dropped
SIMPLIFY_M = 0.2
STEP_M = 1.0         # the boundary is judged every metre
SEAM_M = 0.05        # closes the zoom-18 tile seams of polygons.geojson
STREETS = {"trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
           "trunk_link", "primary_link", "secondary_link", "tertiary_link"}   # OSM highway values of street centre lines
TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


# ── Inputs ────────────────────────────────────────────────────────────────────

def read_tasks(path):
    """The tasks as GeoJSON features with only id, type and street, checked against docs/lines.md."""
    data = json.loads(Path(path).read_text())
    if data.get("type") != "FeatureCollection" or not isinstance(data.get("features"), list):
        raise SystemExit(f"{path}: not a GeoJSON FeatureCollection")
    errors, seen, tasks = [], set(), []
    for i, f in enumerate(data["features"]):
        p, g = f.get("properties") or {}, f.get("geometry") or {}
        tid = p.get("id")
        if not isinstance(tid, str) or not TASK_ID.fullmatch(tid):
            errors.append(f"feature {i}: id must match [A-Za-z0-9_-]{{1,64}}")
        elif tid in seen:
            errors.append(f"feature {i}: id {tid} repeated")
        seen.add(tid)
        if p.get("type") not in ("block", "corner"):
            errors.append(f"feature {i}: type must be block or corner")
        if not isinstance(p.get("street"), str):
            errors.append(f"feature {i}: street must be a string")
        if g.get("type") != "Polygon":
            errors.append(f"feature {i}: geometry must be a Polygon")
        else:
            try:
                poly = shape(g)
                ok = poly.is_valid and not poly.is_empty and np.isfinite(poly.bounds).all()
            except (ValueError, TypeError, IndexError):
                ok = False
            if not ok:
                errors.append(f"feature {i}: invalid polygon")
        tasks.append({"type": "Feature", "properties": {"id": tid, "type": p.get("type"), "street": p.get("street")},
                      "geometry": g})
    if errors:
        raise SystemExit(f"{path}: " + "; ".join(errors))
    if not tasks:
        raise SystemExit(f"{path}: no tasks")
    return tasks


def read_roads(path):
    """Street centre lines (WGS84) from GeoJSON lines or Overpass JSON ways with geometry (`out geom`). Features
    with a `highway` tag are kept only for the street classes in STREETS."""
    data = json.loads(Path(path).read_text())
    lines = []
    if "elements" in data:
        for e in data["elements"]:
            if e.get("type") == "way" and e.get("tags", {}).get("highway") in STREETS:
                if "geometry" not in e:
                    raise SystemExit(f"{path}: Overpass ways need their geometry (query with `out geom`)")
                lines.append(LineString([(p["lon"], p["lat"]) for p in e["geometry"]]))
    else:
        for f in data.get("features", []):
            hw = (f.get("properties") or {}).get("highway")
            if hw is not None and hw not in STREETS:
                continue
            g = shape(f["geometry"])
            lines += [g] if g.geom_type == "LineString" else list(getattr(g, "geoms", []))
    lines = [g for g in lines if g.geom_type == "LineString" and g.length > 0]
    if not lines:
        raise SystemExit(f"{path}: no street centre lines")
    return lines


def read_polygons(data_dir, extra=None):
    """Tile2Net's own polygons by f_type: sidewalks from polygons.geojson (n_suggestion 0; no f_type means
    sidewalk); roads and crosswalks from it too, or from `extra` (Tile2Net's polygon file) when given."""
    out = {"sidewalk": [], "road": [], "crosswalk": []}
    for f in json.loads((Path(data_dir) / "polygons.geojson").read_text())["features"]:
        p = f.get("properties") or {}
        if p.get("n_suggestion", 0) == 0 and f.get("geometry"):
            kind = p.get("f_type", "sidewalk")
            if kind in out and not (extra and kind != "sidewalk"):
                out[kind].append(shape(f["geometry"]))
    if extra:
        import geopandas as gpd
        gdf = gpd.read_parquet(extra) if str(extra).endswith(".parquet") else gpd.read_file(extra)
        gdf = gdf.set_crs(4326) if gdf.crs is None else gdf.to_crs(4326)
        for kind in ("road", "crosswalk"):
            out[kind] += [g for g in gdf.geometry[gdf["f_type"] == kind] if g is not None and not g.is_empty]
    return out


def tile_area(data_dir):
    """The union of the folder's zoom-19 tiles (tiles/<x>_<y>.jpg), WGS84."""
    boxes = []
    for p in (Path(data_dir) / "tiles").glob("*.jpg"):
        x, y = map(int, p.stem.split("_"))
        boxes.append(box(*tile_bounds(x, y)))
    if not boxes:
        raise SystemExit(f"{data_dir}/tiles: no tiles")
    return shapely.unary_union(boxes)


# ── Rules ─────────────────────────────────────────────────────────────────────

def project(geoms, epsg_from, epsg_to):
    tr = Transformer.from_crs(epsg_from, epsg_to, always_xy=True)
    return [shapely.transform(g, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1]))) for g in geoms]


def polygons_of(geoms):
    for g in geoms:
        yield from (g.geoms if g.geom_type == "MultiPolygon" else [g] if g.geom_type == "Polygon" else [])


def classify(rings_xy, centre_lines, roads):
    """One label per boundary segment ('curb', 'back', 'parkway' or None) for each ring (closed coordinate arrays,
    the polygon on the left of each segment, so the right-hand normal points out of it)."""
    tree, cos = shapely.STRtree(centre_lines), np.cos(np.radians(FACING_DEG))
    road = shapely.unary_union(roads) if roads else None
    labels = []
    for xy in rings_xy:
        a, b = xy[:-1], xy[1:]
        t = b - a
        normal = np.column_stack([t[:, 1], -t[:, 0]]) / np.hypot(t[:, 0], t[:, 1])[:, None]
        mid = shapely.points((a + b) / 2)
        src, hit = tree.query_nearest(mid, return_distance=False)
        first = np.unique(src, return_index=True)[1]          # one centre line per segment when tied
        line = np.asarray(centre_lines, dtype=object)[hit[first]]
        near = shapely.get_coordinates(shapely.line_interpolate_point(line, shapely.line_locate_point(line, mid)))
        d = near - (a + b) / 2
        d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
        c = (normal * d).sum(axis=1)
        far = shapely.distance(mid, road) > PARKWAY_M if road is not None else np.ones(len(c), bool)
        lab = np.where(c >= cos, np.where(far, "parkway", "curb"), np.where(c <= -cos, "back", ""))
        labels.append([x or None for x in lab])
    return labels


def runs(xy, labels):
    """Consecutive segments with the same label joined into (label, LineString), the ring's wrap-around included."""
    n = len(labels)
    starts = [i for i in range(n) if labels[i] != labels[i - 1]]
    if not starts:
        return [(labels[0], LineString(xy))] if labels[0] else []
    out = []
    for k, s in enumerate(starts):
        e = starts[(k + 1) % len(starts)]
        idx = list(range(s, e + 1)) if e > s else list(range(s, n)) + list(range(0, e + 1))
        if labels[s]:
            out.append((labels[s], LineString(xy[idx])))
    return out


def edge_lines(sidewalks, centre_lines, roads):
    """(kind, LineString) for the edges of the sidewalk polygons (all in metres)."""
    merged = shapely.unary_union([g.buffer(SEAM_M, join_style="mitre") for g in sidewalks]).buffer(
        -SEAM_M, join_style="mitre")
    rings = []
    for p in polygons_of([merged]):
        p = shapely.geometry.polygon.orient(p, 1.0)       # exterior counter-clockwise, holes clockwise
        for r in [p.exterior, *p.interiors]:
            xy = shapely.get_coordinates(shapely.segmentize(r, STEP_M))
            if len(xy) >= 4:
                rings.append(xy)
    return [run for xy, lab in zip(rings, classify(rings, centre_lines, roads)) for run in runs(xy, lab)]


def regions(outlines):
    """Each task's own area: its outline less the outlines listed before it, so a piece goes to one task only."""
    out, taken = [], Polygon()
    for o in outlines:
        out.append(o.difference(taken))
        taken = taken.union(o)
    return out


def pieces(lines, crosswalks, outlines):
    """(task index, kind, geometry) of the starting pieces, clipped to the tasks, simplified and filtered."""
    out = []
    lines_tree = shapely.STRtree([g for _, g in lines]) if lines else None
    cw_tree = shapely.STRtree(crosswalks) if crosswalks else None
    for ti, region in enumerate(regions(outlines)):
        if region.is_empty:
            continue
        for i in (lines_tree.query(region, predicate="intersects") if lines_tree else []):
            kind, g = lines[i]
            cut = shapely.line_merge(g.intersection(region)) if not region.contains(g) else g
            for part in getattr(cut, "geoms", [cut]):
                if part.geom_type == "LineString":
                    part = part.simplify(SIMPLIFY_M)
                    if part.length >= MIN_M:
                        out.append((ti, kind, part))
        for i in (cw_tree.query(region, predicate="intersects") if cw_tree else []):
            for part in polygons_of([crosswalks[i].intersection(region)]):
                part = Polygon(part.exterior).simplify(SIMPLIFY_M)
                if part.is_valid and part.geom_type == "Polygon" and part.length / 2 >= MIN_M:
                    out.append((ti, "crosswalk", part))
    return out


# ── Main ──────────────────────────────────────────────────────────────────────

def rounded(geom):
    return json.loads(json.dumps(mapping(shapely.set_precision(geom, 1e-7))))


def prefill(args):
    t0 = time.time()
    data = Path(args.data)
    if (data / "campaign.json").exists():
        # The sealed campaign names planted pieces by id: new pieces would point it at the wrong lines.
        raise SystemExit(f"{data}: the lines campaign is already sealed (campaign.json); prefill a fresh folder")
    city = json.loads((data / "city.json").read_text())
    utm = f"EPSG:{city['epsg_utm']}"
    tasks = read_tasks(args.tasks)
    area = tile_area(data)
    outside = [t["properties"]["id"] for t in tasks if not area.contains(shape(t["geometry"]))]
    if outside and not args.drop_outside:
        raise SystemExit(f"{len(outside)} tasks are not inside the folder's tiles (use --drop-outside to drop them): "
                         + ", ".join(outside))
    tasks = [t for t in tasks if t["properties"]["id"] not in set(outside)]
    if not tasks:
        raise SystemExit("no task left inside the folder's tiles")

    polys = read_polygons(data, args.polygons)
    to_utm = lambda gs: project(gs, "EPSG:4326", utm)   # noqa: E731
    outlines = to_utm([shape(t["geometry"]) for t in tasks])
    lines = edge_lines(to_utm(polys["sidewalk"]), to_utm(read_roads(args.roads)), to_utm(polys["road"]))
    found = pieces(lines, list(polygons_of(to_utm(polys["crosswalk"]))), outlines)

    back = project([g for _, _, g in found], utm, "EPSG:4326")
    feats = [{"type": "Feature", "properties": {"task": tasks[ti]["properties"]["id"], "kind": kind, "piece": f"p{n + 1}"},
              "geometry": rounded(g)} for n, ((ti, kind, _), g) in enumerate(zip(found, back))]
    (data / "tasks.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": tasks}) + "\n")
    (data / "lines_prefill.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}) + "\n")

    summary = {"tasks": len(tasks), "dropped_outside": len(outside), "pieces": len(feats),
               "tasks_without_lines": len(tasks) - len({ti for ti, _, _ in found}), "seconds": round(time.time() - t0, 1)}
    for kind in ("curb", "back", "parkway", "crosswalk"):
        geoms = [g for _, k, g in found if k == kind]
        size = ("area_m2", sum(g.area for g in geoms)) if kind == "crosswalk" else ("length_m", sum(g.length for g in geoms))
        summary[kind] = {"pieces": len(geoms), size[0]: round(size[1], 1)}
    print(json.dumps(summary))
    if outside:
        print("dropped (outside the tiles): " + ", ".join(outside))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True, help="a prepared data folder (city.json, polygons.geojson, tiles/)")
    ap.add_argument("--tasks", required=True, help="GeoJSON polygons with id, type (block|corner) and street")
    ap.add_argument("--roads", required=True, help="OpenStreetMap street centre lines: GeoJSON or Overpass JSON")
    ap.add_argument("--polygons", help="Tile2Net's polygons (GeoJSON or GeoParquet, with f_type), for the road and "
                                       "crosswalk polygons when polygons.geojson has only sidewalks")
    ap.add_argument("--drop-outside", action="store_true", help="drop tasks not inside the tiles instead of stopping")
    return prefill(ap.parse_args(argv))


if __name__ == "__main__":
    main()
