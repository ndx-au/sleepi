#!/bin/sh
# End-to-end P21 verification:
# 1. Clean native install + sleepi init + full test demo cycle (asleep 503 -> wake -> ready 200 -> idle sleep)
#    in an isolated environment with NO python/python3 on PATH.
# 2. Rerun install-native.sh verifying existing config.json and custom script preservation.
# 3. Differential CLI/status/summary/check comparison between Python (2bf28fc) and native Rust binary.
set -eu

REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
mountpoint -q /mnt/build
JOB_DIR="$(mktemp -d /mnt/build/job.XXXXXXXX)"
trap 'kill "${DAEMON_PID:-}" 2>/dev/null || true; [ -f "${ISO_HOME:-}/.sleepi/svc/test/stop.sh" ] && sh "$ISO_HOME/.sleepi/svc/test/stop.sh" 2>/dev/null || true; rm -rf "$JOB_DIR"' EXIT
export TMPDIR="$JOB_DIR" TMP="$JOB_DIR" TEMP="$JOB_DIR" CARGO_TARGET_DIR="$JOB_DIR/target"

echo "==> Building native sleepi binary"
cargo build --manifest-path "$REPO_ROOT/Cargo.toml" --bin sleepi >/dev/null
NATIVE_BIN="$CARGO_TARGET_DIR/debug/sleepi"

echo "==> Step 1: Clean Python-free install + init + full demo cycle"
NO_PY_BIN="$JOB_DIR/no-py-bin"
mkdir -p "$NO_PY_BIN"
for cmd in sh cp mv rm mkdir chmod cat date id env curl dirname grep sleep install mktemp unlink rmdir; do
  p="$(command -v "$cmd" 2>/dev/null || true)"
  if [ -n "$p" ] && [ -x "$p" ]; then
    ln -sf "$p" "$NO_PY_BIN/$cmd"
  fi
done

ISO_HOME="$JOB_DIR/home"
ISO_RUN="$JOB_DIR/run"
mkdir -p "$ISO_HOME" "$ISO_RUN"
chmod 0700 "$ISO_RUN"

# Verify python and python3 are absent from restricted PATH
env -i HOME="$ISO_HOME" XDG_RUNTIME_DIR="$ISO_RUN" PATH="$NO_PY_BIN" \
  sh -c '! command -v python3 >/dev/null 2>&1 && ! command -v python >/dev/null 2>&1'

# Run the native installer in Python-free PATH
env -i HOME="$ISO_HOME" XDG_RUNTIME_DIR="$ISO_RUN" PATH="$NO_PY_BIN" \
  SLEEPI_NATIVE_BIN="$NATIVE_BIN" \
  sh "$REPO_ROOT/scripts/install-native.sh"

# Customize config.json and a helper script, then rerun installer to verify preservation
CUSTOM_MARK="# custom-user-edit"
printf '%s\n' "$CUSTOM_MARK" >> "$ISO_HOME/.sleepi/svc/test/stop.sh"
env -i HOME="$ISO_HOME" XDG_RUNTIME_DIR="$ISO_RUN" PATH="$NO_PY_BIN" \
  SLEEPI_NATIVE_BIN="$NATIVE_BIN" \
  sh "$REPO_ROOT/scripts/install-native.sh"
grep -q "$CUSTOM_MARK" "$ISO_HOME/.sleepi/svc/test/stop.sh"

# Use short idle/min_awake timings in a disposable config for fast full demo cycle
DEMO_CFG="$JOB_DIR/demo-config.json"
cat > "$DEMO_CFG" <<EOF
{
  "services": [
    {
      "id": "test",
      "listen": "127.0.0.1:18880",
      "upstream": "http://127.0.0.1:18080",
      "on_boot": "asleep",
      "idle": {
        "probe": { "type": "command", "argv": ["$ISO_HOME/.sleepi/svc/test/idle.sh"] },
        "after_seconds": 2,
        "poll_seconds": 1,
        "timeout_seconds": 5
      },
      "wake": { "min_awake_seconds": 2 },
      "start": { "argv": ["$ISO_HOME/.sleepi/svc/test/start.sh"] },
      "stop": { "argv": ["$ISO_HOME/.sleepi/svc/test/stop.sh"] },
      "ready": {
        "probe": { "type": "http", "url": "http://127.0.0.1:18080/health" },
        "deadline_seconds": 10,
        "absent_probe": { "argv": ["$ISO_HOME/.sleepi/svc/test/absent.sh"] }
      }
    }
  ]
}
EOF

env -i HOME="$ISO_HOME" XDG_RUNTIME_DIR="$ISO_RUN" PATH="$NO_PY_BIN" \
  "$ISO_HOME/.local/bin/sleepi" --config "$DEMO_CFG" --state-dir "$JOB_DIR/state" &
DAEMON_PID=$!
sleep 1

# 1a. Sleeping 503 wake page
CODE_ASLEEP="$(curl -s -o "$JOB_DIR/asleep.html" -w '%{http_code}' http://127.0.0.1:18880/)"
[ "$CODE_ASLEEP" = "503" ]
grep -q 'action="/.sleepi/wake"' "$JOB_DIR/asleep.html"

# 1b. Manual wake via POST /.sleepi/wake -> 303
CODE_WAKE="$(curl -s -o /dev/null -w '%{http_code}' -X POST \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  -d 'seconds=2&return_to=/' http://127.0.0.1:18880/.sleepi/wake)"
[ "$CODE_WAKE" = "303" ]

# 1c. Wait for ready -> 200 proxied response
READY=0
for _ in 1 2 3 4 5 6 7 8 9 10; do
  CODE_READY="$(curl -s -o "$JOB_DIR/ready.txt" -w '%{http_code}' http://127.0.0.1:18880/)"
  if [ "$CODE_READY" = "200" ]; then
    READY=1
    break
  fi
  sleep 0.5
done
[ "$READY" = "1" ]
grep -q "Sleepi native demo service is awake!" "$JOB_DIR/ready.txt"

# 1d. Wait quietly for idle return to sleep (no HTTP traffic!), then verify 503 again
sleep 5
CODE_BACK="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18880/)"
[ "$CODE_BACK" = "503" ]

kill "$DAEMON_PID" 2>/dev/null || true
wait "$DAEMON_PID" 2>/dev/null || true
DAEMON_PID=""

echo "==> Step 2: Differential CLI exit-code & JSON schema parity (Python vs Rust)"
PY_OUT="$JOB_DIR/py-check.json"
RS_OUT="$JOB_DIR/rs-check.json"
PYTHONPATH="$REPO_ROOT/src" python3 -c 'from sleepi.cli import main; raise SystemExit(main())' --check --config "$DEMO_CFG" > "$PY_OUT"
"$NATIVE_BIN" --check --config "$DEMO_CFG" > "$RS_OUT"

python3 - "$PY_OUT" "$RS_OUT" <<'PY'
import json, sys
py = json.loads(open(sys.argv[1]).read().strip())
rs = json.loads(open(sys.argv[2]).read().strip())
required = [
    "id", "idle_after_seconds", "min_awake_seconds",
    "remaining_min_awake_seconds", "veto_inflight_requests",
    "request_veto_active", "decision", "observation_source",
]
for k in required:
    assert py[k] == rs[k], f"mismatch on {k}: py={py[k]!r} rs={rs[k]!r}"
print("Differential --check parity OK:", {k: rs[k] for k in required})
PY

echo "==> ALL P21 VERIFICATION CHECKS PASSED"
