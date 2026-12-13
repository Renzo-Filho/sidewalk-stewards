import hashlib
import json
import os
import re
import time
from pathlib import Path

import pytest
from conftest import CITY, feature_collection

import server


def etag(data: bytes) -> str:
    return f'"{hashlib.sha256(data).hexdigest()}"'


def wait_job(client, url: str) -> dict:
    deadline = time.time() + 10
    while time.time() < deadline:
        job = client.get(url).json()
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError(f"job still running: {job}")


# ── Settings ─────────────────────────────────────────────────────────────────

def test_settings_resolve_relative_paths_and_reject_bad_epochs():
    s = server.load_settings({"DATA_DIR": "some/data"})
    assert s.data_dir == server.REPO_ROOT / "some" / "data"
    assert s.scripts_dir == server.REPO_ROOT / "backend" / "stewards_scripts"
    assert (s.train_epochs, s.cors_origins) == (200, [])
    with pytest.raises(RuntimeError, match="TRAIN_EPOCHS"):
        server.load_settings({"TRAIN_EPOCHS": "lots"})
    with pytest.raises(RuntimeError, match="SCRIPTS_DIR"):
        server.load_settings({"SCRIPTS_DIR": "no/such/folder"})


def test_cors_only_when_origins_are_set(make_client):
    origin = {"Origin": "http://page.test"}
    assert "access-control-allow-origin" not in make_client().get("/api/health", headers=origin).headers
    r = make_client(CORS_ORIGINS="http://page.test, http://other.test").get("/api/health", headers=origin)
    assert r.headers["access-control-allow-origin"] == "http://page.test"
    assert "etag" in r.headers["access-control-expose-headers"].lower()


# ── Read-only endpoints ──────────────────────────────────────────────────────

def test_health(client, data_dir, make_client, tmp_path):
    assert client.get("/api/health").json() == {"status": "ok", "data_dir": True, "model": None}
    (data_dir / "models").mkdir()
    (data_dir / "models" / "newer.pt").write_text("x")
    (data_dir / "models" / "zz_older.pt").write_text("x")
    os.utime(data_dir / "models" / "zz_older.pt", (1, 1))
    assert client.get("/api/health").json()["model"] == "newer.pt"
    missing = make_client(DATA_DIR=str(tmp_path / "missing"))
    assert missing.get("/api/health").json() == {"status": "ok", "data_dir": False, "model": None}


def test_config(client, data_dir):
    assert client.get("/api/config").json() == CITY
    (data_dir / "city.json").unlink()
    assert client.get("/api/config").status_code == 404


@pytest.mark.parametrize("name", ["network", "polygons"])
def test_data_has_strong_etag(client, data_dir, name):
    r = client.get(f"/api/data/{name}")
    assert r.status_code == 200
    assert r.content == (data_dir / f"{name}.geojson").read_bytes()
    assert r.headers["etag"] == etag(r.content)
    assert r.headers["cache-control"] == "no-cache"


def test_data_and_meta_refuse_other_names(client):
    assert client.get("/api/data/city").status_code == 404
    assert client.get("/api/data/meta/meta_z16_8x8").json() == {"tiles": []}
    assert client.get("/api/data/meta/meta_z18_2x2").json() == {"tiles": [1]}
    for name in ("city", "meta_z16_8x8.json", "..%2Fcity", "%2E%2E"):
        assert client.get(f"/api/data/meta/{name}").status_code == 404


def test_tiles_served_and_traversal_blocked(client, data_dir, make_client, tmp_path):
    r = client.get("/tiles/16/1/2.jpg")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"\xff\xd8jpeg", "image/jpeg")
    assert client.get("/tiles/16/1/3.jpg").status_code == 404
    (data_dir / "secret.jpg").write_bytes(b"SECRET")
    (data_dir / "1.jpg").write_bytes(b"SECRET")
    for path in ("/tiles/%2E%2E/%2E%2E/secret.jpg", "/tiles/16/1/..%2F..%2F..%2Fsecret.jpg",
                 "/tiles/map_tiles/%2E%2E/1.jpg", "/tiles/%2E%2E/city.json", "/tiles/%2Fetc%2Fpasswd"):
        r = client.get(path)
        assert r.status_code in (404, 422) and b"SECRET" not in r.content and b"Testville" not in r.content
    assert make_client(DATA_DIR=str(tmp_path / "missing")).get("/tiles/16/1/2.jpg").status_code == 404


# ── Save ─────────────────────────────────────────────────────────────────────

def test_save_network(client, data_dir, monkeypatch):
    original = (data_dir / "network.geojson").read_bytes()
    loaded = client.get("/api/data/network").headers["etag"]
    body = json.dumps(feature_collection(5))

    assert client.post("/api/save-network", content=body).status_code == 428
    assert client.post("/api/save-network", content=body, headers={"If-Match": '"stale"'}).status_code == 412
    assert client.post("/api/save-network", content='{"type": "Feature"}',
                       headers={"If-Match": loaded}).status_code == 400
    assert client.post("/api/save-network", content="not json", headers={"If-Match": loaded}).status_code == 400
    with monkeypatch.context() as m:
        m.setattr(server, "MAX_SAVE_BYTES", 100)
        assert client.post("/api/save-network", content=body, headers={"If-Match": loaded}).status_code == 413
    assert (data_dir / "network.geojson").read_bytes() == original
    assert not (data_dir / "backups").exists()

    r = client.post("/api/save-network", content=body, headers={"If-Match": loaded})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "features": 5}
    assert r.headers["etag"] == client.get("/api/data/network").headers["etag"] == etag(body.encode())
    assert (data_dir / "network.geojson").read_text() == body
    [backup] = (data_dir / "backups").iterdir()
    assert re.fullmatch(r"network_\d{8}T\d{6}\.\d{6}Z\.geojson", backup.name)
    assert backup.read_bytes() == original
    assert not list(data_dir.glob(".network.geojson.*"))  # no temp file left

    # A second save from the same old version is refused and changes nothing.
    other = json.dumps(feature_collection(1))
    assert client.post("/api/save-network", content=other, headers={"If-Match": loaded}).status_code == 412
    assert (data_dir / "network.geojson").read_text() == body


def test_save_refuses_networks_the_page_cannot_read(client, data_dir):
    original = (data_dir / "network.geojson").read_bytes()
    loaded = client.get("/api/data/network").headers["etag"]

    def with_feature(**changes):
        fc = feature_collection(1)
        fc["features"][0].update(changes)
        return json.dumps(fc)

    line = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
    bad = [
        with_feature(geometry=None),
        with_feature(geometry={"type": "Point", "coordinates": [0, 0]}),
        with_feature(geometry={"type": "LineString", "coordinates": [["0", 0], [1, 1]]}),
        with_feature(geometry={"type": "LineString", "coordinates": [[0], [1, 1]]}),
        with_feature(geometry={"type": "LineString", "coordinates": [[True, 0], [1, 1]]}),
        with_feature(geometry={"type": "MultiLineString", "coordinates": [[0, 0], [1, 1]]}),
        with_feature(geometry=line, properties=["f_type"]),
        with_feature(geometry=line).replace("[1, 1]", "[NaN, 1]"),
        "[" * 100_000 + "]" * 100_000,  # nested too deep for json.loads
    ]
    for body in bad:
        assert client.post("/api/save-network", content=body, headers={"If-Match": loaded}).status_code == 400
    assert (data_dir / "network.geojson").read_bytes() == original

    ok = with_feature(geometry={"type": "MultiLineString", "coordinates": [[[0, 0], [1.5, 1]], [[2, 2], [3, 3, 0]]]},
                      properties=None)
    assert client.post("/api/save-network", content=ok, headers={"If-Match": loaded}).status_code == 200


def test_sample_network_passes_the_save_check():
    sample = Path(server.REPO_ROOT) / "samples" / "dorchester" / "network.geojson"
    features = json.loads(sample.read_text())["features"]
    assert features and all(server.is_network_feature(f) for f in features)


def test_save_survives_restart(make_client, data_dir):
    first = make_client()
    body = json.dumps(feature_collection(4))
    saved = first.post("/api/save-network", content=body,
                       headers={"If-Match": first.get("/api/data/network").headers["etag"]})
    assert saved.status_code == 200

    restarted = make_client()
    r = restarted.get("/api/data/network")
    assert r.text == body and r.headers["etag"] == saved.headers["etag"]
    again = restarted.post("/api/save-network", content=json.dumps(feature_collection(2)),
                           headers={"If-Match": "W/" + r.headers["etag"]})  # as a gzipping proxy sends it
    assert again.status_code == 200
    assert len(list((data_dir / "backups").iterdir())) == 2


# ── Train ────────────────────────────────────────────────────────────────────

def test_train_one_job_at_a_time_and_model_naming(client, data_dir, tmp_path, monkeypatch):
    gate, record = tmp_path / "gate", tmp_path / "record.json"
    monkeypatch.setenv("FAKE_GATE", str(gate))
    monkeypatch.setenv("FAKE_RECORD", str(record))
    fc = feature_collection(1)

    job_id = client.post("/api/train", json=fc).json()["job_id"]
    assert client.get(f"/api/train/status/{job_id}").json()["status"] == "running"
    assert client.post("/api/train", json=fc).status_code == 409
    (data_dir / "models").mkdir()
    (data_dir / "models" / "placeholder.pt").write_text("x")
    assert client.post("/api/apply-model", json={"tileIds": ["1_2"]}).status_code == 409
    saved = client.post("/api/save-network", content=json.dumps(feature_collection(1)),
                        headers={"If-Match": client.get("/api/data/network").headers["etag"]})
    assert saved.status_code == 200  # training never writes the network, so saves go on

    gate.touch()
    job = wait_job(client, f"/api/train/status/{job_id}")
    assert job == {"status": "done", "message": "Model trained successfully.", "epoch": 3, "total_epochs": 3}

    seen = json.loads(record.read_text())
    model = Path(seen["args"]["model_output"])
    assert model.parent == data_dir / "models" and model.is_file()
    assert re.fullmatch(r"suggestion_model_\d{8}T\d{6}\.\d{6}Z\.pt", model.name)
    assert seen["args"]["epochs"] == 3
    assert seen["args"]["tiles_dir"] == str(data_dir / "tiles")
    assert seen["STEWARDS_EPSG_UTM"] == "32616"
    assert seen["HELPERS_PATH"].endswith("helper_scripts")
    assert client.get("/api/health").json()["model"] == model.name

    monkeypatch.delenv("FAKE_GATE")
    second = client.post("/api/train", json=fc)  # the lock was released
    assert second.status_code == 200
    wait_job(client, f"/api/train/status/{second.json()['job_id']}")


def test_train_failure_records_stderr_and_leaves_no_model(client, data_dir, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "1")
    job_id = client.post("/api/train", json=feature_collection(1)).json()["job_id"]
    job = wait_job(client, f"/api/train/status/{job_id}")
    assert job["status"] == "error" and "fake failure" in job["message"]
    assert not list((data_dir / "models").glob("*.pt"))


def test_train_rejects_bad_bodies_and_unknown_jobs(client):
    assert client.post("/api/train", json={"type": "Feature"}).status_code == 400
    assert client.post("/api/train", json={"type": "FeatureCollection", "features": []}).status_code == 400
    assert client.get("/api/train/status/nope").status_code == 404
    assert client.get("/api/apply-model/status/nope").status_code == 404


# ── Apply ────────────────────────────────────────────────────────────────────

@pytest.fixture
def with_model(data_dir) -> Path:
    (data_dir / "models").mkdir()
    model = data_dir / "models" / "suggestion_model_20260101T000000.000000Z.pt"
    model.write_text("weights")
    return model


def test_apply_without_model_is_400(client):
    r = client.post("/api/apply-model", json={"tileIds": ["1_2"]})
    assert r.status_code == 400 and "model" in r.json()["detail"]


def test_apply_rejects_bad_tile_ids(client, with_model):
    for ids in ([], ["--output_polygons=/tmp/x"], ["1_2", "../3"], "1_2", [12], ["1_2\n"], ["\u0661_\u0662"]):
        assert client.post("/api/apply-model", json={"tileIds": ids}).status_code == 400


def test_apply_success_replaces_files_after_backup(client, data_dir, with_model, tmp_path, monkeypatch):
    record = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_RECORD", str(record))
    before = {n: (data_dir / f"{n}.geojson").read_bytes() for n in ("polygons", "network")}

    job_id = client.post("/api/apply-model", json={"tileIds": ["1_2", "3_4"]}).json()["job_id"]
    assert wait_job(client, f"/api/apply-model/status/{job_id}") == {"status": "done", "message": ""}

    for name in ("polygons", "network"):
        assert json.loads((data_dir / f"{name}.geojson").read_text())["applied"] == ["1_2", "3_4"]
        [backup] = (data_dir / "backups").glob(f"{name}_*.geojson")
        assert backup.read_bytes() == before[name]
    seen = json.loads(record.read_text())
    assert seen["args"]["model_path"] == str(with_model)
    assert seen["args"]["original_network"] == str(data_dir / "network.geojson")
    assert seen["STEWARDS_EPSG_UTM"] == "32616"
    assert not list(data_dir.glob(".apply_*"))


def test_save_waits_for_apply(client, data_dir, with_model, tmp_path, monkeypatch):
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_GATE", str(gate))
    before = (data_dir / "network.geojson").read_bytes()
    body = json.dumps(feature_collection(4))

    job_id = client.post("/api/apply-model", json={"tileIds": ["1_2"]}).json()["job_id"]
    r = client.post("/api/save-network", content=body, headers={"If-Match": etag(before)})
    assert r.status_code == 409 and "applied" in r.json()["detail"]
    assert (data_dir / "network.geojson").read_bytes() == before

    gate.touch()
    assert wait_job(client, f"/api/apply-model/status/{job_id}")["status"] == "done"
    fresh = client.get("/api/data/network").headers["etag"]
    assert client.post("/api/save-network", content=body, headers={"If-Match": fresh}).status_code == 200


def test_apply_failure_leaves_files_untouched(client, data_dir, with_model, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "1")
    before = {n: (data_dir / f"{n}.geojson").read_bytes() for n in ("polygons", "network")}

    job_id = client.post("/api/apply-model", json={"tileIds": ["1_2"]}).json()["job_id"]
    job = wait_job(client, f"/api/apply-model/status/{job_id}")
    assert job["status"] == "error" and "fake failure" in job["message"]

    for name, content in before.items():
        assert (data_dir / f"{name}.geojson").read_bytes() == content
    assert not (data_dir / "backups").exists()
    assert not list(data_dir.glob(".apply_*"))
