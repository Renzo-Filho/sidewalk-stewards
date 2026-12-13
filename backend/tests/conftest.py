import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import accounts  # noqa: E402
import server  # noqa: E402

FAKE_SCRIPTS = Path(__file__).resolve().parent / "fake_scripts"
CITY = {"name": "Testville", "center": [-71.06, 42.3], "zoom": 16, "epsg_utm": 32616,
        "bbox": [-71.07, 42.29, -71.05, 42.31]}


def feature_collection(n: int = 1) -> dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"f_type": "sidewalk"},
         "geometry": {"type": "LineString", "coordinates": [[0, 0], [i + 1, 1]]}}
        for i in range(n)
    ]}


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    (d / "meta").mkdir(parents=True)
    (d / "map_tiles" / "16" / "1").mkdir(parents=True)
    (d / "city.json").write_text(json.dumps(CITY))
    (d / "network.geojson").write_text(json.dumps(feature_collection(2)))
    (d / "polygons.geojson").write_text(json.dumps(feature_collection(3)))
    (d / "meta" / "meta_z16_8x8.json").write_text('{"tiles": []}')
    (d / "meta" / "meta_z18_2x2.json").write_text('{"tiles": [1]}')
    (d / "map_tiles" / "16" / "1" / "2.jpg").write_bytes(b"\xff\xd8jpeg")
    return d


USER, PASSWORD = "tester", "correct horse battery"


@pytest.fixture
def auth_dir(tmp_path: Path) -> Path:
    return tmp_path / "auth"


@pytest.fixture
def make_anonymous(data_dir: Path, auth_dir: Path, monkeypatch):
    """Build a fresh app on the same data folder (calling it twice = a restart), not logged in."""
    for var in ("FAKE_GATE", "FAKE_FAIL", "FAKE_RECORD"):
        monkeypatch.delenv(var, raising=False)
    env = {"DATA_DIR": str(data_dir), "SCRIPTS_DIR": str(FAKE_SCRIPTS), "TRAIN_EPOCHS": "3",
           "PYTHON_BIN": sys.executable, "AUTH_DIR": str(auth_dir)}
    return lambda **extra: TestClient(server.create_app(server.load_settings({**env, **extra})))


@pytest.fixture
def make_client(make_anonymous, auth_dir: Path):
    """As make_anonymous, logged in as USER (made with an invite code the first time)."""
    def make(**extra):
        client = make_anonymous(**extra)
        store = accounts.Store(auth_dir)
        if USER not in store.read("users.json"):
            store.use_code(store.make_code("invite", None, 1), USER, PASSWORD)
        assert client.post("/api/auth/login", json={"username": USER, "password": PASSWORD}).status_code == 200
        return client
    return make


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()
