"""Compare a prepared data folder with a reference one (e.g. the Dorchester sample): measures, masks, display tiles
and suggestions. Prints one table; tiles are compared where both folders have them.

    python backend/pipeline/compare_city.py OURS REFERENCE
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measures  # noqa: E402


def agreement(a, b):
    """(share equal to 1e-9, median and max absolute difference, correlation) of two equal-length sequences.
    The tolerance only absorbs floating-point summation order in the means."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = np.abs(a - b)
    corr = float(np.corrcoef(a, b)[0, 1]) if a.std() and b.std() else float("nan")
    return float((d <= 1e-9).mean()), float(np.median(d)), float(d.max()), corr


def compare_meta(ours, ref):
    rows = []
    for name in ("meta_z18_2x2", "meta_z16_8x8"):
        a = {r["tile_id"]: r for r in json.loads((ours / "meta" / f"{name}.json").read_text())}
        b = {r["tile_id"]: r for r in json.loads((ref / "meta" / f"{name}.json").read_text())}
        common = sorted(set(a) & set(b))
        same_kids = sum(a[t]["children_1x1"] == b[t]["children_1x1"] for t in common)
        rows.append((f"{name}: records", f"ours {len(a)}, reference {len(b)}, common {len(common)}, "
                                         f"same children {same_kids}"))
        for f in measures.FIELDS:
            if any(a[t].get(f) is None for t in common):
                rows.append((f"{name}.{f}", "not computed (null)"))
                continue
            eq, mad, mx, corr = agreement([a[t][f] for t in common], [b[t][f] for t in common])
            rows.append((f"{name}.{f}", f"equal {eq:.4f}, median |diff| {mad:.3g}, max |diff| {mx:.3g}, "
                                        f"correlation {corr:.6f}"))
    return rows


def compare_masks(ours, ref, folder):
    names = sorted({p.name for p in (ours / folder).glob("*.png")} & {p.name for p in (ref / folder).glob("*.png")})
    equal, agree, inter, union = 0, [], 0, 0
    for n in names:
        a = np.asarray(Image.open(ours / folder / n).convert("L"))
        b = np.asarray(Image.open(ref / folder / n).convert("L"))
        equal += np.array_equal(a, b)
        agree.append((a == b).mean())
        inter += int(((a > 127) & (b > 127)).sum())
        union += int(((a > 127) | (b > 127)).sum())
    return [(folder, f"{len(names)} common tiles, identical {equal}, pixel agreement median {np.median(agree):.6f} "
                     f"min {min(agree):.4f}, IoU of mask > 127 over all tiles {inter / max(union, 1):.4f}")]


def compare_display(ours, ref):
    rows = []
    for z in ("16", "17", "18", "19"):
        a = {p.relative_to(ours / "map_tiles") for p in (ours / "map_tiles" / z).rglob("*.jpg")}
        b = {p.relative_to(ref / "map_tiles") for p in (ref / "map_tiles" / z).rglob("*.jpg")}
        diffs = [np.abs(np.asarray(Image.open(ours / "map_tiles" / p), float)
                        - np.asarray(Image.open(ref / "map_tiles" / p), float)).mean() for p in sorted(a & b)]
        rows.append((f"map_tiles z{z}", f"ours {len(a)}, reference {len(b)}, common {len(a & b)}, mean |diff| "
                                       f"per tile (0-255): median {np.median(diffs):.3f}, max {max(diffs):.3f}"))
    return rows


def compare_suggestions(ours, ref):
    def per_tile(folder):
        fc = json.loads((folder / "polygons.geojson").read_text())["features"]
        out = {}
        for f in fc:
            p = f["properties"]
            out.setdefault(p["tile_id"], [0, 0])[p["n_suggestion"] > 0] += 1
        return out
    a, b = per_tile(ours), per_tile(ref)
    common = sorted(set(a) & set(b))
    rows = [("polygons.geojson", f"ours {sum(v[0] for v in a.values())} Tile2Net + {sum(v[1] for v in a.values())} "
                                 f"suggestions in {len(a)} tiles; reference {sum(v[0] for v in b.values())} + "
                                 f"{sum(v[1] for v in b.values())} in {len(b)} tiles")]
    for i, what in ((0, "Tile2Net polygons per tile"), (1, "suggestions per tile")):
        eq, mad, mx, corr = agreement([a[t][i] for t in common], [b[t][i] for t in common])
        rows.append((what, f"equal {eq:.4f}, median |diff| {mad:.3g}, max |diff| {mx:.3g}, correlation {corr:.6f}"))
    return rows


def main(ours, ref):
    ours, ref = Path(ours), Path(ref)
    rows = (compare_meta(ours, ref) + compare_masks(ours, ref, "masks_tile2net_polygons")
            + compare_masks(ours, ref, "masks_confidence") + compare_display(ours, ref) + compare_suggestions(ours, ref))
    width = max(len(k) for k, _ in rows)
    for k, v in rows:
        print(f"{k:<{width}}  {v}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
