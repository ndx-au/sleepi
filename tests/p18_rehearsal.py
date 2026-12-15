"""P18-S01 portable and macOS lifecycle rehearsal harness (disposable loopback service)."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import platform
import resource
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

from aiohttp import ClientError, web

from sleepi.boot import read_boot_id
from sleepi.config import load_config
from sleepi.operator import operator_snapshot
from sleepi.wake_page import WAKE_PATH

from .daemon_support import (
    action_count,
    client,
    configured_service,
    daemon,
    eventually,
    listen_address,
    serve,
)
from .support import CLI, fixture_args, write_config

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "p18-rehearsal-v1"
VALID_MODES = ("simulated", "live-macos")


class RehearsalError(RuntimeError):
    """Raised when a rehearsal scenario, cleanup check, or validation fails."""


@dataclass
class CleanupTracker:
    """Tracks disposable resources created during a rehearsal run."""

    temp_dirs: list[Path] = field(default_factory=list)
    pids: list[int] = field(default_factory=list)
    ports: list[int] = field(default_factory=list)
    state_paths: list[Path] = field(default_factory=list)


def _git_revision() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if result.returncode == 0:
        return result.stdout.strip()
    return "unknown"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _port_of(address: str) -> int:
    return int(address.rsplit(":", 1)[1])


def _read_process_rss_bytes(pid: int) -> int | None:
    """Read resident set size in bytes on Linux (/proc) or macOS (ps)."""
    if sys.platform == "linux":
        statm = Path(f"/proc/{pid}/statm")
        try:
            pages = int(statm.read_text(encoding="utf-8").split()[1])
            return pages * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            return None
    if sys.platform == "darwin":
        result = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            try:
                return int(result.stdout.strip()) * 1024
            except ValueError:
                return None
    return None


def _sample_child_rusage() -> dict[str, float | int]:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    # Linux reports ru_maxrss in KiB; macOS reports ru_maxrss in bytes.
    max_rss_bytes = (
        int(usage.ru_maxrss)
        if sys.platform == "darwin"
        else int(usage.ru_maxrss) * 1024
    )
    return {
        "cpu_user_seconds": round(float(usage.ru_utime), 6),
        "cpu_system_seconds": round(float(usage.ru_stime), 6),
        "max_rss_bytes": max_rss_bytes,
    }


def verify_cleanup_state(tracker: CleanupTracker) -> dict[str, Any]:
    """Verify all temporary dirs, PIDs, sockets, and loopback ports are removed."""
    leftover_dirs = [str(p) for p in tracker.temp_dirs if p.exists()]
    leftover_state = [str(p) for p in tracker.state_paths if p.exists()]
    orphaned_pids = [pid for pid in tracker.pids if _pid_alive(pid)]
    bound_ports = [port for port in tracker.ports if _port_listening(port)]

    failures: list[str] = []
    if leftover_dirs:
        failures.append(f"leftover temp directories: {len(leftover_dirs)}")
    if leftover_state:
        failures.append(f"leftover state/socket/lock paths: {len(leftover_state)}")
    if orphaned_pids:
        failures.append(f"orphaned processes still alive: {orphaned_pids}")
    if bound_ports:
        failures.append(f"loopback ports still bound: {bound_ports}")

    return {
        "passed": len(failures) == 0,
        "temp_dirs_checked": len(tracker.temp_dirs),
        "state_paths_checked": len(tracker.state_paths),
        "pids_checked": len(tracker.pids),
        "ports_checked": len(tracker.ports),
        "leftover_dirs": leftover_dirs,
        "leftover_state": leftover_state,
        "orphaned_pids": orphaned_pids,
        "bound_ports": bound_ports,
        "failures": failures,
    }


async def _wait_for_front_door(session, front_url: str, services) -> float:
    start = time.monotonic()

    async def ready() -> bool:
        try:
            snap = await operator_snapshot(services)
            if snap[0]["state"] not in ("asleep", "ready"):
                return False
            async with session.get(f"{front_url}/health") as resp:
                return resp.status in (200, 503)
        except (OSError, ClientError):
            return False

    await eventually(ready, timeout=8.0)
    return (time.monotonic() - start) * 1000.0


async def _wake_via_front_door(session, front_url: str) -> float:
    start = time.monotonic()
    async with session.post(
        f"{front_url}{WAKE_PATH}",
        data={"seconds": "60", "return_to": "/health"},
        allow_redirects=False,
    ) as resp:
        if resp.status != 303:
            raise RehearsalError(f"expected 303 from wake, got {resp.status}")

    async def upstream_ready() -> bool:
        try:
            async with session.get(f"{front_url}/health") as resp:
                return resp.status == 200
        except OSError:
            return False

    await eventually(upstream_ready, timeout=5.0)
    return (time.monotonic() - start) * 1000.0


async def _scenario_sleep_resume(
    mode: str, tracker: CleanupTracker
) -> dict[str, Any]:
    """Exercise startup, wake, simulated system sleep/resume, and same-boot check."""
    upstream_paused = False

    async def handler(request: web.Request) -> web.Response:
        if upstream_paused:
            return web.Response(status=503, text="sleeping\n")
        if request.path == "/health":
            return web.Response(status=200, text="ok\n")
        return web.Response(status=200, text="ready\n")

    with TemporaryDirectory(prefix="sleepi-p18-sleep-") as folder:
        root = Path(folder)
        tracker.temp_dirs.append(root)
        tracker.state_paths.extend(
            [
                root / "sleepi.json.state",
                root / "sleepi.json.state" / "operator.sock",
                root / "sleepi.json.state" / "status.sock",
            ]
        )
        front_addr = listen_address()
        tracker.ports.append(_port_of(front_addr))

        pre_boot_id = str(read_boot_id())
        async with serve(handler) as upstream_url, client() as session:
            tracker.ports.append(_port_of(upstream_url))
            svc = configured_service(root, "rehearsal", upstream_url, listen=front_addr)
            svc["on_boot"] = "asleep"
            write_config(root, [svc])
            loaded_services = load_config(root / "sleepi.json")
            front_url = f"http://{front_addr}"

            async with daemon(root) as proc:
                tracker.pids.append(proc.pid)
                startup_ms = await _wait_for_front_door(
                    session, front_url, loaded_services
                )
                wake_ms = await _wake_via_front_door(session, front_url)
                daemon_rss = _read_process_rss_bytes(proc.pid)

                # Simulate system sleep: pause daemon & upstream, then resume.
                sleep_started = time.monotonic()
                upstream_paused = True
                if mode == "simulated":
                    proc.send_signal(signal.SIGSTOP)
                    await asyncio.sleep(0.15)
                    proc.send_signal(signal.SIGCONT)
                else:
                    await asyncio.sleep(0.15)
                upstream_paused = False
                sleep_duration_ms = (time.monotonic() - sleep_started) * 1000.0

                post_boot_id = str(read_boot_id())
                if pre_boot_id != post_boot_id:
                    raise RehearsalError("boot_id changed unexpectedly during sleep/resume")

                async with session.get(f"{front_url}/health") as resp:
                    if resp.status != 200:
                        raise RehearsalError(f"post-resume health returned {resp.status}")

                snapshot = await operator_snapshot(loaded_services)
                state_name = snapshot[0]["state"]

        return {
            "passed": True,
            "mode": mode,
            "startup_latency_ms": round(startup_ms, 3),
            "wake_latency_ms": round(wake_ms, 3),
            "sleep_duration_ms": round(sleep_duration_ms, 3),
            "same_boot_preserved": pre_boot_id == post_boot_id,
            "post_resume_state": state_name,
            "daemon_rss_bytes": daemon_rss,
        }


async def _scenario_lost_network(tracker: CleanupTracker) -> dict[str, Any]:
    """Exercise lost network / unreachable upstream during ready & wake, then recovery."""
    upstream_addr = listen_address()
    tracker.ports.append(_port_of(upstream_addr))

    async def handler(request: web.Request) -> web.Response:
        if request.path == "/health":
            return web.Response(status=200, text="ok\n")
        return web.Response(status=200, text="ready\n")

    with TemporaryDirectory(prefix="sleepi-p18-net-") as folder:
        root = Path(folder)
        tracker.temp_dirs.append(root)
        tracker.state_paths.append(root / "sleepi.json.state")
        front_addr = listen_address()
        tracker.ports.append(_port_of(front_addr))
        front_url = f"http://{front_addr}"
        upstream_url = f"http://{upstream_addr}"

        svc = configured_service(root, "rehearsal", upstream_url, listen=front_addr)
        svc["on_boot"] = "asleep"
        svc["ready"]["deadline_seconds"] = 1
        write_config(root, [svc])
        loaded_services = load_config(root / "sleepi.json")

        async with daemon(root) as proc, client() as session:
            tracker.pids.append(proc.pid)

            # 1. Start upstream, wait for front door, and wake service to ready.
            async with serve(handler, address=upstream_addr):
                await _wait_for_front_door(session, front_url, loaded_services)
                await _wake_via_front_door(session, front_url)

            # 2. Upstream listener is now closed (lost network while ready).
            async with session.get(f"{front_url}/health") as resp:
                lost_status = resp.status
            if lost_status != 503:
                raise RehearsalError(
                    f"expected 503 when upstream network lost, got {lost_status}"
                )

            # 3. Restore upstream and verify clean recovery (direct ready or wake).
            async with serve(handler, address=upstream_addr):
                async with session.get(f"{front_url}/health") as resp:
                    if resp.status == 200:
                        recovery_wake_ms = 0.0
                    else:
                        recovery_wake_ms = await _wake_via_front_door(session, front_url)
                async with session.get(f"{front_url}/health") as resp:
                    recovered_status = resp.status
                if recovered_status != 200:
                    raise RehearsalError(
                        f"expected 200 after network restore, got {recovered_status}"
                    )

        return {
            "passed": True,
            "lost_network_status": lost_status,
            "recovered_status": recovered_status,
            "recovery_wake_latency_ms": round(recovery_wake_ms, 3),
        }


async def _scenario_interrupted_shutdown(tracker: CleanupTracker) -> dict[str, Any]:
    """Abort daemon mid-transition with SIGTERM, verify no orphans/corrupt state & recover."""

    async def handler(request: web.Request) -> web.Response:
        if request.path == "/health":
            return web.Response(status=200, text="ok\n")
        return web.Response(status=200, text="ready\n")

    with TemporaryDirectory(prefix="sleepi-p18-abort-") as folder:
        root = Path(folder)
        tracker.temp_dirs.append(root)
        state_dir = root / "sleepi.json.state"
        tracker.state_paths.extend(
            [state_dir, state_dir / "operator.sock", state_dir / "status.sock"]
        )
        front_addr = listen_address()
        tracker.ports.append(_port_of(front_addr))
        front_url = f"http://{front_addr}"

        async with serve(handler) as upstream_url, client() as session:
            tracker.ports.append(_port_of(upstream_url))
            svc = configured_service(root, "rehearsal", upstream_url, listen=front_addr)
            svc["on_boot"] = "asleep"
            write_config(root, [svc])
            loaded_services = load_config(root / "sleepi.json")

            # First daemon run: wake, then send SIGTERM mid-transition.
            with (root / "daemon.log").open("wb") as log:
                proc1 = await asyncio.create_subprocess_exec(
                    CLI, *fixture_args(()), cwd=root, stdout=log, stderr=log
                )
            tracker.pids.append(proc1.pid)
            await _wait_for_front_door(session, front_url, loaded_services)
            async with session.post(
                f"{front_url}{WAKE_PATH}",
                data={"seconds": "30", "return_to": "/health"},
                allow_redirects=False,
            ):
                pass
            proc1.send_signal(signal.SIGTERM)
            rc1 = await asyncio.wait_for(proc1.wait(), timeout=5.0)

            if _port_listening(_port_of(front_addr)):
                raise RehearsalError("front door port remained bound after SIGTERM")

            # Verify state JSON on disk is intact (not truncated/corrupt).
            state_files = list(state_dir.glob("*.json"))
            for sf in state_files:
                json.loads(sf.read_text(encoding="utf-8"))

            # Restart daemon on same config/state-dir and verify clean recovery.
            async with daemon(root) as proc2:
                tracker.pids.append(proc2.pid)
                recovery_startup_ms = await _wait_for_front_door(
                    session, front_url, loaded_services
                )
                recovery_wake_ms = await _wake_via_front_door(session, front_url)
                starts = action_count(root, "rehearsal", "start")

        return {
            "passed": True,
            "interrupted_returncode": rc1,
            "state_files_valid": len(state_files),
            "port_released_on_abort": True,
            "recovery_startup_latency_ms": round(recovery_startup_ms, 3),
            "recovery_wake_latency_ms": round(recovery_wake_ms, 3),
            "start_action_count": starts,
        }


def validate_rehearsal_report(report: dict[str, Any]) -> None:
    """Validate structure and sanitization invariants of a P18 rehearsal report."""
    if report.get("schema_version") != SCHEMA_VERSION:
        raise RehearsalError(f"unexpected schema_version: {report.get('schema_version')!r}")
    if not report.get("revision"):
        raise RehearsalError("missing git revision")
    env = report.get("environment")
    if not isinstance(env, dict) or env.get("loopback_only") is not True:
        raise RehearsalError("rehearsal must be loopback_only=True")
    if report.get("classification") not in ("simulation/fixture", "live_host"):
        raise RehearsalError(f"invalid classification: {report.get('classification')!r}")
    scenarios = report.get("scenarios", {})
    for name in ("sleep_resume", "lost_network", "interrupted_shutdown"):
        sc = scenarios.get(name)
        if not isinstance(sc, dict) or sc.get("passed") is not True:
            raise RehearsalError(f"scenario {name} did not pass")
    cleanup = report.get("cleanup_verification")
    if not isinstance(cleanup, dict) or cleanup.get("passed") is not True:
        raise RehearsalError(f"cleanup verification failed: {cleanup!r}")
    metrics = report.get("metrics", {})
    for key in ("startup_latency_ms", "wake_latency_ms", "cpu_user_seconds", "cpu_system_seconds"):
        val = metrics.get(key)
        if not isinstance(val, (int, float)) or isinstance(val, bool) or val < 0:
            raise RehearsalError(f"invalid metric {key}: {val!r}")


async def run_rehearsal(*, mode: str = "simulated", opt_in_live: bool = False) -> dict[str, Any]:
    """Run all P18-S01 rehearsal scenarios and post-run cleanup verification."""
    if mode not in VALID_MODES:
        raise RehearsalError(f"unsupported mode {mode!r}; expected one of {VALID_MODES}")
    if mode == "live-macos" and sys.platform != "darwin":
        raise RehearsalError(
            "mode 'live-macos' requires macOS (darwin); use --mode simulated on Linux"
        )
    if opt_in_live:
        raise RehearsalError(
            "live operator service rehearsal is owned by P18-S03 and requires an approved host"
        )

    tracker = CleanupTracker()
    sleep_resume = await _scenario_sleep_resume(mode, tracker)
    lost_network = await _scenario_lost_network(tracker)
    interrupted_shutdown = await _scenario_interrupted_shutdown(tracker)
    cleanup = verify_cleanup_state(tracker)
    if not cleanup["passed"]:
        raise RehearsalError(f"post-run cleanup failed: {cleanup['failures']}")

    rusage = _sample_child_rusage()
    classification = "live_host" if mode == "live-macos" else "simulation/fixture"
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "classification": classification,
        "revision": _git_revision(),
        "environment": {
            "platform": sys.platform,
            "python_version": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "loopback_only": True,
            "mode": mode,
            "opt_in_live_service": False,
        },
        "metrics": {
            "startup_latency_ms": sleep_resume["startup_latency_ms"],
            "wake_latency_ms": sleep_resume["wake_latency_ms"],
            "daemon_rss_bytes": sleep_resume["daemon_rss_bytes"],
            "cpu_user_seconds": rusage["cpu_user_seconds"],
            "cpu_system_seconds": rusage["cpu_system_seconds"],
            "max_rss_bytes": rusage["max_rss_bytes"],
        },
        "scenarios": {
            "sleep_resume": sleep_resume,
            "lost_network": lost_network,
            "interrupted_shutdown": interrupted_shutdown,
        },
        "cleanup_verification": cleanup,
    }
    validate_rehearsal_report(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run P18-S01 portable lifecycle rehearsal")
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        default="live-macos" if sys.platform == "darwin" else "simulated",
        help="Rehearsal execution mode (default: simulated on Linux, live-macos on Darwin)",
    )
    parser.add_argument(
        "--opt-in-live-service",
        action="store_true",
        help="Explicit opt-in flag for live service trials (P18-S03 only)",
    )
    parser.add_argument("--out", type=Path, help="Optional path to write sanitized JSON report")
    args = parser.parse_args()

    report = asyncio.run(
        run_rehearsal(mode=args.mode, opt_in_live=args.opt_in_live_service)
    )
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
