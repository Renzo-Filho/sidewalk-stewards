# Changelog

All notable changes to this fork are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed
- Polygons mode now says why Train or Apply model failed, in the server's words (for example "No trained model in the data folder. Train one first."), instead of "HTTP 400", "Training failed" or "Error — check console". A failed script shows the last line of its output.
- After training, the page says how to use the new model: select tiles with ⇧ held, then press Apply model. Training alone does not change the map.

## [2.0.0-rc.1] - 2026-12-13

Release candidate of lines mode, for a timed test before 2.0.0. Lines mode draws the reference's edge lines block by block, with controls on bias: a sealed blind sample, planted errors checked at submit, a record of where every point came from, and a bias report.

### Added
- Lines mode's API (`backend/lines.py`, docs/lines.md): the task list, task versions with `ETag`/`If-Match`, the sealed campaign (blind tasks and planted errors drawn once from `LINES_SEED`, `LINES_BLIND_SHARE` and `LINES_PLANTED_SHARE`, kept in `campaign_private/` and never served), version 0 with the planted errors applied in the city's UTM zone, checked saves (400, 409, 412, 413, 428), submit with the "noticed" rule for planted errors (422 with reasons that never name the piece), history, restore, `lines_log.jsonl`, and the export in `trace.html`'s format (#26).
- Lines mode in the page (docs/lines.md, #27): a third mode beside polygons and network, switched over the map. It lists the tasks, opens one at a time and zooms to it; draws and edits the four kinds (add a line or crosswalk, move, insert or delete a point, split a line, delete a piece) and the seen marks (a visible mark needs unsure), with a note per piece; keeps each point's `prov` (start, moved, new) and each piece's `piece`; undo and redo inside the task; a timer per task as in `trace.html` (drawing blocked while paused, pauses itself after 5 minutes idle, intervals `{task, start, end}`); Save (`If-Match`; 412 offers to reload; refusals shown with the server's reasons), Submit (saves, then submits; 422 reasons shown as given), the history with Restore (version 0 included), and the export download. Unit tests for the drawing model (`src/utils/linesModel.test.js`).
- Lines mode loads the County's 2025 photo live from its image server (256 px tiles, up to zoom 21), drawn over the data folder's own photo tiles, which come from the same server in the same frame; when the County's server does not answer, the page says so and the local tiles (up to zoom 19) remain (#33). The CSP allows `img.cookcountyil.gov` in `img-src` and `connect-src` (MapLibre fetches raster tiles).
- No model layer in lines mode: the polygons and network mode's layers (Tile2Net's polygons and network, suggestions, heat map, tile borders, brush) and Street View are unmounted, so their layers and sources leave the map's style; they come back when the mode is left. A blind task refuses to open if any layer other than the base map, the photos and lines mode's own is in the style. Blind tasks say "Draw from the photo." only once opened.
- The task list (`GET /api/lines/tasks`) no longer says which tasks are blind, so nobody can pick the prefilled ones in advance; only an opened task carries its `blind` flag, and opening is logged. A blind task's history calls version 0 "empty" instead of "the starting lines".
- `docker-compose.yml` passes `LINES_SEED`, `LINES_BLIND_SHARE` and `LINES_PLANTED_SHARE` from `.env` to the API; before, values set there were ignored and the defaults used.
- `backend/requirements-dev.txt` names shapely and pyproj for the API tests. The API image copies `package.json`, whose version the export records.
- Lines mode records the logged-in account as the labeller of every open, save, submit and restore; the page's initials box is gone, and a name sent in a save is ignored.
- `backend/pipeline/prefill_lines.py` writes lines mode's `tasks.geojson` and `lines_prefill.geojson` into a prepared data folder (#25): it checks the tasks against the contract, refuses (or with `--drop-outside` drops) tasks outside the folder's tiles, and takes the starting curb, back and parkway lines from Tile2Net's sidewalk polygons, judged against OpenStreetMap's street centre lines and Tile2Net's road polygons, and the crosswalks from Tile2Net's crosswalk polygons, clipped to each task.
- `backend/pipeline/bias_report.py` reads `lines_log.jsonl`, `lines_prefill.geojson` and the export (#28): planted errors noticed at each piece's first check, by change, kind and person; the share of points left as Tile2Net drew them (start, moved, new), by kind and person; minutes per 100 m of line drawn, blind against prefilled and by person. The anchoring comparison (median distance to Tile2Net's starting line, blind against prefilled) is withheld until `reference_frozen.json` is in the data folder.

## [1.1.0] - 2026-12-13

### Added
- Accounts with a login page instead of the browser's password popup. Accounts are made only with one-time invite codes (`python accounts.py invite`; also `users`, `reset` and `remove`), so strangers who reach the page cannot sign up. Passwords are kept as salted scrypt hashes and codes as SHA-256 hashes, in `AUTH_DIR` (the Docker volume `auth`).
- Sessions are a signed cookie (HttpOnly, SameSite=Strict, 7 days, `Secure` with `COOKIE_SECURE=1`). Logging out ends the user's sessions on every device; a password reset or a removed account ends them too. Repeated wrong passwords are slowed (10 per name, 50 per address, in 15 minutes).
- The page shows who is logged in with a **Log out** button, and if the session ends mid-work it says so and opens the login in a new tab, so unsaved work is kept.

### Changed
- The API checks the session on every `/api` and `/tiles` route except `/api/health` and the login routes; Caddy sends anyone not logged in to `/login.html` (`forward_auth`). HTTP basic auth and the `BASIC_AUTH_USER` and `BASIC_AUTH_HASH` settings are removed: after updating, make your first account with an invite code (README, step 6).

## [1.0.0] - 2026-12-13

### Added
- Continuous integration: the front end is linted and built, and the API tests run, on every push and pull request.
- The API serves the city's data folder (`DATA_DIR`): `GET /api/health`, `/api/config` (from `city.json`), `/api/data/network` and `/api/data/polygons` (with a strong `ETag`), `/api/data/meta/{name}`, and the display tiles at `/tiles/{z}/{x}/{y}.jpg`, so the separate tile server is no longer needed.
- `POST /api/save-network` moved from the Vite dev server into the API, so production builds can save. It needs `If-Match` (428 without it), answers 412 when the network changed since it was loaded, limits the body to 50 MB (413), answers 409 while the model is being applied (apply would replace the save), writes atomically and keeps the previous file in `DATA_DIR/backups/`.
- API tests (`backend/tests/`, FastAPI `TestClient`, stand-in model scripts) and `backend/requirements-dev.txt`.
- City-preparation tests (`backend/tests/pipeline/`); `backend/requirements-dev.txt` gains numpy, Pillow, shapely, geopandas and rasterio for them (still no torch).
- `.env.example` with the server settings.
- Front-end unit tests (`npm test`, Node's built-in runner) for the network editor's graph functions; CI runs them.
- `backend/pipeline/prepare_city.py` prepares a city's data folder from zoom-19 photo tiles and Tile2Net's polygons, network and per-pixel probabilities: display tiles z16 to z19, model tiles, Tile2Net and confidence masks, `polygons.geojson` with suggestions made in the city's UTM zone, `network.geojson`, both measure files and `city.json`. It refuses tiles whose extent overlaps areas given with `--exclude` (for example held-out test areas). `compare_city.py` compares a prepared folder with a reference one.
- The per-tile measures and confidence masks, whose scripts were not published, rebuilt from their definitions (`backend/pipeline/measures.py`): `n_uncertain` reproduces every Dorchester record exactly; the seven `*_area` measures come from SAM 3 prompted with the field names (`--sam3`) and match the sample closely (correlation at least 0.996 per measure, median difference below 0.0001; a SAM instance near the score threshold now and then differs).
- Docker deployment (`docker-compose.yml`, `docker/`): `web` serves the built page with Caddy behind HTTP basic auth (bcrypt hash in `.env`) with security headers, and proxies `/api` and `/tiles` to `api`; `api` runs the server without `--reload` on a CUDA 13.2 PyTorch image with Tile2Net installed from a fixed commit, as a non-root user, with the GPU and the data folder mounted. Published on `127.0.0.1:8080` by default, for use through an SSH tunnel (S4, S5).
- `backend/pipeline/build_dorchester.py` builds the Dorchester sample data folder from the release asset `stewards_files.zip` and `samples/dorchester/`, the steps the README pointed to but did not give. It adds the 246 display tiles the asset lacks (parents of tiles with a missing child, black where the child is missing) and writes `city.json` and `READY`; the result matches the hand-assembled sample file for file.
- Deployment settings in `.env.example` (`BIND_ADDRESS`, `PORT`, `DATA_PATH`, `STEWARDS_UID`/`STEWARDS_GID`, `BASIC_AUTH_USER`, `BASIC_AUTH_HASH`, `VITE_GOOGLE_MAPS_KEY`).

### Changed
- The API image is reproducible (#16): `backend/constraints.txt` fixes the version of every package that `requirements.txt` and Tile2Net add to the base image (163 pins from the tested image's `pip freeze`), and the base image's filelock, setuptools and dnspython are raised to 4.5.2, 84.2.1 and 2.9.2. `pip-audit` of the image finds no known vulnerabilities.
- Both containers run with `no-new-privileges` and without Linux capabilities (`cap_drop: ALL`); the GPU, the page and the API work unchanged. `.dockerignore` keeps `.env` files out of the build context in every folder, not only the root.
- The model scripts moved from `backend/stewards_files/boston/stewards_scripts/` to `backend/stewards_scripts/`. The README's data step (`rm -rf backend/stewards_files`) deleted them.
- The Dorchester sample (`network.geojson`, `polygons.geojson`, `meta/`) moved from `public/` to `samples/dorchester/`, so production builds no longer ship it.
- Server settings come from the environment or `.env`: `DATA_DIR`, `SCRIPTS_DIR`, `CORS_ORIGINS`, `TRAIN_EPOCHS`, `PYTHON_BIN`, all with defaults and relative paths allowed. They replace the per-file absolute paths (`TILES_DIR`, `T2N_DIR`, `CONF_DIR`, `ORIGINAL_*`, `OUTPUT_*`, `TRAINED_MODEL_OUTPUT`, `SCRIPT_PATH`, `HELPERS_PATH`); the server no longer fails at start when one is missing.
- Training and apply answer 409 while any training or apply job runs. Each training run writes its own model, `DATA_DIR/models/suggestion_model_<UTC timestamp>.pt`; apply uses the newest and answers 400 when there is none. Apply writes to temporary files and replaces `polygons.geojson` and `network.geojson` only when it succeeds, after backing them up. The scripts get the city's UTM zone as `STEWARDS_EPSG_UTM`.
- The page loads its data from the API (`/api/data/network`, `/api/data/polygons`, `/api/data/meta/{name}`) and its map centre and zoom from `/api/config`, instead of static files and a hard-coded Dorchester centre.
- Saving the network sends the network's `ETag` as `If-Match`; if the network changed elsewhere (412), the page says so and offers to reload.
- In development, Vite proxies `/api` and `/tiles` to the API on port 8001; the Vite save plugin is gone.
- Without `VITE_GOOGLE_MAPS_KEY`, the Street View panel says "Street View is not configured." instead of calling Google with an empty key.
- The model scripts take their UTM zone default from `STEWARDS_EPSG_UTM` (32619, Boston, when it is absent); an explicit `--epsg_utm` still wins. They no longer load a `.env` file (since the move its path pointed above the repository root, and the server passes every path as an argument).
- `export_predictions` (training helpers) writes to a relative `exports` folder by default instead of a developer's absolute path.
- README rewritten for this fork: Docker quick start, local development, data folder and API reference, troubleshooting, and security notes, including restricting the Google key to the site's address (S16). It fixes the old README's errors: the variable `TRANED_MODEL_OUTPUT` (the server reads `TRAINED_MODEL_OUTPUT`; both are gone now), `cd stewards` (the folder is `sidewalk-stewards`), Python 3.10 (Tile2Net needs 3.11 or newer), and tiles served as `.png` (they are `.jpg`).
- The API no longer listens on a TCP port in Docker (#15): any user or process on the server could reach it at the `api` container's address on the Docker network without the page's password. It serves only a Unix socket in the named volume `api-socket`, which `web` mounts read-only and Caddy proxies to; the health check uses the socket too.

### Fixed
- Saving the network rewrote lines the user had not edited. On the West Loop network (6,321 features), one node drag and one edge split changed 83 lines: vertices closer than 0.1 m, which the editor joins into one node, were written at the node's position, 29 short connectors came back as zero-length lines, and the 13 MultiLineString crosswalks were split into 38 LineStrings. Each line now keeps its own coordinates until the user moves one of its nodes, and MultiLineStrings stay whole, so the same edit changes 3 lines. A save without edits writes the network back unchanged.
- In `npm run dev`, the network, suggestion and tile-border layers no longer go missing (#13). StrictMode fetches `/api/config` twice; the second, equal config made `useMap` remove the map and build a new one, while the layer hooks stayed attached to the removed map. The map is now rebuilt only when the centre or zoom values change.
- Training learned nothing from the suggestions: `train_from_suggestions.py` rasterized them at zoom 20 for the zoom-19 model tiles, a place more than 50 degrees of longitude away, so every target was empty. They are now rasterized at zoom 19, and the log says how many tiles have suggestion pixels. Comments that called the model tiles zoom 20 and their parents zoom 19 now say zoom 19 and zoom 18.
- Saving the network checks every feature: only LineString and MultiLineString features with finite numeric coordinates are accepted (400 otherwise). A save with a null geometry, a point or text coordinates used to break the page and the apply script for everyone until a backup was restored. JSON nested too deep now gets 400 instead of 500.
- Apply's tile-ID check matches the whole ID (`fullmatch`, ASCII digits): `^\d+_\d+$` also accepted a trailing newline and any Unicode digit.
- `npm audit fix`: MapLibre GL JS 5.24.1 (critical XSS sanitizer bypass, GHSA-jrc7-96c5-q579), protocol-buffers-schema 3.6.1 and 18 advisories in the development tools; only `package-lock.json` changes and `npm audit` reports none.
- A job could hang when a model script wrote a lot to stderr (tqdm progress) while the server read only stdout; stderr now goes to a temporary file.
- Apply passed tile IDs from the request to the script's command line unchecked; only `x_y` tile numbers are accepted now.
- Saving the network no longer drops each edge's properties (S8): `f_type` and any other property survive drags, splits (both halves inherit the parent's), deletions and saves; an edge made by joining two nodes gets `f_type: "sidewalk_connection"`.
- A failed save no longer reloads the network, which discarded the unsaved edits.
- React hooks are no longer called inside the `MapView` render callback (S13); `npm run lint` reports no errors or warnings.
- The page no longer probes every zoom-16 tile at start (S17); the measure files list only tiles with imagery.
- Map layers added after the map has loaded no longer go missing while tiles are still loading (#8). The hooks waited for MapLibre's `load` event whenever `isStyleLoaded()` was false, but that is also false while tiles load, and `load` fires only once: leaving the macro view during tile loading lost the brush-selection fill, and starting to draw a polygon or the heat map's first draw could hit the same race. All layer hooks now share one check (`src/utils/mapLoad.js`).
- The map is no longer drawn at the full window width behind the right pane. MapLibre ignores the first size change its ResizeObserver reports, and the right pane appeared before that first report, so the canvas stayed twice as wide as the map pane (1279 px in a 639 px pane at 1280×720): the city centre sat at the pane's right edge, and the map's bounds, which choose the tiles listed in the right pane, covered an area half of which was hidden. The map is resized once the pane is there.

### Removed
- Compiled Python files (`__pycache__`) and a generated output folder that were committed by mistake.

[Unreleased]: https://github.com/Renzo-Filho/sidewalk-stewards/compare/v2.0.0-rc.1...HEAD
[2.0.0-rc.1]: https://github.com/Renzo-Filho/sidewalk-stewards/compare/v1.1.0...v2.0.0-rc.1
[1.1.0]: https://github.com/Renzo-Filho/sidewalk-stewards/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Renzo-Filho/sidewalk-stewards/compare/aa070d35460affcfce55e72fb31c771c8d6b9cf9...v1.0.0
