#!/bin/sh
# Exit 0 only when the test upstream process is confirmed down.
set -eu
DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
PID_FILE=$DIR/server.pid
if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  exit 1
fi
exit 0
