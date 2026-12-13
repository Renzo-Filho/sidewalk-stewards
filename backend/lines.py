"""Lines mode (docs/lines.md): tasks, saved versions, the sealed campaign, submit checks, history and the export.

The campaign's blind list and planted errors live in DATA_DIR/campaign_private/ and no route reads that folder
for a client: the page learns only whether the open task is blind.
"""
import functools
import json
import math
import random
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import shapely
from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pyproj import Transformer
from shapely.affinity import translate
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import substring, transform
from starlette.concurrency import run_in_threadpool

KINDS = {"curb": "LineString", "back": "LineString", "parkway": "LineString",
         "crosswalk": "Polygon", "mark": "Polygon"}
PROV = {"start", "moved", "new"}
SEEN = {"trees", "hidden", "visible"}
TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")  # fullmatch; the contract's id rule
VERSION_RE = re.compile(r"[0-9]{6}\.json")
MAX_BYTES = 5 * 1024 * 1024
OUTLINE_TOLERANCE_M = 30.0
SHIFT_SIZES_M = [0.5, 1, 2]
LENGTH_CHANGE_M = 3
NOTICED_SHIFT_M = 0.2   # mean movement of a shifted piece's points
NOTICED_END_M = 1.0     # movement of a length change's altered end
V0_ETAG = '"v0"'
UNCHECKED = "A starting line was left unchecked: look again at every line."


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@functools.lru_cache(maxsize=8)
def transformers(epsg: int) -> tuple[Transformer, Transformer]:
    """(WGS84 -> UTM, UTM -> WGS84), both lon/lat order."""
    return (Transformer.from_crs(4326, epsg, always_xy=True),
            Transformer.from_crs(epsg, 4326, always_xy=True))


def vertices(geometry: dict) -> list:
    """The points that carry prov: a LineString's points, a Polygon's outer ring (closing point included)."""
    return geometry["coordinates"] if geometry["type"] == "LineString" else geometry["coordinates"][0]


def flat(g) -> list:
    """A shapely line's or polygon's outer points, as (x, y)."""
    return list((g.exterior if g.geom_type == "Polygon" else g).coords)


# ── Planted errors (pure functions, in metres) ──────────────────────────────────

def draw_campaign(task_ids, pieces: dict, seed: int, blind_share: float, planted_share: float):
    """-> (blind task ids sorted, {task: [change]}). pieces: {piece: (task, kind, geometry in UTM)}."""
    ids = sorted(task_ids)
    blind = sorted(random.Random(seed).sample(ids, round(blind_share * len(ids))))
    prefilled = set(ids) - set(blind)
    candidates = sorted(p for p, (task, _, g) in pieces.items() if task in prefilled and g.length > 0)
    rng = random.Random(seed + 1)
    planted: dict[str, list] = {}
    for piece in sorted(rng.sample(candidates, round(planted_share * len(candidates)))):
        task, kind, g = pieces[piece]
        types = ["shift"] if kind == "crosswalk" else (
            ["shift", "shorten", "lengthen"] if g.length > 2 * LENGTH_CHANGE_M else ["shift", "lengthen"])
        kind_of_change = rng.choice(types)
        if kind_of_change == "shift":
            change = {"piece": piece, "type": "shift", "size_m": rng.choice(SHIFT_SIZES_M), "side": rng.choice([1, -1])}
        else:
            change = {"piece": piece, "type": kind_of_change, "size_m": LENGTH_CHANGE_M,
                      "end": rng.choice(["start", "end"])}
        planted.setdefault(task, []).append(change)
    return blind, planted


def plant(g, change: dict):
    """A piece (shapely, UTM) with its planted change. A shift moves it side*size_m to the left of its longest
    segment's direction (a crosswalk: its outline's longest edge); a length change cuts or extends `end` by size_m."""
    size = change["size_m"]
    if change["type"] == "shift":
        pts = flat(g)
        (x0, y0), (x1, y1) = max(zip(pts, pts[1:]), key=lambda seg: math.dist(*seg))
        k = change["side"] * size / math.dist((x0, y0), (x1, y1))
        return translate(g, -(y1 - y0) * k, (x1 - x0) * k)
    line = g if change["end"] == "end" else g.reverse()
    if change["type"] == "shorten":
        line = substring(line, 0, line.length - size)
    else:
        # Extend along the last metre's direction: the last segment alone may be a stub.
        (x0, y0), (x1, y1) = line.interpolate(max(line.length - 1, 0)).coords[0], line.coords[-1]
        d = math.dist((x0, y0), (x1, y1))
        line = LineString(list(line.coords)[:-1] + [(x1 + (x1 - x0) / d * size, y1 + (y1 - y0) / d * size)])
    return line if change["end"] == "end" else line.reverse()


def noticed(change: dict, planted, current: list) -> bool:
    """Was a planted piece noticed? planted: its geometry as served (UTM); current: [(geometry in UTM, prov)] of the
    submitted features that still carry its piece id."""
    if not current:
        return True   # deleted (or redrawn as a new piece)
    if any("moved" in (prov or []) for _, prov in current):
        return True
    if change["type"] == "shift":
        ref = planted.exterior if planted.geom_type == "Polygon" else planted
        points = [Point(p) for g, _ in current for p in flat(g)]
        return sum(ref.distance(p) for p in points) / len(points) > NOTICED_SHIFT_M
    end = Point(planted.coords[-1 if change["end"] == "end" else 0])
    ends = [Point(p) for g, _ in current for p in (flat(g)[0], flat(g)[-1])]
    return min(end.distance(p) for p in ends) > NOTICED_END_M


# ── Validation of a saved feature ───────────────────────────────────────────────

def check_feature(f, is_line) -> tuple[list[str], dict | None]:
    """(reasons, the feature with only the contract's properties). Distance to the outline is checked apart."""
    if not (isinstance(f, dict) and f.get("type") == "Feature" and isinstance(f.get("properties"), dict)
            and isinstance(f.get("geometry"), dict)):
        return ["is not a GeoJSON Feature with properties and a geometry"], None
    p, g = f["properties"], f["geometry"]
    kind = p.get("kind")
    if kind not in KINDS:
        return [f"kind must be one of {', '.join(KINDS)}"], None
    if g.get("type") != KINDS[kind]:
        return [f"a {kind} must be a {KINDS[kind]}"], None
    coords = g.get("coordinates")
    if KINDS[kind] == "LineString":
        ok = is_line(coords) and len(coords) >= 2
    else:
        ok = isinstance(coords, list) and len(coords) >= 1 and all(
            is_line(r) and len(r) >= 4 and r[0][:2] == r[-1][:2] for r in coords)
    if not ok:
        return ["coordinates must be finite numbers: a line of 2 or more points, a polygon of closed rings "
                "of 4 or more"], None

    reasons, props = [], {"kind": kind}
    for name in ("piece", "note"):
        if p.get(name) is not None and not isinstance(p[name], str):
            reasons.append(f"{name} must be a string")
    if isinstance(p.get("piece"), str):
        props["piece"] = p["piece"]
    props["note"] = p["note"] if isinstance(p.get("note"), str) else ""
    if kind == "mark":
        if p.get("prov") is not None:
            reasons.append("a mark has no prov")
        if p.get("seen") not in SEEN:
            reasons.append(f"seen must be one of {', '.join(sorted(SEEN))}")
        if p.get("unsure") is not None and not isinstance(p["unsure"], bool):
            reasons.append("unsure must be true or false")
        if p.get("seen") == "visible" and p.get("unsure") is not True:
            reasons.append("a visible mark needs unsure: true")
        props.update(seen=p.get("seen"), unsure=p.get("unsure") is True)
    else:
        prov, n = p.get("prov"), len(vertices(g))
        if not (isinstance(prov, list) and len(prov) == n and all(v in PROV for v in prov)):
            reasons.append(f"prov must list start, moved or new for each of the {n} points")
        if p.get("seen") is not None or p.get("unsure") is not None:
            reasons.append("seen and unsure belong on marks only")
        props["prov"] = prov
    return reasons, {"type": "Feature", "geometry": {"type": g["type"], "coordinates": coords}, "properties": props}


def outline_reasons(features: list, outline_utm, to_utm: Transformer) -> list[str]:
    """Every point of every (valid) feature within OUTLINE_TOLERANCE_M of the task's outline."""
    reasons = []
    for i, f in enumerate(features):
        pts = [p for ring in ([f["geometry"]["coordinates"]] if f["geometry"]["type"] == "LineString"
                              else f["geometry"]["coordinates"]) for p in ring]
        xs, ys = to_utm.transform([p[0] for p in pts], [p[1] for p in pts])
        far = float(shapely.distance(outline_utm, shapely.points(list(zip(xs, ys)))).max())
        if not far <= OUTLINE_TOLERANCE_M:  # also catches inf from coordinates out of range
            reasons.append(f"feature {i}: a point lies {far:.0f} m from the task outline "
                           f"({OUTLINE_TOLERANCE_M:.0f} m allowed)")
    return reasons


# ── The router ─────────────────────────────────────────────────────────────────

def make_router(s) -> APIRouter:
    """Lines mode's routes for the settings `s` (server.Settings). Creates the campaign now if it can."""
    try:
        from .server import REPO_ROOT, _is_line, atomic_write, etag_of, if_match_ok, read_body
    except ImportError:
        from server import REPO_ROOT, _is_line, atomic_write, etag_of, if_match_ok, read_body

    data_dir = s.data_dir
    private = data_dir / "campaign_private"
    log_path = data_dir / "lines_log.jsonl"
    package = REPO_ROOT / "package.json"
    tool_version = json.loads(package.read_text())["version"] if package.is_file() else None

    router = APIRouter(prefix="/api/lines")
    task_locks: dict[str, threading.Lock] = {}
    campaign_lock, log_lock = threading.Lock(), threading.Lock()
    memo: dict = {}
    sealed: dict = {}   # campaign.json, blind set, planted, once loaded

    def cached(path: Path, build):
        """build(parsed JSON), redone when the file changes."""
        st = path.stat()
        key = (st.st_mtime_ns, st.st_size)
        hit = memo.get(path)
        if hit is None or hit[0] != key:
            hit = memo[path] = (key, build(json.loads(path.read_bytes())))
        return hit[1]

    def utm() -> tuple[Transformer, Transformer]:
        city = data_dir / "city.json"
        epsg = json.loads(city.read_text()).get("epsg_utm") if city.is_file() else None
        if not isinstance(epsg, int):
            raise RuntimeError("Lines mode needs city.json with epsg_utm (the city's UTM zone).")
        return transformers(epsg)

    def to_utm(g):
        return transform(utm()[0].transform, g)

    def build_tasks(fc: dict) -> dict:
        tasks = {}
        for f in fc.get("features", []):
            p = f.get("properties") or {}
            tid = p.get("id")
            if not (isinstance(tid, str) and TASK_ID_RE.fullmatch(tid)) or tid in tasks:
                raise RuntimeError(f"tasks.geojson: task id {tid!r} is not a unique [A-Za-z0-9_-]{{1,64}} string.")
            outline = shape(f["geometry"])
            tasks[tid] = {"type": p.get("type"), "street": p.get("street"), "outline": outline,
                          "outline_utm": to_utm(outline)}
        return tasks

    def tasks() -> dict:
        path = data_dir / "tasks.geojson"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="tasks.geojson not found in the data folder.")
        return cached(path, build_tasks)

    def build_prefill(fc: dict) -> dict:
        """{task: [feature]} with each piece unique."""
        by_task, seen_pieces = {}, set()
        for f in fc.get("features", []):
            p = f.get("properties") or {}
            if p.get("kind") not in KINDS or p["kind"] == "mark" or f["geometry"]["type"] != KINDS[p["kind"]]:
                raise RuntimeError(f"lines_prefill.geojson: piece {p.get('piece')!r} has a bad kind or geometry.")
            if not isinstance(p.get("piece"), str) or p["piece"] in seen_pieces:
                raise RuntimeError(f"lines_prefill.geojson: piece {p.get('piece')!r} is missing or not unique.")
            seen_pieces.add(p["piece"])
            by_task.setdefault(p.get("task"), []).append(f)
        return by_task

    def prefill() -> dict:
        path = data_dir / "lines_prefill.geojson"
        return cached(path, build_prefill) if path.is_file() else {}

    def campaign() -> tuple[dict, set, dict]:
        """(campaign.json, blind task ids, planted changes by task); created once from the settings."""
        with campaign_lock:
            if not sealed:
                path = data_dir / "campaign.json"
                if not path.is_file():
                    create_campaign(path)
                c = json.loads(path.read_bytes())
                blind_bytes = (private / "blind.json").read_bytes()
                if etag_of(blind_bytes).strip('"') != c["blind_sha256"]:
                    raise RuntimeError("campaign_private/blind.json does not match campaign.json's blind_sha256.")
                sealed.update(campaign=c, blind=set(json.loads(blind_bytes)["tasks"]),
                              planted=json.loads((private / "planted.json").read_bytes()))
            return sealed["campaign"], sealed["blind"], sealed["planted"]

    def create_campaign(path: Path) -> None:
        task_ids = tasks()   # 404 first when there are no tasks
        # The campaign is sealed once: drawn without the starting lines, it would never plant an error.
        if s.lines_planted_share > 0 and not (data_dir / "lines_prefill.geojson").is_file():
            raise RuntimeError("lines_prefill.geojson is missing: put it in the data folder before the first start "
                               "(the campaign is drawn once), or set LINES_PLANTED_SHARE=0.")
        pieces = {f["properties"]["piece"]: (task, f["properties"]["kind"], to_utm(shape(f["geometry"])))
                  for task, fs in prefill().items() for f in fs}
        blind, planted = draw_campaign(task_ids, pieces, s.lines_seed, s.lines_blind_share, s.lines_planted_share)
        blind_bytes = json.dumps({"seed": s.lines_seed, "share": s.lines_blind_share, "tasks": blind}).encode()
        private.mkdir(parents=True, exist_ok=True)
        atomic_write(private / "blind.json", blind_bytes)
        atomic_write(private / "planted.json", json.dumps(planted, indent=1).encode())
        # campaign.json last: its presence means the campaign exists.
        atomic_write(path, json.dumps({
            "created": now(), "seed": s.lines_seed, "blind_share": s.lines_blind_share,
            "planted_share": s.lines_planted_share, "planted_shift_m": SHIFT_SIZES_M,
            "planted_length_m": LENGTH_CHANGE_M, "blind_sha256": etag_of(blind_bytes).strip('"'),
        }, indent=1).encode())

    def task_or_404(tid: str) -> dict:
        # The id never reaches a path unless it is a listed task, so no route can read outside lines/<id>/.
        if not TASK_ID_RE.fullmatch(tid) or tid not in tasks():
            raise HTTPException(status_code=404, detail="Task not found.")
        return tasks()[tid]

    def lock(tid: str) -> threading.Lock:
        return task_locks.setdefault(tid, threading.Lock())

    def saved_versions(tid: str) -> list[int]:
        folder = data_dir / "lines" / tid
        return sorted(int(p.stem) for p in folder.glob("*.json") if VERSION_RE.fullmatch(p.name)) \
            if folder.is_dir() else []

    def version_path(tid: str, n: int) -> Path:
        return data_dir / "lines" / tid / f"{n:06d}.json"

    def version0(tid: str) -> dict:
        _, blind, planted = campaign()
        changes = {c["piece"]: c for c in planted.get(tid, [])}
        features = []
        for f in ([] if tid in blind else prefill().get(tid, [])):
            p, geometry = f["properties"], f["geometry"]
            if p["piece"] in changes:
                g = transform(utm()[1].transform, plant(to_utm(shape(geometry)), changes[p["piece"]]))
                geometry = json.loads(json.dumps(mapping(shapely.transform(g, lambda xy: xy.round(8)))))
            features.append({"type": "Feature", "geometry": {"type": geometry["type"],
                                                             "coordinates": geometry["coordinates"]},
                             "properties": {"kind": p["kind"], "piece": p["piece"],
                                            "prov": ["start"] * len(vertices(geometry)), "note": ""}})
        return {"task": tid, "version": 0, "blind": tid in blind, "state": "new", "labeller": None,
                "saved": None, "timing": [], "features": features}

    def current(tid: str) -> tuple[int, dict, bytes | None, str]:
        """(version, document, file bytes or None for version 0, ETag)."""
        versions = saved_versions(tid)
        if not versions:
            return 0, version0(tid), None, V0_ETAG
        body = version_path(tid, versions[-1]).read_bytes()
        return versions[-1], json.loads(body), body, etag_of(body)

    def write_version(tid: str, doc: dict) -> bytes:
        data = json.dumps(doc).encode()
        target = version_path(tid, doc["version"])
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, data)
        return data

    def log(labeller, tid, action, from_version, to_version, checks=None) -> None:
        row = {"time": now(), "labeller": labeller, "task": tid, "action": action,
               "from_version": from_version, "to_version": to_version, "checks": checks}
        with log_lock, log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def read_opened() -> set:
        if not log_path.is_file():
            return set()
        rows = []
        for line in log_path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass  # a line cut by a crash
        return {r.get("task") for r in rows if isinstance(r, dict) and r.get("action") == "open"}

    opened = read_opened()

    def need_if_match(if_match: str | None) -> str:
        if not if_match:
            raise HTTPException(status_code=428, detail="If-Match header required: send the ETag you loaded.")
        return if_match

    def stale(if_match: str, tag: str) -> None:
        if not if_match_ok(if_match, tag):
            raise HTTPException(status_code=412, detail="The task changed since it was loaded. Reload it.")

    def answer(doc: dict, data: bytes) -> Response:
        return Response(json.dumps({"version": doc["version"]}), media_type="application/json",
                        headers={"ETag": etag_of(data)})

    def feature_reasons(features: list, task: dict) -> tuple[list[str], list[dict]]:
        reasons, clean = [], []
        for i, f in enumerate(features):
            why, cleaned = check_feature(f, _is_line)
            reasons += [f"feature {i}: {w}" for w in why]
            clean.append(cleaned)
        if not reasons:
            reasons = outline_reasons(clean, task["outline_utm"], utm()[0])
        return reasons, clean

    # Create the campaign at start when the tasks are there; a bad tasks or prefill file stops the server here.
    if (data_dir / "tasks.geojson").is_file():
        campaign()

    @router.get("/tasks")
    def list_tasks() -> dict:
        c, _, _ = campaign()
        out = []
        for tid, t in tasks().items():
            versions = saved_versions(tid)
            state = json.loads(version_path(tid, versions[-1]).read_bytes())["state"] if versions else "new"
            # No blind flag here: the page learns it only for the task it opens (docs/lines.md).
            out.append({"id": tid, "type": t["type"], "street": t["street"], "state": state, "version": versions[-1] if versions else None,
                        "bbox": list(t["outline"].bounds), "outline": mapping(t["outline"])})
        return {"campaign": c, "tasks": out}

    @router.get("/task/{tid}")
    def get_task(tid: str, request: Request) -> Response:
        task_or_404(tid)
        with lock(tid):
            n, doc, body, tag = current(tid)
            if tid not in opened:
                opened.add(tid)
                log(request.state.user, tid, "open", n, n)
        return Response(body or json.dumps(doc).encode(), media_type="application/json",
                        headers={"ETag": tag, "Cache-Control": "no-cache"})

    @router.put("/task/{tid}")
    async def save_task(tid: str, request: Request) -> Response:
        task = task_or_404(tid)
        if_match = need_if_match(request.headers.get("if-match"))
        raw = await read_body(request, MAX_BYTES)
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise HTTPException(status_code=400, detail="Body is not valid JSON.")
        reasons = []
        if not isinstance(body, dict):
            body = {}
            reasons.append("the body must be an object with timing and features")
        # The labeller is the logged-in account (accounts.py), never a name sent in the body.
        labeller, timing, features = request.state.user, body.get("timing"), body.get("features")
        if not (isinstance(timing, list) and all(
                isinstance(t, dict) and all(isinstance(t.get(k), str) for k in ("task", "start", "end"))
                for t in timing)):
            reasons.append("timing must be a list of {task, start, end} strings")
        if not isinstance(features, list):
            reasons.append("features must be a list")
        if reasons:
            return JSONResponse({"reasons": reasons}, status_code=400)

        def check_and_write():
            reasons, clean = feature_reasons(features, task)
            if reasons:
                return JSONResponse({"reasons": reasons}, status_code=400)
            with lock(tid):
                n, doc, _, tag = current(tid)
                if doc["state"] == "submitted":
                    raise HTTPException(status_code=409, detail="The task is submitted: restore a version first.")
                stale(if_match, tag)
                new = {"task": tid, "version": n + 1, "blind": doc["blind"], "state": "in_progress",
                       "labeller": labeller, "saved": now(), "timing": timing, "features": clean, "action": "save"}
                data = write_version(tid, new)
                log(labeller, tid, "save", n, n + 1)
            return answer(new, data)

        return await run_in_threadpool(check_and_write)

    @router.post("/task/{tid}/submit")
    def submit_task(tid: str, request: Request, if_match: str | None = Header(None)) -> Response:
        task = task_or_404(tid)
        if_match = need_if_match(if_match)
        _, _, planted = campaign()
        with lock(tid):
            n, doc, _, tag = current(tid)
            if doc["state"] == "submitted":
                raise HTTPException(status_code=409, detail="The task is already submitted.")
            stale(if_match, tag)
            reasons, _ = feature_reasons(doc["features"], task)
            if not any(f["properties"]["kind"] != "mark" for f in doc["features"]):
                reasons.append("Draw at least one line before submitting.")
            served = {c["piece"]: c for c in planted.get(tid, [])}
            checks = []
            if served:
                starts = {f["properties"]["piece"]: shape(f["geometry"]) for f in prefill().get(tid, [])}
                for piece, change in served.items():
                    current_pieces = [(to_utm(shape(f["geometry"])), f["properties"].get("prov"))
                                      for f in doc["features"] if f["properties"].get("piece") == piece]
                    ok = noticed(change, plant(to_utm(starts[piece]), change), current_pieces)
                    checks.append({**change, "noticed": ok})
                if not all(c["noticed"] for c in checks):
                    reasons.append(UNCHECKED)
            user = request.state.user
            if reasons:
                log(user, tid, "submit", n, None, checks)
                return JSONResponse({"reasons": reasons}, status_code=422)
            new = {**doc, "version": n + 1, "state": "submitted", "labeller": user, "saved": now(), "action": "submit"}
            data = write_version(tid, new)
            log(user, tid, "submit", n, n + 1, checks)
        return answer(new, data)

    @router.get("/task/{tid}/history")
    def history(tid: str) -> list:
        task_or_404(tid)
        out = []
        for n in saved_versions(tid):
            d = json.loads(version_path(tid, n).read_bytes())
            out.append({"version": n, "saved": d["saved"], "labeller": d["labeller"], "state": d["state"],
                        "action": d.get("action")})
        return out

    @router.post("/task/{tid}/restore/{version}")
    def restore(tid: str, version: int, request: Request, if_match: str | None = Header(None)) -> Response:
        task_or_404(tid)
        if_match = need_if_match(if_match)
        with lock(tid):
            n, doc, _, tag = current(tid)
            stale(if_match, tag)
            if version == 0:
                source = version0(tid)
            elif 1 <= version <= n and version_path(tid, version).is_file():
                source = json.loads(version_path(tid, version).read_bytes())
            else:
                raise HTTPException(status_code=404, detail="No such version.")
            labeller = request.state.user
            # The time already worked stays: only the drawing goes back.
            new = {**source, "version": n + 1, "state": "in_progress", "labeller": labeller, "saved": now(),
                   "timing": doc["timing"], "action": "restore"}
            data = write_version(tid, new)
            log(labeller, tid, "restore", n, n + 1)
        return answer(new, data)

    @router.get("/export")
    def export() -> dict:
        c, _, _ = campaign()
        city = data_dir / "city.json"
        area = json.loads(city.read_text()).get("name") if city.is_file() else None
        done, timing, people, features = [], [], set(), []
        for tid in tasks():
            versions = saved_versions(tid)
            if not versions:
                continue
            doc = json.loads(version_path(tid, versions[-1]).read_bytes())
            if doc["state"] != "submitted":
                continue
            done.append(tid)
            timing += doc["timing"]
            people.add(doc["labeller"])
            for f in doc["features"]:
                p = f["properties"]
                props = {"kind": p["kind"], "note": p.get("note", ""), "by": doc["labeller"], "task": tid,
                         "blind": doc["blind"]}
                if p["kind"] == "mark":
                    props.update(seen=p["seen"], unsure=p.get("unsure", False))
                else:
                    props["prov"] = p["prov"]
                    if "piece" in p:
                        props["piece"] = p["piece"]
                    props["length_m"] = round(to_utm(shape(f["geometry"])).length, 2)
                features.append({"type": "Feature", "geometry": f["geometry"], "properties": props})
        return {"type": "FeatureCollection",
                "metadata": {"area": area,
                             "labeller": "several" if len(people) > 1 else next(iter(people), ""),
                             "reference": "v3", "guide": "docs/REFERENCE_V3_GUIDE_2026-12-04.md",
                             "frame": "Cook County servers (the orthophoto as served): NAD83 + (-0.48 m east, "
                                      "+0.86 m north); walk2net.evaluate.reference.drawn moves it into NAD83",
                             "done": done, "timing": timing, "saved": now(), "tool": "stewards-lines",
                             "tool_version": tool_version, "campaign_sha256": c["blind_sha256"]},
                "features": features}

    return router
