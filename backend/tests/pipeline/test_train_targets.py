"""Training targets are rasterized at the model tiles' zoom (19): the page's suggestions carry zoom-18 tile_ids,
whose zoom-19 children are the model tiles. Needs the training script's dependencies; skipped without them."""
import sys
from pathlib import Path

import pytest

for name in ("torch", "cv2", "segmentation_models_pytorch", "geopandas", "rasterio", "tqdm", "matplotlib", "scipy"):
    pytest.importorskip(name)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[2] / "stewards_scripts"
sys.path[:0] = [str(SCRIPTS / "helper_scripts"), str(SCRIPTS)]
import geopandas as gpd  # noqa: E402
import train_from_suggestions as tfs  # noqa: E402
from shapely.geometry import box  # noqa: E402

PARENT = (79310, 97010)                    # a zoom-18 tile in Dorchester
CHILD = (2 * PARENT[0], 2 * PARENT[1])     # its north-west zoom-19 child


def suggestion_on_west_half_of_child():
    w, s, e, n = tfs.get_tile_bounds(*CHILD, 19)
    return gpd.GeoDataFrame({"tile_id": [f"{PARENT[0]}_{PARENT[1]}"], "n_suggestion": [1]},
                            geometry=[box(w, s, (w + e) / 2, n)], crs=4326)


def test_children_of_zoom18_parents_are_the_zoom19_model_tiles(tmp_path):
    for d in ("tiles", "t2n", "conf"):
        (tmp_path / d).mkdir()
    for x in (CHILD[0], CHILD[0] + 1):
        for y in (CHILD[1], CHILD[1] + 1):
            (tmp_path / "tiles" / f"{x}_{y}.jpg").write_bytes(b"")
            (tmp_path / "t2n" / f"{x}_{y}.png").write_bytes(b"")
            (tmp_path / "conf" / f"{x}_{y}.png").write_bytes(b"")
    ids = tfs.find_covered_tile_ids(suggestion_on_west_half_of_child(), tmp_path / "tiles", tmp_path / "t2n",
                                    tmp_path / "conf")
    assert sorted(ids) == sorted(f"{CHILD[0] + dx}_{CHILD[1] + dy}" for dx in (0, 1) for dy in (0, 1))


def test_suggestion_is_rasterized_where_it_lies(tmp_path):
    tid = f"{CHILD[0]}_{CHILD[1]}"
    tfs.rasterize_suggestions_to_gt(suggestion_on_west_half_of_child(), [tid], tmp_path)
    mask = np.asarray(Image.open(tmp_path / f"{tid}.png"))
    assert mask[:, :120].min() == 255 and mask[:, 136:].max() == 0   # west half filled, east half empty
