"""Stewards API: serves one city's data folder and runs the model scripts.

Run from the repository root:  uvicorn backend.server:app --port 8001
or from backend/:              uvicorn server:app --port 8001
Settings come from the environment or the repo-root .env (see .env.example).
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

try:
    from .accounts import auth_dir, make_auth   # uvicorn backend.server:app
except ImportError:
    from accounts import auth_dir, make_auth    # uvicorn server:app, from backend/ (and the tests)

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")

MAX_SAVE_BYTES = 50 * 1024 * 1024
DATA_FILES = {"network": "network.geojson", "polygons": "polygons.geojson"}
META_NAMES = {"meta_z16_8x8", "meta_z18_2x2"}
# Used with fullmatch: "$" would also accept a trailing newline, and \d any Unicode digit.
TILE_ID_RE = re.compile(r"[0-9]+_[0-9]+")
EPOCH_RE = re.compile(r"Epoch\s+(\d+)/(\d+)")


def _is_line(coords) -> bool:
    """A list of positions, each [lon, lat, ...] of finite numbers (json.loads accepts NaN)."""
    return isinstance(coords, list) and all(
        isinstance(p, list) and len(p) >= 2
        and all(type(c) is int or (type(c) is float and math.isfinite(c)) for c in p)
        for p in coords
    )


def is_network_feature(f) -> bool:
    """A Feature the page and the model scripts can read back: a (Multi)LineString."""
    if not (isinstance(f, dict) and f.get("type") == "Feature"):
        return False
    if not isinstance(f.get("properties"), (dict, type(None))):
        return False
    g = f.get("geometry")
    if not isinstance(g, dict):
        return False
    if g.get("type") == "LineString":
        return _is_line(g.get("coordinates"))
    if g.get("type") == "MultiLineString":
        lines = g.get("coordinates")
        return isinstance(lines, list) and all(_is_line(line) for line in lines)
    return False


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    scripts_dir: Path
    cors_origins: list[str]
    train_epochs: int
    python_bin: str
    auth_dir: Path
    cookie_secure: bool = False
    lines_seed: int = 1213
    lines_blind_share: float = 0.2
    lines_planted_share: float = 0.1


def _repo_path(value: str) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else REPO_ROOT / path).resolve()


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    """Read the settings once; raise a clear error for a bad value."""
    raw_epochs = env.get("TRAIN_EPOCHS") or "200"
    try:
        epochs = int(raw_epochs)
    except ValueError:
        epochs = 0
    if epochs < 1:
        raise RuntimeError(f"TRAIN_EPOCHS must be a positive integer, got {raw_epochs!r}.")

    try:
        seed = int(env.get("LINES_SEED") or "1213")
    except ValueError:
        raise RuntimeError(f"LINES_SEED must be an integer, got {env.get('LINES_SEED')!r}.")
    shares = {}
    for name, default in (("LINES_BLIND_SHARE", "0.2"), ("LINES_PLANTED_SHARE", "0.1")):
        try:
            shares[name] = float(env.get(name) or default)
        except ValueError:
            shares[name] = -1.0
        if not 0 <= shares[name] <= 1:
            raise RuntimeError(f"{name} must be a number from 0 to 1, got {env.get(name)!r}.")

    scripts_dir = _repo_path(env.get("SCRIPTS_DIR") or "backend/stewards_scripts")
    for name in ("train_from_suggestions.py", "apply_model.py"):
        if not (scripts_dir / name).is_file():
            raise RuntimeError(f"SCRIPTS_DIR ({scripts_dir}) has no {name}.")

    return Settings(
        data_dir=_repo_path(env.get("DATA_DIR") or "data"),
        scripts_dir=scripts_dir,
        cors_origins=[o.strip() for o in env.get("CORS_ORIGINS", "").split(",") if o.strip()],
        train_epochs=epochs,
        python_bin=env.get("PYTHON_BIN") or sys.executable,
        lines_seed=seed,
        lines_blind_share=shares["LINES_BLIND_SHARE"],
        lines_planted_share=shares["LINES_PLANTED_SHARE"],
        auth_dir=auth_dir(env),
        cookie_secure=(env.get("COOKIE_SECURE") or "").lower() in ("1", "true", "yes"),
    )


def etag_of(data: bytes) -> str:
    return f'"{hashlib.sha256(data).hexdigest()}"'


def if_match_ok(if_match: str, current: str | None) -> bool:
    # A proxy that gzips the response (nginx) turns the ETag weak ("W/..."); the
    # value is still the hash of the file's bytes, so the prefix is ignored.
    return current in [t.strip().removeprefix("W/") for t in if_match.split(",")]


async def read_body(request: Request, limit: int) -> bytes:
    """The request body, or 413 as soon as it passes `limit` bytes."""
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(status_code=413, detail=f"Body larger than {limit} bytes.")
        chunks.append(chunk)
    return b"".join(chunks)


def atomic_write(target: Path, data: bytes) -> None:
    """Write via a temp file in the same folder, then swap it in atomically."""
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if target.is_file():
            shutil.copymode(target, tmp)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def utc_stamp() -> str:
    # Microseconds keep two saves in the same second from sharing a backup name.
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")


def newest_model(models_dir: Path) -> Path | None:
    models = [p for p in models_dir.glob("*.pt") if p.is_file()]
    return max(models, key=lambda p: (p.stat().st_mtime, p.name)) if models else None


def run_script(cmd: list, extra_env: dict, on_line, stdin_text: str | None = None):
    """Run a model script; return (exit code, stdout lines, stderr text).

    stderr goes to a temporary file, not a pipe: tqdm writes its progress there,
    and a full stderr pipe would stall the script while we read stdout.
    """
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", **extra_env}
    with tempfile.TemporaryFile("w+", encoding="utf-8") as err:
        proc = subprocess.Popen(
            [str(c) for c in cmd],
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=err,
            encoding="utf-8",
            env=env,
        )
        if stdin_text is not None:
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except BrokenPipeError:
                pass  # the script died early; its stderr says why
        lines = []
        for line in proc.stdout:
            lines.append(line)
            on_line(line)
        proc.wait()
        err.seek(0)
        return proc.returncode, lines, err.read()


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or load_settings()
    data_dir, models_dir, backups_dir = s.data_dir, s.data_dir / "models", s.data_dir / "backups"

    app = FastAPI(title="Sidewalk Stewards API")
    # Accounts: every /api and /tiles route needs a session, except health and the login routes.
    auth_router, auth_middleware = make_auth(s.auth_dir, s.cookie_secure)
    app.include_router(auth_router)
    app.middleware("http")(auth_middleware)
    if s.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=s.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["ETag"],
        )

    # ponytail: job status lives in memory and is lost on restart; fine for one server process.
    train_jobs: dict[str, dict] = {}
    apply_jobs: dict[str, dict] = {}
    gpu_lock = threading.Lock()   # one training or apply job at a time
    data_lock = threading.Lock()  # check-and-replace of the data files
    applying = threading.Event()  # set while an apply job runs (training never writes the network)

    def read_city() -> dict:
        path = data_dir / "city.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def script_env() -> dict:
        env = {"HELPERS_PATH": str(s.scripts_dir / "helper_scripts")}
        epsg = read_city().get("epsg_utm")
        if epsg:
            env["STEWARDS_EPSG_UTM"] = str(epsg)
        return env

    def backup(path: Path) -> None:
        if path.is_file():
            backups_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backups_dir / f"{path.stem}_{utc_stamp()}{path.suffix}")

    def replace_with(target: Path, data: bytes) -> None:
        """Back up the old file, then write the new one atomically."""
        backup(target)
        atomic_write(target, data)

    def claim_gpu() -> None:
        if not gpu_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="A training or apply job is already running.")

    # ── Read-only endpoints ──────────────────────────────────────────────────

    @app.get("/api/health")
    def health() -> dict:
        model = newest_model(models_dir)
        return {"status": "ok", "data_dir": data_dir.is_dir(), "model": model.name if model else None}

    @app.get("/api/config")
    def config() -> dict:
        if not (data_dir / "city.json").is_file():
            raise HTTPException(status_code=404, detail="city.json not found in the data folder.")
        return read_city()

    @app.get("/api/data/meta/{name}")
    def meta(name: str) -> Response:
        if name not in META_NAMES or not (data_dir / "meta" / f"{name}.json").is_file():
            raise HTTPException(status_code=404, detail="Not found.")
        return Response((data_dir / "meta" / f"{name}.json").read_bytes(), media_type="application/json")

    @app.get("/api/data/{name}")
    def data(name: str) -> Response:
        if name not in DATA_FILES:
            raise HTTPException(status_code=404, detail="Not found.")
        path = data_dir / DATA_FILES[name]
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"{path.name} not found in the data folder.")
        body = path.read_bytes()
        return Response(
            body,
            media_type="application/geo+json",
            headers={"ETag": etag_of(body), "Cache-Control": "no-cache"},
        )

    # ── Network save ─────────────────────────────────────────────────────────

    @app.post("/api/save-network")
    async def save_network(request: Request) -> Response:
        if_match = request.headers.get("if-match")
        if not if_match:
            raise HTTPException(status_code=428, detail="If-Match header required: send the ETag you loaded.")

        body = await read_body(request, MAX_SAVE_BYTES)

        try:
            fc = json.loads(body)
        except (ValueError, RecursionError):  # RecursionError: nesting too deep
            raise HTTPException(status_code=400, detail="Body is not valid JSON.")
        # A bad network on disk breaks the page and the model scripts for everyone.
        if not (
            isinstance(fc, dict)
            and fc.get("type") == "FeatureCollection"
            and isinstance(fc.get("features"), list)
            and all(is_network_feature(f) for f in fc["features"])
        ):
            raise HTTPException(
                status_code=400,
                detail="Expected a GeoJSON FeatureCollection of LineString or MultiLineString Features.",
            )

        def check_and_write() -> None:
            target = data_dir / DATA_FILES["network"]
            with data_lock:
                # Apply starts from the network as it was; its result would replace this save.
                if applying.is_set():
                    raise HTTPException(
                        status_code=409,
                        detail="The model is being applied to some tiles; save again when it finishes.",
                    )
                current = etag_of(target.read_bytes()) if target.is_file() else None
                if not if_match_ok(if_match, current):
                    raise HTTPException(
                        status_code=412,
                        detail="The network changed since it was loaded. Reload it and save again.",
                    )
                replace_with(target, body)

        await run_in_threadpool(check_and_write)
        return Response(
            json.dumps({"ok": True, "features": len(fc["features"])}),
            media_type="application/json",
            headers={"ETag": etag_of(body)},
        )

    # ── Training ─────────────────────────────────────────────────────────────

    def train_worker(job_id: str, cmd: list, env: dict, model_path: Path, geojson: str) -> None:
        job = train_jobs[job_id]

        def on_line(line: str) -> None:
            m = EPOCH_RE.search(line)
            if m:
                job["epoch"], job["total_epochs"] = int(m.group(1)), int(m.group(2))

        try:
            code, lines, stderr = run_script(cmd, env, on_line, geojson)
            if code == 0:
                job.update(status="done", message="Model trained successfully.", epoch=job["total_epochs"])
            else:
                model_path.unlink(missing_ok=True)  # never leave a broken "newest" model behind
                full = f"STDOUT:\n{''.join(lines[-60:])}\n\nSTDERR:\n{stderr[-2000:]}"
                print(f"\n[TRAINING ERROR — job {job_id}]\n{full}\n")
                job.update(status="error", message=full)
        except Exception as exc:
            print(f"\n[TRAINING EXCEPTION — job {job_id}]\n{exc}\n")
            job.update(status="error", message=str(exc))
        finally:
            gpu_lock.release()

    @app.post("/api/train")
    def start_training(body: dict) -> dict:
        if body.get("type") != "FeatureCollection" or not isinstance(body.get("features"), list):
            raise HTTPException(status_code=400, detail="Expected a GeoJSON FeatureCollection.")
        if not body["features"]:
            raise HTTPException(status_code=400, detail="No features in FeatureCollection.")

        model_path = models_dir / f"suggestion_model_{utc_stamp()}.pt"
        cmd = [
            s.python_bin, "-u", s.scripts_dir / "train_from_suggestions.py",
            "--tiles_dir",    data_dir / "tiles",
            "--t2n_dir",      data_dir / "masks_tile2net_polygons",
            "--conf_dir",     data_dir / "masks_confidence",
            "--model_output", model_path,
            "--epochs",       s.train_epochs,
            "--head",         "fix",
        ]
        env = script_env()

        claim_gpu()
        job_id = str(uuid.uuid4())
        train_jobs[job_id] = {"status": "running", "message": "", "epoch": 0, "total_epochs": s.train_epochs}
        threading.Thread(
            target=train_worker, args=(job_id, cmd, env, model_path, json.dumps(body)), daemon=True
        ).start()
        return {"job_id": job_id}

    @app.get("/api/train/status/{job_id}")
    def train_status(job_id: str) -> dict:
        job = train_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return job

    # ── Apply model ──────────────────────────────────────────────────────────

    def apply_worker(job_id: str, tile_ids: list[str], model: Path, env: dict) -> None:
        job = apply_jobs[job_id]
        print(f"\n[INFERENCE START — job {job_id}] {len(tile_ids)} tiles")

        def on_line(line: str) -> None:
            line = line.rstrip()
            if line:
                print(f"  [inference] {line}")
                job["message"] = line

        try:
            # Outputs go to a temp folder inside DATA_DIR (same file system, so os.replace is atomic).
            with tempfile.TemporaryDirectory(dir=data_dir, prefix=".apply_") as tmp:
                outputs = [Path(tmp) / DATA_FILES["polygons"], Path(tmp) / DATA_FILES["network"]]
                cmd = [
                    s.python_bin, "-u", s.scripts_dir / "apply_model.py",
                    "--tile_ids",          *tile_ids,
                    "--model_path",        model,
                    "--tiles_dir",         data_dir / "tiles",
                    "--t2n_dir",           data_dir / "masks_tile2net_polygons",
                    "--conf_dir",          data_dir / "masks_confidence",
                    "--original_polygons", data_dir / DATA_FILES["polygons"],
                    "--original_network",  data_dir / DATA_FILES["network"],
                    "--output_polygons",   outputs[0],
                    "--output_network",    outputs[1],
                    "--head", "fix",
                ]
                code, _, stderr = run_script(cmd, env, on_line)
                if code == 0 and all(p.is_file() for p in outputs):
                    with data_lock:
                        for out in outputs:
                            target = data_dir / out.name
                            backup(target)
                            os.replace(out, target)
                    print(f"[INFERENCE DONE — job {job_id}]\n")
                    apply_jobs[job_id] = {"status": "done", "message": ""}
                else:
                    if code == 0:
                        message = "The model script finished without writing both output files."
                    else:
                        message = stderr[-800:] or job["message"] or "Unknown error."
                    print(f"\n[INFERENCE ERROR — job {job_id}]\n{message}\n")
                    apply_jobs[job_id] = {"status": "error", "message": message}
        except Exception as exc:
            print(f"\n[INFERENCE EXCEPTION — job {job_id}]\n{exc}\n")
            apply_jobs[job_id] = {"status": "error", "message": str(exc)}
        finally:
            applying.clear()
            gpu_lock.release()

    @app.post("/api/apply-model")
    def start_inference(body: dict) -> dict:
        tile_ids = body.get("tileIds", [])
        if not tile_ids:
            raise HTTPException(status_code=400, detail="No tile IDs provided.")
        # Tile IDs go on the script's command line: allow only "x_y" so none can pass as an option.
        if not isinstance(tile_ids, list) or not all(isinstance(t, str) and TILE_ID_RE.fullmatch(t) for t in tile_ids):
            raise HTTPException(status_code=400, detail='Tile IDs must look like "x_y" (zoom-18 tile numbers).')
        model = newest_model(models_dir)
        if model is None:
            raise HTTPException(status_code=400, detail="No trained model in the data folder. Train one first.")
        env = script_env()

        claim_gpu()
        applying.set()
        job_id = str(uuid.uuid4())
        apply_jobs[job_id] = {"status": "running", "message": ""}
        threading.Thread(target=apply_worker, args=(job_id, tile_ids, model, env), daemon=True).start()
        return {"job_id": job_id}

    @app.get("/api/apply-model/status/{job_id}")
    def apply_status(job_id: str) -> dict:
        job = apply_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return job

    # Lines mode (docs/lines.md). Imported here, not at the top: lines.py imports this module's helpers.
    try:
        from .lines import make_router  # uvicorn backend.server:app
    except ImportError:
        from lines import make_router  # uvicorn server:app, from backend/ (and the tests)
    app.include_router(make_router(s))

    # ── Display tiles ────────────────────────────────────────────────────────
    # Integer path parts only, so a request cannot leave map_tiles/. (StaticFiles answers
    # 500 on every request while the folder is missing; this answers 404.)
    @app.get("/tiles/{z}/{x}/{y}.jpg")
    def tile(z: int, x: int, y: int) -> FileResponse:
        path = data_dir / "map_tiles" / str(z) / str(x) / f"{y}.jpg"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Tile not found.")
        return FileResponse(path, media_type="image/jpeg")

    return app


app = create_app()
