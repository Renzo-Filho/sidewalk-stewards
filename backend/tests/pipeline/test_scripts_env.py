"""The model scripts take the city's UTM zone from STEWARDS_EPSG_UTM; an explicit --epsg_utm still wins.

Needs the scripts' heavy dependencies (torch, segmentation_models_pytorch, geopandas, rasterio); skipped without them.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

for name in ("torch", "segmentation_models_pytorch", "geopandas", "rasterio", "tqdm"):
    pytest.importorskip(name)

SCRIPTS = Path(__file__).resolve().parents[2] / "stewards_scripts"
PROBE = """
import sys
sys.path.insert(0, {helpers!r}); sys.path.insert(0, {scripts!r})
sys.argv = ["generate_suggestions.py", "--input", "x", "--tiles_dir", "y"] + sys.argv[1:]
import argparse, polygon_fixing, generate_suggestions
def stop(self, *a, **k):
    print(polygon_fixing.DEFAULT_EPSG_UTM, self.parse_known_args(*a, **k)[0].epsg_utm)
    raise SystemExit(0)
argparse.ArgumentParser.parse_args = stop
generate_suggestions.main()
"""


def probe(env_value, *args):
    env = {k: v for k, v in os.environ.items() if k != "STEWARDS_EPSG_UTM"}
    if env_value is not None:
        env["STEWARDS_EPSG_UTM"] = env_value
    code = PROBE.format(helpers=str(SCRIPTS / "helper_scripts"), scripts=str(SCRIPTS))
    out = subprocess.run([sys.executable, "-c", code, *args], env=env, capture_output=True, text=True, check=True,
                         cwd=SCRIPTS)
    return out.stdout.split()[-2:]


def test_default_is_boston_without_the_variable():
    assert probe(None) == ["32619", "32619"]


def test_variable_sets_the_default():
    assert probe("32616") == ["32616", "32616"]


def test_explicit_argument_wins():
    assert probe("32616", "--epsg_utm", "32618") == ["32616", "32618"]
