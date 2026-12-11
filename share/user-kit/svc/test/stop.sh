#!/bin/sh
# Stop the loopback test upstream and record one lifecycle stop.
set -eu
DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
printf '%s\n' stop >> "$DIR/stop.count"
PID_FILE=$DIR/server.pid
if [ ! -f "$PID_FILE" ]; then
  exit 0
fi
pid=$(cat "$PID_FILE")
kill "$pid" 2>/dev/null || true
attempt=0
while [ "$attempt" -lt 50 ]; do
  if ! kill -0 "$pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    exit 0
  fi
  attempt=$((attempt + 1))
  sleep 0.05
done
kill -9 "$pid" 2>/dev/null || true
rm -f "$PID_FILE"
exit 0
