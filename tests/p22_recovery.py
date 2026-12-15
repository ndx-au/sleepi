"""Exercise P22 recovery and known-bad controls through both installed Linux launchers."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import time
from typing import Callable, TypeVar

from .p18_rehearsal import CleanupTracker, verify_cleanup_state
from .p22_comparison import (
    _free_port,
    _http_get,
    _http_post_form,
    _install,
    _stop_proc,
    _wait_tcp,
    _wait_wake_form,
    _write_config,
    _write_loopback_service,
    git_revision,
)

T = TypeVar("T")
SAVED_OTHER_BOOT = "00000000-0000-4000-8000-000000000000"


def _wait(get: Callable[[], T], accept: Callable[[T], bool], timeout: int = 8) -> T:
    deadline = time.monotonic() + timeout
    while True:
        result = get()
        if accept(result):
            return result
        if time.monotonic() >= deadline:
            raise RuntimeError(f"unexpected recovery observation: {result!r}")
        time.sleep(0.04)


def _launches(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


def _verify_resumed_hold(ready: dict, resumed: dict, live: dict, sampled_ns: int) -> None:
    hold = ready["wake_hold"]
    if resumed["wake_hold"] != hold:
        raise ValueError("recovery changed the saved wake hold")
    remaining = live["remaining_min_awake_seconds"]
    deadline_ns = hold["ready_ns"] + hold["seconds"] * 10**9
    expected_seconds = (deadline_ns - sampled_ns + 10**9 - 1) // 10**9
    if type(remaining) is not int or remaining <= 3 or abs(remaining - expected_seconds) > 1:
        raise ValueError("recovery lost or reset the original wake deadline")


def _verify_ready_restore(status: int, body: bytes, starts: int) -> None:
    if (status, body, starts) != (200, b"hello-sleepi", 1):
        raise ValueError("restore did not return HTTP 200 and start the prior ready service once")


def _exercise(case: str, cwd: Path, launcher: list[str], env: dict[str, str]) -> dict:
    cwd.mkdir()
    front, upstream = _free_port(), _free_port()
    while front == upstream:
        upstream = _free_port()
    svc = cwd / "svc"
    start, stop, idle, absent = _write_loopback_service(svc, upstream_port=upstream, idle_value=60)
    cfg = cwd / "config.json"
    url = f"http://127.0.0.1:{front}/"
    args = [*launcher, "--config", str(cfg)]
    state = cfg.with_name(cfg.name + ".state")
    path = state / (sha256(b"bench").hexdigest() + ".json")
    _write_config(
        cfg, listen_port=front, upstream_port=upstream, start_sh=start, stop_sh=stop,
        idle_sh=idle, absent_sh=absent, hold_seconds=3, idle_seconds=120, poll_seconds=1,
        on_boot="restore", deadline_seconds=1 if case == "unknown" else 15,
    )

    def read_state() -> dict | None:
        return json.loads(path.read_text()) if path.exists() else None

    def live_check() -> dict:
        return json.loads(subprocess.check_output([*args, "--check"], cwd=cwd, env=env, timeout=10))

    def operator_status() -> dict:
        return json.loads(subprocess.check_output(
            [*launcher, "status", "--config", str(cfg)], cwd=cwd, env=env, timeout=10
        ))[0]

    def launch() -> subprocess.Popen:
        with (cwd / "daemon.log").open("ab") as log:
            child = subprocess.Popen(args, cwd=cwd, env=env, stdout=log, stderr=log)
        try:
            _wait_tcp(front)
        except BaseException:
            _stop_proc(child)
            raise
        return child

    def seed(stable: str) -> None:
        state.mkdir(mode=0o700)
        path.write_text(json.dumps({
            "version": 1,
            "service_id": "bench",
            "boot_id": SAVED_OTHER_BOOT,
            "stable": stable,
            "transition": None,
            "wake_hold": None,
            "pending_wake_seconds": None,
        }))
        path.chmod(0o600)

    proc = None
    try:
        if case in ("hold", "lost-hold-control"):
            proc = launch()
            _wait_wake_form(url)
            status = _http_post_form(f"{url}.sleepi/wake", {"seconds": "14", "return_to": "/"})
            if status != 303:
                raise RuntimeError(f"expected accepted wake, got HTTP {status}")
            observed = _wait(read_state, lambda row: row is not None and row["stable"] == "ready")
            if not observed["wake_hold"] or observed["wake_hold"]["seconds"] != 14:
                raise ValueError("durable record did not include the selected 14-second hold")
            _stop_proc(proc)
            proc = None
            if _http_get(f"http://127.0.0.1:{upstream}/health")[0] != 200:
                raise RuntimeError("upstream lost readiness with only the supervisor stopped")
            if case == "lost-hold-control":
                path.write_text(json.dumps({**observed, "wake_hold": None}))
            proc = launch()
            resumed = _wait(live_check, lambda row: row["observation_source"] == "live"
                            and type(row["remaining_min_awake_seconds"]) is int)
            sampled = time.monotonic_ns()
            current = read_state()
            if _launches(svc / "starts") != 1:
                raise RuntimeError("restart started the already-ready upstream")
            try:
                _verify_resumed_hold(observed, current, resumed, sampled)
            except ValueError as err:
                if case != "lost-hold-control":
                    raise
                return {"rejected": str(err), "starts": 1}
            if case == "lost-hold-control":
                raise RuntimeError("recovery check accepted a dropped hold")
            return {"saved_seconds": observed["wake_hold"]["seconds"],
                    "remaining_after_restart": resumed["remaining_min_awake_seconds"], "starts": 1}

        if case == "invalid":
            state.mkdir(mode=0o700)
            path.write_text("{invalid")
            path.chmod(0o600)
        else:
            seed("asleep" if case in ("asleep", "bypassed-restore-control") else "ready")
        original = path.read_bytes()
        if case == "unknown":
            absent.write_text("#!/bin/sh\nexit 1\n")
        proc = launch()
        if case in ("unknown", "invalid"):
            target_state = "unavailable" if case == "unknown" else "asleep"
            row = _wait(operator_status, lambda result: result["state"] == target_state)
            if row["can_wake"]:
                raise RuntimeError(f"{case}: operator status allowed a wake")
            status, body = _http_get(url)
            if (status != 503 or b'action="/.sleepi/wake"' in body
                    or path.read_bytes() != original or _launches(svc / "starts") != 0):
                raise RuntimeError(f"{case}: state or lifecycle changed without a valid observation")
            return {"http": status, "starts": 0, "record_untouched": True}
        if case == "ready":
            status, body = _wait(lambda: _http_get(url), lambda pair: pair[0] == 200)
            saved = _wait(read_state, lambda row: row["boot_id"] != SAVED_OTHER_BOOT
                          and row["stable"] == "ready")
            _verify_ready_restore(status, body, _launches(svc / "starts"))
            return {"http": status, "starts": 1, "stable": saved["stable"]}
        status = _wait_wake_form(url)
        saved = _wait(read_state, lambda row: row["boot_id"] != SAVED_OTHER_BOOT)
        starts = _launches(svc / "starts")
        if status != 503 or starts != 0 or saved["stable"] != "asleep":
            raise RuntimeError("restore did not preserve the prior asleep service")
        if case == "bypassed-restore-control":
            outcome, body = _http_get(url)
            try:
                _verify_ready_restore(outcome, body, starts)
            except ValueError as err:
                return {"rejected": str(err), "http": outcome, "starts": starts}
            raise RuntimeError("recovery check accepted the bypassed restore result")
        return {"http": status, "starts": starts, "stable": saved["stable"]}
    finally:
        _stop_proc(proc)
        subprocess.run([str(stop)], check=True, cwd=cwd, env=env, timeout=10)
        if not verify_cleanup_state(CleanupTracker(ports=[front, upstream]))["passed"]:
            raise RuntimeError("recovery trace left a listener active")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-bin", type=Path, required=True)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = {}
    for runtime in ("python", "rust"):
        home = (args.work_dir / runtime).resolve()
        launcher, env, _, _ = _install(runtime, home, args.native_bin.resolve(), args.wheel_dir.resolve())
        rows[runtime] = {
            case: _exercise(case, home / case, launcher, env)
            for case in ("hold", "lost-hold-control", "ready", "asleep",
                         "bypassed-restore-control", "unknown", "invalid")
        }
    args.output.write_text(json.dumps({"tested_revision": git_revision(), "runtimes": rows}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
