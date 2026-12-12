"""Stand-in for the training script: same arguments, no torch."""
import argparse
import sys
from pathlib import Path

from _common import fail, start

p = argparse.ArgumentParser()
for name in ("--tiles_dir", "--t2n_dir", "--conf_dir", "--model_output", "--head"):
    p.add_argument(name, required=True)
p.add_argument("--epochs", type=int, required=True)
args = p.parse_args()

geojson = sys.stdin.read()
start(args)
fail(args.model_output)
for epoch in range(1, args.epochs + 1):
    print(f"Epoch {epoch:3d}/{args.epochs}  loss=0.1")
Path(args.model_output).parent.mkdir(parents=True, exist_ok=True)
Path(args.model_output).write_text(geojson)
