"""Lines mode's bias report: planted errors noticed, the share of points left as Tile2Net drew them, minutes per 100 m.

    python backend/pipeline/bias_report.py --data ~/stewards/data/mycity --export lines_export.geojson [--json]

Reads DATA_DIR/lines_log.jsonl and lines_prefill.geojson, and the export (the page's Export button, or
GET /api/lines/export). The rules are in backend/pipeline/README.md ("Bias report").

The anchoring comparison (how much closer the corrected lines sit to Tile2Net than the blind ones) scores Tile2Net
against the drawing, so it is withheld until DATA_DIR/reference_frozen.json exists: write that file by hand only once
the reference is frozen.
"""
import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

LINES = ("curb", "back", "parkway")      # the kinds measured in metres for the pace
PROV = ("start", "moved", "new")
FROZEN = "reference_frozen.json"


def read_json_lines(path: Path) -> list:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass   # a line cut by a crash
    return [r for r in rows if isinstance(r, dict)]


def ratio(n, d, digits=3):
    return round(n / d, digits) if d else None


# ── Planted errors ───────────────────────────────────────────────────────────

def planted(log: list, kind_of: dict) -> dict:
    """Each planted piece's first check: later submits follow the 'left unchecked' message, so they are prompted."""
    first, refused = {}, 0
    for r in log:
        if r.get("action") != "submit" or not r.get("checks"):
            continue
        if not all(c["noticed"] for c in r["checks"]):
            refused += 1
        for c in r["checks"]:
            first.setdefault((r["task"], c["piece"]), {**c, "kind": kind_of.get(c["piece"]), "by": r.get("labeller")})
    groups = {"size": lambda c: f"{c['type']} {c['size_m']:g} m", "kind": lambda c: c["kind"],
              "person": lambda c: c["by"]}
    out = {"checked": len(first), "noticed": sum(c["noticed"] for c in first.values()),
           "submits_refused_for_unchecked_lines": refused}
    for name, key in groups.items():
        tally: dict = {}
        for c in first.values():
            t = tally.setdefault(str(key(c)), [0, 0])
            t[0] += c["noticed"]
            t[1] += 1
        out[f"by_{name}"] = {k: {"noticed": n, "checked": m, "share": ratio(n, m)} for k, (n, m) in sorted(tally.items())}
    return out


# ── Provenance ───────────────────────────────────────────────────────────────

def provenance(features: list) -> dict:
    """Shares of points start / moved / new on prefilled tasks, by kind and by person (blind tasks are all new)."""
    out: dict = {"by_kind": {}, "by_person": {}}
    for f in features:
        p = f["properties"]
        if p["kind"] == "mark" or p.get("blind"):
            continue
        for group, key in (("by_kind", p["kind"]), ("by_person", p["by"]), ("by_kind", "all")):
            counts = out[group].setdefault(key, dict.fromkeys(PROV, 0))
            for v in p["prov"]:
                counts[v] += 1
    if "all" in out["by_kind"]:
        out["by_kind"]["all"] = out["by_kind"].pop("all")   # last in the table
    for group in out.values():
        for key, counts in group.items():
            total = sum(counts.values())
            group[key] = {"points": total, **{v: ratio(counts[v], total) for v in PROV}}
    return out


# ── Pace ─────────────────────────────────────────────────────────────────────

def minutes_by_task(timing: list) -> dict:
    out: dict = {}
    for t in timing:
        start = datetime.fromisoformat(t["start"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(t["end"].replace("Z", "+00:00"))
        out[t["task"]] = out.get(t["task"], 0) + max((end - start).total_seconds(), 0) / 60
    return out


def pace(export: dict) -> dict:
    """Minutes per 100 m of line drawn (curb, back, parkway), blind against prefilled, and by person.
    A task without timed minutes is counted as untimed and left out of the pace."""
    minutes = minutes_by_task(export["metadata"].get("timing", []))
    tasks: dict = {}
    for f in export["features"]:
        p = f["properties"]
        t = tasks.setdefault(p["task"], {"blind": p["blind"], "by": p["by"], "metres": 0.0})
        if p["kind"] in LINES:
            t["metres"] += p["length_m"]
    out: dict = {"untimed_tasks": sorted(tid for tid in tasks if not minutes.get(tid))}
    for group, key in (("by_mode", lambda t: "blind" if t["blind"] else "prefilled"), ("by_person", lambda t: t["by"])):
        sums: dict = {}
        for tid, t in tasks.items():
            if minutes.get(tid):
                s = sums.setdefault(key(t), [0, 0.0, 0.0])
                s[0] += 1
                s[1] += minutes[tid]
                s[2] += t["metres"]
        out[group] = {k: {"tasks": n, "minutes": round(m, 1), "metres": round(d, 1),
                          "min_per_100m": ratio(100 * m, d, 1)} for k, (n, m, d) in sorted(sums.items())}
    return out


# ── Anchoring (only once the reference is frozen) ────────────────────────────

def anchoring(data: Path, export: dict, prefill: dict) -> dict:
    """Distance from each submitted line point to Tile2Net's starting line of the same kind in the same task:
    median over blind tasks against prefilled ones. The difference is the pull towards Tile2Net."""
    from pyproj import Transformer
    from shapely.geometry import Point, shape
    from shapely.ops import transform, unary_union

    epsg = json.loads((data / "city.json").read_text())["epsg_utm"]
    to_utm = Transformer.from_crs(4326, epsg, always_xy=True).transform
    starts: dict = {}
    for f in prefill["features"]:
        p = f["properties"]
        if p["kind"] in LINES:
            starts.setdefault((p["task"], p["kind"]), []).append(transform(to_utm, shape(f["geometry"])))
    starts = {k: unary_union(v) for k, v in starts.items()}
    dist: dict = {"blind": [], "prefilled": []}
    for f in export["features"]:
        p = f["properties"]
        start = starts.get((p["task"], p["kind"]))
        if p["kind"] in LINES and start is not None:
            line = transform(to_utm, shape(f["geometry"]))
            dist["blind" if p["blind"] else "prefilled"] += [start.distance(Point(xy)) for xy in line.coords]
    med = {k: round(statistics.median(v), 2) if v else None for k, v in dist.items()}
    return {"median_m": med, "points": {k: len(v) for k, v in dist.items()},
            "prefilled_minus_blind_m": round(med["prefilled"] - med["blind"], 2) if None not in med.values() else None}


# ── Report ───────────────────────────────────────────────────────────────────

def report(data: Path, export: dict) -> dict:
    log_path, prefill_path = data / "lines_log.jsonl", data / "lines_prefill.geojson"
    prefill = json.loads(prefill_path.read_text()) if prefill_path.is_file() else {"features": []}
    kind_of = {f["properties"]["piece"]: f["properties"]["kind"] for f in prefill["features"]}
    log = read_json_lines(log_path) if log_path.is_file() else []
    tasks = {f["properties"]["task"]: f["properties"]["blind"] for f in export["features"]}
    out = {"export_saved": export["metadata"].get("saved"), "campaign_sha256": export["metadata"].get("campaign_sha256"),
           "submitted_tasks": {"blind": sum(tasks.values()), "prefilled": len(tasks) - sum(tasks.values())},
           "planted": planted(log, kind_of), "provenance": provenance(export["features"]), "pace": pace(export)}
    frozen = data / FROZEN
    out["anchoring"] = anchoring(data, export, prefill) if frozen.is_file() else \
        f"withheld: it scores Tile2Net against the drawing, so it waits until {FROZEN} exists (reference frozen)"
    return out


def table(rows: dict, columns: list, first: str) -> str:
    lines = [f"| {first} | " + " | ".join(columns) + " |", "|---" * (len(columns) + 1) + "|"]
    lines += [f"| {k} | " + " | ".join("" if v.get(c) is None else str(v[c]) for c in columns) + " |"
              for k, v in rows.items()]
    return "\n".join(lines)


def markdown(r: dict) -> str:
    p, prov, pc = r["planted"], r["provenance"], r["pace"]
    parts = [
        "# Bias report",
        f"Export saved {r['export_saved']}; campaign {r['campaign_sha256']}. Submitted tasks: "
        f"{r['submitted_tasks']['prefilled']} prefilled, {r['submitted_tasks']['blind']} blind.",
        "## Planted errors noticed (first check of each piece)",
        f"{p['noticed']} of {p['checked']} noticed. Submits refused for an unchecked line: "
        f"{p['submits_refused_for_unchecked_lines']}.",
        table(p["by_size"], ["noticed", "checked", "share"], "Change"),
        table(p["by_kind"], ["noticed", "checked", "share"], "Kind"),
        table(p["by_person"], ["noticed", "checked", "share"], "Person"),
        "## Points by origin, prefilled tasks (share of points)",
        table(prov["by_kind"], ["points", *PROV], "Kind"),
        table(prov["by_person"], ["points", *PROV], "Person"),
        "## Minutes per 100 m of line drawn (curb, back, parkway)",
        table(pc["by_mode"], ["tasks", "minutes", "metres", "min_per_100m"], "Tasks"),
        table(pc["by_person"], ["tasks", "minutes", "metres", "min_per_100m"], "Person"),
        f"Untimed tasks, left out: {', '.join(pc['untimed_tasks']) or 'none'}.",
        "## Anchoring",
    ]
    a = r["anchoring"]
    parts.append(a if isinstance(a, str) else
                 f"Median distance to Tile2Net's starting line: blind {a['median_m']['blind']} m "
                 f"({a['points']['blind']} points), prefilled {a['median_m']['prefilled']} m "
                 f"({a['points']['prefilled']} points); prefilled minus blind {a['prefilled_minus_blind_m']} m.")
    return "\n\n".join(parts) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True, type=Path, help="the city's data folder")
    ap.add_argument("--export", required=True, type=Path, help="the lines export (GeoJSON)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    a = ap.parse_args(argv)
    export = json.loads(a.export.read_text())
    if export.get("metadata", {}).get("tool") != "stewards-lines":
        sys.exit(f"{a.export} is not a Stewards lines export (metadata.tool is not stewards-lines).")
    r = report(a.data, export)
    print(json.dumps(r, indent=1) if a.json else markdown(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
