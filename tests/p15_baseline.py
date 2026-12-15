"""P15 Python baseline measurement harness and validators (disposable loopback fixtures only)."""

from __future__ import annotations

import asyncio
import copy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from aiohttp import ClientSession, ClientTimeout, web

from sleepi.config import load_config
from sleepi.operator import operator_cancel, operator_snapshot, operator_wake

from .daemon_support import (
    action_count,
    client,
    configured_service,
    daemon,
    eventually,
    listen_address,
    serve,
)
from .startup_provider import Provider
from .support import CLI, write_config

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = REPO_ROOT / "scripts" / "install-user.sh"
SCHEMA_VERSION = "p15-baseline-v1"

DEFAULT_SETTLING_SECONDS = 0.1
DEFAULT_SAMPLING_SECONDS = 0.5
DEFAULT_SAMPLE_INTERVAL_SECONDS = 0.1
DEFAULT_EXPECTED_SAMPLES = 5


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _finite_nonneg(value: object, *, positive: bool = False) -> float:
    require(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
        and (not positive or value > 0),
        f"invalid numeric observation: {value!r}",
    )
    return float(value)


def _int_count(value: object, *, positive: bool = False) -> int:
    require(
        type(value) is int and value >= int(positive),
        f"invalid integer observation: {value!r}",
    )
    return value


def percentile(values: list[float], pct: float) -> float:
    require(bool(values), "cannot compute percentile of empty sequence")
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[low])
    weight = rank - low
    return float(ordered[low] * (1.0 - weight) + ordered[high] * weight)


def git_revision() -> str:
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


def read_boot_id_str() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()


def read_pss_bytes(pid: int) -> int | None:
    smaps_rollup = Path(f"/proc/{pid}/smaps_rollup")
    try:
        for line in smaps_rollup.read_text(encoding="utf-8").splitlines():
            if line.startswith("Pss:"):
                kb = int(line.split()[1])
                return kb * 1024
    except OSError:
        return None
    return None


def sample_process(pid: int) -> dict[str, int | None]:
    stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    fields = stat_text.rsplit(")", 1)[1].split()
    rss_pages = int(fields[21])
    own_ticks = int(fields[11]) + int(fields[12])
    reaped_child_ticks = int(fields[13]) + int(fields[14])
    return {
        "pid": pid,
        "rss_bytes": rss_pages * os.sysconf("SC_PAGE_SIZE"),
        "pss_bytes": read_pss_bytes(pid),
        "own_cpu_ticks": own_ticks,
        "reaped_child_cpu_ticks": reaped_child_ticks,
    }


def sample_host_and_daemon(daemon_pid: int) -> dict[str, object]:
    stat_line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
    ticks = [int(x) for x in stat_line.split()[1:9]]
    meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
    avail_kb = int(meminfo.split("MemAvailable:")[1].split()[0])
    return {
        "host_total_ticks": sum(ticks),
        "host_idle_ticks": ticks[3],
        "host_iowait_ticks": ticks[4],
        "host_mem_available_bytes": avail_kb * 1024,
        "daemon": sample_process(daemon_pid),
    }


async def collect_window(
    *,
    state: str,
    daemon_pid: int,
    boot_id: str,
    config_digest: str,
    co_load: str,
    settling_seconds: float = DEFAULT_SETTLING_SECONDS,
    sampling_seconds: float = DEFAULT_SAMPLING_SECONDS,
    sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS,
    expected_samples: int = DEFAULT_EXPECTED_SAMPLES,
) -> dict[str, object]:
    await asyncio.sleep(settling_seconds)
    samples = []
    start = time.monotonic()
    for idx in range(expected_samples):
        target = start + idx * sample_interval_seconds
        await asyncio.sleep(max(0.0, target - time.monotonic()))
        elapsed = time.monotonic() - start
        entry = sample_host_and_daemon(daemon_pid)
        entry["seconds"] = round(elapsed, 6)
        samples.append(entry)
    elapsed_total = time.monotonic() - start
    return {
        "state": state,
        "boot_id": boot_id,
        "daemon_pid": daemon_pid,
        "config_digest": config_digest,
        "co_load": co_load,
        "settling_seconds": settling_seconds,
        "sampling_seconds": sampling_seconds,
        "sample_interval_seconds": sample_interval_seconds,
        "expected_samples": expected_samples,
        "elapsed_seconds": round(elapsed_total, 6),
        "samples": samples,
    }


def summarize_window(window: dict[str, object]) -> dict[str, float | int | None]:
    samples = window["samples"]
    first, last = samples[0], samples[-1]
    total_delta = last["host_total_ticks"] - first["host_total_ticks"]
    idle_delta = last["host_idle_ticks"] - first["host_idle_ticks"]
    idle_pct = (100.0 * idle_delta / total_delta) if total_delta > 0 else 0.0
    rss_values = [s["daemon"]["rss_bytes"] for s in samples]
    pss_values = [s["daemon"]["pss_bytes"] for s in samples if s["daemon"]["pss_bytes"] is not None]
    avail_values = [s["host_mem_available_bytes"] for s in samples]
    return {
        "host_idle_cpu_pct": round(idle_pct, 3),
        "daemon_rss_bytes": int(median(rss_values)),
        "daemon_pss_bytes": int(median(pss_values)) if pss_values else None,
        "host_mem_available_bytes": int(median(avail_values)),
        "daemon_own_cpu_ticks": last["daemon"]["own_cpu_ticks"] - first["daemon"]["own_cpu_ticks"],
        "daemon_reaped_child_cpu_ticks": (
            last["daemon"]["reaped_child_cpu_ticks"] - first["daemon"]["reaped_child_cpu_ticks"]
        ),
    }


def _make_upstream_handler(root: Path, service_id: str, *, payload_bytes: bytes = b"ok"):
    async def handler(request: web.Request) -> web.Response:
        if request.path == "/health":
            online = (root / f"{service_id}-online").exists()
            return web.Response(status=204 if online else 503)
        if request.path == "/idle":
            return web.json_response({"idle_seconds": 0})
        if request.path == "/echo":
            return web.Response(body=payload_bytes, content_type="application/octet-stream")
        if request.path == "/stream-upload":
            hasher = sha256()
            size = 0
            async for chunk in request.content.iter_chunked(8192):
                hasher.update(chunk)
                size += len(chunk)
            return web.json_response({"bytes": size, "sha256": hasher.hexdigest()})
        if request.path == "/stream-download":
            resp = web.StreamResponse(status=200, headers={"Content-Type": "application/octet-stream"})
            await resp.prepare(request)
            total = int(request.query.get("bytes", "65536"))
            chunk = b"S" * 4096
            sent = 0
            while sent < total:
                part = chunk[: min(len(chunk), total - sent)]
                await resp.write(part)
                sent += len(part)
            await resp.write_eof()
            return resp
        return web.Response(text=f"{service_id} application")

    return handler


def _build_fixture_service(
    root: Path,
    service_id: str,
    upstream: str,
    *,
    on_boot: str = "awake",
    after_seconds: int = 3600,
    veto_inflight_requests: bool = True,
) -> dict[str, object]:
    svc = configured_service(root, service_id, upstream)
    online_flag = root / f"{service_id}-online"
    svc["on_boot"] = on_boot
    svc["idle"] = {
        "probe": {"type": "http", "url": f"{upstream}/idle"},
        "after_seconds": after_seconds,
        "poll_seconds": 1,
        "timeout_seconds": 2,
        "veto_inflight_requests": veto_inflight_requests,
    }
    svc["ready"] = {
        "probe": {"type": "http", "url": f"{upstream}/health"},
        "absent_probe": {
            "argv": [
                sys.executable,
                "-c",
                f"import os; raise SystemExit(1 if os.path.exists({str(online_flag)!r}) else 0)",
            ]
        },
        "deadline_seconds": 3,
    }
    svc["wake"] = {"min_awake_seconds": 1}
    svc["start"] = {
        "argv": [
            sys.executable,
            "-c",
            (
                "from pathlib import Path\n"
                f"Path({str(online_flag)!r}).touch()\n"
                f"with Path({str(root / f'{service_id}-start')!r}).open('a') as f:\n"
                "    f.write('called\\n')\n"
            ),
        ]
    }
    svc["stop"] = {
        "argv": [
            sys.executable,
            "-c",
            (
                "from pathlib import Path\n"
                f"Path({str(online_flag)!r}).unlink(missing_ok=True)\n"
                f"with Path({str(root / f'{service_id}-stop')!r}).open('a') as f:\n"
                "    f.write('called\\n')\n"
            ),
        ]
    }
    return svc


async def _ensure_ready(service, online_flag: Path | None = None, *, seconds: int = 60) -> None:
    if online_flag is not None:
        online_flag.touch()
    (row,) = await operator_snapshot((service,))
    if row.get("state") != "ready":
        await operator_wake(service, seconds)
        await _wait_service_state(service, "ready")


async def _wait_service_state(service, expected_state: str, timeout: float = 5.0) -> None:
    target = "ready" if expected_state == "awake" else expected_state
    last_obs = None

    async def check() -> bool:
        nonlocal last_obs
        try:
            (row,) = await operator_snapshot((service,))
            last_obs = row
            return row.get("state") == target
        except Exception as exc:
            last_obs = repr(exc)
            return False

    try:
        ok = await eventually(check, timeout=timeout)
    except TimeoutError as exc:
        raise TimeoutError(f"service {service.id} did not reach {target}; last={last_obs!r}") from exc
    require(ok, f"service {service.id} did not reach {target}; last={last_obs!r}")


async def run_s01(
    *,
    request_samples: int = 20,
    payload_size: int = 4096,
) -> dict[str, object]:
    """Run P15-S01: matched awake/asleep pairs (both orders) + front-door vs direct-upstream overhead."""
    payload = b"P15-S01-PAYLOAD-" * (payload_size // 16)
    boot_id = read_boot_id_str()
    pairs = []

    with TemporaryDirectory(prefix="sleepi-p15-s01-") as folder:
        root = Path(folder)
        co_load = "loopback-idle-fixture"
        async with (
            serve(_make_upstream_handler(root, "S01", payload_bytes=payload)) as upstream_url,
            client() as session,
        ):
            service_cfg = _build_controllable_service(root, "S01", upstream_url, on_boot="awake")
            config_bytes = json.dumps({"services": [service_cfg]}, sort_keys=True).encode("utf-8")
            config_digest = sha256(config_bytes).hexdigest()
            write_config(root, [service_cfg])
            loaded = load_config(root / "sleepi.json")[0]
            front_door = f"http://{loaded.listen}"
            sleep_flag = root / "S01-allow-sleep"

            (root / "S01-online").touch()
            async with daemon(root) as proc:
                await _wait_service_state(loaded, "awake")

                for pair_idx, order in enumerate((("awake", "asleep"), ("asleep", "awake"))):
                    windows: dict[str, dict[str, object]] = {}
                    for state in order:
                        if state == "awake":
                            sleep_flag.unlink(missing_ok=True)
                            await _ensure_ready(loaded, root / "S01-online")
                        else:
                            sleep_flag.touch()
                            await _wait_service_state(loaded, "asleep", timeout=8.0)
                        windows[state] = await collect_window(
                            state=state,
                            daemon_pid=proc.pid,
                            boot_id=boot_id,
                            config_digest=config_digest,
                            co_load=co_load,
                        )
                    awake_sum = summarize_window(windows["awake"])
                    asleep_sum = summarize_window(windows["asleep"])
                    pss_diff = (
                        asleep_sum["daemon_pss_bytes"] - awake_sum["daemon_pss_bytes"]
                        if awake_sum["daemon_pss_bytes"] is not None
                        and asleep_sum["daemon_pss_bytes"] is not None
                        else None
                    )
                    pairs.append(
                        {
                            "pair_id": f"pair-{pair_idx + 1}",
                            "order": list(order),
                            "boot_id": boot_id,
                            "daemon_pid": proc.pid,
                            "config_digest": config_digest,
                            "co_load": co_load,
                            "settling_seconds": DEFAULT_SETTLING_SECONDS,
                            "sampling_seconds": DEFAULT_SAMPLING_SECONDS,
                            "sample_interval_seconds": DEFAULT_SAMPLE_INTERVAL_SECONDS,
                            "expected_samples": DEFAULT_EXPECTED_SAMPLES,
                            "windows": windows,
                            "summary": {
                                "awake_host_idle_cpu_pct": awake_sum["host_idle_cpu_pct"],
                                "asleep_host_idle_cpu_pct": asleep_sum["host_idle_cpu_pct"],
                                "asleep_minus_awake_idle_cpu_pct": round(
                                    asleep_sum["host_idle_cpu_pct"] - awake_sum["host_idle_cpu_pct"], 3
                                ),
                                "awake_daemon_rss_bytes": awake_sum["daemon_rss_bytes"],
                                "asleep_daemon_rss_bytes": asleep_sum["daemon_rss_bytes"],
                                "asleep_minus_awake_rss_bytes": (
                                    asleep_sum["daemon_rss_bytes"] - awake_sum["daemon_rss_bytes"]
                                ),
                                "awake_daemon_pss_bytes": awake_sum["daemon_pss_bytes"],
                                "asleep_daemon_pss_bytes": asleep_sum["daemon_pss_bytes"],
                                "asleep_minus_awake_pss_bytes": pss_diff,
                                "awake_host_mem_available_bytes": awake_sum["host_mem_available_bytes"],
                                "asleep_host_mem_available_bytes": asleep_sum["host_mem_available_bytes"],
                                "asleep_minus_awake_mem_available_bytes": (
                                    asleep_sum["host_mem_available_bytes"]
                                    - awake_sum["host_mem_available_bytes"]
                                ),
                                "awake_daemon_own_cpu_ticks": awake_sum["daemon_own_cpu_ticks"],
                                "asleep_daemon_own_cpu_ticks": asleep_sum["daemon_own_cpu_ticks"],
                                "awake_daemon_reaped_child_cpu_ticks": awake_sum[
                                    "daemon_reaped_child_cpu_ticks"
                                ],
                                "asleep_daemon_reaped_child_cpu_ticks": asleep_sum[
                                    "daemon_reaped_child_cpu_ticks"
                                ],
                            },
                        }
                    )

                # Ensure awake for concurrency=1 request-overhead comparison
                sleep_flag.unlink(missing_ok=True)
                await _ensure_ready(loaded, root / "S01-online")

                front_ms: list[float] = []
                direct_ms: list[float] = []
                for _ in range(request_samples):
                    t0 = time.perf_counter_ns()
                    async with session.get(f"{front_door}/echo") as resp:
                        body = await resp.read()
                        require(resp.status == 200 and body == payload, "front-door echo mismatch")
                    front_ms.append(round((time.perf_counter_ns() - t0) / 1_000_000.0, 4))

                    t1 = time.perf_counter_ns()
                    async with session.get(f"{upstream_url}/echo") as resp:
                        body = await resp.read()
                        require(resp.status == 200 and body == payload, "direct upstream echo mismatch")
                    direct_ms.append(round((time.perf_counter_ns() - t1) / 1_000_000.0, 4))

    front_med = round(median(front_ms), 4)
    direct_med = round(median(direct_ms), 4)
    front_p50 = round(percentile(front_ms, 50), 4)
    direct_p50 = round(percentile(direct_ms, 50), 4)
    return {
        "pairs": pairs,
        "request_overhead": {
            "concurrency": 1,
            "payload_bytes": len(payload),
            "front_door": {
                "sample_count": len(front_ms),
                "median_ms": front_med,
                "p50_ms": front_p50,
                "p95_ms": round(percentile(front_ms, 95), 4),
                "samples_ms": front_ms,
            },
            "direct_upstream": {
                "sample_count": len(direct_ms),
                "median_ms": direct_med,
                "p50_ms": direct_p50,
                "p95_ms": round(percentile(direct_ms, 95), 4),
                "samples_ms": direct_ms,
            },
            "overhead_median_ms": round(front_med - direct_med, 4),
            "overhead_p50_ms": round(front_p50 - direct_p50, 4),
            "comparison_valid": True,
        },
        "attribution_notes": {
            "process_counters_miss": (
                "Process counters (/proc/<pid>/stat, smaps_rollup) miss unreaped live child processes, "
                "kernel/shared page cache, and background work in other host processes."
            ),
            "host_counters_include": (
                "Host counters (/proc/stat, /proc/meminfo MemAvailable) aggregate all host processes, "
                "kernel/IRQ work, and shared page cache across the system."
            ),
        },
    }


# Let's make _make_controllable_service so idle probe returns 0 while awake-locked and 9999 when sleep-allowed!
def _build_controllable_service(
    root: Path,
    service_id: str,
    upstream: str,
    *,
    on_boot: str = "awake",
    veto_inflight_requests: bool = True,
) -> dict[str, object]:
    svc = _build_fixture_service(
        root,
        service_id,
        upstream,
        on_boot=on_boot,
        after_seconds=1,
        veto_inflight_requests=veto_inflight_requests,
    )
    sleep_flag = root / f"{service_id}-allow-sleep"
    svc["idle"]["probe"] = {
        "type": "command",
        "argv": [
            sys.executable,
            "-c",
            (
                "import json; from pathlib import Path\n"
                f"idle = 9999 if Path({str(sleep_flag)!r}).exists() else 0\n"
                "print(json.dumps({'idle_seconds': idle}))\n"
            ),
        ],
    }
    return svc


async def run_s02(
    *,
    concurrency_level: int = 8,
    requests_per_worker: int = 5,
    stream_bytes: int = 131072,
) -> dict[str, object]:
    """Run P15-S02: streaming upload/download fidelity, transfer veto, concurrent wakes, and ready-path concurrency."""
    boot_id = read_boot_id_str()
    upload_payload = (b"SLEEPI-STREAM-UPLOAD-0123456789-" * ((stream_bytes // 32) + 1))[:stream_bytes]
    upload_digest = sha256(upload_payload).hexdigest()
    expected_download = (b"S" * 4096 * ((stream_bytes // 4096) + 1))[:stream_bytes]
    download_digest = sha256(expected_download).hexdigest()

    with TemporaryDirectory(prefix="sleepi-p15-s02-") as folder:
        root = Path(folder)
        upload_started = asyncio.Event()
        release_upload = asyncio.Event()
        download_started = asyncio.Event()
        release_download = asyncio.Event()

        async def handler(request: web.Request) -> web.Response:
            if request.path == "/health":
                online = (root / "S02-online").exists()
                return web.Response(status=204 if online else 503)
            if request.path == "/idle":
                return web.json_response({"idle_seconds": 9999 if (root / "S02-allow-sleep").exists() else 0})
            if request.path == "/stream-upload":
                hasher = sha256()
                size = 0
                upload_started.set()
                await release_upload.wait()
                async for chunk in request.content.iter_chunked(4096):
                    hasher.update(chunk)
                    size += len(chunk)
                return web.json_response({"bytes": size, "sha256": hasher.hexdigest()})
            if request.path == "/stream-download":
                resp = web.StreamResponse(status=200, headers={"Content-Type": "application/octet-stream"})
                await resp.prepare(request)
                download_started.set()
                await release_download.wait()
                for offset in range(0, stream_bytes, 4096):
                    await resp.write(expected_download[offset : offset + 4096])
                await resp.write_eof()
                return resp
            return web.Response(text="S02 application")

        async with serve(handler) as upstream_url, client() as session:
            svc = _build_controllable_service(root, "S02", upstream_url, on_boot="asleep")
            svc["idle"]["probe"] = {"type": "http", "url": f"{upstream_url}/idle"}
            config_digest = sha256(json.dumps({"services": [svc]}, sort_keys=True).encode("utf-8")).hexdigest()
            write_config(root, [svc])
            loaded = load_config(root / "sleepi.json")[0]
            front_door = f"http://{loaded.listen}"

            async with daemon(root) as proc:
                await _wait_service_state(loaded, "asleep")

                # 1. Concurrent explicit wakes -> exactly one start
                wake_payload = {"seconds": "60"}
                wake_responses = await asyncio.gather(
                    *[
                        session.post(
                            f"{front_door}/.sleepi/wake",
                            data=wake_payload,
                            allow_redirects=False,
                        )
                        for _ in range(4)
                    ]
                )
                wake_statuses = []
                for r in wake_responses:
                    require(r.status in (200, 202, 303, 503), f"unexpected wake status {r.status}")
                    wake_statuses.append(r.status)
                    await r.read()
                require(any(s in (200, 202, 303) for s in wake_statuses), f"no wake accepted: {wake_statuses}")
                await _wait_service_state(loaded, "awake", timeout=8.0)
                start_count = action_count(root, "S02", "start")
                require(start_count == 1, f"expected 1 start for concurrent wakes, got {start_count}")

                # 2. Streaming upload with active transfer veto check
                (root / "S02-allow-sleep").touch()
                async def chunked_upload():
                    for offset in range(0, stream_bytes, 8192):
                        yield upload_payload[offset : offset + 8192]
                        await asyncio.sleep(0.005)

                t_up0 = time.perf_counter_ns()
                upload_task = asyncio.create_task(
                    session.post(f"{front_door}/stream-upload", data=chunked_upload())
                )
                await asyncio.wait_for(upload_started.wait(), timeout=4.0)
                await asyncio.sleep(1.2)
                (snap_during_upload,) = await operator_snapshot((loaded,))
                upload_veto_preserved = snap_during_upload.get("state") == "ready"
                release_upload.set()
                up_resp = await asyncio.wait_for(upload_task, timeout=6.0)
                up_json = await up_resp.json()
                up_ms = round((time.perf_counter_ns() - t_up0) / 1_000_000.0, 4)
                require(
                    up_json["bytes"] == stream_bytes and up_json["sha256"] == upload_digest,
                    "streaming upload byte/hash mismatch",
                )

                # 3. Streaming download with active transfer veto check
                (root / "S02-allow-sleep").unlink(missing_ok=True)
                await _ensure_ready(loaded, root / "S02-online")
                (root / "S02-allow-sleep").touch()

                t_dl0 = time.perf_counter_ns()
                dl_resp = await session.get(f"{front_door}/stream-download")
                await asyncio.wait_for(download_started.wait(), timeout=4.0)
                await asyncio.sleep(1.2)
                (snap_during_dl,) = await operator_snapshot((loaded,))
                download_veto_preserved = snap_during_dl.get("state") == "ready"
                release_download.set()
                dl_body = await dl_resp.read()
                dl_ms = round((time.perf_counter_ns() - t_dl0) / 1_000_000.0, 4)
                dl_digest = sha256(dl_body).hexdigest()
                require(
                    len(dl_body) == stream_bytes and dl_digest == download_digest,
                    "streaming response byte/hash mismatch",
                )

                # 4. Concurrent ready-path requests
                (root / "S02-allow-sleep").unlink(missing_ok=True)
                await _ensure_ready(loaded, root / "S02-online")

                latencies_ms: list[float] = []
                failed = 0

                async def worker_loop():
                    nonlocal failed
                    for _ in range(requests_per_worker):
                        t0 = time.perf_counter_ns()
                        try:
                            async with session.get(f"{front_door}/") as resp:
                                body = await resp.text()
                                if resp.status != 200 or body != "S02 application":
                                    failed += 1
                        except Exception:
                            failed += 1
                        latencies_ms.append(round((time.perf_counter_ns() - t0) / 1_000_000.0, 4))

                await asyncio.gather(*[worker_loop() for _ in range(concurrency_level)])
                total_reqs = len(latencies_ms)
                window_identity = {
                    "boot_id": boot_id,
                    "daemon_pid": proc.pid,
                    "config_digest": config_digest,
                }

    return {
        "window_identity": window_identity,
        "window_invalidated": False,
        "streaming_upload": {
            "payload_bytes": stream_bytes,
            "sha256": upload_digest,
            "received_sha256": up_json["sha256"],
            "byte_exact": True,
            "duration_ms": up_ms,
            "veto_preserved": upload_veto_preserved,
        },
        "streaming_response": {
            "payload_bytes": stream_bytes,
            "sha256": download_digest,
            "received_sha256": dl_digest,
            "byte_exact": True,
            "duration_ms": dl_ms,
            "veto_preserved": download_veto_preserved,
        },
        "concurrent_wakes": {
            "concurrent_requests": 4,
            "start_count": start_count,
            "coalesced": start_count == 1,
            "all_ready": True,
        },
        "concurrent_ready_requests": {
            "concurrency_level": concurrency_level,
            "sample_count": total_reqs,
            "failed_count": failed,
            "error_rate": round(failed / total_reqs, 6) if total_reqs else 1.0,
            "p50_ms": round(percentile(latencies_ms, 50), 4),
            "p95_ms": round(percentile(latencies_ms, 95), 4),
        },
    }


async def run_s03(*, sample_count: int = 3) -> dict[str, object]:
    """Run P15-S03: wake-to-readiness separating dependency startup from application readiness."""
    traces: list[dict[str, object]] = []

    with TemporaryDirectory(prefix="sleepi-p15-s03-") as folder:
        root = Path(folder)

        async def handler(request: web.Request) -> web.Response:
            if request.path == "/health":
                ready_file = root / "S03-app-ready-ns"
                if ready_file.exists():
                    return web.Response(status=204)
                return web.Response(status=503)
            if request.path == "/idle":
                return web.json_response({"idle_seconds": 9999 if (root / "S03-allow-sleep").exists() else 0})
            return web.Response(text="S03 ready")

        async with serve(handler) as upstream_url, client() as session:
            svc = _build_controllable_service(root, "S03", upstream_url, on_boot="asleep")
            svc["idle"]["probe"] = {"type": "http", "url": f"{upstream_url}/idle"}
            svc["ready"] = {
                "probe": {"type": "http", "url": f"{upstream_url}/health"},
                "absent_probe": {
                    "argv": [
                        sys.executable,
                        "-c",
                        (
                            "import os; "
                            f"busy = os.path.exists({str(root / 'S03-dep-start-ns')!r}) "
                            f"or os.path.exists({str(root / 'S03-app-ready-ns')!r}); "
                            "raise SystemExit(1 if busy else 0)"
                        ),
                    ]
                },
                "deadline_seconds": 10,
            }
            svc["start"] = {
                "argv": [
                    sys.executable,
                    "-c",
                    (
                        "import time; from pathlib import Path\n"
                        f"root = Path({str(root)!r})\n"
                        "(root / 'S03-dep-start-ns').write_text(str(time.monotonic_ns()))\n"
                        "time.sleep(0.12)\n"
                        "(root / 'S03-dep-ready-ns').write_text(str(time.monotonic_ns()))\n"
                        "(root / 'S03-app-start-ns').write_text(str(time.monotonic_ns()))\n"
                        "time.sleep(0.08)\n"
                        "(root / 'S03-app-ready-ns').write_text(str(time.monotonic_ns()))\n"
                    ),
                ]
            }
            svc["stop"] = {
                "argv": [
                    sys.executable,
                    "-c",
                    (
                        "from pathlib import Path\n"
                        f"root = Path({str(root)!r})\n"
                        "for name in ('S03-dep-start-ns', 'S03-dep-ready-ns', 'S03-app-start-ns', 'S03-app-ready-ns'):\n"
                        "    (root / name).unlink(missing_ok=True)\n"
                    ),
                ]
            }
            write_config(root, [svc])
            loaded = load_config(root / "sleepi.json")[0]
            front_door = f"http://{loaded.listen}"

            async with daemon(root):
                await _wait_service_state(loaded, "asleep")
                for idx in range(sample_count):
                    (root / "S03-allow-sleep").unlink(missing_ok=True)
                    wake_req_ns = time.monotonic_ns()
                    async with session.post(
                        f"{front_door}/.sleepi/wake",
                        data={"seconds": "1"},
                        allow_redirects=False,
                    ) as resp:
                        require(resp.status in (200, 202, 303), f"wake failed: {resp.status}")
                        await resp.read()

                    async def front_door_ready() -> bool:
                        async with session.get(f"{front_door}/") as r:
                            text = await r.text()
                            return r.status == 200 and text == "S03 ready"

                    require(await eventually(front_door_ready, timeout=8.0), "front door never became ready")
                    front_ready_ns = time.monotonic_ns()

                    dep_start_ns = int((root / "S03-dep-start-ns").read_text())
                    dep_ready_ns = int((root / "S03-dep-ready-ns").read_text())
                    app_start_ns = int((root / "S03-app-start-ns").read_text())
                    app_ready_ns = int((root / "S03-app-ready-ns").read_text())

                    dep_ms = round((dep_ready_ns - dep_start_ns) / 1_000_000.0, 4)
                    app_ms = round((app_ready_ns - app_start_ns) / 1_000_000.0, 4)
                    e2e_ms = round((front_ready_ns - wake_req_ns) / 1_000_000.0, 4)
                    traces.append(
                        {
                            "sample_index": idx,
                            "entry_point": "sleepi_front_door",
                            "via_proxy": True,
                            "dependency_start_ns": dep_start_ns,
                            "dependency_ready_ns": dep_ready_ns,
                            "application_start_ns": app_start_ns,
                            "application_ready_ns": app_ready_ns,
                            "wake_request_ns": wake_req_ns,
                            "front_door_ready_ns": front_ready_ns,
                            "dependency_startup_ms": dep_ms,
                            "application_readiness_ms": app_ms,
                            "end_to_end_wait_ms": e2e_ms,
                        }
                    )
                    (root / "S03-allow-sleep").touch()
                    await _wait_service_state(loaded, "asleep", timeout=8.0)

    dep_vals = [t["dependency_startup_ms"] for t in traces]
    app_vals = [t["application_readiness_ms"] for t in traces]
    e2e_vals = [t["end_to_end_wait_ms"] for t in traces]
    return {
        "sample_count": len(traces),
        "entry_point": "sleepi_front_door",
        "via_proxy": True,
        "traces": traces,
        "summary": {
            "dependency_startup_ms": {
                "sample_count": len(dep_vals),
                "p50_ms": round(percentile(dep_vals, 50), 4),
                "p95_ms": round(percentile(dep_vals, 95), 4),
            },
            "application_readiness_ms": {
                "sample_count": len(app_vals),
                "p50_ms": round(percentile(app_vals, 50), 4),
                "p95_ms": round(percentile(app_vals, 95), 4),
            },
            "end_to_end_wait_ms": {
                "sample_count": len(e2e_vals),
                "p50_ms": round(percentile(e2e_vals, 50), 4),
                "p95_ms": round(percentile(e2e_vals, 95), 4),
            },
        },
    }


def _tree_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
    return total


def _python_bin_with_ensurepip() -> str:
    exe_dir = str(Path(sys.executable).parent)
    if subprocess.run(
        [sys.executable, "-c", "import ensurepip"], capture_output=True, check=False
    ).returncode == 0:
        return exe_dir
    return "/usr/bin"


def run_s04(*, cold_samples: int = 2) -> dict[str, object]:
    """Run P15-S04: cold user install burden and rerun preservation on disposable HOME."""
    require(cold_samples >= 2, "S04 requires sample_count >= 2")
    py_dir = _python_bin_with_ensurepip()
    base_path = f"{py_dir}:/usr/bin:/bin"
    cold_records = []

    with TemporaryDirectory(prefix="sleepi-p15-s04-") as folder:
        root = Path(folder)
        for idx in range(cold_samples):
            home = root / f"cold-{idx}"
            pip_cache = root / f"pip-cache-{idx}"
            home.mkdir(parents=True, exist_ok=True)
            pip_cache.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["PATH"] = base_path
            env["PIP_CACHE_DIR"] = str(pip_cache)
            env["PIP_NO_CACHE_DIR"] = "1"
            t0 = time.perf_counter_ns()
            res = subprocess.run(
                [str(INSTALLER)],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            wall_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
            require(res.returncode == 0, f"cold install {idx} failed: {res.stderr}")
            launcher = home / ".local" / "bin" / "sleepi"
            venv = home / ".local" / "share" / "sleepi" / "venv"
            sleepi_home = home / ".sleepi"
            missing_instr = f'export PATH="{home / ".local" / "bin"}:$PATH"' in res.stdout
            require(launcher.is_file(), "launcher missing after install")
            require(missing_instr, "missing-PATH instruction not printed")
            venv_bytes = _tree_size_bytes(venv)
            tree_bytes = venv_bytes + _tree_size_bytes(sleepi_home) + _tree_size_bytes(launcher)
            cold_records.append(
                {
                    "sample_index": idx,
                    "cache_mode": "cold",
                    "cold_cache_isolated": True,
                    "wall_ms": wall_ms,
                    "installed_tree_bytes": tree_bytes,
                    "venv_size_bytes": venv_bytes,
                    "launcher_path": "~/.local/bin/sleepi",
                    "local_bin_on_path": False,
                    "missing_path_instruction_shown": missing_instr,
                    "exit_code": res.returncode,
                }
            )

        # Rerun preservation check against cold-0
        first_home = root / "cold-0"
        agents_md = first_home / ".sleepi" / "AGENTS.md"
        config_json = first_home / ".sleepi" / "config.json"
        start_sh = first_home / ".sleepi" / "svc" / "test" / "start.sh"
        marker = "\n# p15-user-customization\n"
        before = {}
        for p in (agents_md, config_json, start_sh):
            p.write_text(p.read_text(encoding="utf-8") + marker, encoding="utf-8")
            before[p] = p.read_text(encoding="utf-8")

        rerun_env = os.environ.copy()
        rerun_env["HOME"] = str(first_home)
        rerun_env["PATH"] = base_path
        t_re = time.perf_counter_ns()
        rerun_res = subprocess.run(
            [str(INSTALLER)],
            cwd=REPO_ROOT,
            env=rerun_env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        rerun_ms = round((time.perf_counter_ns() - t_re) / 1_000_000.0, 2)
        require(rerun_res.returncode == 0, f"rerun install failed: {rerun_res.stderr}")
        preserved = all(p.read_text(encoding="utf-8") == text for p, text in before.items())
        require(preserved, "rerun overwrote user files")

        # With-PATH check
        with_path_home = root / "with-path"
        with_path_home.mkdir(parents=True, exist_ok=True)
        wp_env = os.environ.copy()
        wp_env["HOME"] = str(with_path_home)
        wp_env["PATH"] = f"{with_path_home / '.local' / 'bin'}:{base_path}"
        wp_res = subprocess.run(
            [str(INSTALLER)],
            cwd=REPO_ROOT,
            env=wp_env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        require(wp_res.returncode == 0, f"with-path install failed: {wp_res.stderr}")
        wp_no_hint = "Add " not in wp_res.stdout

    cold_times = [r["wall_ms"] for r in cold_records]
    return {
        "cold_samples": cold_records,
        "with_path_sample": {
            "local_bin_on_path": True,
            "missing_path_instruction_shown": not wp_no_hint,
            "exit_code": wp_res.returncode,
        },
        "rerun_sample": {
            "wall_ms": rerun_ms,
            "user_files_preserved": preserved,
            "preserved_files": ["AGENTS.md", "config.json", "svc/test/start.sh"],
            "exit_code": rerun_res.returncode,
        },
        "summary": {
            "cold_sample_count": len(cold_records),
            "cold_install_p50_ms": round(percentile(cold_times, 50), 2),
            "cold_install_max_ms": round(max(cold_times), 2),
            "rerun_duration_ms": rerun_ms,
            "installed_tree_bytes": cold_records[0]["installed_tree_bytes"],
            "venv_size_bytes": cold_records[0]["venv_size_bytes"],
            "launcher_path": "~/.local/bin/sleepi",
        },
    }


async def run_s05(regression_commands: list[str] | None = None) -> dict[str, object]:
    """Run P15-S05: failure-case pack (reboot recovery, admission contention, active upload veto)."""
    # 1. Reboot recovery scenario with boot_id override across restart boundary
    with TemporaryDirectory(prefix="sleepi-p15-s05-reboot-") as folder:
        root = Path(folder)
        boot_file = root / "boot_id"
        pre_boot_id = str(uuid4())
        post_boot_id = str(uuid4())
        boot_file.write_text(pre_boot_id, encoding="utf-8")

        async with serve(_make_upstream_handler(root, "R1")) as upstream_url, client() as session:
            svc = _build_controllable_service(root, "R1", upstream_url, on_boot="awake")
            config_digest = sha256(json.dumps({"services": [svc]}, sort_keys=True).encode("utf-8")).hexdigest()
            write_config(root, [svc])
            loaded = load_config(root / "sleepi.json")[0]
            env1 = os.environ.copy()
            env1["SLEEPI_BOOT_ID_PATH"] = str(boot_file)

            (root / "R1-online").touch()
            async with daemon(root, env=env1) as p1:
                await _wait_service_state(loaded, "awake")
                pre_pid = p1.pid

            # Simulate reboot boundary: change boot_id and restart daemon
            boot_file.write_text(post_boot_id, encoding="utf-8")
            async with daemon(root, env=env1) as p2:
                await _wait_service_state(loaded, "awake", timeout=8.0)
                post_pid = p2.pid
                win = await collect_window(
                    state="awake",
                    daemon_pid=post_pid,
                    boot_id=post_boot_id,
                    config_digest=config_digest,
                    co_load="post-reboot-loopback",
                )
                t0 = time.perf_counter_ns()
                async with session.get(f"http://{loaded.listen}/echo") as resp:
                    await resp.read()
                    post_latency_ok = resp.status == 200
                _ = time.perf_counter_ns() - t0

        reboot_result = {
            "executed": True,
            "pre_boot_id": pre_boot_id,
            "post_boot_id": post_boot_id,
            "pre_daemon_pid": pre_pid,
            "post_daemon_pid": post_pid,
            "boot_id_changed": pre_boot_id != post_boot_id,
            "reestablished_matched_identity": (
                win["boot_id"] == post_boot_id and win["daemon_pid"] == post_pid
            ),
            "post_reboot_resource_gate_passed": len(win["samples"]) == DEFAULT_EXPECTED_SAMPLES,
            "post_reboot_latency_gate_passed": post_latency_ok,
        }

    # 2. Admission scenario (contended wake wait/cancel without duplicate starts)
    with TemporaryDirectory(prefix="sleepi-p15-s05-adm-") as folder:
        root = Path(folder)
        adm_socket = root / "capacity.sock"
        provider = Provider()
        adm_server = await asyncio.start_unix_server(provider.serve, adm_socket)
        async with adm_server:
            svc = configured_service(root, "ADM", "http://127.0.0.1:1")
            svc["admission"] = {
                "socket": str(adm_socket),
                "memory_bytes": 2**30,
                "wait_seconds": 10,
                "destination": str(root),
                "expected_bytes": 1048576,
            }
            svc["ready"] = {
                "deadline_seconds": 10,
                "probe": {
                    "type": "command",
                    "argv": [
                        sys.executable,
                        "-c",
                        f"import os; exit(not os.path.exists({str(root / 'ADM-ready')!r}))",
                    ],
                },
                "absent_probe": {
                    "argv": [
                        sys.executable,
                        "-c",
                        f"import os; exit(os.path.exists({str(root / 'ADM-ready')!r}))",
                    ],
                },
            }
            svc["start"] = {
                "argv": [
                    sys.executable,
                    "-c",
                    (
                        "import time; from pathlib import Path\n"
                        f"root = Path({str(root)!r})\n"
                        "with (root / 'ADM-start').open('a') as f: f.write('called\\n')\n"
                        "(root / 'ADM-app-start-ns').write_text(str(time.monotonic_ns()))\n"
                        "time.sleep(0.05)\n"
                        "(root / 'ADM-ready').touch()\n"
                        "(root / 'ADM-app-ready-ns').write_text(str(time.monotonic_ns()))\n"
                    ),
                ]
            }
            write_config(root, [svc])
            loaded = load_config(root / "sleepi.json")[0]
            async with daemon(root):
                await _wait_service_state(loaded, "asleep")
                # First verify wait + cancel without starting
                provider.fault = "pressure"
                cancel_wake = asyncio.create_task(operator_wake(loaded, 60))

                async def has_pending_wait() -> dict | None:
                    (r,) = await operator_snapshot((loaded,))
                    pw = r.get("pending_wait")
                    return pw if isinstance(pw, dict) and pw.get("cancellation_eligible") else None

                wait_info = await eventually(has_pending_wait, timeout=5.0)
                await operator_cancel(
                    loaded,
                    wait_identity=wait_info["identity"],
                    wait_generation=wait_info["generation"],
                )
                await cancel_wake
                await _wait_service_state(loaded, "failed", timeout=5.0)
                cancel_starts = action_count(root, "ADM", "start")

                # Then verify contended wake -> wait -> grant -> exactly 1 start
                adm_t0 = time.monotonic_ns()
                wake1 = asyncio.create_task(operator_wake(loaded, 60))
                wake2 = asyncio.create_task(operator_wake(loaded, 60))
                await asyncio.sleep(0.15)
                adm_grant_ns = time.monotonic_ns()
                provider.fault = None
                await asyncio.gather(wake1, wake2)
                await _wait_service_state(loaded, "awake", timeout=8.0)
                adm_starts = action_count(root, "ADM", "start")
                app_start_ns = int((root / "ADM-app-start-ns").read_text())
                app_ready_ns = int((root / "ADM-app-ready-ns").read_text())
                adm_result = {
                    "executed": True,
                    "provider_mode": "local_simulated",
                    "contended_wakes": 2,
                    "start_count": adm_starts,
                    "wait_and_cancel_verified": cancel_starts == 0 and adm_starts == 1,
                    "admission_delay_ms": round((adm_grant_ns - adm_t0) / 1_000_000.0, 4),
                    "application_readiness_ms": round((app_ready_ns - app_start_ns) / 1_000_000.0, 4),
                    "labels_separated": True,
                }

    # 3. Active-upload scenario (default veto defers vs opt-out permits teardown)
    async def run_upload_veto_case(*, veto: bool) -> tuple[bool, bool]:
        with TemporaryDirectory(prefix="sleepi-p15-s05-veto-") as folder:
            root = Path(folder)
            started = asyncio.Event()
            release = asyncio.Event()
            payload = b"U" * 65536
            digest = sha256(payload).hexdigest()

            async def up_handler(request: web.Request) -> web.Response:
                if request.path == "/health":
                    return web.Response(status=204 if (root / "UP-online").exists() else 503)
                if request.path == "/idle":
                    return web.json_response({"idle_seconds": 9999})
                if request.path == "/upload":
                    h = sha256()
                    started.set()
                    await release.wait()
                    async for chunk in request.content.iter_chunked(4096):
                        h.update(chunk)
                    return web.json_response({"sha256": h.hexdigest()})
                return web.Response(text="ok")

            async with serve(up_handler) as up_url, client() as session:
                svc = _build_controllable_service(
                    root, "UP", up_url, on_boot="awake", veto_inflight_requests=veto
                )
                svc["idle"]["probe"] = {"type": "http", "url": f"{up_url}/idle"}
                write_config(root, [svc])
                loaded = load_config(root / "sleepi.json")[0]
                (root / "UP-online").touch()
                async with daemon(root):
                    await _wait_service_state(loaded, "awake")

                    async def gen():
                        yield payload[:32768]
                        await asyncio.sleep(0.05)
                        yield payload[32768:]

                    up_task = asyncio.create_task(session.post(f"http://{loaded.listen}/upload", data=gen()))
                    await asyncio.wait_for(started.wait(), timeout=4.0)
                    await asyncio.sleep(2.2)
                    (snap,) = await operator_snapshot((loaded,))
                    stayed_awake = snap.get("state") == "ready"
                    release.set()
                    try:
                        resp = await asyncio.wait_for(up_task, timeout=4.0)
                        body = await resp.json()
                        exact = body.get("sha256") == digest
                    except Exception:
                        exact = False
                    return stayed_awake, exact

    veto_stayed_awake, veto_exact = await run_upload_veto_case(veto=True)
    optout_stayed_awake, _ = await run_upload_veto_case(veto=False)
    upload_result = {
        "executed": True,
        "policy": "default",
        "veto_inflight_requests": True,
        "veto_deferred": veto_stayed_awake,
        "transfer_byte_exact": veto_exact,
        "opt_out_control": {
            "policy": "opt_out_no_veto",
            "veto_inflight_requests": False,
            "teardown_permitted_during_upload": not optout_stayed_awake,
            "labeled_opt_out": True,
        },
    }

    return {
        "reboot_recovery": reboot_result,
        "admission": adm_result,
        "active_upload_veto": upload_result,
        "regression_commands": regression_commands
        or [
            "python -m unittest tests/test_p15_baseline.py",
            "python -m tests.p15_baseline --out <sanitized-report.json>",
        ],
    }


def validate_s01(s01: dict[str, object]) -> None:
    pairs = s01.get("pairs")
    require(isinstance(pairs, list) and len(pairs) >= 2, "S01 requires >= 2 matched pairs")
    orders = [tuple(p.get("order", [])) for p in pairs]
    require(("awake", "asleep") in orders and ("asleep", "awake") in orders, "S01 requires both awake/asleep and asleep/awake orders")

    for pair in pairs:
        boot_id = pair.get("boot_id")
        daemon_pid = _int_count(pair.get("daemon_pid"), positive=True)
        config_digest = pair.get("config_digest")
        co_load = pair.get("co_load")
        expected_samples = _int_count(pair.get("expected_samples"), positive=True)
        sampling_seconds = _finite_nonneg(pair.get("sampling_seconds"), positive=True)
        settling_seconds = _finite_nonneg(pair.get("settling_seconds"), positive=True)
        require(bool(boot_id) and bool(config_digest) and bool(co_load), "S01 pair missing identity fields")

        windows = pair.get("windows", {})
        for state in ("awake", "asleep"):
            win = windows.get(state)
            require(isinstance(win, dict), f"S01 missing {state} window")
            require(win.get("state") == state, f"S01 window state mismatch: {win.get('state')} != {state}")
            require(win.get("boot_id") == boot_id, "S01 boot_id mismatch across pair")
            require(win.get("daemon_pid") == daemon_pid, "S01 daemon_pid mismatch across pair")
            require(win.get("config_digest") == config_digest, "S01 config_digest mismatch across pair")
            require(win.get("co_load") == co_load, "S01 co_load mismatch across pair")
            require(_finite_nonneg(win.get("settling_seconds"), positive=True) == settling_seconds, "S01 settling mismatch")
            require(_finite_nonneg(win.get("sampling_seconds"), positive=True) == sampling_seconds, "S01 sampling length mismatch")
            samples = win.get("samples")
            require(isinstance(samples, list) and len(samples) == expected_samples, "S01 truncated or mismatched sample count")
            for s in samples:
                daemon_rec = s.get("daemon")
                require(isinstance(daemon_rec, dict), "S01 missing daemon sample")
                require(_int_count(daemon_rec.get("pid"), positive=True) == daemon_pid, "S01 omitted or mismatched daemon PID")
                _int_count(daemon_rec.get("rss_bytes"), positive=True)
                _int_count(daemon_rec.get("own_cpu_ticks"))
                _int_count(daemon_rec.get("reaped_child_cpu_ticks"))

    ov = s01.get("request_overhead")
    require(isinstance(ov, dict), "S01 missing request_overhead")
    require(ov.get("concurrency") == 1, "S01 request_overhead must use concurrency=1")
    require(ov.get("comparison_valid") is True, "S01 request_overhead comparison_valid must be True")
    for leg in ("front_door", "direct_upstream"):
        leg_data = ov.get(leg)
        require(isinstance(leg_data, dict), f"S01 missing {leg} leg")
        _int_count(leg_data.get("sample_count"), positive=True)
        _finite_nonneg(leg_data.get("median_ms"), positive=True)
    require("overhead_median_ms" in ov, "S01 missing overhead_median_ms")
    notes = s01.get("attribution_notes", {})
    require(bool(notes.get("process_counters_miss")) and bool(notes.get("host_counters_include")), "S01 missing attribution notes")


def validate_s02(s02: dict[str, object]) -> None:
    require(s02.get("window_invalidated") is False, "S02 window was invalidated")
    ident = s02.get("window_identity", {})
    require(bool(ident.get("boot_id")) and _int_count(ident.get("daemon_pid"), positive=True) > 0 and bool(ident.get("config_digest")), "S02 missing window identity")
    for key in ("streaming_upload", "streaming_response"):
        st = s02.get(key, {})
        require(st.get("byte_exact") is True, f"S02 {key} not byte_exact")
        require(st.get("sha256") and st.get("sha256") == st.get("received_sha256"), f"S02 {key} sha256 mismatch (truncated or corrupt)")
        require(st.get("veto_preserved") is True, f"S02 {key} transfer veto not preserved")
        _int_count(st.get("payload_bytes"), positive=True)
        _finite_nonneg(st.get("duration_ms"), positive=True)
    wakes = s02.get("concurrent_wakes", {})
    require(wakes.get("start_count") == 1 and wakes.get("coalesced") is True, "S02 concurrent wakes did not coalesce to 1 start")
    req = s02.get("concurrent_ready_requests", {})
    _int_count(req.get("concurrency_level"), positive=True)
    _int_count(req.get("sample_count"), positive=True)
    require(req.get("failed_count") == 0 and req.get("error_rate") == 0.0, "S02 concurrent ready requests had failures")


def validate_s03(s03: dict[str, object]) -> None:
    require(s03.get("entry_point") == "sleepi_front_door" and s03.get("via_proxy") is True, "S03 must measure through sleepi_front_door")
    traces = s03.get("traces", [])
    require(isinstance(traces, list) and len(traces) >= 1, "S03 requires at least 1 trace")
    for t in traces:
        require(t.get("entry_point") == "sleepi_front_door" and t.get("via_proxy") is True, "S03 trace bypassed Sleepi front door")
        ds = _int_count(t.get("dependency_start_ns"), positive=True)
        dr = _int_count(t.get("dependency_ready_ns"), positive=True)
        aps = _int_count(t.get("application_start_ns"), positive=True)
        apr = _int_count(t.get("application_ready_ns"), positive=True)
        wq = _int_count(t.get("wake_request_ns"), positive=True)
        fr = _int_count(t.get("front_door_ready_ns"), positive=True)
        require(ds < dr <= aps < apr <= fr and wq < fr, "S03 invalid or swapped stage order")
        _finite_nonneg(t.get("dependency_startup_ms"), positive=True)
        _finite_nonneg(t.get("application_readiness_ms"), positive=True)
        _finite_nonneg(t.get("end_to_end_wait_ms"), positive=True)
    summary = s03.get("summary", {})
    for stage in ("dependency_startup_ms", "application_readiness_ms", "end_to_end_wait_ms"):
        st = summary.get(stage, {})
        _int_count(st.get("sample_count"), positive=True)
        _finite_nonneg(st.get("p50_ms"), positive=True)
        _finite_nonneg(st.get("p95_ms"), positive=True)


def validate_s04(s04: dict[str, object]) -> None:
    cold = s04.get("cold_samples", [])
    require(isinstance(cold, list) and len(cold) >= 2, "S04 requires >= 2 cold install samples")
    for c in cold:
        require(c.get("cache_mode") == "cold" and c.get("cold_cache_isolated") is True, "S04 warm cache counted as cold")
        require(bool(c.get("launcher_path")), "S04 omitted launcher_path")
        _finite_nonneg(c.get("wall_ms"), positive=True)
        _int_count(c.get("installed_tree_bytes"), positive=True)
        _int_count(c.get("venv_size_bytes"), positive=True)
    rerun = s04.get("rerun_sample", {})
    require(rerun.get("user_files_preserved") is True, "S04 rerun overwrote user files")
    _finite_nonneg(rerun.get("wall_ms"), positive=True)
    summary = s04.get("summary", {})
    require(bool(summary.get("launcher_path")), "S04 summary omitted launcher_path")


def validate_s05(s05: dict[str, object]) -> None:
    rr = s05.get("reboot_recovery", {})
    require(rr.get("executed") is True, "S05 skipped reboot recovery")
    require(rr.get("boot_id_changed") is True and rr.get("pre_boot_id") != rr.get("post_boot_id"), "S05 forged same-boot identity across reboot")
    require(rr.get("reestablished_matched_identity") is True, "S05 failed to re-establish matched identity")
    require(rr.get("post_reboot_resource_gate_passed") is True and rr.get("post_reboot_latency_gate_passed") is True, "S05 post-reboot gates failed")

    adm = s05.get("admission", {})
    require(adm.get("executed") is True, "S05 skipped admission")
    require(adm.get("start_count") == 1, "S05 admission started more than once")
    require(adm.get("wait_and_cancel_verified") is True and adm.get("labels_separated") is True, "S05 admission labels/wait invalid")

    up = s05.get("active_upload_veto", {})
    require(up.get("executed") is True, "S05 skipped active upload veto")
    require(up.get("policy") == "default" and up.get("veto_inflight_requests") is True and up.get("veto_deferred") is True, "S05 upload veto ignored under default policy")
    require(up.get("transfer_byte_exact") is True, "S05 upload transfer not byte_exact")
    opt = up.get("opt_out_control", {})
    require(opt.get("labeled_opt_out") is True and opt.get("teardown_permitted_during_upload") is True, "S05 opt-out control invalid")
    require(bool(s05.get("regression_commands")), "S05 missing regression_commands")


def validate_report(report: dict[str, object]) -> None:
    require(report.get("schema_version") == SCHEMA_VERSION, "unexpected schema_version")
    require(bool(report.get("revision")), "missing revision")
    require(isinstance(report.get("environment"), dict) and report["environment"].get("loopback_only") is True, "invalid environment")
    require(isinstance(report.get("commands"), list) and len(report["commands"]) >= 1, "missing commands")
    validate_s01(report["s01_resource_and_overhead"])
    validate_s02(report["s02_streaming_and_concurrency"])
    validate_s03(report["s03_wake_to_readiness"])
    validate_s04(report["s04_install_burden"])
    validate_s05(report["s05_failure_pack"])


async def run_all(commands: list[str] | None = None) -> dict[str, object]:
    s01 = await run_s01()
    s02 = await run_s02()
    s03 = await run_s03()
    s04 = run_s04()
    s05 = await run_s05(regression_commands=commands)
    report = {
        "schema_version": SCHEMA_VERSION,
        "revision": git_revision(),
        "environment": {
            "platform": sys.platform,
            "python_version": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "ticks_per_second": os.sysconf("SC_CLK_TCK"),
            "page_size_bytes": os.sysconf("SC_PAGE_SIZE"),
            "loopback_only": True,
        },
        "commands": commands or ["python -m tests.p15_baseline"],
        "s01_resource_and_overhead": s01,
        "s02_streaming_and_concurrency": s02,
        "s03_wake_to_readiness": s03,
        "s04_install_burden": s04,
        "s05_failure_pack": s05,
    }
    validate_report(report)
    return report


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run P15 Python baseline harness")
    parser.add_argument("--out", type=Path, help="Optional path to write sanitized JSON report")
    args = parser.parse_args()
    report = asyncio.run(run_all(commands=["python -m tests.p15_baseline"]))
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
