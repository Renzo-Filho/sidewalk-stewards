# Sidewalk Stewards

![Sidewalk Stewards](./public/sidewalk-stewards.png)

Stewards is a visual analytics tool for detecting, verifying, and repairing pedestrian network errors from aerial imagery through an interactive human-in-the-loop workflow.

This repository is a fork of [urban-toolkit/sidewalk-stewards](https://github.com/urban-toolkit/sidewalk-stewards). It keeps Stewards' method and interface and makes the tool easier to install, run on a server, and point at a new city.

## What this fork changes

Release 1.0.0 ("Stewards live") changes how Stewards is set up and served, not how it detects or repairs errors. The full list is in [CHANGELOG.md](CHANGELOG.md).

- **One data folder per city.** The settings name a single folder (`DATA_DIR`) instead of eleven absolute paths. The API serves the network, the polygons, the per-tile measures and the map tiles from it, so the separate tile server is gone.
- **Saving goes through the API.** Saving the network worked only with the Vite development server. The API now saves it, refuses a save made from an outdated copy, and keeps a backup of every earlier version.
- **Training runs cannot collide.** Each run writes its own model file, and the API refuses a second training or apply job while one is running.
- **Docker deployment.** One command starts the page and the API on a GPU machine, behind a login page with accounts made from invite codes.
- **New cities.** The scripts that prepare a city's data folder are in the repository ([backend/pipeline/README.md](backend/pipeline/README.md)), and the city's settings (name, map centre, UTM zone) live in its `city.json`.

## Contents

- [Quick start with Docker](#quick-start-with-docker)
- [Local development without Docker](#local-development-without-docker)
- [The data folder](#the-data-folder)
- [The API](#the-api)
- [Preparing a new city](#preparing-a-new-city)
- [Troubleshooting](#troubleshooting)
- [Security notes](#security-notes)
- [Credits](#credits)

## Quick start with Docker

Two containers run the tool:

| Container | What it does | Port |
|---|---|---|
| `web` | Serves the built page with [Caddy](https://caddyserver.com/), sends anyone not logged in to the login page, and passes `/api/*` and `/tiles/*` to `api` | Published on `127.0.0.1:8080` |
| `api` | The FastAPI server and the PyTorch/Tile2Net model scripts, on the GPU | None: a Unix socket in the volume `api-socket`, shared with `web` only |

### Requirements

- A Linux machine with an NVIDIA GPU and driver 595 or newer (the image uses CUDA 13.2). Without a GPU, delete the line `gpus: all` from `docker-compose.yml`; training then runs on the CPU, slowly.
- Docker with Compose (tested with Docker 29 and Compose 5.6) and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
- About 15 GB of disk for the images, plus the data folder (Dorchester: about 560 MB, and 535 MB for its download).

### 1. Get the code

```bash
git clone https://github.com/Renzo-Filho/sidewalk-stewards.git
cd sidewalk-stewards
```

### 2. Prepare a data folder

The data folder holds one city; its layout is described in [The data folder](#the-data-folder). For the Dorchester (Boston) sample, build it from the original team's release asset ([stewards_files.zip](https://github.com/urban-toolkit/sidewalk-stewards/releases/tag/v1.0-data), 535 MB: tiles, masks and a placeholder model) and the files in `samples/dorchester/`, as [backend/pipeline/README.md](backend/pipeline/README.md#the-dorchester-sample) explains (needs Python 3 with `numpy` and `Pillow`):

```bash
curl -LO https://github.com/urban-toolkit/sidewalk-stewards/releases/download/v1.0-data/stewards_files.zip
python3 backend/pipeline/build_dorchester.py stewards_files.zip data/dorchester
```

The zip can be deleted afterwards. For another city, see [Preparing a new city](#preparing-a-new-city).

The included model is a placeholder (untrained or minimally trained weights): training and applying a model work end to end, but its corrections mean little until you train it.

### 3. Write `.env`

```bash
cp .env.example .env
```

Then edit `.env`:

- `DATA_PATH`: the data folder on this machine (`./data/dorchester` for the sample).
- `STEWARDS_UID` and `STEWARDS_GID`: the owner of the data folder (`id -u` and `id -g`). The API runs as this user, so it can write models and backups.
- `COOKIE_SECURE`: leave `0` behind an SSH tunnel; set `1` once the site is served over HTTPS.
- `VITE_GOOGLE_MAPS_KEY` (optional): a Google Maps key for Street View. Without it, the Street View panel says it is not configured.

Every setting is described in [.env.example](.env.example).

### 4. Start

```bash
docker compose up -d --build
docker compose ps        # api should become "healthy" within a minute
```

The first build downloads the PyTorch image (about 3.3 GB, 10 GB on disk) and takes several minutes.

### 5. Open the page

The page is published on `127.0.0.1:8080` of the server only. From your own computer, open an SSH tunnel:

```bash
ssh -N -L 8080:127.0.0.1:8080 user@server
```

and browse to <http://localhost:8080>. The site shows its login page.

### 6. Accounts

There is no open sign-up: each account needs a one-time **invite code**, which you make on the server:

```bash
docker compose exec api python accounts.py invite              # one code; --count 5 for five
```

Send the person the code, or the link `http://localhost:8080/login.html?code=<code>` (through their own tunnel), and they choose their user name and password under **Create an account or reset your password**. A code works once and expires after 14 days (`--days` to change). Make your own account the same way.

| Task | Command |
|---|---|
| List the accounts | `docker compose exec api python accounts.py users` |
| Someone forgot their password | `docker compose exec api python accounts.py reset <name>`: a code, valid 3 days, with which they set a new one (their open sessions end) |
| Remove an account | `docker compose exec api python accounts.py remove <name>` (their sessions end at once) |

Accounts live in the Docker volume `auth`: passwords as salted scrypt hashes, codes as SHA-256 hashes, and the key that signs sessions. A session lasts 7 days; **Log out** (bottom left of the page) ends it on every device. After 10 wrong passwords for one name (or 50 from one address) in 15 minutes, logins wait.

### Day-to-day commands

| Task | Command |
|---|---|
| Follow the logs | `docker compose logs -f api` (or `web`) |
| Stop | `docker compose down` |
| Update to a new version | `git pull && docker compose up -d --build` |
| Change a password | `docker compose exec api python accounts.py reset <name>` (see step 6) |
| Change the Google key | New key in `.env`, then `docker compose up -d --build web` (the key is built into the page) |
| Check that the GPU is visible | `docker compose run --rm api python -c "import torch; print(torch.cuda.is_available())"` |

## Local development without Docker

You need Node.js 20.19 or newer (22 recommended) and Python 3.11 or 3.12 (Tile2Net needs 3.11 or newer).

**Python environment.** Use a dedicated environment (conda or venv). Install PyTorch first, with the build for your GPU from [pytorch.org](https://pytorch.org/get-started/locally/); then Tile2Net, which is not on PyPI, from the commit this fork is tested with; then the server's dependencies:

```bash
conda create -n stewards python=3.12
conda activate stewards
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu132   # pick yours on pytorch.org
pip install "tile2net @ https://github.com/VIDA-NYU/tile2net/archive/c737a4e8c8b907ee3c80739673c67140ce95483d.tar.gz"
pip install -r backend/requirements.txt
```

**Settings.** Copy `.env.example` to `.env` and set `DATA_DIR` to your data folder (a relative path starts at the repository root). Accounts are kept in `AUTH_DIR` (default `./auth`); make your first invite code with `python backend/accounts.py invite`. The deployment block at the end of `.env.example` is read only by Docker Compose; `VITE_GOOGLE_MAPS_KEY` is read by both.

**Run the API** (terminal 1):

```bash
cd backend
uvicorn server:app --host 127.0.0.1 --port 8001
```

Add `--reload` while you edit the server; do not use it in production.

**Run the page** (terminal 2, from the repository root):

```bash
npm ci
npm run dev
```

Open <http://localhost:5173>. Vite passes `/api` and `/tiles` to the API on port 8001.

Before a pull request, run what CI runs:

```bash
npm test && npm run lint && npm run build
pip install -r backend/requirements-dev.txt && pytest -q backend/tests
```

## The data folder

`DATA_DIR` (in Docker, the folder `DATA_PATH` mounted at `/data`) holds one city:

```
DATA_DIR/
  city.json                     {"name": str, "center": [lon, lat], "zoom": number, "epsg_utm": int, "bbox": [west, south, east, north]}
  map_tiles/{z}/{x}/{y}.jpg     display tiles, zoom 16-19, 256 px
  tiles/{x}_{y}.jpg             model tiles, zoom 19, 256 px
  masks_tile2net_polygons/{x}_{y}.png
  masks_confidence/{x}_{y}.png
  polygons.geojson              Tile2Net polygons (n_suggestion 0) + suggestions (1, 2, ...), with tile_id
  network.geojson               Tile2Net network, every edge with f_type
  meta/meta_z16_8x8.json        per-tile measures; list only tiles that have imagery
  meta/meta_z18_2x2.json
  models/                       one .pt file per training run (suggestion_model_<UTC timestamp>.pt); the newest is used; a placeholder model may be present
  backups/                      earlier versions of network.geojson and polygons.geojson (timestamped)
  tasks.geojson                 lines mode: one Polygon per task (id, type, street)
  lines_prefill.geojson         lines mode: the starting lines per task (task, kind, piece)
  campaign.json                 lines mode: written once by the server (seed, shares, blind_sha256)
  campaign_private/             lines mode: blind.json and planted.json; never served
  lines/<task id>/000001.json   lines mode: one file per saved version of a task
  lines_log.jsonl               lines mode: one row per open, save, submit (with its checks) and restore
```

The lines-mode files are specified in [docs/lines.md](docs/lines.md). The server creates `campaign.json` and `campaign_private/` at start when `tasks.geojson` is present and `campaign.json` is not, from `LINES_SEED`, `LINES_BLIND_SHARE` and `LINES_PLANTED_SHARE`; put `lines_prefill.geojson` in place before that first start, or no errors are planted. Never edit or delete the campaign files afterwards: the server refuses to start when `blind.json` no longer matches `blind_sha256`.

The folder is git-ignored when it sits at `./data`. Never commit imagery, masks, models or `.env`.

## The API

The page calls these with relative URLs.

| Method and path | Behaviour |
|---|---|
| `GET /api/health` | `{"status": "ok", "data_dir": bool, "model": "<newest model file name>" or null}` |
| `POST /api/auth/login` | `{"username", "password"}`; 200 with the session cookie, 401 wrong login, 429 too many attempts |
| `POST /api/auth/signup` | `{"code", "username", "password"}`: an invite code creates the account, a reset code sets a new password; 201 with the session cookie, or 400 `{"reasons": [...]}` |
| `POST /api/auth/logout` | Ends the user's sessions on every device and clears the cookie |
| `GET /api/auth/me` | `{"user": "<name>"}` |
| `GET /api/auth/check` | For Caddy's `forward_auth`: 200 with a session; otherwise a redirect to `/login.html` for pages and 401 for `/api` and `/tiles` |
| `GET /api/config` | the content of `city.json` |
| `GET /api/data/network`, `GET /api/data/polygons` | the GeoJSON, with a strong `ETag` (quoted sha256 hex of the file bytes) and `Cache-Control: no-cache` |
| `GET /api/data/meta/meta_z16_8x8`, `GET /api/data/meta/meta_z18_2x2` | the measure files; any other name is 404 |
| `POST /api/save-network` | body: a GeoJSON FeatureCollection; header `If-Match: <etag>` required (428 without it); 412 if the current file's ETag differs; otherwise atomic write, previous file copied to `backups/`, response `{"ok": true, "features": n}` with the new `ETag` header; bodies over 50 MiB get 413 |
| `POST /api/train`, `GET /api/train/status/{job_id}` | trains a model from the selected suggestions; 409 while any GPU job (train or apply) runs; epochs from the setting `TRAIN_EPOCHS` (default 200) |
| `POST /api/apply-model`, `GET /api/apply-model/status/{job_id}` | applies the newest model to the selected tiles; 409 while any GPU job runs; 400 if no model exists; replaces `polygons.geojson` and `network.geojson` only on success, after a backup |
| `GET /tiles/{z}/{x}/{y}.jpg` | display tiles from `DATA_DIR/map_tiles/` |
| `GET /api/lines/tasks` | lines mode: `{"campaign": <campaign.json>, "tasks": [{"id", "type", "street", "blind", "state", "version", "bbox"}]}`; the blind list itself is never served |
| `GET /api/lines/task/{id}` | the task's current version with its `ETag`; a task never saved answers version 0 (`ETag: "v0"`): the starting lines with the planted errors, or nothing for a blind task |
| `PUT /api/lines/task/{id}` | body `{"labeller", "timing", "features"}`; `If-Match` required (428), 412 if out of date, 409 once submitted, 413 above 5 MiB, 400 `{"reasons": [...]}` for a bad feature (kind, geometry, finite coordinates, `prov`, `seen`, a point over 30 m from the task outline); writes the next version, `{"version": n}` with the new `ETag` |
| `POST /api/lines/task/{id}/submit` | `If-Match` required; 200 `{"version": n}`, or 422 `{"reasons": [...]}` (no line, a point outside the outline, a planted error not noticed) |
| `GET /api/lines/task/{id}/history`, `POST /api/lines/task/{id}/restore/{version}` | the saved versions; restore copies a version (0 included) to a new `in_progress` version, `If-Match` required |
| `GET /api/lines/export` | every submitted task's latest version as one FeatureCollection in `trace.html`'s format |

The model scripts receive the city's UTM zone in the environment variable `STEWARDS_EPSG_UTM`.

## Preparing a new city

[backend/pipeline/README.md](backend/pipeline/README.md) explains how to turn zoom-19 aerial tiles and Tile2Net's outputs (polygons, network, per-pixel probabilities) into a complete data folder: display tiles, model tiles, masks, suggestions, the per-tile measures and `city.json`. Point `DATA_PATH` (Docker) or `DATA_DIR` (development) at the new folder and restart: `docker compose up -d`.

## Troubleshooting

**The login page says the code is not valid.**
Codes work once and expire (14 days for invites, 3 for resets). Make a new one (step 6). A reset code works only with the user name it was made for.

**The page keeps going back to the login page after a successful login.**
The browser is not keeping the session cookie. With `COOKIE_SECURE=1` the site must be opened over HTTPS; behind an SSH tunnel keep it `0`.

**A banner says "Your session has ended".**
The session expired (after 7 days) or you logged out elsewhere. Your unsaved work stays on the page: log in again in the new tab the banner opens, come back, and repeat the last action.

**`/api/...` requests return 502.**
The `api` container is not running or not ready. Check `docker compose ps` and `docker compose logs api`. A common cause is a wrong `DATA_PATH`; the health check, which needs no login, shows whether the API found the folder: `curl http://localhost:8080/api/health` through the tunnel.

**`could not select device driver "nvidia"`, or `torch.cuda.is_available()` is `False`.**
Install the NVIDIA Container Toolkit and restart Docker. Check the driver with `nvidia-smi`: the image needs driver 595 or newer. With an older driver, change the base image in `docker/api/Dockerfile` to a `pytorch/pytorch` tag with an older CUDA version.

**Training or saving fails with `Permission denied`.**
The API cannot write to the data folder. Set `STEWARDS_UID` and `STEWARDS_GID` to the folder's owner (`stat -c '%u %g' <folder>`), then rebuild: `docker compose up -d --build api`. If the API then stops at start with `Permission denied` on `/run/stewards/api.sock`, the socket volume still belongs to the old user: `docker compose down -v` (it removes only that volume, not the data folder) and `docker compose up -d`.

**Training or applying a model fails on a machine without internet access.**
Both need it once per new `api` container: training downloads the ImageNet weights of the model's ResNet-34 encoder from Hugging Face, and applying lets Tile2Net build its index of imagery sources from online map servers.

**A save fails with 412.**
Someone (or another tab) saved the network after you loaded it. The page offers to reload the current version; repeat your edits on it. Earlier versions are in `backups/`.

**A save fails with 413.**
The network is larger than 50 MiB, the limit of both the web server and the API.

**The map tiles are blank.**
Check that `map_tiles/{z}/{x}/{y}.jpg` exists in the data folder for zoom levels 16 to 19.

**The Street View panel says it is not configured, or Google shows an error.**
The key is built into the page: set `VITE_GOOGLE_MAPS_KEY` and rebuild `web`. The key needs the Maps JavaScript API and the Street View Static API enabled, and its website restriction must include the address you open the page at (for example `http://localhost:8080/*` when you use the tunnel).

**Port 8080 is already in use on the server.**
Set another `PORT` in `.env` and use it in the tunnel.

## Security notes

- **Logins are only safe over an SSH tunnel or HTTPS.** Without encryption, the password and the session cookie cross the network in plain text. Over HTTPS, set `COOKIE_SECURE=1`.
- **Never publish the page on `0.0.0.0` without TLS.** The default `BIND_ADDRESS=127.0.0.1` keeps it reachable only from the server itself, which is all the SSH tunnel needs. To serve it to a network, put a reverse proxy with an HTTPS certificate in front of the `web` container.
- **Anyone with an account can change the data.** They can overwrite the network and start GPU jobs. Give invite codes only to people who should edit, remove accounts that are no longer needed, and include `backups/` and the `auth` volume in your backups.
- **The API checks the session itself, and has no network port.** Every `/api` and `/tiles` route except the health check and the login routes refuses a request without a valid session cookie, signed with the key in the `auth` volume. In Docker the API listens only on a Unix socket in the volume `api-socket`, which only `web` mounts (read-only). Named volumes live under `/var/lib/docker`, which other accounts on the server cannot read; members of the `docker` group can, but they control every container anyway. Do not add a `ports:` entry or a TCP `--port` to `api`. In local development the API listens on `127.0.0.1:8001`: run it only on your own machine.
- **Restrict the Google key.** It is built into the page's JavaScript, so anyone who loads the page can read it. In Google Cloud, restrict it to the site's address (HTTP referrers) and to the Maps JavaScript API and Street View Static API.
- **Keep `.env` private.** It is git-ignored and kept out of the Docker images; do not commit it.

## Credits

Sidewalk Stewards was designed and built by its original authors at [urban-toolkit](https://github.com/urban-toolkit); the original repository is [urban-toolkit/sidewalk-stewards](https://github.com/urban-toolkit/sidewalk-stewards). This fork keeps their method, interface and sample data. The pedestrian networks come from [Tile2Net](https://github.com/VIDA-NYU/tile2net). The basemap is © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, © [CARTO](https://carto.com/).
