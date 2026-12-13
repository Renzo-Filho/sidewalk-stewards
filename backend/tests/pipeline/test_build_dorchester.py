import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import build_dorchester as bd  # noqa: E402
import prepare_city as pc  # noqa: E402

X, Y = 158598, 193982  # two zoom-19 tiles (X, Y) and (X + 1, Y): the top half of one zoom-18 parent


def jpeg(colour):
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), colour).save(buf, "JPEG")
    return buf.getvalue()


def make_zip(path):
    red = jpeg((255, 0, 0))
    members = {f"stewards_files/map_tiles/tiles/16/{X // 8}/{Y // 8}.jpg": b"authors-z16",
               "stewards_files/map_tiles/build_pyramid.py": b"",
               "stewards_files/boston/outputs/suggestion_model.pt": b"weights",
               "stewards_files/boston/outputs/corrected_network_global.geojson": b"{}",
               "stewards_files/boston/masks_groundtruth_polygons/a.png": b""}
    for x in (X, X + 1):
        members[f"stewards_files/map_tiles/tiles/19/{x}/{Y}.jpg"] = red
        members[f"stewards_files/boston/tiles/{x}_{Y}.jpg"] = red
        members[f"stewards_files/boston/masks_tile2net_polygons/{x}_{Y}.png"] = b"t2n"
        members[f"stewards_files/boston/masks_confidence/{x}_{Y}.png"] = b"grey"
        members[f"stewards_files/boston/masks_confidence/{x}_{Y}_prob_mask.png"] = b"colour"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("stewards_files/boston/tiles/", b"")
        for name, data in members.items():
            z.writestr(name, data)


def make_sample(path):
    (path / "meta").mkdir(parents=True)
    for name in ("polygons.geojson", "network.geojson", "meta/meta_z16_8x8.json", "meta/meta_z18_2x2.json"):
        (path / name).write_text(name)


def test_builds_the_data_folder(tmp_path):
    make_zip(tmp_path / "stewards_files.zip")
    make_sample(tmp_path / "sample")
    out = tmp_path / "dorchester"
    counts, added = bd.build(tmp_path / "stewards_files.zip", out, tmp_path / "sample")

    files = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert files == sorted([
        "READY", "city.json", "network.geojson", "polygons.geojson", "meta/meta_z16_8x8.json", "meta/meta_z18_2x2.json",
        f"models/{bd.MODEL}", f"map_tiles/16/{X // 8}/{Y // 8}.jpg", f"map_tiles/17/{X // 4}/{Y // 4}.jpg",
        f"map_tiles/18/{X // 2}/{Y // 2}.jpg",
        *[f"map_tiles/19/{x}/{Y}.jpg" for x in (X, X + 1)], *[f"tiles/{x}_{Y}.jpg" for x in (X, X + 1)],
        *[f"masks_tile2net_polygons/{x}_{Y}.png" for x in (X, X + 1)],
        *[f"masks_confidence/{x}_{Y}.png" for x in (X, X + 1)]])
    assert (out / "backups").is_dir() and added == {18: 1, 17: 1, 16: 0}
    assert (out / f"map_tiles/16/{X // 8}/{Y // 8}.jpg").read_bytes() == b"authors-z16"  # the asset's tiles are kept
    assert (out / f"masks_confidence/{X}_{Y}.png").read_bytes() == b"grey"
    assert (out / f"models/{bd.MODEL}").read_bytes() == b"weights"
    assert (out / "meta/meta_z18_2x2.json").read_text() == "meta/meta_z18_2x2.json"

    parent = np.asarray(Image.open(out / f"map_tiles/18/{X // 2}/{Y // 2}.jpg"))
    assert parent[:120].mean(axis=(0, 1))[0] > 240 and parent[136:].max() < 10  # children on top, black below
    city = json.loads((out / "city.json").read_text())
    assert city["bbox"] == [round(v, 6) for v in pc.extent({(X, Y), (X + 1, Y)})]
    assert (city["name"], city["zoom"], city["epsg_utm"]) == ("Dorchester, Boston", 13, 32619)
    assert "map_tiles z19 2" in (out / "READY").read_text()

    with pytest.raises(SystemExit):
        bd.build(tmp_path / "stewards_files.zip", out, tmp_path / "sample")


def test_refuses_members_outside_the_folder():
    with pytest.raises(SystemExit):
        bd.target("stewards_files/boston/tiles/../../../evil.jpg")
    assert bd.target("stewards_files/boston/tiles/1_2.jpg").as_posix() == "tiles/1_2.jpg"
    assert bd.target("stewards_files/boston/masks_confidence/1_2_prob_mask.png") is None
