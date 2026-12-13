import json
import math
import sys
from pathlib import Path

import pytest

shapely = pytest.importorskip("shapely")
pytest.importorskip("pyproj")
from shapely.geometry import LineString, box, shape  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import prefill_lines as pl  # noqa: E402

# A street along y = 0 (metres), its road polygon from y = -5 to 5.
CENTRE = [LineString([(-100, 0), (100, 0)])]
ROAD = [box(-100, -5, 100, 5)]


def by_kind(lines):
    out = {}
    for kind, g in lines:
        out.setdefault(kind, []).append(g)
    return out


def test_curb_faces_the_street_and_back_is_opposite_across_a_tile_seam():
    halves = [box(-40, 5, 0, 8), box(0, 5, 40, 8)]          # one sidewalk cut at a zoom-18 tile edge
    k = by_kind(pl.edge_lines(halves, CENTRE, ROAD))
    assert set(k) == {"curb", "back"} and len(k["curb"]) == 1 and len(k["back"]) == 1
    curb, back = k["curb"][0], k["back"][0]
    assert curb.length == pytest.approx(80, abs=0.5) and back.length == pytest.approx(80, abs=0.5)
    assert {round(y, 2) for _, y in curb.coords} == {5.0} and {round(y, 2) for _, y in back.coords} == {8.0}


def test_street_on_the_other_side_swaps_curb_and_back():
    k = by_kind(pl.edge_lines([box(-40, -8, 40, -5)], CENTRE, ROAD))
    assert {round(y, 2) for _, y in k["curb"][0].coords} == {-5.0}
    assert {round(y, 2) for _, y in k["back"][0].coords} == {-8.0}


def test_parkway_when_the_road_polygon_is_more_than_a_metre_away():
    k = by_kind(pl.edge_lines([box(-40, -12, 40, -9)], CENTRE, ROAD))   # a 4 m strip between road and paving
    assert set(k) == {"parkway", "back"}
    assert {round(y, 2) for _, y in k["parkway"][0].coords} == {-9.0}
    near = by_kind(pl.edge_lines([box(-40, -9, 40, -5.8)], CENTRE, ROAD))   # 0.8 m away: still the curb
    assert set(near) == {"curb", "back"}


def test_crosswalk_passes_through():
    cw = box(50, -5, 55, 5)
    (ti, kind, g), = pl.pieces([], [cw], [box(0, -15, 60, 15)])
    assert (ti, kind) == (0, "crosswalk") and g.equals(cw)


def test_a_piece_across_two_tasks_is_split_and_overlaps_go_to_the_first():
    line = [("curb", LineString([(-40, 5), (40, 5)]))]
    got = pl.pieces(line, [], [box(-45, -15, 0, 15), box(-5, -15, 60, 15)])   # outlines overlap from -5 to 0
    assert [(ti, kind) for ti, kind, _ in got] == [(0, "curb"), (1, "curb")]
    assert [round(g.length, 3) for _, _, g in got] == [40, 40]


def test_short_pieces_are_dropped_and_lines_simplified():
    zigzag = LineString([(0, 5), (5, 5.1), (10, 5), (11.5, 5)])
    got = pl.pieces([("curb", LineString([(0, 5), (1.5, 5)])), ("back", zigzag)], [], [box(-1, 0, 20, 10)])
    assert [(k, len(g.coords)) for _, k, g in got] == [("back", 2)]


def utm_to_wgs(xy, origin):
    tr = pl.Transformer.from_crs("EPSG:32616", "EPSG:4326", always_xy=True)
    return [list(tr.transform(origin[0] + x, origin[1] + y)) for x, y in xy]


def ring(b):
    w, s, e, n = b
    return [(w, s), (e, s), (e, n), (w, n), (w, s)]


def make_city(root, tasks):
    """A data folder near Chicago (UTM 16N): tiles around the origin, a sidewalk, a road and a crosswalk."""
    tr = pl.Transformer.from_crs("EPSG:4326", "EPSG:32616", always_xy=True)
    lon, lat = -87.65, 41.88
    origin = tr.transform(lon, lat)
    n = 2 ** 19
    x0, y0 = int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    (root / "tiles").mkdir(parents=True)
    for dx in range(-3, 4):
        for dy in range(-3, 4):
            (root / "tiles" / f"{x0 + dx}_{y0 + dy}.jpg").write_bytes(b"")
    (root / "city.json").write_text(json.dumps({"name": "Testville", "epsg_utm": 32616}))
    poly = lambda b, **p: {"type": "Feature", "properties": p,   # noqa: E731
                           "geometry": {"type": "Polygon", "coordinates": [utm_to_wgs(ring(b), origin)]}}
    (root / "polygons.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        poly((-40, 5, 40, 8), n_suggestion=0, f_type="sidewalk"),
        poly((-40, 20, 40, 23), n_suggestion=1, f_type="sidewalk"),       # a suggestion: never a starting line
        poly((-100, -5, 100, 5), n_suggestion=0, f_type="road"),
        poly((20, -5, 25, 5), n_suggestion=0, f_type="crosswalk")]}))
    (root / "roads.json").write_text(json.dumps({"elements": [
        {"type": "way", "id": 1, "tags": {"highway": "residential"},
         "geometry": [{"lon": p[0], "lat": p[1]} for p in utm_to_wgs([(-100, 0), (100, 0)], origin)]},
        {"type": "way", "id": 2, "tags": {"highway": "footway"},
         "geometry": [{"lon": p[0], "lat": p[1]} for p in utm_to_wgs([(-100, 15), (100, 15)], origin)]}]}))
    (root / "tasks_in.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        poly(b, id=i, type="block", street="main", extra="dropped") for i, b in tasks]}))
    return root


def run(root, *extra):
    return pl.main(["--data", str(root), "--tasks", str(root / "tasks_in.geojson"), "--roads", str(root / "roads.json"),
                    *extra])


def test_writes_both_files_as_the_contract_defines(tmp_path):
    root = make_city(tmp_path, [("west-b1", (-45, -15, 0, 30)), ("east-b1", (0, -15, 60, 30))])
    run(root)
    tasks = json.loads((root / "tasks.geojson").read_text())
    assert [f["properties"] for f in tasks["features"]] == [
        {"id": "west-b1", "type": "block", "street": "main"}, {"id": "east-b1", "type": "block", "street": "main"}]
    feats = json.loads((root / "lines_prefill.geojson").read_text())["features"]
    assert all(set(f["properties"]) == {"task", "kind", "piece"} for f in feats)
    assert len({f["properties"]["piece"] for f in feats}) == len(feats)
    got = sorted((f["properties"]["task"], f["properties"]["kind"], f["geometry"]["type"]) for f in feats)
    assert got == [("east-b1", "back", "LineString"), ("east-b1", "crosswalk", "Polygon"), ("east-b1", "curb", "LineString"),
                   ("west-b1", "back", "LineString"), ("west-b1", "curb", "LineString")]
    for f in feats:
        g = shape(f["geometry"])
        assert -88 < g.bounds[0] < -87 and 41 < g.bounds[1] < 42


def test_refuses_a_folder_whose_campaign_is_sealed(tmp_path):
    root = make_city(tmp_path, [("west-b1", (-45, -15, 0, 30))])
    (root / "campaign.json").write_text("{}")
    with pytest.raises(SystemExit, match="already sealed"):
        run(root)
    assert not (root / "lines_prefill.geojson").exists()


def test_refuses_tasks_outside_the_tiles_unless_asked_to_drop_them(tmp_path):
    root = make_city(tmp_path, [("in-b1", (-45, -15, 0, 30)), ("out-b1", (2000, 0, 2050, 30))])
    with pytest.raises(SystemExit, match="out-b1"):
        run(root)
    assert not (root / "tasks.geojson").exists()
    summary = run(root, "--drop-outside")
    assert summary["dropped_outside"] == 1 and summary["tasks"] == 1


@pytest.mark.parametrize("bad, reason", [
    ({"id": "a b", "type": "block", "street": "s"}, "id must match"),
    ({"id": "a", "type": "street", "street": "s"}, "type must be"),
    ({"id": "a", "type": "block"}, "street must be"),
])
def test_task_validation(tmp_path, bad, reason):
    f = tmp_path / "t.geojson"
    f.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": bad, "geometry": {"type": "Polygon", "coordinates": [ring((0, 0, 1, 1))]}}]}))
    with pytest.raises(SystemExit, match=reason):
        pl.read_tasks(f)
