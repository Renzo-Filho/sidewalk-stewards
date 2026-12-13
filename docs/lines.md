# Lines mode: the shared contract

Lines mode draws edge lines block by block, for a reference that methods are scored against. It covers the curb, the back of the paving, the paving's edge at a parkway, and painted crosswalks. This page fixes the data, the API and the export that the server, the page and the pipeline share. Change it only in its own pull request.

## Kinds and seen marks

| `kind` | Geometry | Meaning |
|---|---|---|
| `curb` | LineString | The curb line |
| `back` | LineString | The back of the paving |
| `parkway` | LineString | The paving's edge at a parkway (grass strip) |
| `crosswalk` | Polygon | A painted crosswalk |
| `mark` | Polygon (a box) | A stretch seen badly: `seen` is `trees` (under trees), `hidden` (behind a vehicle or in shadow) or `visible`. `unsure: true` flags a stretch the person is unsure of; a `visible` mark needs `unsure: true` |

**Frame.** Everything is in WGS84 (EPSG:4326), in the frame of the photo as the County's server serves it. The export's `metadata.frame` says so. The starting lines must be in that frame too: they come from Tile2Net run on that photo.

## Data folder (additions)

```
DATA_DIR/
  tasks.geojson               FeatureCollection, one Polygon per task.
                              properties: id (string, [A-Za-z0-9_-]{1,64}), type ("block" | "corner"), street (string)
  lines_prefill.geojson       FeatureCollection of starting lines, before any planted error.
                              properties: task (task id), kind (curb | back | parkway | crosswalk), piece (string, unique in the file)
  campaign.json               written once by the server when the campaign is created (see below); public
  campaign_private/           never served
    blind.json                {"seed": int, "share": float, "tasks": [task ids, sorted]}
    planted.json              {"<task id>": [{"piece": str, "type": "shift" | "shorten" | "lengthen",
                                              "size_m": float, "side": 1 | -1 (shift), "end": "start" | "end" (length)}]}
  lines/<task id>/<version>.json   one file per saved version; version is an integer, 1, 2, ... (zero-padded to 6 digits in the name)
  lines_log.jsonl             one JSON object per line: {"time", "labeller", "task", "action", "from_version", "to_version", "checks"}
                              action: "open" | "save" | "submit" | "restore"; checks: the submit checks (null otherwise)
  reference_frozen.json       written by hand once the reference is frozen; until then the bias report
                              (backend/pipeline/bias_report.py) withholds its anchoring comparison
```

`campaign.json`:

```json
{"created": "2026-12-13T12:00:00Z", "seed": 1213, "blind_share": 0.2, "planted_share": 0.1,
 "planted_shift_m": [0.5, 1, 2], "planted_length_m": 3, "blind_sha256": "<sha256 hex of campaign_private/blind.json's bytes>"}
```

The server creates the campaign at start if `campaign.json` is missing and `tasks.geojson` exists, from the settings `LINES_SEED` (default 1213), `LINES_BLIND_SHARE` (0.2) and `LINES_PLANTED_SHARE` (0.1). After that it never changes them. The blind tasks are `round(share × number of tasks)` drawn with Python's `random.Random(seed).sample` from the sorted task ids. The planted pieces are drawn the same way, from the prefilled tasks' pieces with seed `seed + 1`. Each planted piece gets a type and size drawn from the same generator. A change can only be planted where the piece is long enough: shortening needs a piece longer than 2 × 3 m, and crosswalks are only ever shifted.

A task version (`lines/<task>/<version>.json`):

```json
{"task": "morgan-b3", "version": 4, "blind": false, "state": "in_progress", "labeller": "renzo",
 "saved": "2026-12-13T12:00:00Z", "timing": [{"task": "morgan-b3", "start": "...", "end": "..."}],
 "features": [{"type": "Feature", "geometry": {...},
               "properties": {"kind": "curb", "piece": "p17", "prov": ["start", "moved", "new"], "note": ""}}]}
```

- `state` is `"in_progress"` or `"submitted"`; version 0, built by the server and never written, is `"new"` with `labeller` and `saved` null, `timing` empty and the ETag `"v0"`.
- `action` (`save`, `submit` or `restore`) says what made the version.
- A save keeps only the properties listed here. A refused save answers 400 `{"reasons": [...]}`.
- `labeller` is the logged-in account (README, "Accounts") that made the version: the one who saved, submitted or restored it. The page never sends it, and a name in the body is ignored.
- Submit takes no body: it checks and seals the current version, so the page saves first.
- `prov` has one entry per vertex: per point for a LineString, and per point of the outer ring for a Polygon, the closing point included.
  - `start`: the starting line's point, not moved.
  - `moved`: the starting line's point, moved.
  - `new`: added by the person.

  Marks have no `prov`. Points of a planted piece count as `start` until moved; the page does not know a piece was planted.
- `piece` is kept from the starting line, and is absent on new pieces. Splitting a piece keeps the id on both halves.

## API (behind the page's password, like the rest)

| Method and path | Behaviour |
|---|---|
| `GET /api/lines/tasks` | `{"campaign": <campaign.json>, "tasks": [{"id", "type", "street", "state": "new" \| "in_progress" \| "submitted", "version": int \| null, "bbox": [w, s, e, n], "outline": <GeoJSON geometry>}]}`. The page draws `outline`, the shape the 30 m check uses. The list says nothing of which tasks are blind, so nobody can pick the prefilled ones in advance: only an opened task carries its `blind` flag, and opening is logged |
| `GET /api/lines/task/{id}` | The current version, with `ETag` (quoted sha256 of the version file's bytes). A task never opened returns version 0, which is never written: for a prefilled task, its starting pieces with the planted errors applied and `prov` all `start`; for a blind task, no features. ETag of version 0 is `"v0"`. Logs `open` the first time |
| `PUT /api/lines/task/{id}` | Body `{"timing", "features"}`; the labeller is the logged-in account. `If-Match` is required: 428 without it, 412 if out of date. Each feature is validated: kind, geometry type, finite coordinates, `prov` length, `seen` values, every point within 30 m of the task outline. Answers 400 with the reasons, or 413 above 5 MB. On success it writes the next version and answers `{"version": n}` with the new `ETag`. A submitted task cannot be saved (409) until it is restored |
| `POST /api/lines/task/{id}/submit` | Needs `If-Match` for the current version. Checks: at least one line; every point inside the outline (30 m tolerance); every planted piece noticed. On success: the state becomes `submitted` (a new version), 200 `{"version": n}`. Otherwise 422 `{"reasons": [...]}`. A reason never names which piece was planted; it says "a starting line was left unchecked: look again at every line". Each planted check is logged |
| `GET /api/lines/task/{id}/history` | `[{"version", "saved", "labeller", "state", "action"}]` |
| `POST /api/lines/task/{id}/restore/{version}` | Needs `If-Match` for the current version. Copies that version's drawing to a new version with state `in_progress`, keeping the current version's `timing` (time worked is never lost); logs `restore`. Version 0 can be restored. Restoring is how a submitted task is opened again |
| `GET /api/lines/export` | Every submitted task's latest version as one FeatureCollection in `trace.html`'s format (below) |

**Noticed** (planted errors): a planted piece is noticed when any of these holds:
- the submitted features no longer contain that `piece`;
- one of its points has `prov` `moved`;
- for a shift, its geometry moved by more than 0.2 m on average;
- for a length change, its changed end moved by more than 1 m.

## Export (`GET /api/lines/export`)

`trace.html`'s format, so `experiments.ref3_progress` and `walk2net.evaluate.reference` in the research repository read it unchanged.

```json
{"type": "FeatureCollection",
 "metadata": {"area": "<city.json name>", "labeller": "<labeller, or 'several'>", "reference": "v3",
              "guide": "docs/REFERENCE_V3_GUIDE_2026-12-04.md",
              "frame": "Cook County servers (the orthophoto as served): NAD83 + (-0.48 m east, +0.86 m north); walk2net.evaluate.reference.drawn moves it into NAD83",
              "done": [submitted task ids], "timing": [all intervals], "saved": "<ISO time>",
              "tool": "stewards-lines", "tool_version": "<package.json version>", "campaign_sha256": "<blind_sha256>"},
 "features": [{"type": "Feature", "geometry": {...},
               "properties": {"kind", "note", "by", "task", "blind", "prov", "piece", "seen", "unsure", "length_m"}}]}
```

- `seen` and `unsure` appear on marks only.
- `length_m` is given on lines and crosswalks (a crosswalk's outline), in metres, measured in the city's UTM zone; never on marks.
- `by` is the labeller of the task's latest version.

## Page

- **Lines mode** is a third mode beside polygons and network. It lists the tasks and opens one at a time.
- **The County's 2025 photo comes live:** a raster source from `https://img.cookcountyil.gov/imagery/rest/services/CookOrtho2025/ImageServer/exportImage` (bbox in EPSG:3857, 256 px, `format=jpgpng`), up to zoom 21. Production adds `img.cookcountyil.gov` to the CSP's `img-src`. The data folder's own photo tiles stay visible under it: they were fetched from the same server with the same request and not resampled, so they are in the same frame, and an outage of the County's server still leaves zoom 19.
- **When the open task is blind,** every model layer is removed from the map's style, and Street View is disabled. The model layers are Tile2Net's polygons and network, the suggestions, the heat map and the tile borders.
- **Undo and redo** work inside the task. **History** restores a version.
- **The timer** works as `trace.html`'s: drawing is blocked while it is paused, and intervals are `{task, start, end}`.
