"""The bias report (backend/pipeline/bias_report.py) on a session run through the API."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import bias_report  # noqa: E402
from conftest import USER  # noqa: E402
from test_lines import OTHER, a_line, lc, lines_dir, other, save, submit  # noqa: E402,F401  (fixtures)


def test_report_on_a_session(lc, other, lines_dir, tmp_path, capsys):
    # USER submits t1 as served: every planted piece unnoticed, refused. Then moves a point of each and submits.
    assert submit(lc, "t1").status_code == 422
    doc = lc.get("/api/lines/task/t1").json()
    for f in doc["features"]:
        f["properties"]["prov"][0] = "moved"
    assert save(lc, "t1", doc["features"], '"v0"').status_code == 200
    assert submit(lc, "t1").status_code == 200
    # OTHER deletes the starting lines of t3 and draws one curb: every planted piece noticed at the first check.
    assert save(other, "t3", [a_line(3)], '"v0"').status_code == 200
    assert submit(other, "t3").status_code == 200
    export = lc.get("/api/lines/export").json()

    r = bias_report.report(lines_dir, export)
    p = r["planted"]
    assert (p["checked"], p["noticed"], p["submits_refused_for_unchecked_lines"]) == (8, 4, 1)
    assert p["by_person"] == {OTHER: {"noticed": 4, "checked": 4, "share": 1.0},
                              USER: {"noticed": 0, "checked": 4, "share": 0.0}}
    assert set(p["by_kind"]) == {"curb", "back", "parkway", "crosswalk"}
    assert all(v["checked"] == 2 for v in p["by_kind"].values())
    assert sum(v["checked"] for v in p["by_size"].values()) == 8

    prov = r["provenance"]
    assert prov["by_person"][OTHER] == {"points": 2, "start": 0.0, "moved": 0.0, "new": 1.0}
    mine = prov["by_person"][USER]
    assert mine["new"] == 0.0 and mine["moved"] > 0 and mine["start"] > 0

    pace = r["pace"]
    assert pace["by_mode"]["prefilled"]["tasks"] == 2 and pace["by_mode"]["prefilled"]["minutes"] == 10
    assert pace["by_person"][OTHER] == {"tasks": 1, "minutes": 5, "metres": 100.0, "min_per_100m": 5.0}
    assert pace["untimed_tasks"] == [] and "blind" not in pace["by_mode"]

    assert r["anchoring"].startswith("withheld")
    path = tmp_path / "export.geojson"
    path.write_text(json.dumps(export))
    assert bias_report.main(["--data", str(lines_dir), "--export", str(path)]) == 0
    assert "4 of 8 noticed" in capsys.readouterr().out


def test_anchoring_only_once_the_reference_is_frozen(lines_dir):
    def line(task, dy, blind):
        f = a_line(task, dy=dy)
        f["properties"].update(task=f"t{task}", blind=blind, by=USER, length_m=100)
        return f
    # A prefilled curb on Tile2Net's (y + 5) and a blind one 2 m away (y + 7).
    export = {"metadata": {"tool": "stewards-lines", "timing": []},
              "features": [line(0, 5, False), line(1, 7, True)]}
    assert bias_report.report(lines_dir, export)["anchoring"].startswith("withheld")
    (lines_dir / bias_report.FROZEN).write_text("{}")
    a = bias_report.report(lines_dir, export)["anchoring"]
    assert a["median_m"] == {"blind": pytest.approx(2, abs=0.01), "prefilled": pytest.approx(0, abs=0.01)}
    assert a["prefilled_minus_blind_m"] == pytest.approx(-2, abs=0.01)
    assert a["points"] == {"blind": 2, "prefilled": 2}


def test_refuses_a_file_that_is_not_a_lines_export(lines_dir, tmp_path):
    path = tmp_path / "x.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "metadata": {}, "features": []}))
    with pytest.raises(SystemExit, match="not a Stewards lines export"):
        bias_report.main(["--data", str(lines_dir), "--export", str(path)])
