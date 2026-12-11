#!/bin/sh
# Start the loopback test upstream and record one lifecycle start.
set -eu
DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
printf '%s\n' start >> "$DIR/start.count"
PID=$DIR/server.pid
if [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  exit 0
fi
__SLEEPI_PYTHON__ "$DIR/server.py" "$DIR" >> "$DIR/server.log" 2>&1 &
echo $! > "$PID"
attempt=0
while [ "$attempt" -lt 50 ]; do
  if __SLEEPI_PYTHON__ -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:18767/health", timeout=0.2).read()' >/dev/null 2>&1; then
    touch "$DIR/activity"
    exit 0
  fi
  attempt=$((attempt + 1))
  sleep 0.05
done
echo "sleepi test upstream did not become ready" >&2
exit 1
