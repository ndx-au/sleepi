#!/bin/sh
# Report seconds since the last non-health request to the test upstream.
set -eu
DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
exec __SLEEPI_PYTHON__ - "$DIR/activity" << 'PY'
import json
import sys
import time
from pathlib import Path

activity = Path(sys.argv[1])
if not activity.is_file():
    raise SystemExit("activity timestamp missing")
age = int(time.time() - activity.stat().st_mtime)
if age < 0:
    age = 0
print(json.dumps({"idle_seconds": age}))
PY
