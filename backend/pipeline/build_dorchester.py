"""Build the Dorchester (Boston) sample data folder from the release asset stewards_files.zip and samples/dorchester/.

    python backend/pipeline/build_dorchester.py stewards_files.zip data/dorchester

See "The Dorchester sample" in backend/pipeline/README.md.
"""
import argparse
import json
import shutil
import sys
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_city import DISPLAY_ZOOMS, Z, downsample, extent  # noqa: E402

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "dorchester"
MODEL = "suggestion_model_00000000T000000Z_placeholder.pt"
CITY = {"name": "Dorchester, Boston", "center": [-71.06, 42.3], "zoom": 13, "epsg_utm": 32619}
# Member of the zip (folder or file) -> path in the data folder. Everything else in the zip is not used.
COPIES = {
    "stewards_files/map_tiles/tiles/": "map_tiles/",
    "stewards_files/boston/tiles/": "tiles/",
    "stewards_files/boston/masks_tile2net_polygons/": "masks_tile2net_polygons/",
    "stewards_files/boston/masks_confidence/": "masks_confidence/",  # the grey masks, not *_prob_mask.png
    "stewards_files/boston/outputs/suggestion_model.pt": "models/" + MODEL,
}


def target(name):
    """The data-folder path of a zip member, or None if the member is not used."""
    if name.endswith("/") or name.endswith("_prob_mask.png"):
        return None
    for src, dst in COPIES.items():
        if name == src or (src.endswith("/") and name.startswith(src)):
            rel = PurePosixPath(dst + name[len(src):])
            if rel.is_absolute() or ".." in rel.parts:
                raise SystemExit(f"refusing zip member outside the data folder: {name}")
            return rel
    return None


def build(zip_path, out, sample=SAMPLE):
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} exists and is not empty; give a new folder")
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            rel = target(info.filename)
            if rel:
                (out / rel).parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(out / rel, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    for name in ("polygons.geojson", "network.geojson", "meta/meta_z16_8x8.json", "meta/meta_z18_2x2.json"):
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(sample) / name, out / name)
    (out / "backups").mkdir(exist_ok=True)

    # The asset lacks the parents of tiles with a missing child; make them as prepare_city does.
    z19 = out / "map_tiles" / str(Z)
    tiles = {(int(p.parent.name), int(p.stem)) for p in z19.glob("*/*.jpg")}
    added = {}
    for z in DISPLAY_ZOOMS:
        k = 2 ** (Z - z)
        added[z] = 0
        for px, py in sorted({(x // k, y // k) for x, y in tiles}):
            dst = out / "map_tiles" / str(z) / str(px) / f"{py}.jpg"
            if dst.exists():
                continue
            kids = {(x - px * k, y - py * k): Image.open(z19 / str(x) / f"{y}.jpg")
                    for x in range(px * k, px * k + k) for y in range(py * k, py * k + k) if (x, y) in tiles}
            dst.parent.mkdir(parents=True, exist_ok=True)
            downsample(kids, k).save(dst, quality=90)
            added[z] += 1

    city = dict(CITY, bbox=[round(v, 6) for v in extent(tiles)])
    (out / "city.json").write_text(json.dumps(city, indent=2) + "\n")
    counts = {f"map_tiles z{z}": sum(1 for _ in (out / "map_tiles" / str(z)).glob("*/*.jpg")) for z in (16, 17, 18, 19)}
    counts.update({d: sum(1 for _ in (out / d).iterdir())
                   for d in ("tiles", "masks_tile2net_polygons", "masks_confidence", "models", "backups")})
    summary = (f"{CITY['name']} ready: " + ", ".join(f"{k} {v}" for k, v in counts.items())
               + "; parent display tiles added (black where a child is missing): "
               + ", ".join(f"z{z} {n}" for z, n in added.items()))
    (out / "READY").write_text(summary + "\n")
    print(summary)
    return counts, added


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("zip", help="the release asset stewards_files.zip")
    ap.add_argument("out", help="new data folder")
    ap.add_argument("--sample", default=str(SAMPLE), help="folder with polygons.geojson, network.geojson and meta/")
    args = ap.parse_args(argv)
    build(args.zip, args.out, args.sample)


if __name__ == "__main__":
    main()
