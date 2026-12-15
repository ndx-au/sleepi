"""Compare installed Sleepi status clients and the pinned Ops Man console."""

import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from math import ceil
import resource
from statistics import median
import subprocess
import sys
import time

from .p22_comparison import (
    _free_port, _install, _stop_proc, _wait_tcp, _write_config,
    _write_loopback_service, git_revision,
)

# Time only the installed provider process. Return its original stdout to Ops Man.
CLIENT = """import json
import os
from pathlib import Path
from math import ceil
import resource
import subprocess
import sys
import time

name = Path(sys.argv[0]).name
expected = ["status"] if name == "sleepi" else ["snapshot", "--json"]
if sys.argv[1:] != expected:
    raise SystemExit("passive profile received an unexpected command")
argv = [os.environ[name.upper()], *expected]
if name == "sleepi":
    argv += ["--config", os.environ["PROVIDER_CONFIG"]]
start = time.monotonic()
process = subprocess.run(argv, stdout=subprocess.PIPE, timeout=4, check=True)
wall_ms = 1000 * (time.monotonic() - start)
usage = resource.getrusage(resource.RUSAGE_CHILDREN)
age_ms = None
if name == "sleepi":
    rows = json.loads(process.stdout)
    if len(rows) != 2 or any(row["freshness"] != "live" for row in rows):
        raise SystemExit("invalid passive status")
    age_ms = (time.monotonic_ns() - min(row["observed_ns"] for row in rows)) / 1e6
with open(os.environ["COST"], "a") as out:
    print(json.dumps([name, usage.ru_utime + usage.ru_stime, usage.ru_maxrss,
                      None, None, wall_ms, age_ms]), file=out)
sys.stdout.buffer.write(process.stdout)
"""


def passive_state(config, services, leases):
    state_dir = config.with_name(config.name + ".state")
    return {
        "config": sha256(config.read_bytes()).hexdigest(),
        "state": {path.name: sha256(path.read_bytes()).hexdigest()
                  for path in sorted(state_dir.glob("*.json"))},
        "starts": [len((root / "starts").read_bytes().splitlines())
                   if (root / "starts").is_file() else 0 for root in services],
        "leases": leases,
    }


def fresh_rows(raw):
    rows = json.loads(raw)
    assert len(rows) == 2, rows
    now = time.monotonic_ns()
    for row in rows:
        assert row["schema"] == 1 and row["freshness"] == "live", row
        assert 0 <= now - row["observed_ns"] <= 30_000_000_000, row
        assert row["state"] == "asleep" and row["remaining_min_awake_seconds"] == 0, row
    assert len({row["daemon_instance"] for row in rows}) == 1
    return rows[0]["daemon_instance"]


def timing(arm):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic()
    raw = subprocess.check_output(arm["argv"] + ["status"], env=arm["env"], timeout=8)
    wall_ms = 1000 * (time.monotonic() - start)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    fresh_rows(raw)
    return {
        "wall_ms": wall_ms,
        "cpu_ms": 1000 * ((after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)),
    }


def prepare(stack, root, runtime, args):
    launcher, env, _, proof = _install(runtime, root, args.native_bin, args.wheel_dir)
    services = []
    for index in range(2):
        directory = root / str(index)
        listen, upstream = _free_port(), _free_port()
        while upstream == listen:
            upstream = _free_port()
        start, stop, idle, absent = _write_loopback_service(directory, upstream_port=upstream)
        config = directory / "cfg.json"
        _write_config(config, listen_port=listen, upstream_port=upstream, start_sh=start,
                      stop_sh=stop, idle_sh=idle, absent_sh=absent)
        row = json.loads(config.read_bytes())["services"][0]
        row["id"] = f"bench-{index}"
        services.append((directory, row, listen))
    config = root / "profile.json"
    config.write_text(json.dumps({"services": [row for _, row, _ in services]}))
    log = stack.enter_context((root / "daemon.log").open("wb"))
    argv = [*launcher, "--config", str(config)]

    def start_daemon():
        proc = subprocess.Popen(argv, env=env, stdout=log, stderr=log)
        stack.callback(_stop_proc, proc)
        for _, _, listen in services:
            _wait_tcp(listen)
        return proc

    proc = start_daemon()

    def status():
        return subprocess.check_output(argv + ["status"], env=env, timeout=8)

    first = fresh_rows(status())
    _stop_proc(proc)
    proc = start_daemon()
    second = fresh_rows(status())
    assert first != second, "daemon restart reused its instance"
    unavailable = subprocess.check_output(argv + ["status"], env=dict(env, XDG_RUNTIME_DIR=str(root / "missing")), timeout=8)
    assert all(row["state"] == "unreachable" and not row["can_wake"]
               for row in json.loads(unavailable))

    if runtime == "rust":
        former = subprocess.run(argv + ["wake", "bench-0", "--daemon-instance", first],
                                env=env, capture_output=True, timeout=8)
        assert former.returncode and b"daemon instance changed" in former.stderr
    service_dirs = [directory for directory, _, _ in services]
    before = passive_state(config, service_dirs, None)
    assert before["starts"] == [0, 0]
    return dict(argv=argv, config=config, env=env, proof=proof, service_dirs=service_dirs,
                process=proc, launcher=launcher[0], expected=before)


async def profile(pinned, arm, root, args):
    shim = root / "tools"
    shim.mkdir()
    for name in ("sleepi", "rcop"):
        wrapper = shim / name
        wrapper.write_text(f"#!{sys.executable}\n{CLIENT}")
        wrapper.chmod(0o700)
    env = dict(arm["env"], PATH=str(shim), TERM="xterm-256color", RCOP=str(args.rcop),
               SLEEPI=arm["launcher"], PROVIDER_CONFIG=str(arm["config"]),
               COST=str(root / "cost.jsonl"))
    async with pinned.rcop_service(args.resource_copd, root, env):
        before = passive_state(arm["config"], arm["service_dirs"], pinned.leases(args.rcop, env))
        begin = pinned.proc_sample(arm["process"].pid)
        await asyncio.to_thread(pinned.profile, args.ops_man, env, args.seconds)
        end = pinned.proc_sample(arm["process"].pid)
        after = passive_state(arm["config"], arm["service_dirs"], pinned.leases(args.rcop, env))
        pinned.same_state(before, after)
        pinned.rejects("passive state changed", pinned.same_state, before,
                       dict(before, starts=[1, 0]))
    rows = [json.loads(line) for line in Path(env["COST"]).read_text().splitlines()]
    ages = [row[6] for row in rows if row[0] == "sleepi"]
    assert ages and all(0 <= age <= 30_000 for age in ages), ages
    print("Sleepi resident", json.dumps(pinned.daemon_cost(begin, end)), flush=True)
    print("Sleepi age ms", min(ages), median(ages), max(ages), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("native-bin", "wheel-dir", "ops-man", "ops-man-scripts",
                   "rcop", "resource-copd", "work-dir", "output"):
        parser.add_argument("--" + option, type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--seconds", type=int, default=600)
    args = parser.parse_args()
    sys.path.insert(0, str(args.ops_man_scripts))
    import check_pinned as pinned

    with ExitStack() as stack:
        arms = {runtime: prepare(stack, args.work_dir / runtime, runtime, args)
                for runtime in ("python", "rust")}
        timings = {"python": [], "rust": []}
        for i in range(40):
            for runtime in (("python", "rust") if i % 2 == 0 else ("rust", "python")):
                timings[runtime].append(timing(arms[runtime]))
        for runtime, arm in arms.items():
            assert passive_state(arm["config"], arm["service_dirs"], None) == arm["expected"]
        args.output.write_text(json.dumps({
            "source": git_revision(),
            "proof": {key: arm["proof"] for key, arm in arms.items()},
            "timings": timings,
        }, indent=2) + "\n")
        for runtime, rows in timings.items():
            metrics = {}
            for key in ("cpu_ms", "wall_ms"):
                values = sorted(row[key] for row in rows)
                metrics[key] = (median(values), values[ceil(0.95 * len(values)) - 1])
            print(runtime, metrics, flush=True)
        for runtime, arm in arms.items():
            print(f"Starting {runtime} console profile", flush=True)
            asyncio.run(profile(pinned, arm, args.work_dir / runtime, args))


if __name__ == "__main__":
    main()
