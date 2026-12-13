# Stewards API: FastAPI server and the PyTorch/Tile2Net model scripts.
# CUDA 13.2 needs NVIDIA driver 595 or newer on the host.
FROM pytorch/pytorch:2.15.0-cuda13.2-cudnn9-runtime

# OpenCV needs these shared libraries.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# The base image installs torch into the system Python; pip must be allowed to add to it.
ENV PIP_BREAK_SYSTEM_PACKAGES=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUNBUFFERED=1

# Tile2Net is not on PyPI: install it from a fixed commit. The constraints keep
# the base image's CUDA build of torch; without them pip may replace it.
ARG TILE2NET_COMMIT=c737a4e8c8b907ee3c80739673c67140ce95483d
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip freeze | grep -E '^torch(vision)?==' > /tmp/constraints.txt \
    && pip install -c /tmp/constraints.txt -r /tmp/requirements.txt \
        "tile2net @ https://github.com/VIDA-NYU/tile2net/archive/${TILE2NET_COMMIT}.tar.gz" \
    && python -c "from tile2net.raster.pednet import PedNet; import torch, cv2, geopandas, rasterio"

# Run as a non-root user whose ids match the owner of the data folder on the host.
ARG UID=1000
ARG GID=1000
RUN groupadd -o -g "$GID" stewards && useradd -o -m -u "$UID" -g "$GID" stewards

WORKDIR /app/backend
COPY backend/ ./
# Folders the model scripts write to at run time: Tile2Net caches its imagery
# coverage index inside its package, and apply_model.py writes its topology
# project to ./outputs. /run/stewards holds the API's socket; a new volume
# mounted there takes this owner.
RUN install -d -o stewards -g stewards outputs /run/stewards \
    "$(python -c 'import os, tile2net; print(os.path.dirname(tile2net.__file__))')/resources"
COPY docker/api/healthcheck.py /app/healthcheck.py
ENV DATA_DIR=/data
USER stewards
# No TCP port: the API listens only on a Unix socket in the volume it shares with
# web, so nothing else on the server can reach it without the page's password.
CMD ["uvicorn", "server:app", "--uds", "/run/stewards/api.sock"]
