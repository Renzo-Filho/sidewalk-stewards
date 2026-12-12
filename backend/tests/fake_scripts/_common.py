"""Shared behaviour of the stand-in scripts, steered by environment variables.

FAKE_GATE    wait (up to 10 s) until this file exists, so a test can hold a job open
FAKE_FAIL    write junk outputs, print to stderr and exit 1
FAKE_RECORD  write the arguments and the relevant environment to this JSON file
"""
import json
import os
import sys
import time
from pathlib import Path


def start(args) -> None:
    record = os.environ.get("FAKE_RECORD")
    if record:
        Path(record).write_text(json.dumps({
            "args": vars(args),
            "STEWARDS_EPSG_UTM": os.environ.get("STEWARDS_EPSG_UTM"),
            "HELPERS_PATH": os.environ.get("HELPERS_PATH"),
        }))
    gate = os.environ.get("FAKE_GATE")
    if gate:
        deadline = time.time() + 10
        while not Path(gate).exists() and time.time() < deadline:
            time.sleep(0.02)


def fail(*outputs) -> None:
    if os.environ.get("FAKE_FAIL"):
        for out in outputs:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text("junk")
        print("Traceback: fake failure", file=sys.stderr)
        sys.exit(1)
