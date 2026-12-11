#!/bin/sh
# Install Sleepi for the current user. No elevated privileges are required.
set -eu

if [ "$(id -u)" -eq 0 ]; then
  echo "sleepi: refusing to run as root; run this installer as the user who will launch Sleepi" >&2
  exit 1
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
REPO=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
KIT=$REPO/share/user-kit
if [ ! -f "$KIT/AGENTS.md" ]; then
  echo "sleepi: installer kit is missing at $KIT" >&2
  exit 1
fi

SOURCE=${1:-$REPO}
HOME_DIR=$(readlink -f "$HOME")
LOCAL_BIN=$HOME_DIR/.local/bin
LAUNCHER=$LOCAL_BIN/sleepi
VENV=$HOME_DIR/.local/share/sleepi/venv
ROOT=$HOME_DIR/.sleepi
PYTHON=$VENV/bin/python

mkdir -p "$LOCAL_BIN" "$ROOT/svc/test"
if ! python3 -c 'import ensurepip' >/dev/null 2>&1; then
  echo "sleepi: python3 cannot create a virtual environment; install the python3-venv package" >&2
  exit 1
fi
python3 -m venv "$VENV"
# Reinstall the package even when its version number is unchanged so a rerun
# refreshes the program without touching user configuration.
"$PYTHON" -m pip install --disable-pip-version-check --upgrade "$SOURCE"
"$PYTHON" -m pip install --disable-pip-version-check --force-reinstall --no-deps "$SOURCE"

cat > "$LAUNCHER" << EOF
#!/bin/sh
exec "$VENV/bin/sleepi" "\$@"
EOF
chmod 755 "$LAUNCHER"

export SLEEPI_LAUNCHER=$LAUNCHER
export SLEEPI_HOME=$ROOT
export SLEEPI_VENV=$VENV
export SLEEPI_PYTHON=$PYTHON
export LOCAL_BIN

install_text() {
  src=$1
  dest=$2
  mode=$3
  if [ -e "$dest" ]; then
    echo "preserved: $dest"
    return
  fi
  mkdir -p "$(dirname "$dest")"
  SLEEPI_TEMPLATE_SRC=$src SLEEPI_TEMPLATE_DEST=$dest "$PYTHON" - << 'PY'
import os
from pathlib import Path

src = Path(os.environ["SLEEPI_TEMPLATE_SRC"])
dest = Path(os.environ["SLEEPI_TEMPLATE_DEST"])
text = src.read_text(encoding="utf-8")
for key in ("SLEEPI_LAUNCHER", "SLEEPI_HOME", "SLEEPI_VENV", "SLEEPI_PYTHON", "LOCAL_BIN"):
    text = text.replace(f"__{key}__", os.environ[key])
dest.write_text(text, encoding="utf-8")
PY
  chmod "$mode" "$dest"
  echo "created: $dest"
}

install_text "$KIT/AGENTS.md" "$ROOT/AGENTS.md" 644
install_text "$KIT/svc/test/AGENTS.md" "$ROOT/svc/test/AGENTS.md" 644
install_text "$KIT/svc/test/start.sh" "$ROOT/svc/test/start.sh" 755
install_text "$KIT/svc/test/stop.sh" "$ROOT/svc/test/stop.sh" 755
install_text "$KIT/svc/test/idle.sh" "$ROOT/svc/test/idle.sh" 755
install_text "$KIT/svc/test/absent.sh" "$ROOT/svc/test/absent.sh" 755
install_text "$KIT/svc/test/server.py" "$ROOT/svc/test/server.py" 644

if [ -e "$ROOT/config.json" ]; then
  echo "preserved: $ROOT/config.json"
else
  SLEEPI_CONFIG=$ROOT/config.json "$PYTHON" - << 'PY'
import json
import os
from pathlib import Path

home = Path(os.environ["SLEEPI_HOME"])
svc = home / "svc" / "test"
config = {
    "services": [
        {
            "id": "test",
            "listen": "127.0.0.1:18766",
            "upstream": "http://127.0.0.1:18767",
            "idle": {
                "probe": {"type": "command", "argv": [str(svc / "idle.sh")]},
                "after_seconds": 3,
                "poll_seconds": 1,
                "timeout_seconds": 5,
                "veto_inflight_requests": True,
            },
            "wake": {"min_awake_seconds": 3},
            "start": {"argv": [str(svc / "start.sh")]},
            "stop": {"argv": [str(svc / "stop.sh")]},
            "ready": {
                "probe": {"type": "http", "url": "http://127.0.0.1:18767/health"},
                "absent_probe": {"argv": [str(svc / "absent.sh")]},
                "deadline_seconds": 15,
            },
            "on_boot": "asleep",
        }
    ]
}
Path(os.environ["SLEEPI_CONFIG"]).write_text(
    json.dumps(config, indent=2) + "\n", encoding="utf-8"
)
PY
  chmod 644 "$ROOT/config.json"
  echo "created: $ROOT/config.json"
fi

echo "Installed launcher: $LAUNCHER"
if command -v sleepi >/dev/null 2>&1; then
  echo "command -v sleepi: $(command -v sleepi)"
else
  echo "command -v sleepi: not found"
fi

on_path=0
old_ifs=$IFS
IFS=:
for entry in ${PATH-}; do
  if [ -n "$entry" ]; then
    resolved=$(readlink -f "$entry" 2>/dev/null || true)
    if [ "$resolved" = "$LOCAL_BIN" ]; then
      on_path=1
    fi
  fi
done
IFS=$old_ifs

if [ "$on_path" -eq 0 ]; then
  echo "Add $LOCAL_BIN to PATH:"
  echo "  export PATH=\"$LOCAL_BIN:\$PATH\""
fi
