import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import measures  # noqa: E402


def test_confidence_is_the_top_class_probability():
    probs = np.zeros((4, 2, 2), np.uint8)
    probs[0] = [[200, 10], [64, 0]]
    probs[3] = [[55, 245], [191, 255]]
    assert measures.confidence(probs).tolist() == [[200, 245], [191, 255]]


def test_float_probabilities_are_floored_like_tile2net():
    probs = np.array([[[0.999, 0.25]], [[0.001, 0.75]]])
    assert measures.confidence(probs).tolist() == [[254, 191]]


def test_n_uncertain_counts_pixels_below_128():
    conf = np.array([[127, 128], [0, 255]], np.uint8)
    assert measures.n_uncertain(conf) == 2


def test_tile_record_leaves_sam_fields_empty():
    r = measures.tile_record("10_20", np.full((4, 4), 100, np.uint8))
    assert r["n_uncertain"] == 16 and r["tile_id"] == "10_20"
    assert all(r[f] is None for f in measures.SAM_FIELDS)


def test_sam_prompt_is_the_field_name():
    assert measures.prompt("paved_plaza_surface_area") == "paved plaza surface"
    assert measures.prompt("road_marking_surface_area") == "road marking surface"


def test_tile_record_takes_sam_areas():
    r = measures.tile_record("1_2", np.zeros((2, 2), np.uint8), {"isolated_walkway_area": 0.25})
    assert r["isolated_walkway_area"] == 0.25 and r["meandering_sidewalk_area"] is None


def test_aggregate_takes_the_mean_over_children_present():
    recs = [dict(measures.tile_record(t, np.zeros((1, 1), np.uint8)), n_uncertain=n)
            for t, n in [("4_6", 10), ("5_6", 20), ("5_7", 60), ("7_6", 5)]]
    z18 = measures.aggregate(recs, 2)
    assert [r["tile_id"] for r in z18] == ["2_3", "3_3"]
    assert z18[0] == {"tile_id": "2_3", "k": 2, "children_1x1": ["4_6", "5_6", "5_7"],
                      **{f: None for f in measures.SAM_FIELDS}, "n_uncertain": 30.0}
    z16 = measures.aggregate(recs, 8)
    assert len(z16) == 1 and z16[0]["n_uncertain"] == pytest.approx(23.75) and z16[0]["k"] == 8


def test_children_are_sorted_like_the_sample():
    recs = [dict(measures.tile_record(t, np.zeros((1, 1), np.uint8))) for t in ["9_8", "10_8", "8_9"]]
    assert measures.aggregate(recs, 8)[0]["children_1x1"] == ["10_8", "8_9", "9_8"]
