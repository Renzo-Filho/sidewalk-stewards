"""Stand-in for the apply script: same arguments, no torch."""
import argparse
import json
from pathlib import Path

from _common import fail, start

p = argparse.ArgumentParser()
p.add_argument("--tile_ids", nargs="+", required=True)
for name in ("--model_path", "--tiles_dir", "--t2n_dir", "--conf_dir", "--original_polygons",
             "--original_network", "--output_polygons", "--output_network", "--head"):
    p.add_argument(name, required=True)
args = p.parse_args()

start(args)
fail(args.output_polygons, args.output_network)
print(f"  {len(args.tile_ids)} zoom-18 tiles")
for out in (args.output_polygons, args.output_network):
    Path(out).write_text(json.dumps({"type": "FeatureCollection", "features": [], "applied": args.tile_ids}))
