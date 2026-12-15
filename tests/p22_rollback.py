"""Rehearse the installed Python -> native -> Python transition on loopback."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time

from .p18_rehearsal import CleanupTracker, verify_cleanup_state
from .p22_comparison import (
    REPO_ROOT,
    git_revision,
    _free_port,
    _http_get,
    _http_post_form,
    _install,
    _stop_proc,
    _wait_tcp,
    _wait_wake_form,
    _write_config,
    _write_loopback_service,
)


def _run(argv: list[str], env: dict[str, str], cwd: Path) -> str:
    result = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise RuntimeError(f"command exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def _read_saved_state(env: dict[str, str], home: Path, state_dir: Path) -> dict:
    """Decode the fixture using the installed frozen Python package's state reader."""
    python = home / ".local/share/sleepi/venv/bin/python"
    script = """
from dataclasses import asdict
import json
from pathlib import Path
import sys
from sleepi.state import StateStore, StateReadError
record = StateStore(Path(sys.argv[1])).load("bench")
if isinstance(record, StateReadError):
    sys.exit(f"state snapshot {record.kind}: {record.detail}")
print(json.dumps(asdict(record), default=str))
"""
    return json.loads(_run([str(python), "-I", "-c", script, str(state_dir)], env, home))


def _restore(
    env: dict[str, str], home: Path, snapshot: Path, state_dir: Path, backup_launcher: Path,
    launcher: Path,
) -> None:
    # Validate before touching the active files. This path is used by the negative control too.
    saved = _read_saved_state(env, home, snapshot)
    if saved["stable"] != "asleep" or saved["transition"] is not None:
        raise RuntimeError("expected stable asleep state snapshot for this rehearsal")
    records = list(snapshot.glob("*.json"))
    if len(records) != 1:
        raise RuntimeError("expected one state record in the fixture snapshot")
    state_stage = state_dir / ".p22-restore-state"
    launcher_stage = launcher.with_name(".p22-restore-launcher")
    shutil.copy2(records[0], state_stage)
    shutil.copy2(backup_launcher, launcher_stage)
    os.replace(state_stage, state_dir / records[0].name)
    os.replace(launcher_stage, launcher)


def _count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _wait_status(url: str, expected: int) -> None:
    end = time.monotonic() + 15
    while time.monotonic() < end:
        code, body = _http_get(url)
        if code == expected and (code != 200 or body == b"hello-sleepi"):
            return
        time.sleep(0.04)
    raise RuntimeError(f"expected HTTP {expected}, last result was {code}")


def run_rollback(native_bin: Path, wheel_dir: Path, work_dir: Path) -> dict:
    work_dir.mkdir()
    home = work_dir / "home"
    cmd, env, _, source_proof = _install("python", home, native_bin, wheel_dir)
    launcher = Path(cmd[0])
    config = home / ".sleepi/config.json"
    state_dir = config.with_name(config.name + ".state")
    user_notes = config.parent / "AGENTS.md"
    with user_notes.open("a", encoding="utf-8") as notes:
        notes.write("\nP22 user customization.\n")
    backup_launcher = work_dir / "python-launcher"
    shutil.copy2(launcher, backup_launcher)

    front, upstream = _free_port(), _free_port()
    while front == upstream:
        upstream = _free_port()
    url = f"http://127.0.0.1:{front}/"
    svc = config.parent / "svc/bench"
    start, stop, idle, absent = _write_loopback_service(svc, upstream_port=upstream, idle_value=60)
    stops = svc / "stops"
    with stop.open("a", encoding="utf-8") as script:
        script.write(f"printf '%s\\n' stop >> {shlex.quote(str(stops))}\n")
    _write_config(
        config, listen_port=front, upstream_port=upstream, start_sh=start, stop_sh=stop,
        idle_sh=idle, absent_sh=absent, hold_seconds=6, idle_seconds=1, poll_seconds=1,
        on_boot="restore",
    )
    protected = {path: path.read_bytes() for path in (config, user_notes, start, stop, idle, absent)}
    result = {"tested_revision": git_revision(), "source_proof": source_proof, "cycles": {}}

    def check_protected() -> None:
        for path, original in protected.items():
            _require(path.read_bytes() == original, f"user file changed: {path.name}")

    def cycle(name: str, completed: int) -> dict:
        counters = (_count(svc / "starts"), _count(stops))
        _require(counters == (completed, completed), f"{name}: counter mismatch before startup")
        check_args = [str(launcher), "--check"]
        offline = json.loads(_run(check_args, env, home))
        _require(offline["id"] == "bench" and offline["probe_error"] is None
                 and offline["observation_source"] == "offline", f"{name}: offline check failed")
        with (work_dir / f"{name}.log").open("wb") as log:
            proc = subprocess.Popen([str(launcher)], env=env, cwd=home, stdout=log, stderr=log)
        try:
            _wait_tcp(front)
            _wait_wake_form(url)
            _require((_count(svc / "starts"), _count(stops)) == counters,
                     f"{name}: passive visit or startup ran a lifecycle action")
            _require(_http_post_form(f"{url}.sleepi/wake", {"seconds": "6", "return_to": "/"}) == 303,
                     f"{name}: wake request rejected")
            _wait_status(url, 200)
            for _ in range(10):
                awake = _read_saved_state(env, home, state_dir)
                if awake["stable"] == "ready" and awake["transition"] is None:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"{name}: ready state was not saved, last stable was {awake['stable']}")
            for _ in range(8):
                live = json.loads(_run(check_args, env, home))
                if live["observation_source"] == "live":
                    break
                time.sleep(0.1)
            _require(live["id"] == "bench" and live["observation_source"] == "live"
                     and live["probe_error"] is None, f"{name}: live check failed: {live!r}")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                asleep = _read_saved_state(env, home, state_dir)
                if asleep["stable"] == "asleep" and asleep["transition"] is None:
                    break
                # Keep the application route quiet during the idle window.
                time.sleep(0.2)
            else:
                raise TimeoutError(f"{name}: idle sleep did not reach durable asleep state")
            _wait_wake_form(url)
        finally:
            _stop_proc(proc)
        checks = verify_cleanup_state(CleanupTracker(ports=[front, upstream]))
        _require(checks["passed"], f"{name}: supervisor or upstream remains active")
        asleep = _read_saved_state(env, home, state_dir)
        _require(asleep["stable"] == "asleep" and asleep["transition"] is None,
                 f"{name}: asleep state was not saved")
        _require((_count(svc / "starts"), _count(stops)) == (completed + 1, completed + 1),
                 f"{name}: expected exactly one start and one stop")
        check_protected()
        return {"check_sources": ["offline", "live"], "http_statuses": [503, 200, 503],
                "states": ["ready", "asleep"], "total_starts": completed + 1,
                "total_stops": completed + 1, "ports_closed": 2}

    try:
        result["cycles"]["python_before"] = cycle("python-before", 0)
        snapshot = work_dir / "saved"
        shutil.copytree(state_dir, snapshot)
        record, = snapshot.glob("*.json")
        active_record = state_dir / record.name
        _require(record.read_bytes() == active_record.read_bytes(), "snapshot bytes differ from source")

        env["SLEEPI_NATIVE_BIN"] = str(native_bin)
        _run(["sh", str(REPO_ROOT / "scripts/install-native.sh")], env, home)
        _require(launcher.read_bytes() == native_bin.read_bytes(), "native installer chose wrong binary")
        _require(record.read_bytes() == active_record.read_bytes(), "upgrade changed saved state")
        check_protected()
        result["cycles"]["rust"] = cycle("native", 1)

        bad = work_dir / "corrupt-snapshot"
        shutil.copytree(snapshot, bad)
        (bad / record.name).write_text("{broken", encoding="utf-8")
        before = (active_record.read_bytes(), launcher.read_bytes())
        try:
            _restore(env, home, bad, state_dir, backup_launcher, launcher)
        except RuntimeError as exc:
            _require("state snapshot invalid" in str(exc), "wrong corrupt snapshot diagnostic")
            _require((active_record.read_bytes(), launcher.read_bytes()) == before,
                     "failed rollback changed active state or launcher")
        else:
            raise RuntimeError("rollback accepted a known-bad state snapshot")

        _restore(env, home, snapshot, state_dir, backup_launcher, launcher)
        _require(record.read_bytes() == active_record.read_bytes(), "rollback changed snapshot bytes")
        _require(launcher.read_bytes() == backup_launcher.read_bytes(), "Python launcher not restored")
        result["cycles"]["python_restored"] = cycle("python-after", 2)
        return {
            **result,
            "user_files_preserved": len(protected),
            "upgrade_preserved_state_bytes": True,
            "rollback_restored_state_bytes": True,
            "corruption_control": "invalid snapshot rejected before touching active state or launcher",
        }
    finally:
        if (svc / "upstream.pid").exists():
            subordinate = subprocess.run([str(stop)], env=env, cwd=home, timeout=10)
            _require(subordinate.returncode == 0, "fixture cleanup failed")
        checks = verify_cleanup_state(CleanupTracker(ports=[front, upstream]))
        _require(checks["passed"], "loopback listeners remained after cleanup")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-bin", type=Path, required=True)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run_rollback(args.native_bin.resolve(), args.wheel_dir.resolve(), args.work_dir.resolve())
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
