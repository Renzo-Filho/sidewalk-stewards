import json
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import prepare_city as pc  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fake_scripts"


def test_tile_bounds_of_known_tile():
    w, s, e, n = pc.tile_bounds(0, 0, 1)
    assert (w, e) == (-180.0, 0.0) and n == pytest.approx(85.0511, abs=1e-4) and s == 0.0


def test_extent_and_inside():
    tiles = {(10, 20), (11, 21)}
    w, s, e, n = pc.extent(tiles, z=5)
    assert (w, n) == pc.tile_bounds(10, 20, 5)[::3] and (s, e) == pc.tile_bounds(11, 21, 5)[1:3]
    assert pc.inside(10, 20, (w, s, e, n), z=5)
    assert not pc.inside(12, 20, (w, s, e, n), z=5)


def test_downsample_places_children_and_fills_missing_with_black():
    red = Image.new("RGB", (256, 256), (255, 0, 0))
    out = np.asarray(pc.downsample({(0, 0): red, (1, 1): red}, 2))
    assert out.shape == (256, 256, 3)
    assert tuple(out[10, 10]) == (255, 0, 0) and tuple(out[200, 200]) == (255, 0, 0)
    assert tuple(out[10, 200]) == (0, 0, 0) and tuple(out[200, 10]) == (0, 0, 0)


def test_find_tiles_reads_both_layouts(tmp_path):
    (tmp_path / "a" / "5").mkdir(parents=True)
    (tmp_path / "a" / "5" / "7.png").write_bytes(b"")
    (tmp_path / "a" / "8_9.jpg").write_bytes(b"")
    (tmp_path / "a" / "SHA256SUMS").write_bytes(b"")
    assert set(pc.find_tiles(tmp_path / "a")) == {(5, 7), (8, 9)}


def test_refuses_a_box_that_overlaps_an_excluded_area(tmp_path):
    pytest.importorskip("shapely")
    f = tmp_path / "areas.geojson"
    f.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "test A"},
         "geometry": {"type": "Polygon", "coordinates": [[[1, 0], [2, 0], [2, 1], [1, 1], [1, 0]]]}}]}))
    areas = pc.excluded_areas([f])
    pc.refuse_if_excluded((0, 0, 1, 1), areas)          # touching the edge is allowed
    with pytest.raises(SystemExit, match="test A"):
        pc.refuse_if_excluded((0, 0, 1.5, 1), areas)


def synthetic_city(root):
    """A 4 x 4 block of zoom-19 tiles with Tile2Net-like outputs: two sidewalks, a road, a network, probabilities."""
    x0, y0 = 134472, 194840
    for dx in range(4):
        (root / "photos" / str(x0 + dx)).mkdir(parents=True)
        for dy in range(4):
            Image.new("RGB", (256, 256), (40 * dx, 40 * dy, 90)).save(root / "photos" / str(x0 + dx) / f"{y0 + dy}.png")
    w, s, e, n = pc.extent({(x0, y0), (x0 + 3, y0 + 3)})
    lon = lambda f: w + f * (e - w)
    lat = lambda f: n - f * (n - s)
    rect = lambda a, b, c, d: [[[lon(a), lat(b)], [lon(c), lat(b)], [lon(c), lat(d)], [lon(a), lat(d)], [lon(a), lat(b)]]]
    feats = [("sidewalk", rect(0.1, 0.1, 0.9, 0.15)), ("sidewalk", rect(0.1, 0.6, 0.15, 0.9)),
             ("road", rect(0.2, 0.2, 0.8, 0.4))]
    (root / "polygons.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"f_type": t}, "geometry": {"type": "Polygon", "coordinates": c}}
        for t, c in feats]}))
    (root / "network.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"f_type": "sidewalk"},
         "geometry": {"type": "LineString", "coordinates": [[lon(0.1), lat(0.12)], [lon(1.5), lat(0.12)]]}}]}))
    (root / "probs").mkdir()
    probs = np.zeros((4, 1024, 1024), np.uint8)
    probs[3] = 255
    probs[3, :256, :256] = 100       # the north-west tile is uncertain everywhere
    np.savez_compressed(root / "probs" / "0_0_0.npz", probs=probs)
    (root / "probs" / "index.csv").write_text(
        "image,xtile,ytile,zoom,tile_step,top,left,bottom,right,height,width\n"
        f"0_0_0,{x0},{y0},19,4,{n},{w},{s},{e},1024,1024\n")
    return x0, y0, (w, s, e, n)


def test_prepares_a_city_end_to_end(tmp_path):
    for name in ("geopandas", "rasterio", "shapely"):
        pytest.importorskip(name)
    x0, y0, (w, s, e, n) = synthetic_city(tmp_path)
    out = tmp_path / "data"
    pc.main(city_args(tmp_path, out, "Testville"))
    city = json.loads((out / "city.json").read_text())
    assert city["name"] == "Testville" and city["epsg_utm"] == 32616 and city["zoom"] == 16
    assert city["bbox"] == [round(v, 6) for v in (w, s, e, n)]
    assert len(list((out / "tiles").glob("*.jpg"))) == 16
    assert {p.name for p in (out / "masks_confidence").iterdir()} == {f"{x0 + i}_{y0 + j}.png" for i in range(4) for j in range(4)}
    for z, count in ((19, 16), (18, 4), (17, 1), (16, 1)):
        assert len(list((out / "map_tiles" / str(z)).rglob("*.jpg"))) == count
    assert np.asarray(Image.open(out / "masks_confidence" / f"{x0}_{y0}.png")).max() == 100
    t2n = np.asarray(Image.open(out / "masks_tile2net_polygons" / f"{x0 + 1}_{y0}.png"))
    assert set(np.unique(t2n)) == {0, 255}               # the first sidewalk crosses this tile
    road_only = np.asarray(Image.open(out / "masks_tile2net_polygons" / f"{x0 + 1}_{y0 + 1}.png"))
    assert road_only.max() == 0                          # roads are not in the sidewalk mask
    z18 = json.loads((out / "meta" / "meta_z18_2x2.json").read_text())
    z16 = json.loads((out / "meta" / "meta_z16_8x8.json").read_text())
    assert len(z18) == 4 and len(z16) == 1
    nw = next(r for r in z18 if r["tile_id"] == f"{x0 // 2}_{y0 // 2}")
    assert nw["n_uncertain"] == 256 * 256 / 4 and nw["paved_plaza_surface_area"] is None
    assert z16[0]["n_uncertain"] == 256 * 256 / 16
    net = json.loads((out / "network.geojson").read_text())["features"]
    assert net[0]["properties"]["f_type"] == "sidewalk"
    assert max(c[0] for c in net[0]["geometry"]["coordinates"]) == pytest.approx(e)   # clipped to the extent
    call = json.loads((out / "polygons.geojson.call.json").read_text())
    assert call["env"] == "32616" and call["argv"][call["argv"].index("--epsg_utm") + 1] == "32616"
    assert "--filter_across_roads" in call["argv"]
    assert (out / "READY").read_text().startswith("Testville ready:")
    assert (out / "models").is_dir() and (out / "backups").is_dir()
    with pytest.raises(SystemExit, match="not empty"):
        pc.main(["--tiles", str(tmp_path / "photos"), "--polygons", "x", "--network", "x", "--probs", "x",
                 "--out", str(out), "--name", "T", "--epsg-utm", "32616"])


def test_refuses_tiles_in_an_excluded_area_before_writing(tmp_path):
    for name in ("geopandas", "rasterio", "shapely"):
        pytest.importorskip(name)
    x0, _, (w, s, e, n) = synthetic_city(tmp_path)
    f = tmp_path / "areas.geojson"
    f.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "buffer"}, "geometry": {"type": "Polygon", "coordinates": [[
            [e - 1e-5, s], [e + 1, s], [e + 1, n], [e - 1e-5, n], [e - 1e-5, s]]]}}]}))
    out = tmp_path / "data"
    with pytest.raises(SystemExit, match="buffer"):
        pc.main(city_args(tmp_path, out, "T") + ["--exclude", str(f)])
    assert not out.exists()
    west_half = [str(w), str(s), str(pc.tile_bounds(x0 + 2, 0)[0]), str(n)]
    pc.main(city_args(tmp_path, out, "T") + ["--exclude", str(f), "--box", *west_half])
    assert len(list((out / "tiles").glob("*.jpg"))) == 8


def city_args(root, out, name):
    return ["--tiles", str(root / "photos"), "--polygons", str(root / "polygons.geojson"),
            "--network", str(root / "network.geojson"), "--probs", str(root / "probs"),
            "--out", str(out), "--name", name, "--epsg-utm", "32616", "--scripts-dir", str(FAKE)]
