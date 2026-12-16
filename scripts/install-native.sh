#!/bin/sh
# Install a verified native binary without starting services.
set -eu

if [ "$(id -u)" -eq 0 ]; then
  echo "install-native.sh: run as the installation user, or use the systemd guide." >&2
  exit 1
fi

binary=${SLEEPI_NATIVE_BIN:-}
if [ -z "$binary" ] || [ ! -f "$binary" ] || [ ! -x "$binary" ]; then
  echo "install-native.sh: set SLEEPI_NATIVE_BIN to the verified executable." >&2
  exit 1
fi

destination="$HOME/.local/bin"
launcher="$destination/sleepi"
mkdir -p "$destination"
if [ -d "$launcher" ]; then
  echo "install-native.sh: $launcher is a directory." >&2
  exit 1
fi

staging=$(mktemp -d "$destination/.sleepi-install.XXXXXXXX")
trap 'unlink "$staging/previous" 2>/dev/null || true; unlink "$staging/sleepi" 2>/dev/null || true; rmdir "$staging"' EXIT
install -m 0755 "$binary" "$staging/sleepi"
"$staging/sleepi" --help >/dev/null
if [ -e "$launcher" ] || [ -L "$launcher" ]; then
  cp -Pp "$launcher" "$staging/previous"
fi
mv -f "$staging/sleepi" "$launcher"
if ! "$launcher" init; then
  if [ -e "$staging/previous" ] || [ -L "$staging/previous" ]; then
    mv -f "$staging/previous" "$launcher"
  else
    unlink "$launcher"
  fi
  echo "install-native.sh: initialization failed. Reverted the executable." >&2
  exit 1
fi
printf 'Installed native sleepi to %s\n' "$launcher"
