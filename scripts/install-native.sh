#!/bin/sh
# Opt-in native Rust Sleepi user installer (M9 / P21-S03).
# Preserves existing ~/.sleepi/config.json and user-edited files.
# Python remains the default shipping runtime (scripts/install-user.sh) until P22.
set -eu

if [ "$(id -u)" -eq 0 ]; then
  echo "install-native.sh: refuse to run as root; use systemd + /opt/sleepi/bin/sleepi for system installs." >&2
  exit 1
fi

BIN_SOURCE="${SLEEPI_NATIVE_BIN:-}"
if [ -z "$BIN_SOURCE" ]; then
  echo "install-native.sh: set SLEEPI_NATIVE_BIN=/path/to/sleepi (built via cargo build --release)" >&2
  exit 1
fi
if [ ! -x "$BIN_SOURCE" ]; then
  echo "install-native.sh: binary not executable: $BIN_SOURCE" >&2
  exit 1
fi

DEST_DIR="${HOME}/.local/bin"
DEST_BIN="${DEST_DIR}/sleepi"
mkdir -p "$DEST_DIR"
cp "$BIN_SOURCE" "${DEST_BIN}.tmp"
chmod 0755 "${DEST_BIN}.tmp"
mv -f "${DEST_BIN}.tmp" "$DEST_BIN"

# Initialize ~/.sleepi/ without overwriting existing config.json or custom scripts
"$DEST_BIN" init

echo "Installed native sleepi to $DEST_BIN"
