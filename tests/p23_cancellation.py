"""Exercise installed wait cancellation against a private startup provider."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import threading

from .p18_rehearsal import CleanupTracker, verify_cleanup_state
from .p22_admission import _assert_denied, _provider
from .p22_comparison import (
    _free_port, _http_get, _install, _stop_proc, _wait_tcp, _wait_wake_form,
    _write_config, _write_loopback_service, git_revision,
)
from .p22_recovery import _launches, _wait


def exercise(home, runtime, native, wheels, drop_cancel):
    launcher, env, _, provenance = _install(runtime, home, native, wheels)
    front, upstream = _free_port(), _free_port()
    while front == upstream:
        upstream = _free_port()
    url = f"http://127.0.0.1:{front}/"
    svc = home / "svc"
    start, stop, idle, absent = _write_loopback_service(svc, upstream_port=upstream)
    cfg = home / "cfg.json"
    state = cfg.with_name(cfg.name + ".state") / (sha256(b"bench").hexdigest() + ".json")
    provider_socket = home / "p.sock"
    _write_config(
        cfg, listen_port=front, upstream_port=upstream, start_sh=start, stop_sh=stop,
        idle_sh=idle, absent_sh=absent, hold_seconds=30, deadline_seconds=5,
    )
    content = json.loads(cfg.read_text())
    content["services"][0]["admission"] = {
        "socket": str(provider_socket), "memory_bytes": 1024, "wait_seconds": 5,
        "destination": str(svc), "expected_bytes": 1024,
    }
    cfg.write_text(json.dumps(content))
    grant_received = threading.Event()
    send_grant = threading.Event()

    def hold_grant(req, reply):
        if req["op"] == "acquire" and reply["status"] == "granted" and not send_grant.is_set():
            grant_received.set()
            send_grant.wait(timeout=3)

    def cli(*args, check=True):
        return subprocess.run(
            [*launcher, *args, "--config", str(cfg)], cwd=home, env=env,
            text=True, capture_output=True, timeout=8, check=check,
        )

    def status():
        return json.loads(cli("status").stdout)[0]

    def releases():
        return [req["request_id"] for _, req, _ in provider.trace if req["op"] == "release"]

    def assert_asleep():
        http, _ = _http_get(url)
        starts = _launches(svc / "starts")
        saved = json.loads(state.read_text())
        _assert_denied(http, starts, saved)
        return dict(http=http, starts=starts, durable_state=saved["stable"])

    def concurrent_wakes():
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: cli("wake", "bench"), range(3)))

    def cancel_stale(wait):
        operator, = Path(env["XDG_RUNTIME_DIR"]).glob(f"sleepi-{os.getuid()}/*.op")
        with socket.socket(socket.AF_UNIX) as stream:
            stream.settimeout(2)
            stream.connect(str(operator))
            stream.sendall((json.dumps({
                "op": "cancel",
                "wait_identity": wait["identity"],
                "wait_generation": wait["generation"],
            }) + "\n").encode())
            with stream.makefile("rb") as reader:
                return json.loads(reader.readline())

    with _provider(provider_socket, "pressure", hold_grant) as provider:
        proc = None
        try:
            with (home / "daemon.log").open("wb") as log:
                proc = subprocess.Popen(
                    [*launcher, "--config", str(cfg)], cwd=home, env=env, stdout=log, stderr=log,
                )
            _wait_tcp(front)
            _wait_wake_form(url)
            if cli("cancel", "bench", check=False).returncode == 0:
                raise AssertionError("cancel accepted without a pending wait")
            concurrent_wakes()
            wait = _wait(lambda: status()["pending_wait"], lambda w: bool(w))
            repeated = status()["pending_wait"]
            if not wait["cancellation_eligible"] or any(
                repeated[key] != wait[key] for key in ("identity", "generation")
            ):
                raise AssertionError("pending wait was unstable or ineligible")
            _wait(lambda: list(provider.trace),
                  lambda t: any(req["op"] == "acquire" and res["status"] == "retry" for _, req, res in t))

            if not drop_cancel:
                cli("cancel", "bench")
                _wait(releases, lambda r: len(r) == 1)
                _wait(status, lambda row: row["state"] != "starting")
                while_pending = assert_asleep()

                concurrent_wakes()
                second = _wait(lambda: status()["pending_wait"], lambda w: bool(w))
                if second["identity"] == wait["identity"] or second["generation"] <= wait["generation"]:
                    raise AssertionError("later wait reused the first wait's identity or generation")
                if runtime == "rust":
                    # Send the old identity and the current identity with the old generation.
                    for stale in (wait, dict(second, generation=wait["generation"])):
                        if cancel_stale(stale)["ok"] or status()["pending_wait"] != second:
                            raise AssertionError("stale RPC changed the later pending wait")

            provider.fault = None
            if not grant_received.wait(timeout=3):
                raise AssertionError("fixture never obtained the in-flight grant")
            if not drop_cancel:
                cli("cancel", "bench")
            send_grant.set()
            _wait(releases, lambda r: len(r) == (1 if drop_cancel else 2))
            if drop_cancel:
                if _launches(svc / "starts") != 1:
                    raise AssertionError("negative control failed to launch from the grant")
                try:
                    assert_asleep()
                except ValueError as err:
                    return {"known_bad_rejected": str(err), "starts": 1}
                raise AssertionError("the cancellation gate accepted a launch after lost cancellation")

            _wait(status, lambda row: row["pending_wait"] is None and row["state"] != "starting")
            after_grant = assert_asleep()
            if provider.holder is not None:
                raise AssertionError("capacity still held after cancellation")
            if releases()[0] == releases()[1]:
                raise AssertionError("provider release reused the cancelled ticket")
            if cli("cancel", "bench", check=False).returncode == 0:
                raise AssertionError("cancel accepted after the wait cleared")

            concurrent_wakes()
            _wait(lambda: _http_get(url), lambda result: result == (200, b"hello-sleepi"))
            _wait(releases, lambda r: len(r) == 3)
            starts = _launches(svc / "starts")
            ops = [req["op"] for _, req, _ in provider.trace]
            if starts != 1 or ops.count("begin") != 3 or provider.holder is not None:
                raise AssertionError(f"deduplication or provider cleanup failed: {ops}, {starts=}")
            return {
                "provenance": provenance, "wait_generation": wait["generation"],
                "next_wait_generation": second["generation"],
                "startup_wait_cancelled": while_pending, "inflight_grant_cancelled": after_grant,
                "normal_grant": {"http": 200, "starts": starts},
                "provider_trace": [[req["op"], req.get("request_id"), res["status"]]
                                   for _, req, res in provider.trace],
                "releases": releases(),
            }
        finally:
            send_grant.set()
            _stop_proc(proc)
            subprocess.run([str(stop)], check=True, cwd=home, env=env, timeout=10)
            if not verify_cleanup_state(CleanupTracker(ports=[front, upstream]))["passed"]:
                raise RuntimeError("cancellation fixture left a listener active")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-bin", type=Path, required=True)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {
        runtime: exercise(args.work_dir / name, runtime if name != "bad" else "rust",
                          args.native_bin, args.wheel_dir, name == "bad")
        for runtime, name in (("python", "py"), ("rust", "rs"), ("control", "bad"))
    }
    args.output.write_text(json.dumps({"tested_revision": git_revision(), "results": results},
                                      indent=2) + "\n")


if __name__ == "__main__":
    main()
