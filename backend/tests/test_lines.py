"""Lines mode (docs/lines.md): campaign, versions, validation, submit checks, history, restore and export."""
import copy
import hashlib
import json
import math
import shutil
from pathlib import Path

import pytest
from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon, shape
from shapely.ops import transform

import accounts
import lines
import server
from conftest import USER

EPSG = 32616  # conftest's city.json
TO_LL = Transformer.from_crs(EPSG, 4326, always_xy=True)
TO_UTM = Transformer.from_crs(4326, EPSG, always_xy=True)
N_TASKS = 10


def ll(points):
    return [list(TO_LL.transform(x, y)) for x, y in points]


def utm(geometry: dict):
    return transform(TO_UTM.transform, shape(geometry))


def task_box(i):
    x0, y0 = 448000 + 200 * i, 4636000
    return x0, y0, [(x0, y0), (x0 + 100, y0), (x0 + 100, y0 + 40), (x0, y0 + 40), (x0, y0)]


def write_lines_data(d: Path) -> None:
    tasks, pieces = [], []
    for i in range(N_TASKS):
        x0, y0, box = task_box(i)
        tid = f"t{i}"
        tasks.append({"type": "Feature", "properties": {"id": tid, "type": "block", "street": "Test St"},
                      "geometry": {"type": "Polygon", "coordinates": [ll(box)]}})
        shapes = {
            "curb": ("LineString", ll([(x0, y0 + 5), (x0 + 50, y0 + 5), (x0 + 100, y0 + 5)])),
            "back": ("LineString", ll([(x0, y0 + 35), (x0 + 100, y0 + 35)])),
            "parkway": ("LineString", ll([(x0 + 10, y0 + 20), (x0 + 14, y0 + 20)])),  # 4 m: never shortened
            "crosswalk": ("Polygon", [ll([(x0 + 90, y0 + 5), (x0 + 98, y0 + 5), (x0 + 98, y0 + 35),
                                          (x0 + 90, y0 + 35), (x0 + 90, y0 + 5)])]),
        }
        for kind, (gtype, coords) in shapes.items():
            pieces.append({"type": "Feature", "properties": {"task": tid, "kind": kind, "piece": f"{tid}-{kind}"},
                           "geometry": {"type": gtype, "coordinates": coords}})
    (d / "tasks.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": tasks}))
    (d / "lines_prefill.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": pieces}))


@pytest.fixture
def lines_dir(data_dir):
    write_lines_data(data_dir)
    return data_dir


@pytest.fixture
def lc(lines_dir, make_client):
    """A client on the lines data with every prefilled piece planted and no blind task."""
    return make_client(LINES_BLIND_SHARE="0", LINES_PLANTED_SHARE="1")


OTHER = "helper2"


@pytest.fixture
def other(lc, make_anonymous, auth_dir):
    """A second account on the same data, logged in as OTHER."""
    client = make_anonymous(LINES_BLIND_SHARE="0", LINES_PLANTED_SHARE="1")
    store = accounts.Store(auth_dir)
    store.use_code(store.make_code("invite", None, 1), OTHER, "another long password")
    assert client.post("/api/auth/login", json={"username": OTHER, "password": "another long password"}).status_code == 200
    return client


def private(d: Path, name: str):
    return json.loads((d / "campaign_private" / name).read_text())


def log_rows(d: Path) -> list:
    return [json.loads(line) for line in (d / "lines_log.jsonl").read_text().splitlines()]


def a_line(tid_index=0, kind="curb", dy=5, prov=None):
    x0, y0, _ = task_box(tid_index)
    coords = ll([(x0, y0 + dy), (x0 + 100, y0 + dy)])
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"kind": kind, "prov": prov or ["new", "new"], "note": ""}}


def a_mark(tid_index=0, seen="trees", unsure=False):
    x0, y0, _ = task_box(tid_index)
    ring = ll([(x0 + 20, y0 + 2), (x0 + 30, y0 + 2), (x0 + 30, y0 + 8), (x0 + 20, y0 + 8), (x0 + 20, y0 + 2)])
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": {"kind": "mark", "seen": seen, "unsure": unsure, "note": ""}}


def save(client, tid, features, etag):
    body = {"timing": [{"task": tid, "start": "2026-12-13T12:00:00Z",
                                              "end": "2026-12-13T12:05:00Z"}], "features": features}
    return client.put(f"/api/lines/task/{tid}", json=body, headers={"If-Match": etag})


# ── Campaign ─────────────────────────────────────────────────────────────────

def test_campaign_created_once_sealed_and_deterministic(lines_dir, make_client, tmp_path):
    make_client(LINES_SEED="7")
    c = json.loads((lines_dir / "campaign.json").read_text())
    blind_bytes = (lines_dir / "campaign_private" / "blind.json").read_bytes()
    assert c["blind_sha256"] == hashlib.sha256(blind_bytes).hexdigest()
    assert (c["seed"], c["blind_share"], c["planted_share"]) == (7, 0.2, 0.1)
    assert (c["planted_shift_m"], c["planted_length_m"]) == ([0.5, 1, 2], 3)
    blind = json.loads(blind_bytes)
    assert blind["seed"] == 7 and len(blind["tasks"]) == round(0.2 * N_TASKS) and blind["tasks"] == sorted(blind["tasks"])
    planted = private(lines_dir, "planted.json")
    n_prefilled_pieces = 4 * (N_TASKS - len(blind["tasks"]))
    assert sum(len(v) for v in planted.values()) == round(0.1 * n_prefilled_pieces)
    assert not set(planted) & set(blind["tasks"])

    # Never changed afterwards, whatever the settings say.
    make_client(LINES_SEED="8", LINES_BLIND_SHARE="0.5")
    assert (lines_dir / "campaign_private" / "blind.json").read_bytes() == blind_bytes
    assert json.loads((lines_dir / "campaign.json").read_text()) == c

    # Same seed, same inputs: the same campaign.
    other = tmp_path / "other"
    other.mkdir()
    for name in ("city.json", "tasks.geojson", "lines_prefill.geojson"):
        shutil.copy(lines_dir / name, other / name)
    make_client(DATA_DIR=str(other), LINES_SEED="7")
    for name in ("blind.json", "planted.json"):
        assert (other / "campaign_private" / name).read_bytes() == (lines_dir / "campaign_private" / name).read_bytes()


def test_tampered_blind_list_stops_the_server(lines_dir, make_client):
    make_client()
    (lines_dir / "campaign_private" / "blind.json").write_text('{"seed": 1, "share": 0.2, "tasks": []}')
    with pytest.raises(RuntimeError, match="blind_sha256"):
        make_client()


def test_no_campaign_without_the_starting_lines(lines_dir, make_client):
    (lines_dir / "lines_prefill.geojson").unlink()
    with pytest.raises(RuntimeError, match="lines_prefill.geojson is missing"):
        make_client()
    assert not (lines_dir / "campaign.json").exists()
    make_client(LINES_PLANTED_SHARE="0")   # a campaign without planted errors is still allowed
    assert (lines_dir / "campaign.json").exists()


def test_no_campaign_without_tasks(client, data_dir):
    assert client.get("/api/lines/tasks").status_code == 404
    assert not (data_dir / "campaign.json").exists()


def test_draw_campaign_plants_only_where_it_fits():
    pieces = {f"p{i:03d}": ("t", kind, g) for i, (kind, g) in enumerate(
        [("crosswalk", Polygon([(0, 0), (8, 0), (8, 3), (0, 3)]))] * 100
        + [("curb", LineString([(0, 0), (5, 0)]))] * 100)}
    _, planted = lines.draw_campaign(["t"], pieces, 1, 0, 1)
    for change in planted["t"]:
        kind = pieces[change["piece"]][1]
        assert change["type"] == "shift" if kind == "crosswalk" else change["type"] in ("shift", "lengthen")
    assert {c["type"] for c in planted["t"]} == {"shift", "lengthen"}


# ── The blind list and planted errors are never served ───────────────────────

def test_private_files_never_served(lines_dir, make_client):
    client = make_client()   # default shares: some tasks blind, some pieces planted
    blind = private(lines_dir, "blind.json")["tasks"]
    assert blind and private(lines_dir, "planted.json")
    planted_text = (lines_dir / "campaign_private" / "planted.json").read_text()
    blind_text = (lines_dir / "campaign_private" / "blind.json").read_text()
    # Submit one task (by deleting everything planted) so the export has content.
    tid = next(t for t in (f"t{i}" for i in range(N_TASKS)) if t not in blind)
    r = client.get(f"/api/lines/task/{tid}")
    assert save(client, tid, [a_line(int(tid[1:]))], r.headers["etag"]).status_code == 200
    assert submit(client, tid).status_code == 200

    responses = [client.get("/api/lines/tasks"), client.get("/api/lines/export")]
    responses += [client.get(f"/api/lines/task/t{i}") for i in range(N_TASKS)]
    responses += [client.get(f"/api/lines/task/t{i}/history") for i in range(N_TASKS)]
    for path in ["/api/lines/task/..%2Fcampaign_private%2Fblind", "/api/lines/task/campaign_private",
                 "/api/lines/task/%2e%2e/history", "/api/lines/task/..%2F..%2Fcampaign_private/history",
                 "/api/data/..%2Fcampaign_private%2Fblind.json", "/campaign_private/blind.json",
                 "/api/lines/campaign_private/blind.json", "/api/data/campaign_private",
                 "/api/lines/task/t0%2F..%2F..%2Fcampaign_private%2Fplanted"]:
        r = client.get(path)
        assert r.status_code in (404, 405), path
        responses.append(r)
    for r in responses:
        text = r.text
        assert "campaign_private" not in text
        assert blind_text not in text and planted_text not in text
        assert json.dumps(blind) not in text and '"size_m"' not in text and '"side"' not in text
        for word in ("shorten", "lengthen", '"shift"'):
            assert word not in text
    # The list carries no blind flag: only an opened task says whether it is blind.
    listed = client.get("/api/lines/tasks").json()["tasks"]
    assert set(listed[0]) == {"id", "type", "street", "state", "version", "bbox", "outline"}
    assert sorted(t for t in (f"t{i}" for i in range(N_TASKS)) if client.get(f"/api/lines/task/{t}").json()["blind"]) == blind


# ── Version 0 ────────────────────────────────────────────────────────────────

def test_version0_blind_is_empty(lines_dir, make_client):
    client = make_client(LINES_BLIND_SHARE="1")
    r = client.get("/api/lines/task/t3")
    assert r.status_code == 200 and r.headers["etag"] == '"v0"'
    doc = r.json()
    assert (doc["version"], doc["blind"], doc["features"]) == (0, True, [])
    assert not (lines_dir / "lines").exists()   # version 0 is never written


def test_version0_prefilled_carries_the_planted_changes(lc, lines_dir):
    planted = {c["piece"]: c for c in private(lines_dir, "planted.json")["t1"]}
    assert len(planted) == 4
    start = {f["properties"]["piece"]: utm(f["geometry"])
             for f in json.loads((lines_dir / "lines_prefill.geojson").read_text())["features"]}
    doc = lc.get("/api/lines/task/t1").json()
    assert doc["blind"] is False and len(doc["features"]) == 4
    for f in doc["features"]:
        p = f["properties"]
        assert set(p["prov"]) == {"start"} and len(p["prov"]) == len(lines.vertices(f["geometry"]))
        change, g, s = planted[p["piece"]], utm(f["geometry"]), start[p["piece"]]
        if change["type"] == "shift":
            assert g.centroid.distance(s.centroid) == pytest.approx(change["size_m"], abs=0.01)
            assert g.length == pytest.approx(s.length, abs=0.01)
        else:
            sign = 1 if change["type"] == "lengthen" else -1
            assert g.length == pytest.approx(s.length + sign * 3, abs=0.01)
    # The page does not see which piece was planted: no field says so.
    assert all(set(f["properties"]) == {"kind", "piece", "prov", "note"} for f in doc["features"])


def test_open_logged_the_first_time_only(lc, lines_dir, make_client):
    lc.get("/api/lines/task/t0")
    lc.get("/api/lines/task/t0")
    make_client(LINES_BLIND_SHARE="0", LINES_PLANTED_SHARE="1").get("/api/lines/task/t0")   # after a restart
    rows = [r for r in log_rows(lines_dir) if r["action"] == "open"]
    assert len(rows) == 1
    assert set(rows[0]) == {"time", "labeller", "task", "action", "from_version", "to_version", "checks"}


# ── Save ─────────────────────────────────────────────────────────────────────

def test_save_status_codes_and_versions(lc, lines_dir):
    assert lc.put("/api/lines/task/nope", json={}, headers={"If-Match": '"v0"'}).status_code == 404
    assert lc.put("/api/lines/task/t0", json={"timing": [], "features": []}).status_code == 428
    assert save(lc, "t0", [a_line()], '"stale"').status_code == 412
    big = {"timing": [], "features": [], "pad": "x" * (5 * 1024 * 1024)}
    assert lc.put("/api/lines/task/t0", json=big, headers={"If-Match": '"v0"'}).status_code == 413

    r = save(lc, "t0", [a_line(), a_mark()], '"v0"')
    assert r.status_code == 200 and r.json() == {"version": 1}
    file = lines_dir / "lines" / "t0" / "000001.json"
    assert r.headers["etag"] == f'"{hashlib.sha256(file.read_bytes()).hexdigest()}"'
    doc = json.loads(file.read_text())
    assert (doc["version"], doc["state"], doc["labeller"], doc["blind"]) == (1, "in_progress", USER, False)
    assert len(doc["timing"]) == 1 and len(doc["features"]) == 2
    got = lc.get("/api/lines/task/t0")
    assert got.headers["etag"] == r.headers["etag"] and got.content == file.read_bytes()

    assert save(lc, "t0", [a_line()], '"v0"').status_code == 412
    r2 = save(lc, "t0", [a_line()], r.headers["etag"])
    assert r2.json() == {"version": 2}
    assert save(lc, "t0", [], "W/" + r2.headers["etag"]).status_code == 200   # weak form accepted, as for the network
    rows = [r for r in log_rows(lines_dir) if r["action"] == "save"]
    assert [(r["from_version"], r["to_version"], r["labeller"], r["checks"]) for r in rows] == \
        [(0, 1, USER, None), (1, 2, USER, None), (2, 3, USER, None)]


def bad(feature, **props):
    f = copy.deepcopy(feature)
    f["properties"].update(props)
    return f


@pytest.mark.parametrize("feature, words", [
    (bad(a_line(), kind="kerb"), "kind must be"),
    ({**a_line(), "geometry": a_mark()["geometry"]}, "must be a LineString"),
    (bad(a_mark(), kind="crosswalk", prov=["new"] * 5) | {"geometry": a_line()["geometry"]}, "must be a Polygon"),
    (bad(a_line(), prov=["new"]), "prov must list"),
    (bad(a_line(), prov=["new", "drawn"]), "prov must list"),
    (bad(a_mark(), seen="foggy"), "seen must be"),
    (bad(a_mark(), seen="visible", unsure=False), "needs unsure"),
    (bad(a_mark(), prov=["new"] * 5), "a mark has no prov"),
    (bad(a_line(), seen="trees"), "marks only"),
    (a_line(dy=80), "from the task outline"),
    (a_line(tid_index=3), "from the task outline"),
    ({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[0, 0]]},
      "properties": {"kind": "curb", "prov": ["new"]}}, "coordinates must be"),
    ({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[0, 0], ["a", 1]]},
      "properties": {"kind": "curb", "prov": ["new", "new"]}}, "coordinates must be"),
    ("not a feature", "not a GeoJSON Feature"),
])
def test_save_validation_reasons(lc, lines_dir, feature, words):
    r = save(lc, "t0", [a_line(), feature], '"v0"')
    assert r.status_code == 400
    assert any(words in reason and reason.startswith("feature 1:") for reason in r.json()["reasons"]), r.json()
    assert not (lines_dir / "lines").exists()


def test_the_labeller_is_the_account_not_the_body(lc, lines_dir):
    body = {"labeller": "someone-else", "timing": [], "features": [a_line()]}
    assert lc.put("/api/lines/task/t0", json=body, headers={"If-Match": '"v0"'}).status_code == 200
    assert lc.get("/api/lines/task/t0").json()["labeller"] == USER
    assert {r["labeller"] for r in log_rows(lines_dir) if r["task"] == "t0"} == {USER}   # the save and the open


def test_save_rejects_non_finite_and_bad_bodies(lc):
    nan = json.dumps({"timing": [], "features": [a_line()]}).replace(
        json.dumps(a_line()["geometry"]["coordinates"][0][0]), "NaN", 1)
    assert "NaN" in nan
    r = lc.put("/api/lines/task/t0", content=nan, headers={"If-Match": '"v0"', "Content-Type": "application/json"})
    assert r.status_code == 400 and "coordinates must be" in r.json()["reasons"][0]
    assert lc.put("/api/lines/task/t0", content="not json", headers={"If-Match": '"v0"'}).status_code == 400
    for body in ([], {"timing": [{}], "features": []}, {"timing": [], "features": {}}):
        assert lc.put("/api/lines/task/t0", json=body, headers={"If-Match": '"v0"'}).status_code == 400


# ── Submit ───────────────────────────────────────────────────────────────────

def submit(client, tid):
    return client.post(f"/api/lines/task/{tid}/submit",
                       headers={"If-Match": client.get(f"/api/lines/task/{tid}").headers["etag"]})


def test_submit_refused_while_a_planted_piece_is_unnoticed(lc, lines_dir):
    assert lc.post("/api/lines/task/t2/submit").status_code == 428
    assert lc.post("/api/lines/task/t2/submit", headers={"If-Match": '"stale"'}).status_code == 412
    r = submit(lc, "t2")
    assert r.status_code == 422 and r.json() == {"reasons": [lines.UNCHECKED]}
    assert "t2-" not in r.text   # the reason never names the piece
    row = log_rows(lines_dir)[-1]
    assert (row["action"], row["from_version"], row["to_version"]) == ("submit", 0, None)
    assert len(row["checks"]) == 4 and not any(c["noticed"] for c in row["checks"])

    # Mark one point of every planted piece as moved: noticed.
    doc = lc.get("/api/lines/task/t2").json()
    for f in doc["features"]:
        f["properties"]["prov"][0] = "moved"
    v1 = save(lc, "t2", doc["features"], '"v0"')
    r = submit(lc, "t2")
    assert r.status_code == 200 and r.json() == {"version": 2}
    assert json.loads((lines_dir / "lines" / "t2" / "000002.json").read_text())["state"] == "submitted"
    assert v1.status_code == 200
    assert all(c["noticed"] for c in log_rows(lines_dir)[-1]["checks"])
    # A submitted task can neither be saved nor submitted again.
    etag = lc.get("/api/lines/task/t2").headers["etag"]
    assert save(lc, "t2", [a_line(2)], etag).status_code == 409
    assert submit(lc, "t2").status_code == 409


def test_submit_accepts_deleted_planted_pieces_and_needs_a_line(lc):
    assert save(lc, "t4", [a_mark(4)], '"v0"').status_code == 200
    r = submit(lc, "t4")
    assert r.status_code == 422 and "at least one line" in r.json()["reasons"][0]
    assert save(lc, "t4", [a_line(4)], lc.get("/api/lines/task/t4").headers["etag"]).status_code == 200
    assert submit(lc, "t4").status_code == 200


def test_submit_on_a_task_without_planted_pieces(lines_dir, make_client):
    client = make_client(LINES_BLIND_SHARE="0", LINES_PLANTED_SHARE="0")
    r = submit(client, "t5")   # version 0 as served, nothing planted
    assert r.status_code == 200 and r.json() == {"version": 1}
    assert log_rows(lines_dir)[-1]["checks"] == []


def test_noticed_thresholds():
    line = LineString([(0, 0), (50, 0), (100, 0)])
    shift = {"piece": "p", "type": "shift", "size_m": 1, "side": 1}
    planted = lines.plant(line, shift)
    assert planted.coords[0] == pytest.approx((0, 1))   # left of the direction of travel
    start = ["start"] * 3
    assert not lines.noticed(shift, planted, [(planted, start)])
    assert lines.noticed(shift, planted, [])                                         # deleted
    assert lines.noticed(shift, planted, [(planted, ["start", "moved", "start"])])   # a point moved
    assert lines.noticed(shift, planted, [(translate(planted, 0, -0.3), start)])     # moved 0.3 m on average
    assert not lines.noticed(shift, planted, [(translate(planted, 0, -0.1), start)])
    # A split keeps the piece id on both halves; unmoved halves are not noticed.
    halves = [(LineString(planted.coords[:2]), ["start"] * 2), (LineString(planted.coords[1:]), ["start"] * 2)]
    assert not lines.noticed(shift, planted, halves)

    for end, index in (("end", -1), ("start", 0)):
        change = {"piece": "p", "type": "lengthen", "size_m": 3, "end": end}
        planted = lines.plant(line, change)
        assert planted.length == pytest.approx(103)
        assert not lines.noticed(change, planted, [(planted, start)])
        moved = list(planted.coords)
        moved[index] = (moved[index][0] - 1.5 * (1 if end == "end" else -1), 0)
        assert lines.noticed(change, planted, [(LineString(moved), start)])
        moved[index] = (planted.coords[index][0] - 0.5 * (1 if end == "end" else -1), 0)
        assert not lines.noticed(change, planted, [(LineString(moved), start)])
        cut = {"piece": "p", "type": "shorten", "size_m": 3, "end": end}
        assert lines.plant(line, cut).length == pytest.approx(97)
    crosswalk = Polygon([(0, 0), (8, 0), (8, 30), (0, 30)])
    moved = lines.plant(crosswalk, {"piece": "c", "type": "shift", "size_m": 2, "side": -1})
    assert moved.centroid.distance(crosswalk.centroid) == pytest.approx(2)


def test_submit_accepts_a_shifted_piece_moved_back(lines_dir, make_client):
    """Through the API: move each planted piece back onto its starting line, prov left as start."""
    client = make_client(LINES_BLIND_SHARE="0", LINES_PLANTED_SHARE="1")
    start = {f["properties"]["piece"]: f["geometry"]
             for f in json.loads((lines_dir / "lines_prefill.geojson").read_text())["features"]}
    doc = client.get("/api/lines/task/t6").json()
    for f in doc["features"]:
        f["geometry"] = start[f["properties"]["piece"]]
        f["properties"]["prov"] = ["start"] * len(lines.vertices(f["geometry"]))
    assert save(client, "t6", doc["features"], '"v0"').status_code == 200
    assert submit(client, "t6").status_code == 200


# ── History and restore ──────────────────────────────────────────────────────

def test_history_and_restore(lc, other, lines_dir):
    assert lc.get("/api/lines/task/t7/history").json() == []
    e1 = save(lc, "t7", [a_line(7)], '"v0"').headers["etag"]
    e2 = save(other, "t7", [a_line(7), a_line(7, "back", 35)], e1).headers["etag"]
    assert submit(other, "t7").status_code == 200
    etag = lc.get("/api/lines/task/t7").headers["etag"]
    assert lc.post("/api/lines/task/t7/restore/1").status_code == 428
    assert lc.post("/api/lines/task/t7/restore/1", headers={"If-Match": e2}).status_code == 412
    assert lc.post("/api/lines/task/t7/restore/9", headers={"If-Match": etag}).status_code == 404
    r = lc.post("/api/lines/task/t7/restore/1", headers={"If-Match": etag})
    assert r.status_code == 200 and r.json() == {"version": 4}
    doc = lc.get("/api/lines/task/t7").json()
    assert (doc["state"], doc["labeller"], len(doc["features"])) == ("in_progress", USER, 1)
    hist = lc.get("/api/lines/task/t7/history").json()
    assert [(h["version"], h["labeller"], h["state"], h["action"]) for h in hist] == [
        (1, USER, "in_progress", "save"), (2, OTHER, "in_progress", "save"),
        (3, OTHER, "submitted", "submit"), (4, USER, "in_progress", "restore")]
    assert all(h["saved"] for h in hist)
    # Restoring version 0 starts again from the served starting lines.
    r = lc.post("/api/lines/task/t7/restore/0", headers={"If-Match": r.headers["etag"]})
    doc = lc.get("/api/lines/task/t7").json()
    assert len(doc["features"]) == 4
    assert len(doc["timing"]) == 1   # version 0 has no timing, but the time already worked is kept
    rows = [r for r in log_rows(lines_dir) if r["action"] == "restore"]
    assert [(r["from_version"], r["to_version"]) for r in rows] == [(3, 4), (4, 5)]
    tasks = {t["id"]: t for t in lc.get("/api/lines/tasks").json()["tasks"]}
    assert (tasks["t7"]["state"], tasks["t7"]["version"]) == ("in_progress", 5)
    assert (tasks["t8"]["state"], tasks["t8"]["version"]) == ("new", None)
    assert tasks["t7"]["outline"]["type"] == "Polygon"   # the shape the 30 m check uses


# ── Export ───────────────────────────────────────────────────────────────────

def test_export_in_trace_format(lc, other, lines_dir):
    assert save(lc, "t8", [a_line(8), a_mark(8, "visible", True)], '"v0"').status_code == 200
    assert submit(lc, "t8").status_code == 200
    assert save(other, "t9", [a_line(9, "back", 35)], '"v0"').status_code == 200   # not submitted
    out = lc.get("/api/lines/export").json()
    meta = out["metadata"]
    campaign = json.loads((lines_dir / "campaign.json").read_text())
    assert out["type"] == "FeatureCollection"
    assert (meta["area"], meta["labeller"], meta["reference"], meta["tool"]) == ("Testville", USER, "v3", "stewards-lines")
    assert meta["guide"] == "docs/REFERENCE_V3_GUIDE_2026-12-04.md" and meta["frame"].startswith("Cook County servers")
    assert meta["done"] == ["t8"] and meta["timing"][0]["task"] == "t8" and meta["saved"]
    assert meta["campaign_sha256"] == campaign["blind_sha256"]
    assert meta["tool_version"] == json.loads((server.REPO_ROOT / "package.json").read_text())["version"]
    line, mark = out["features"]
    assert line["properties"] == {"kind": "curb", "note": "", "by": USER, "task": "t8", "blind": False,
                                  "prov": ["new", "new"], "length_m": pytest.approx(100, abs=0.01)}
    assert mark["properties"] == {"kind": "mark", "note": "", "by": USER, "task": "t8", "blind": False,
                                  "seen": "visible", "unsure": True}

    assert submit(other, "t9").status_code == 200
    assert lc.get("/api/lines/export").json()["metadata"]["labeller"] == "several"


def test_settings_validate_lines_values():
    s = server.load_settings({})
    assert (s.lines_seed, s.lines_blind_share, s.lines_planted_share) == (1213, 0.2, 0.1)
    for env in ({"LINES_SEED": "x"}, {"LINES_BLIND_SHARE": "1.5"}, {"LINES_PLANTED_SHARE": "lots"}):
        with pytest.raises(RuntimeError, match=next(iter(env))):
            server.load_settings(env)
