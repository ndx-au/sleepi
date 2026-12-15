#!/usr/bin/env bash
set -euo pipefail

# Portable P18-S01 lifecycle rehearsal runner (disposable loopback service only).
# Real service activity remains strictly opt-in via P18-S03 on approved hosts.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PYTHON_BIN="${SLEEPI_PYTHON:-python3}"

cd "$REPO_ROOT"
exec "$PYTHON_BIN" -m tests.p18_rehearsal "$@"
