# Changelog

All notable changes to this fork are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Continuous integration: the front end is linted and built, and the API tests run, on every push and pull request.
- The API serves the city's data folder (`DATA_DIR`): `GET /api/health`, `/api/config` (from `city.json`), `/api/data/network` and `/api/data/polygons` (with a strong `ETag`), `/api/data/meta/{name}`, and the display tiles at `/tiles/{z}/{x}/{y}.jpg`, so the separate tile server is no longer needed.
- `POST /api/save-network` moved from the Vite dev server into the API, so production builds can save. It needs `If-Match` (428 without it), answers 412 when the network changed since it was loaded, limits the body to 50 MB (413), answers 409 while the model is being applied (apply would replace the save), writes atomically and keeps the previous file in `DATA_DIR/backups/`.
- API tests (`backend/tests/`, FastAPI `TestClient`, stand-in model scripts) and `backend/requirements-dev.txt`.
- `.env.example` with the server settings.

### Changed
- The model scripts moved from `backend/stewards_files/boston/stewards_scripts/` to `backend/stewards_scripts/`. The README's data step (`rm -rf backend/stewards_files`) deleted them.
- The Dorchester sample (`network.geojson`, `polygons.geojson`, `meta/`) moved from `public/` to `samples/dorchester/`, so production builds no longer ship it.
- Server settings come from the environment or `.env`: `DATA_DIR`, `SCRIPTS_DIR`, `CORS_ORIGINS`, `TRAIN_EPOCHS`, `PYTHON_BIN`, all with defaults and relative paths allowed. They replace the per-file absolute paths (`TILES_DIR`, `T2N_DIR`, `CONF_DIR`, `ORIGINAL_*`, `OUTPUT_*`, `TRAINED_MODEL_OUTPUT`, `SCRIPT_PATH`, `HELPERS_PATH`); the server no longer fails at start when one is missing.
- Training and apply answer 409 while any training or apply job runs. Each training run writes its own model, `DATA_DIR/models/suggestion_model_<UTC timestamp>.pt`; apply uses the newest and answers 400 when there is none. Apply writes to temporary files and replaces `polygons.geojson` and `network.geojson` only when it succeeds, after backing them up. The scripts get the city's UTM zone as `STEWARDS_EPSG_UTM`.

### Fixed
- A job could hang when a model script wrote a lot to stderr (tqdm progress) while the server read only stdout; stderr now goes to a temporary file.
- Apply passed tile IDs from the request to the script's command line unchecked; only `x_y` tile numbers are accepted now.

### Removed
- Compiled Python files (`__pycache__`) and a generated output folder that were committed by mistake.
