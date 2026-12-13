"""Prepare a city's data folder (DATA_DIR) from zoom-19 photo tiles and Tile2Net's outputs.

    python backend/pipeline/prepare_city.py \\
        --tiles PHOTO_DIR --polygons POLYGONS --network NETWORK --probs PROBS_DIR \\
        --out data/mycity --name "My City" --epsg-utm 32616 [--box W S E N] [--exclude AREAS.geojson ...]

See backend/pipeline/README.md for the inputs, the outputs and the refusal of excluded areas.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
from math import atan, degrees, pi, sinh
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measures  # noqa: E402

Z = 19
SIZE = 256
DISPLAY_ZOOMS = (18, 17, 16)
SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "stewards_scripts"


# ── Tile maths ────────────────────────────────────────────────────────────────

def tile_bounds(x, y, z=Z):
    """(west, south, east, north) in degrees of slippy tile x, y at zoom z."""
    n = 2.0 ** z
    lon = lambda i: i / n * 360.0 - 180.0
    lat = lambda j: degrees(atan(sinh(pi * (1 - 2 * j / n))))
    return lon(x), lat(y + 1), lon(x + 1), lat(y)


def extent(tiles, z=Z):
    """(west, south, east, north) covering the tiles {(x, y), ...}."""
    xs = [x for x, _ in tiles]
    ys = [y for _, y in tiles]
    w, _, _, n = tile_bounds(min(xs), min(ys), z)
    _, s, e, _ = tile_bounds(max(xs), max(ys), z)
    return w, s, e, n


def inside(x, y, box, z=Z):
    """True if tile x, y lies entirely within box (west, south, east, north)."""
    w, s, e, n = tile_bounds(x, y, z)
    return w >= box[0] and s >= box[1] and e <= box[2] and n <= box[3]


def downsample(children, grid, size=SIZE):
    """One display tile from a grid x grid block of child tiles {(dx, dy): image}; missing children are black."""
    mosaic = Image.new("RGB", (size * grid, size * grid))
    for (dx, dy), im in children.items():
        mosaic.paste(im.convert("RGB").resize((size, size)) if im.size != (size, size) else im.convert("RGB"),
                     (dx * size, dy * size))
    return mosaic.resize((size, size), Image.Resampling.LANCZOS)


# ── The guard on excluded areas ───────────────────────────────────────────────

def excluded_areas(paths):
    """[(name, shapely polygon)] from GeoJSON files of polygons in degrees, each feature named by properties.name."""
    from shapely.geometry import shape
    areas = []
    for path in paths:
        for i, f in enumerate(json.loads(Path(path).read_text())["features"]):
            name = (f.get("properties") or {}).get("name") or f"{Path(path).name} feature {i}"
            areas.append((name, shape(f["geometry"])))
    return areas


def refuse_if_excluded(box, areas):
    """Raise SystemExit if the box (west, south, east, north) overlaps any excluded area."""
    from shapely.geometry import box as make_box
    b = make_box(*box)
    hit = [name for name, poly in areas if b.intersection(poly).area > 0]
    if hit:
        raise SystemExit(f"refused: the tiles' extent {[round(v, 6) for v in box]} overlaps excluded "
                         f"area(s): {', '.join(hit)}. Choose tiles outside them (--box).")


# ── Inputs ────────────────────────────────────────────────────────────────────

def find_tiles(folder):
    """{(x, y): path} of zoom-19 photo tiles named <x>/<y>.<ext> or <x>_<y>.<ext> (jpg, jpeg or png)."""
    out = {}
    for p in Path(folder).rglob("*"):
        if p.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            continue
        parts = p.stem.split("_") if "_" in p.stem else [p.parent.name, p.stem]
        if len(parts) == 2 and all(s.isdigit() for s in parts):
            out[(int(parts[0]), int(parts[1]))] = p
    return out


def confidence_from_probs(folder, wanted):
    """{(x, y): confidence mask} for the wanted tiles, from Tile2Net's probability files: index.csv and one
    <image>.npz (probs: classes x height x width) per stitched image (network/experiments/tile2net_probabilities.py)."""
    folder, out = Path(folder), {}
    with open(folder / "index.csv", newline="") as f:
        for row in csv.DictReader(f):
            x0, y0, step = int(row["xtile"]), int(row["ytile"]), int(row["tile_step"])
            if int(row["zoom"]) != Z:
                raise SystemExit(f"{folder}: image {row['image']} is at zoom {row['zoom']}, expected {Z}")
            todo = [(x, y) for x in range(x0, x0 + step) for y in range(y0, y0 + step) if (x, y) in wanted]
            if not todo:
                continue
            conf = measures.confidence(np.load(folder / f"{row['image']}.npz")["probs"])
            px = conf.shape[0] // step
            for x, y in todo:
                tile = conf[(y - y0) * px:(y - y0 + 1) * px, (x - x0) * px:(x - x0 + 1) * px]
                out[(x, y)] = tile if px == SIZE else np.asarray(Image.fromarray(tile).resize((SIZE, SIZE)))
    return out


def confidence_from_masks(folder, wanted):
    """{(x, y): confidence mask} from ready-made masks <x>_<y>.png."""
    out = {}
    for x, y in wanted:
        p = Path(folder) / f"{x}_{y}.png"
        if p.exists():
            out[(x, y)] = np.asarray(Image.open(p).convert("L"))
    return out


def read_frame(path):
    import geopandas as gpd
    gdf = gpd.read_parquet(path) if str(path).endswith(".parquet") else gpd.read_file(path)
    gdf = gdf.set_crs(4326) if gdf.crs is None else gdf.to_crs(4326)
    return gdf


def clip(gdf, box, kind):
    """The features clipped to the box, keeping only their parts of one kind ("Polygon" or "LineString", single or
    multi), as the scripts' clip_polygons_to_tile does; features left with nothing of that kind are dropped."""
    from shapely.ops import unary_union

    def keep(g):
        if g is None or g.is_empty:
            return None
        if g.geom_type in (kind, "Multi" + kind):
            return g
        parts = [p for p in getattr(g, "geoms", []) if p.geom_type in (kind, "Multi" + kind)]
        return unary_union(parts) if parts else None

    gdf = gdf.copy()
    gdf["geometry"] = [keep(g) for g in gdf.geometry.clip_by_rect(*box)]
    return gdf[gdf.geometry.notna()].reset_index(drop=True)


def rasterize(gdf, x, y):
    """256 x 256 mask (0/255) of the polygons over tile x, y, as the model scripts rasterize (rasterio, valid
    geometries only)."""
    from rasterio import features
    from rasterio.transform import from_bounds
    from shapely.geometry import box as make_box
    w, s, e, n = tile_bounds(x, y)
    hits = gdf.geometry.iloc[gdf.sindex.query(make_box(w, s, e, n))]
    shapes = [(g, 1) for g in hits if g is not None and g.is_valid]
    if not shapes:
        return np.zeros((SIZE, SIZE), np.uint8)
    m = features.rasterize(shapes, out_shape=(SIZE, SIZE), transform=from_bounds(w, s, e, n, SIZE, SIZE), fill=0,
                           dtype=np.uint8)
    return (m > 0).astype(np.uint8) * 255


# ── Main ──────────────────────────────────────────────────────────────────────

def prepare(args):
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} exists and is not empty; give a new folder")

    photos = find_tiles(args.tiles)
    if args.box:
        photos = {t: p for t, p in photos.items() if inside(*t, args.box)}
    if not photos:
        raise SystemExit(f"no zoom-19 photo tiles found in {args.tiles}" + (" inside --box" if args.box else ""))
    box = extent(photos)
    refuse_if_excluded(box, excluded_areas(args.exclude or []))
    conf = (confidence_from_probs(args.probs, photos) if args.probs else confidence_from_masks(args.confidence, photos))
    missing = len(photos) - len(conf)
    tiles = sorted(conf)
    if not tiles:
        raise SystemExit("no photo tile has Tile2Net probabilities")
    box = extent(tiles)
    print(f"{len(tiles)} tiles ({missing} photo tiles without probabilities skipped), extent {box}")

    for d in ("tiles", "masks_tile2net_polygons", "masks_confidence", "meta", "models", "backups"):
        (out / d).mkdir(parents=True, exist_ok=True)

    # Model and display tiles
    for x, y in tiles:
        src, dst = photos[(x, y)], out / "tiles" / f"{x}_{y}.jpg"
        if src.suffix.lower() in (".jpg", ".jpeg"):
            dst.write_bytes(src.read_bytes())
        else:
            Image.open(src).convert("RGB").save(dst, quality=95)
        (out / "map_tiles" / str(Z) / str(x)).mkdir(parents=True, exist_ok=True)
        os.link(dst, out / "map_tiles" / str(Z) / str(x) / f"{y}.jpg")
        Image.fromarray(conf[(x, y)]).save(out / "masks_confidence" / f"{x}_{y}.png")
    for z in DISPLAY_ZOOMS:
        k = 2 ** (Z - z)
        for px, py in sorted({(x // k, y // k) for x, y in tiles}):
            kids = {(x - px * k, y - py * k): Image.open(out / "tiles" / f"{x}_{y}.jpg")
                    for x in range(px * k, px * k + k) for y in range(py * k, py * k + k) if (x, y) in conf}
            (out / "map_tiles" / str(z) / str(px)).mkdir(parents=True, exist_ok=True)
            downsample(kids, k).save(out / "map_tiles" / str(z) / str(px) / f"{py}.jpg", quality=90)

    # Tile2Net's polygons (masks, suggestions) and network
    polygons = clip(read_frame(args.polygons), box, "Polygon")
    sidewalks = polygons[polygons["f_type"] == "sidewalk"] if "f_type" in polygons else polygons
    for x, y in tiles:
        Image.fromarray(rasterize(sidewalks, x, y)).save(out / "masks_tile2net_polygons" / f"{x}_{y}.png")
    network = read_frame(args.network)
    if "f_type" not in network:
        raise SystemExit(f"{args.network}: the network has no f_type column")
    network = clip(network, box, "LineString")
    (out / "network.geojson").write_text(network[["f_type", "geometry"]].to_json(drop_id=True))
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "polygons.geojson"
        src.write_text(polygons.to_json(drop_id=True))
        cmd = [sys.executable, str(Path(args.scripts_dir) / "generate_suggestions.py"), "--input", str(src),
               "--tiles_dir", str(out / "tiles"), "--output", str(out / "polygons.geojson"),
               "--epsg_utm", str(args.epsg_utm)]
        if "f_type" in polygons and (polygons["f_type"] == "road").any():
            cmd.append("--filter_across_roads")   # the road-overlap rule of the paper (section V-D)
        subprocess.run(cmd, check=True, cwd=tmp, env={**os.environ, "STEWARDS_EPSG_UTM": str(args.epsg_utm)})

    # Measures and city
    areas = [None] * len(tiles)
    if args.sam3:
        print(f"SAM 3 on {len(tiles)} tiles ...")
        areas = list(measures.sam_areas((Image.open(out / "tiles" / f"{x}_{y}.jpg").convert("RGB") for x, y in tiles),
                                        args.sam3))
    records = [measures.tile_record(f"{t[0]}_{t[1]}", conf[t], a) for t, a in zip(tiles, areas)]
    for name, k in (("meta_z18_2x2", 2), ("meta_z16_8x8", 8)):
        (out / "meta" / f"{name}.json").write_text(json.dumps(measures.aggregate(records, k), indent=1))
    notes = {"n_uncertain": N_UNCERTAIN_NOTE, **{f: SAM_NOTE.format(prompt=measures.prompt(f)) if args.sam3 else
                                                 NO_SAM_NOTE for f in measures.SAM_FIELDS}}
    (out / "meta" / "README.json").write_text(json.dumps(notes, indent=1) + "\n")
    w, s, e, n = (round(v, 6) for v in box)
    city = {"name": args.name, "center": args.center or [round((w + e) / 2, 6), round((s + n) / 2, 6)],
            "zoom": int(args.zoom) if args.zoom.is_integer() else args.zoom, "epsg_utm": args.epsg_utm,
            "bbox": [w, s, e, n]}
    (out / "city.json").write_text(json.dumps(city, indent=2) + "\n")

    counts = {d: sum(1 for p in (out / d).rglob("*") if p.is_file()) for d in
              ("tiles", "masks_tile2net_polygons", "masks_confidence")}
    counts.update({f"map_tiles z{z}": sum(1 for _ in (out / "map_tiles" / str(z)).rglob("*.jpg")) for z in (16, 17, 18, 19)})
    counts["polygons"] = len(json.loads((out / "polygons.geojson").read_text())["features"])
    counts["network edges"] = len(network)
    counts.update({name: len(json.loads((out / "meta" / f"{name}.json").read_text())) for name in
                   ("meta_z18_2x2", "meta_z16_8x8")})
    summary = f"{args.name} ready: " + ", ".join(f"{k} {v}" for k, v in counts.items())
    (out / "READY").write_text(summary + "\n")
    print(summary)
    return counts


N_UNCERTAIN_NOTE = ("pixels of the zoom-19 confidence mask below 128 (Tile2Net's top class probability < 0.502); "
                    "parents: mean over children with imagery. Reproduces the Dorchester sample exactly.")
SAM_NOTE = ("share of the zoom-19 tile covered by SAM 3 masks for the prompt '{prompt}' (thresholds 0.5), "
            "4 decimals; parents: mean over children. Matches the Dorchester sample closely (correlation >= 0.996).")
NO_SAM_NOTE = "null: needs SAM 3 (prepare_city --sam3 MODEL_DIR); not computed for this city"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tiles", required=True, help="zoom-19 photo tiles: <x>/<y>.png|jpg or <x>_<y>.png|jpg")
    ap.add_argument("--polygons", required=True, help="Tile2Net polygons (GeoJSON or GeoParquet, with f_type)")
    ap.add_argument("--network", required=True, help="Tile2Net network (GeoJSON or GeoParquet, with f_type)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--probs", help="Tile2Net probability files (index.csv and <image>.npz)")
    src.add_argument("--confidence", help="ready-made confidence masks <x>_<y>.png")
    ap.add_argument("--out", required=True, help="new data folder")
    ap.add_argument("--name", required=True, help="city name shown by the page")
    ap.add_argument("--epsg-utm", type=int, required=True, help="the city's UTM zone, e.g. 32616")
    ap.add_argument("--center", type=float, nargs=2, metavar=("LON", "LAT"), help="default: the extent's centre")
    ap.add_argument("--zoom", type=float, default=16.0, help="initial map zoom (default 16)")
    ap.add_argument("--box", type=float, nargs=4, metavar=("W", "S", "E", "N"),
                    help="use only the tiles entirely inside this box (degrees)")
    ap.add_argument("--exclude", action="append",
                    help="GeoJSON of polygons the tiles' extent must not overlap (repeatable); the run is refused if it does")
    ap.add_argument("--sam3", metavar="MODEL_DIR",
                    help="SAM 3 weights (transformers format) for the seven *_area measures; without it they are null")
    ap.add_argument("--scripts-dir", default=str(SCRIPTS_DIR), help="folder of generate_suggestions.py")
    prepare(ap.parse_args(argv))


if __name__ == "__main__":
    main()
