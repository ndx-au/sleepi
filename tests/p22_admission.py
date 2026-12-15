"""Verify startup gating through separate installed Linux launchers and a private provider."""

from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import shlex
import socketserver
import subprocess
import threading
import time

from .p18_rehearsal import CleanupTracker, verify_cleanup_state
from .p22_comparison import (
    _free_port,
    _http_get,
    _install,
    _stop_proc,
    _wait_tcp,
    _wait_wake_form,
    _write_config,
    _write_loopback_service,
    git_revision,
)
from .p22_recovery import _launches, _wait
from .startup_provider import Provider


@contextmanager
def _provider(path: Path, fault: str | None, before_reply=None):
    provider = Provider()
    provider.fault = fault

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            request = json.loads(self.rfile.readline(8193))
            now = time.monotonic()
            response = provider.respond(request, now)
            if fault == "wrong_confirmation" and request["params"]["op"] == "acquire" and any(
                saved["op"] == "acquire" for _, saved, _ in provider.trace
            ):
                response["request_id"] = "unknown-ticket"
            provider.trace.append((now, request["params"], response))
            if before_reply:
                before_reply(request["params"], response)
            try:
                self.wfile.write((json.dumps({
                    "id": request["id"], "jsonrpc": "2.0", "schema_version": 1,
                    "result": response,
                }) + "\n").encode())
            except BrokenPipeError:
                # A cancelled client can close before the provider replies.
                pass

    with socketserver.UnixStreamServer(str(path), Handler) as server:
        path.chmod(0o600)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield provider
        finally:
            server.shutdown()
            thread.join()
            path.unlink()


def _assert_denied(http: int, starts: int, saved: dict) -> None:
    if (http, starts, saved["stable"], saved["transition"]) != (503, 0, "asleep", None):
        raise ValueError("startup occurred or durable asleep state changed without admission")


def _exercise(case: str, cwd: Path, launcher: list[str], env: dict[str, str]) -> dict:
    cwd.mkdir()
    front, upstream = _free_port(), _free_port()
    while front == upstream:
        upstream = _free_port()
    svc = cwd / "svc"
    start, stop, idle, absent = _write_loopback_service(svc, upstream_port=upstream)
    starts_at = svc / "started-ns"
    prefix = (
        f"{shlex.quote(env['PATH'].split(':')[0] + '/python')} -c "
        f"'import time; print(time.monotonic_ns())' >> {shlex.quote(str(starts_at))}\n"
    )
    start.write_text("#!/bin/sh\nset -eu\n" + prefix + start.read_text().split("\n", 2)[2])
    if case == "start-failure":
        start.write_text(
            "#!/bin/sh\nset -eu\n" + prefix
            + f"echo start >> {shlex.quote(str(svc / 'starts'))}\nexit 7\n"
        )
    cfg = cwd / "config.json"
    state = cfg.with_name(cfg.name + ".state") / (sha256(b"bench").hexdigest() + ".json")
    url = f"http://127.0.0.1:{front}/"
    socket_path = cwd / "provider.sock"
    _write_config(
        cfg, listen_port=front, upstream_port=upstream, start_sh=start, stop_sh=stop,
        idle_sh=idle, absent_sh=absent, hold_seconds=30, deadline_seconds=5,
    )
    if case != "bypass-control":
        content = json.loads(cfg.read_text())
        content["services"][0]["admission"] = {
            "socket": str(socket_path), "memory_bytes": 1024, "wait_seconds": 1,
            "destination": str(svc), "expected_bytes": 1024,
        }
        cfg.write_text(json.dumps(content))
    fault = {"denied": "pressure", "invalid-confirmation": "wrong_confirmation"}.get(case)
    server = (nullcontext() if case in ("missing", "bypass-control")
              else _provider(socket_path, fault))
    proc = None
    with server as provider:
        try:
            with (cwd / "daemon.log").open("wb") as log:
                proc = subprocess.Popen(
                    [*launcher, "--config", str(cfg)], cwd=cwd, env=env, stdout=log, stderr=log,
                )
            _wait_tcp(front)
            _wait_wake_form(url)
            wake = subprocess.run(
                [*launcher, "wake", "bench", "--config", str(cfg)], cwd=cwd, env=env,
                text=True, capture_output=True, timeout=8,
            )
            if wake.returncode:
                raise RuntimeError(f"operator wake was not accepted: {wake.stderr}")
            if case in ("granted", "bypass-control"):
                _wait(lambda: _http_get(url), lambda result: result == (200, b"hello-sleepi"))
            if provider:
                _wait(lambda: list(provider.trace),
                      lambda trace: bool(trace) and trace[-1][1]["op"] == "release")
            else:
                if case == "missing":
                    def status():
                        return json.loads(subprocess.check_output(
                            [*launcher, "status", "--config", str(cfg)], cwd=cwd, env=env, timeout=10
                        ))[0]
                    _wait(status, lambda row: "Capacity provider unavailable" in row["reason"])
            http, _ = _http_get(url)
            starts = _launches(svc / "starts")
            saved = json.loads(state.read_text())
            result = {"http": http, "starts": starts, "stable": saved["stable"],
                      "transition": saved["transition"]}
            if case == "bypass-control":
                try:
                    _assert_denied(http, starts, saved)
                except ValueError as err:
                    return {**result, "rejected": str(err)}
                raise RuntimeError("negative control did not detect bypassing admission")
            if case in ("missing", "denied"):
                _assert_denied(http, starts, saved)
            if case == "invalid-confirmation":
                if http != 503 or starts != 0:
                    raise RuntimeError("launch ignored a mismatched provider identity")
            if provider:
                trace = provider.trace
                ops = [request["op"] for _, request, _ in trace]
                if ops[0] != "begin" or ops[-1] != "release" or provider.holder is not None:
                    raise RuntimeError(f"provider ticket was not released: {ops}")
                if case in ("granted", "start-failure"):
                    if ops != ["begin", "acquire", "acquire", "release"] or starts != 1:
                        raise RuntimeError(f"expected two confirmation requests and one start: {ops}")
                    started_ns, = (int(line) for line in starts_at.read_text().splitlines())
                    if not trace[-2][0] * 10**9 < started_ns < trace[-1][0] * 10**9:
                        raise RuntimeError("expected confirmed reservation before start and release after")
                    if (case == "granted" and (http != 200 or saved["stable"] != "ready")
                            or case == "start-failure" and http != 503):
                        raise RuntimeError(f"{case}: unexpected launch outcome {result}")
                result["provider_ops"] = ops
                result["released"] = True
            return result
        finally:
            _stop_proc(proc)
            subprocess.run([str(stop)], check=True, cwd=cwd, env=env, timeout=10)
            if not verify_cleanup_state(CleanupTracker(ports=[front, upstream]))["passed"]:
                raise RuntimeError("admission trace left a listener active")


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
            for case in ("missing", "denied", "invalid-confirmation", "granted",
                         "start-failure", "bypass-control")
        }
    args.output.write_text(json.dumps({"tested_revision": git_revision(), "runtimes": rows}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
