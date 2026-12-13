"""Stand-in for generate_suggestions.py: copies the input polygons with tile_id and n_suggestion 0, and records
its arguments and STEWARDS_EPSG_UTM next to the output."""
import json
import os
import sys

args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
fc = json.load(open(args["--input"]))
for f in fc["features"]:
    f["properties"] = {"tile_id": "0_0", "n_suggestion": 0}
json.dump(fc, open(args["--output"], "w"))
json.dump({"argv": sys.argv[1:], "env": os.environ.get("STEWARDS_EPSG_UTM")},
          open(args["--output"] + ".call.json", "w"))
