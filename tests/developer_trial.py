"""Bounded Linux benchmark for a disposable conversion process and installed Sleepi."""

import asyncio
import json
import math
import os
import sys
import tempfile
import time
from hashlib import sha256
from pathlib import Path
from statistics import median

from aiohttp import web

from sleepi.activity_json import read_activity_json

from .conversion_support import Converter, enqueue, snapshot, verify_outputs
from .daemon_support import client, configured_service, daemon, eventually, serve
from .sleep_support import APP, SleepFixture, idle
from .support import write_config

PAYLOAD = b"example document\n" * 256
DIGEST = sha256(PAYLOAD).hexdigest()
INTERVAL = 0.25
SAMPLES = 5
ORDERS = ("awake asleep", "asleep awake")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


async def worker(address):
    async with Converter().running() as app:
        app.start.set()
        app.finish.set()

        async def handler(request):
            if request.path == "/idle":
                state = snapshot(app)
                busy = any(state[k] for k in ("workers", "transfers", "queued"))
                return idle(
                    0
                    if busy or not Path("eligible").exists()
                    else state["idle_seconds"]
                )
            if request.path.startswith("/fixture/"):
                return await app.serve(request)
            return web.Response(text=APP)

        async with serve(handler, address=address):
            Path("online").touch()
            while not Path("stop").exists():
                await asyncio.sleep(0.025)
            require(
                not (app.transfers or app.converting.is_set() or app.jobs.qsize()),
                "busy at shutdown",
            )
        Path("online").unlink()


def process_sample(pid):
    root = Path("/proc") / str(pid)
    fields = (root / "stat").read_text().rsplit(")", 1)[1].split()
    io = dict(line.split(": ") for line in (root / "io").read_text().splitlines())
    return {
        "rss_bytes": int(fields[21]) * os.sysconf("SC_PAGE_SIZE"),
        "cpu_ticks": int(fields[11]) + int(fields[12]),
        "read_bytes": int(io["read_bytes"]),
    }


def sample(proxy, service):
    ticks = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    available = Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]
    return {
        "available_bytes": int(available) * 1024,
        "total_ticks": sum(ticks),
        "idle_ticks": ticks[3],
        "proxy": process_sample(proxy.pid),
        "service": process_sample(service.pid) if service else None,
    }


async def window(proxy, service):
    samples = []
    start = time.monotonic()
    for index in range(SAMPLES):
        await asyncio.sleep(max(0, start + INTERVAL * index - time.monotonic()))
        elapsed = time.monotonic() - start
        samples.append(dict(sample(proxy, service), seconds=elapsed))
    return {
        "state": "awake" if service else "asleep",
        "input": DIGEST,
        "samples": samples,
    }


def number(n, positive=False):
    require(
        type(n) in (int, float)
        and math.isfinite(n)
        and n >= 0
        and (not positive or n > 0),
        "invalid observation",
    )
    return n


def count(n, positive=False):
    require(type(n) is int and n >= int(positive), "invalid integer observation")
    return n


def check_processes(records, *, starting=False):
    previous = None
    for record in records:
        rss = count(record["rss_bytes"], positive=not starting)
        require(rss % 1024 == 0, "invalid RSS")
        for field in ("cpu_ticks", "read_bytes"):
            value = count(record[field])
            if previous is not None:
                require(value >= previous[field], f"decreasing {field}")
        previous = record


def check_startup(pair):
    startup = pair["startup"]
    require(isinstance(startup, list) and startup, "missing startup samples")
    require(count(pair["startup_count"]) == len(startup), "missing startup sample")
    elapsed = 0
    for point in startup:
        require(number(point["elapsed_ms"]) > elapsed, "invalid startup time")
        elapsed = point["elapsed_ms"]
    require(elapsed == pair["click_to_ready_ms"], "inconsistent wake latency")
    before, after = pair["windows"]
    # One proxy spans both windows. A new worker starts after the asleep window.
    if before["state"] == "awake":
        timeline = before["samples"] + after["samples"] + startup
        worker = startup
    else:
        timeline = before["samples"] + startup + after["samples"]
        worker = startup + after["samples"]
    check_processes(point["proxy"] for point in timeline)
    check_processes((point["service"] for point in worker), starting=True)
    require(startup[-1]["service"]["rss_bytes"] > 0, "missing ready worker")
    require(
        count(pair["startup_read_bytes"]) == startup[-1]["service"]["read_bytes"],
        "inconsistent startup reads",
    )
    peak = max(
        point["service"]["rss_bytes"] + point["proxy"]["rss_bytes"] for point in startup
    )
    require(count(pair["peak_combined_rss_bytes"]) == peak, "inconsistent startup peak")
    return peak


def check_host_delta(previous, point):
    total_delta = count(point["total_ticks"] - previous["total_ticks"], positive=True)
    require(
        0 <= point["idle_ticks"] - previous["idle_ticks"] <= total_delta,
        "invalid CPU delta",
    )


def summarize_window(row, hz):
    require(row["input"] == DIGEST, "unmatched workload")
    samples = row["samples"]
    require(len(samples) == SAMPLES, "missing samples")
    awake = row["state"] == "awake"
    for index, point in enumerate(samples):
        require(
            abs(number(point["seconds"]) - index * INTERVAL) < INTERVAL / 4,
            "unmatched sample timing",
        )
        for key in ("available_bytes", "idle_ticks", "total_ticks"):
            count(point[key], positive=True)
        require(point["idle_ticks"] <= point["total_ticks"], "invalid idle CPU")
        if index:
            check_host_delta(samples[index - 1], point)
        require((point["service"] is not None) == awake, "wrong service state")
    if awake:
        check_processes(point["service"] for point in samples)
    first, last = samples[0], samples[-1]
    duration = last["seconds"] - first["seconds"]
    total = number(last["total_ticks"] - first["total_ticks"], positive=True)
    idle_delta = number(last["idle_ticks"] - first["idle_ticks"])
    require(idle_delta <= total, "invalid idle CPU")
    data = {
        "state": row["state"],
        "available_bytes_median": median(p["available_bytes"] for p in samples),
        "host_idle_percent": 100 * idle_delta / total,
    }
    for name in ("proxy", "service") if awake else ("proxy",):
        cpu = number(last[name]["cpu_ticks"] - first[name]["cpu_ticks"])
        data[name] = {
            "rss_bytes_median": median(p[name]["rss_bytes"] for p in samples),
            "cpu_one_core_percent": 100 * cpu / duration / hz,
            "read_bytes": number(last[name]["read_bytes"] - first[name]["read_bytes"]),
        }
    return data


def review(report):
    require(len(report) == len(ORDERS), "missing pairs")
    latencies, windows, peaks = [], [], []
    last_host = None
    for pair, order in zip(report, ORDERS):
        require(
            [w["state"] for w in pair["windows"]] == order.split(), "unmatched windows"
        )
        hz = count(pair["ticks_per_second"], positive=True)
        require(hz == report[0]["ticks_per_second"], "different clock rates")
        for row in pair["windows"]:
            windows.append(summarize_window(row, hz))
            if last_host is not None:
                check_host_delta(last_host, row["samples"][0])
            last_host = row["samples"][-1]
        require(pair["workload"] == [DIGEST, DIGEST], "unmatched workload")
        require(
            [count(code) for code in pair["request_statuses"]]
            == [202, 200, 303, 200, 202, 200],
            "failed request",
        )
        for field in ("accepted", "verified"):
            require([count(receipt) for receipt in pair[field]] == [1, 1], "lost job")
        require(count(pair["failed_requests"]) == 0, "failed request")
        latencies.append(number(pair["click_to_ready_ms"], positive=True))
        peaks.append(check_startup(pair))
    latencies.sort()
    return {
        "windows": windows,
        "samples_per_window": SAMPLES,
        "wake_count": len(latencies),
        "click_to_ready_ms": {
            f"p{p}": latencies[math.ceil(len(latencies) * p / 100) - 1]
            for p in (50, 95)
        },
        "peak_combined_rss_bytes": max(peaks),
        "failed_requests": 0,
        "jobs_verified": 2 * len(report),
    }


def authorize(plan):
    """Offline checklist only. This harness has no live deployment mode."""
    for field in (
        "service_selected",
        "routing_approved",
        "rollback_rehearsed",
        "checks_during_work",
        "workload_agreed",
        "triggers_agreed",
    ):
        require(plan.get(field) is True, field)
    for field in ("max_p95_ms", "min_savings_bytes", "cycles"):
        number(plan[field], positive=True)
    require(type(plan["cycles"]) is int and plan["cycles"] >= 2, "cycles")


async def pair(root, order):
    fixture = SleepFixture(root, "A")
    address = fixture.app_address
    upstream = "http://" + address
    config = configured_service(root, "A", upstream)
    fixture.origin = "http://" + config["listen"]
    config["idle"].update(
        after_seconds=1,
        poll_seconds=1,
        probe={"type": "http", "url": upstream + "/idle"},
    )
    config["ready"]["deadline_seconds"] = 10
    config["ready"]["absent_probe"] = {
        "argv": [
            sys.executable,
            "-c",
            "from pathlib import Path; raise SystemExit(Path('online').exists())",
        ]
    }
    for action in ("start", "stop"):
        config[action]["argv"] = [
            sys.executable,
            "-c",
            (
                "from pathlib import Path; import time\n"
                f"Path('{action}').touch()\n"
                f"while Path('online').exists() == {action == 'stop'}: time.sleep(0.01)"
            ),
        ]
    write_config(root, [config])
    env = dict(os.environ, XDG_RUNTIME_DIR=str(root))
    result = {
        "accepted": [],
        "verified": [],
        "windows": [],
        "workload": [],
        "ticks_per_second": os.sysconf("SC_CLK_TCK"),
        "request_statuses": [],
    }
    statuses = result["request_statuses"]

    async def launch():
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "tests.developer_trial",
            address,
            cwd=root,
            env=dict(env, PYTHONPATH=str(Path(__file__).resolve().parents[1])),
        )

    async def convert():
        result["workload"].append(sha256(PAYLOAD).hexdigest())
        receipt = await enqueue(fixture.origin, PAYLOAD)
        statuses.append(202)  # enqueue requires this response
        result["accepted"].append(receipt)
        await verify_outputs(fixture.origin, {receipt: PAYLOAD})
        statuses.append(200)  # verify_outputs validates status and bytes
        result["verified"].append(receipt)

    async def online():
        return (root / "online").exists()

    service = await launch()
    try:
        await eventually(online, 10)
        async with client() as fixture.session, daemon(root, env=env) as proxy:
            await fixture.wait_view(APP)
            await convert()
            if order.startswith("awake"):
                result["windows"].append(await window(proxy, service))
            (root / "eligible").touch()
            require(await asyncio.wait_for(service.wait(), 10) == 0, "stop failed")
            await fixture.wait_view('data-state="asleep"')
            result["windows"].append(await window(proxy, None))
            (root / "stop").unlink()
            (root / "eligible").unlink()
            start = time.monotonic()
            statuses.append((await fixture.submit(seconds=0))[0])
            require(statuses[-1] == 303, "wake failed")
            while not (root / "start").exists():
                await asyncio.sleep(0.01)
            service = await launch()
            startup = []
            while True:
                status, text = await fixture.read()
                elapsed_ms = (time.monotonic() - start) * 1000
                proc = process_sample(service.pid)
                startup.append(
                    {
                        "service": proc,
                        "proxy": process_sample(proxy.pid),
                        "elapsed_ms": elapsed_ms,
                    }
                )
                if (status, text) == (200, APP):
                    break
                require(status == 503 and 'data-state="starting"' in text, "wake error")
                await asyncio.sleep(0.025)
            statuses.append(status)
            result.update(
                failed_requests=sum(code >= 400 for code in statuses),
                click_to_ready_ms=elapsed_ms,
                startup=startup,
                startup_count=len(startup),
                peak_combined_rss_bytes=max(
                    point["service"]["rss_bytes"] + point["proxy"]["rss_bytes"]
                    for point in startup
                ),
                startup_read_bytes=proc["read_bytes"],
            )
            await convert()
            if order.endswith("awake"):
                result["windows"].append(await window(proxy, service))
    finally:
        if service.returncode is None:
            service.terminate()
            await service.wait()
    return result


async def run():
    report = []
    for order in ORDERS:
        with tempfile.TemporaryDirectory() as folder:
            async with asyncio.timeout(30):
                report.append(await pair(Path(folder), order))
    return report


if __name__ == "__main__":
    if sys.argv[1:] == ["--review"]:
        print(
            json.dumps(review(read_activity_json(sys.stdin.buffer.read())["samples"]))
        )
    elif sys.argv[1:] == ["--preflight"]:
        authorize(read_activity_json(sys.stdin.buffer.read()))
        print("Checklist complete. No deployment performed.")
    elif len(sys.argv) == 2 and sys.argv[1].startswith("127.0.0.1:"):
        asyncio.run(worker(sys.argv[1]))
    elif len(sys.argv) != 1:
        raise SystemExit(
            "Usage: python -m tests.developer_trial [--review | --preflight]"
        )
    else:
        observations = asyncio.run(run())
        print(json.dumps({"samples": observations, "summary": review(observations)}))
