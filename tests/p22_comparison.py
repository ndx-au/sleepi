"""P22-S01 matched Linux Python-vs-Rust measurement harness and validator.

Runs matched workloads against separate disposable Python and native Rust Sleepi
instances on the same Linux host (never running two supervisors concurrently or
sharing a state directory), and validates that workloads, sample counts, and
required metrics match before reporting pass.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import re
import shlex
import socket
from statistics import median
import subprocess
from typing import Any
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from .p15_baseline import git_revision, percentile, sample_process
from .p18_rehearsal import CleanupTracker, verify_cleanup_state

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "p22-linux-comparison-v2"
PYTHON_REF_SHA = "2bf28fc"

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_tcp(port: int, timeout: float = 10.0) -> None:
    start = time.monotonic()
    deadline = start + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.01)
    raise TimeoutError(f"port 127.0.0.1:{port} did not open within {timeout}s")


def _http_get(url: str, timeout: float = 5.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _wait_wake_form(url: str) -> int:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status, body = _http_get(url)
        if status == 503 and b'action="/.sleepi/wake"' in body:
            return status
        time.sleep(0.02)
    raise TimeoutError("front door did not show an available wake form")



def _http_post_form(
    url: str, fields: dict[str, str] | list[tuple[str, str]], timeout: float = 5.0
) -> int:
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if path.is_file():
        return path.stat().st_size
    for root, _dirs, files in os.walk(path):
        for name in files:
            fp = Path(root) / name
            if not fp.is_symlink():
                try:
                    total += fp.stat().st_size
                except OSError:
                    pass
    return total


def _write_loopback_service(
    service_dir: Path,
    *,
    upstream_port: int,
    stream_mib: int = 8,
    idle_value: int = 0,
    stream_byte: bytes = b"x",
) -> tuple[Path, Path, Path, Path]:
    """Create disposable loopback HTTP server + start/stop/idle/absent scripts."""
    service_dir.mkdir(parents=True, exist_ok=True)
    pid_file = service_dir / "upstream.pid"
    ready_file = service_dir / "upstream.ready"
    server_py = service_dir / "upstream.py"
    stream_bytes = stream_mib * 1024 * 1024
    def q(path: Path) -> str:
        return shlex.quote(str(path))


    server_py.write_text(
        f"""import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAYLOAD = {stream_byte!r} * (64 * 1024)
CHUNKS = {stream_bytes // (64 * 1024)}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
        elif self.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(PAYLOAD) * CHUNKS))
            self.end_headers()
            for _ in range(CHUNKS):
                self.wfile.write(PAYLOAD)
        else:
            body = b"hello-sleepi"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

server = ThreadingHTTPServer(("127.0.0.1", {upstream_port}), Handler)
time.sleep(0.10)
with open({str(ready_file)!r}, "w") as fh:
    fh.write(f"{{time.monotonic():.6f}}\\n")
server.serve_forever()
""",
        encoding="utf-8",
    )

    start_sh = service_dir / "start.sh"
    start_sh.write_text(
        f"""#!/bin/sh
set -eu
rm -f {q(ready_file)}
printf '%s\\n' start >> {q(service_dir / "starts")}
{q(sys.executable)} {q(server_py)} >{q(service_dir / "upstream.log")} 2>&1 &
echo $! > {q(pid_file)}
""",
        encoding="utf-8",
    )
    start_sh.chmod(0o755)

    stop_sh = service_dir / "stop.sh"
    stop_sh.write_text(
        f"""#!/bin/sh
set -eu
if [ -f {q(pid_file)} ]; then
  pid="$(cat {q(pid_file)} || true)"
  if [ -n "$pid" ]; then
    kill "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.05
    done
  fi
  rm -f {q(pid_file)}
fi
rm -f {q(ready_file)}
""",
        encoding="utf-8",
    )
    stop_sh.chmod(0o755)

    idle_sh = service_dir / "idle.sh"
    idle_payload = json.dumps({"idle_seconds": idle_value})
    idle_sh.write_text(f"#!/bin/sh\necho '{idle_payload}'\n", encoding="utf-8")
    idle_sh.chmod(0o755)

    absent_sh = service_dir / "absent.sh"
    absent_sh.write_text(
        f"""#!/bin/sh
if [ -f {q(pid_file)} ]; then
  pid="$(cat {q(pid_file)} || true)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    exit 1
  fi
fi
exit 0
""",
        encoding="utf-8",
    )
    absent_sh.chmod(0o755)

    return start_sh, stop_sh, idle_sh, absent_sh


def _write_config(
    config_path: Path,
    *,
    listen_port: int,
    upstream_port: int,
    start_sh: Path,
    stop_sh: Path,
    idle_sh: Path,
    absent_sh: Path,
    hold_seconds: int = 60,
    idle_seconds: int = 60,
    poll_seconds: int = 10,
    on_boot: str = "asleep",
    deadline_seconds: int = 15,
) -> None:
    cfg = {
        "services": [
            {
                "id": "bench",
                "listen": f"127.0.0.1:{listen_port}",
                "upstream": f"http://127.0.0.1:{upstream_port}",
                "on_boot": on_boot,
                "idle": {
                    "probe": {"type": "command", "argv": [str(idle_sh)]},
                    "after_seconds": idle_seconds,
                    "poll_seconds": poll_seconds,
                    "timeout_seconds": 5,
                },
                "wake": {"min_awake_seconds": hold_seconds},
                "start": {"argv": [str(start_sh)]},
                "stop": {"argv": [str(stop_sh)]},
                "ready": {
                    "probe": {
                        "type": "http",
                        "url": f"http://127.0.0.1:{upstream_port}/health",
                    },
                    "deadline_seconds": deadline_seconds,
                    "absent_probe": {"argv": [str(absent_sh)]},
                },
            }
        ]
    }
    config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _stop_proc(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _measure_runtime(
    *,
    name: str,
    cmd_prefix: list[str],
    work_dir: Path,
    env: dict[str, str],
    install_metrics: dict[str, Any],
    cli_samples: int,
    startup_samples: int,
    wake_samples: int,
    request_samples: int,
    stream_mib: int,
    idle_seconds: float,
    stream_byte: bytes = b"x",
) -> dict[str, object]:
    rt_dir = work_dir / name
    rt_dir.mkdir(parents=True, exist_ok=True)
    svc_dir = rt_dir / "svc"
    state_dir = rt_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)

    listen_port = _free_port()
    upstream_port = _free_port()
    while upstream_port == listen_port:
        upstream_port = _free_port()
    start_sh, stop_sh, idle_sh, absent_sh = _write_loopback_service(
        svc_dir, upstream_port=upstream_port, stream_mib=stream_mib, stream_byte=stream_byte
    )
    config_path = rt_dir / "config.json"
    _write_config(
        config_path,
        listen_port=listen_port,
        upstream_port=upstream_port,
        start_sh=start_sh,
        stop_sh=stop_sh,
        idle_sh=idle_sh,
        absent_sh=absent_sh,
    )

    daemon_args = [*cmd_prefix, "--config", str(config_path), "--state-dir", str(state_dir)]
    check_args = [*cmd_prefix, "--check", "--config", str(config_path)]

    def daemon() -> subprocess.Popen[bytes]:
        with (rt_dir / "daemon.log").open("ab") as log:
            return subprocess.Popen(daemon_args, env=env, stdout=log, stderr=log)

    def check() -> subprocess.CompletedProcess[str]:
        return subprocess.run(check_args, env=env, capture_output=True, text=True, timeout=15)

    # 1. CLI --check latency
    cli_latencies: list[float] = []
    check_json_out: dict[str, object] = {}
    for _ in range(cli_samples):
        t0 = time.monotonic()
        res = check()
        cli_latencies.append((time.monotonic() - t0) * 1000.0)
        if res.returncode:
            raise RuntimeError(f"{name}: check failed: {res.stderr.strip()}")
        check_json_out = json.loads(res.stdout)

    idle_good = idle_sh.read_bytes()
    try:
        idle_sh.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
        failed_check = check()
        failed_check_json = json.loads(failed_check.stdout)
        if failed_check.returncode != 1 or not failed_check_json["probe_error"]:
            raise RuntimeError(f"{name}: failed probe did not fail check")
    finally:
        idle_sh.write_bytes(idle_good)

    # 2. Daemon startup latency (N runs)
    startup_latencies: list[float] = []
    for _ in range(startup_samples):
        t0 = time.monotonic()
        proc = daemon()
        try:
            _wait_tcp(listen_port)
            startup_latencies.append((time.monotonic() - t0) * 1000.0)
        finally:
            _stop_proc(proc)

    # 3. Idle CPU + RSS/PSS
    proc = daemon()
    clk_tck = os.sysconf("SC_CLK_TCK")
    try:
        _wait_tcp(listen_port, timeout=10.0)
        time.sleep(0.25)  # settling
        s0 = sample_process(proc.pid)
        t0 = time.monotonic()
        rss_samples: list[int] = []
        pss_samples: list[int] = []
        steps = 5
        for _ in range(steps):
            time.sleep(idle_seconds / steps)
            cur = sample_process(proc.pid)
            rss_samples.append(int(cur["rss_bytes"]))
            pss = cur["pss_bytes"]
            if pss is not None:
                pss_samples.append(pss)
        s1 = sample_process(proc.pid)
        elapsed = time.monotonic() - t0
        cpu_ticks = int(s1["own_cpu_ticks"]) - int(s0["own_cpu_ticks"])
        if cpu_ticks < 0 or len(pss_samples) != steps:
            raise RuntimeError(f"{name}: missing/invalid idle observations")

        # 4. Wake-to-readiness latency (N cycles)
        wake_proxy_ms: list[float] = []
        wake_upstream_ms: list[float] = []
        wake_app_ms: list[float] = []
        ready_file = svc_dir / "upstream.ready"
        starts = svc_dir / "starts"
        for index in range(wake_samples):
            _stop_proc(proc)
            subprocess.run([str(stop_sh)], check=True, timeout=10)
            proc = daemon()
            _wait_tcp(listen_port, timeout=10.0)
            passive_code = _wait_wake_form(f"http://127.0.0.1:{listen_port}/")

            if len(starts.read_text().splitlines() if starts.exists() else []) != index:
                raise RuntimeError(f"{name}: passive request started the service")
            rejected = {
                label: _http_post_form(
                    f"http://127.0.0.1:{listen_port}/.sleepi/wake",
                    [("return_to", "/"), *durations],
                )
                for label, durations in {
                    "nonnumeric": [("seconds", "invalid")],
                    "missing": [],
                    "empty": [("seconds", "")],
                    "duplicate": [("seconds", "60"), ("seconds", "60")],
                }.items()
            }
            if set(rejected.values()) != {400} or len(
                starts.read_text().splitlines() if starts.exists() else []
            ) != index:
                raise RuntimeError(f"{name}: unexpected invalid-form results {rejected}")

            t_wake = time.monotonic()
            wake_code = _http_post_form(
                f"http://127.0.0.1:{listen_port}/.sleepi/wake",
                {"seconds": "60", "return_to": "/"},
            )
            if wake_code != 303:
                raise RuntimeError(f"{name}: expected 303 from wake, got {wake_code}")

            upstream_ready_at: float | None = None
            proxy_ready_at: float | None = None
            deadline = t_wake + 15.0
            while time.monotonic() < deadline:
                if upstream_ready_at is None and ready_file.exists():
                    try:
                        upstream_ready_at = float(ready_file.read_text(encoding="utf-8").strip())
                    except ValueError:
                        pass
                code, body = _http_get(f"http://127.0.0.1:{listen_port}/")
                if code == 200 and body == b"hello-sleepi":
                    proxy_ready_at = time.monotonic()
                    break
                time.sleep(0.01)
            if proxy_ready_at is None:
                raise TimeoutError(f"{name}: proxy did not become ready within 15s")
            if upstream_ready_at is None and ready_file.exists():
                upstream_ready_at = float(ready_file.read_text(encoding="utf-8").strip())
            wake_proxy_ms.append((proxy_ready_at - t_wake) * 1000.0)
            if upstream_ready_at is None or not t_wake <= upstream_ready_at <= proxy_ready_at:
                raise RuntimeError(f"{name}: missing or misordered upstream readiness observation")
            wake_upstream_ms.append((upstream_ready_at - t_wake) * 1000.0)
            wake_app_ms.append((proxy_ready_at - upstream_ready_at) * 1000.0)
            if starts.read_text().splitlines() != ["start"] * (index + 1):
                raise RuntimeError(f"{name}: expected one start per accepted wake")

        # 5. Proxy request latency & streaming throughput (service is awake)
        req_latencies: list[float] = []
        for _ in range(request_samples):
            t0 = time.monotonic()
            code, body = _http_get(f"http://127.0.0.1:{listen_port}/")
            if code != 200 or body != b"hello-sleepi":
                raise RuntimeError(f"{name}: unexpected proxy response {code}")
            req_latencies.append((time.monotonic() - t0) * 1000.0)

        t0 = time.monotonic()
        code, stream_body = _http_get(f"http://127.0.0.1:{listen_port}/stream", timeout=30.0)
        stream_elapsed = time.monotonic() - t0
        expected_bytes = stream_mib * 1024 * 1024
        if code != 200 or stream_body != b"x" * expected_bytes:
            raise RuntimeError(
                f"{name}: stream mismatch HTTP {code}, {len(stream_body)}/{expected_bytes} bytes, "
                f"SHA256 {sha256(stream_body).hexdigest()}"
            )
    finally:
        _stop_proc(proc)
        subprocess.run([str(stop_sh)], check=True, timeout=10)
        cleanup = verify_cleanup_state(CleanupTracker(ports=[listen_port, upstream_port]))
        if not cleanup["passed"]:
            raise RuntimeError(f"{name}: {cleanup['failures']}")

    observations = {
        "cli_ms": cli_latencies,
        "startup_ms": startup_latencies,
        "wake_proxy_ms": wake_proxy_ms,
        "wake_upstream_ms": wake_upstream_ms,
        "wake_application_ms": wake_app_ms,
        "request_ms": req_latencies,
        "rss_bytes": rss_samples,
        "pss_bytes": pss_samples,
        "idle_cpu_ticks": cpu_ticks,
        "clock_ticks_per_second": clk_tck,
        "idle_actual_seconds": elapsed,
        "stream_seconds": stream_elapsed,
        "stream_bytes": expected_bytes,
        **install_metrics,
    }
    return {
        "runtime": name,
        **_metric_summaries(observations),
        "observations": observations,
        "contract": {
            "check": check_json_out,
            "failed_check": failed_check_json,
            "failed_check_exit": failed_check.returncode,
            "passive_http": passive_code,
            "invalid_wake_http": rejected,
            "wake_http": wake_code,
            "start_count": len(starts.read_text().splitlines()),
            "proxy_response": "hello-sleepi",
            "stream_sha256": sha256(stream_body).hexdigest(),
            "cleanup_passed": cleanup["passed"],
        },
        "samples": {
            "cli_samples": cli_samples,
            "startup_samples": startup_samples,
            "wake_samples": wake_samples,
            "request_samples": request_samples,
            "stream_mib": stream_mib,
            "idle_seconds": idle_seconds,
        },
    }


def _fixture_env(home: Path) -> dict[str, str]:
    home.mkdir(parents=True)
    runtime_dir = home / "runtime"
    runtime_dir.mkdir(mode=0o700)
    return {
        "HOME": str(home),
        "XDG_RUNTIME_DIR": str(runtime_dir),
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "TMPDIR": str(home),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_NO_CACHE_DIR": "1",
    }


def _install(
    runtime: str, home: Path, native_bin: Path, wheel_dir: Path
) -> tuple[list[str], dict[str, str], dict[str, Any], object]:
    env = _fixture_env(home)
    venv = home / ".local/share/sleepi/venv"
    launcher = home / ".local/bin/sleepi"
    if runtime == "python":
        wheel, = wheel_dir.glob("sleepi-*.whl")
        env.update(PIP_NO_INDEX="1", PIP_FIND_LINKS=str(wheel_dir))
        command = ["sh", str(REPO_ROOT / "scripts/install-user.sh"), str(wheel)]
    else:
        env["SLEEPI_NATIVE_BIN"] = str(native_bin)
        command = ["sh", str(REPO_ROOT / "scripts/install-native.sh")]
    t0 = time.monotonic()
    result = subprocess.run(command, cwd=home, env=env, capture_output=True, text=True, timeout=120)
    install_ms = (time.monotonic() - t0) * 1000
    (home / "install.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    result.check_returncode()
    if runtime == "python":
        py = venv / "bin/python"
        subprocess.run([str(py), "-m", "pip", "check"], cwd=home, env=env, check=True,
                       capture_output=True, timeout=15)
        verify_script = """
import importlib.metadata as metadata
import json
import sleepi.cli
print(json.dumps({
    "module": sleepi.cli.__file__,
    "packages": {d.metadata["Name"].lower(): d.version for d in metadata.distributions()},
}))
"""
        check = json.loads(subprocess.check_output(
            [str(py), "-I", "-c", verify_script], cwd=home, env=env, timeout=15
        ))
        module = Path(check["module"]).resolve(strict=True)
        if not module.is_relative_to(venv.resolve(strict=True)):
            raise RuntimeError("Python CLI imported outside the isolated installation")
        paths = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", PYTHON_REF_SHA, "src/sleepi"],
            cwd=REPO_ROOT, text=True, timeout=15,
        ).splitlines()
        for path in paths:
            expected = subprocess.check_output(
                ["git", "show", f"{PYTHON_REF_SHA}:{path}"], cwd=REPO_ROOT, timeout=15
            )
            if module.parent.joinpath(Path(path).relative_to("src/sleepi")).read_bytes() != expected:
                raise RuntimeError(f"Python installation differs from reference at {path}")
        package_versions = {
            name: version for name, version in sorted(check["packages"].items())
            if name not in {"sleepi", "pip", "setuptools", "wheel"}
        }
        source_proof = {
            "matched_package_files": len(paths),
            "release_artifact_sha256": sha256(wheel.read_bytes()).hexdigest(),
            "installed_dependency_versions": package_versions,
        }
    else:
        digest = sha256(native_bin.read_bytes()).hexdigest()
        if sha256(launcher.read_bytes()).hexdigest() != digest:
            raise RuntimeError("Installed Rust binary differs from release artifact")
        # Added package dependencies; existing system shared libraries are outside this boundary.
        package_versions = {}
        source_proof = {"release_artifact_sha256": digest}
    return [str(launcher)], env, {
        "installer_wall_ms": install_ms,
        "install_bytes": {
            "launcher": _dir_size_bytes(launcher),
            "environment": _dir_size_bytes(venv),
            "kit": _dir_size_bytes(home / ".sleepi"),
        },
        "installed_packages": sorted(package_versions),

    }, source_proof


SAMPLE_COUNTS = {
    "cli_samples", "startup_samples", "wake_samples", "request_samples", "stream_mib", "idle_seconds",
}
OBSERVATION_COUNTS = {
    "cli_ms": "cli_samples",
    "startup_ms": "startup_samples",
    "wake_proxy_ms": "wake_samples",
    "wake_upstream_ms": "wake_samples",
    "wake_application_ms": "wake_samples",
    "request_ms": "request_samples",
    "rss_bytes": 5,
    "pss_bytes": 5,
}


CONTRACT_FIELDS = {
    "check", "failed_check", "failed_check_exit", "passive_http", "invalid_wake_http",
    "wake_http", "start_count", "proxy_response", "stream_sha256", "cleanup_passed",
}
CHECK_FIELDS = {
    "id", "idle_seconds", "probe_error", "idle_after_seconds", "min_awake_seconds",
    "remaining_min_awake_seconds", "veto_inflight_requests", "request_veto_active",
    "decision", "decision_reasons", "observation_source",
}
INSTALL_LOCATIONS = {"launcher", "environment", "kit"}


def _metric_summaries(raw: dict[str, Any]) -> dict[str, int | float]:
    cpu = raw["idle_cpu_ticks"] / raw["clock_ticks_per_second"] / raw["idle_actual_seconds"]
    return {
        "idle_cpu_percent": round(cpu * 100.0, 4),
        "idle_rss_bytes": int(median(raw["rss_bytes"])),
        "idle_pss_bytes": int(median(raw["pss_bytes"])),
        "cli_check_latency_ms": round(median(raw["cli_ms"]), 3),
        "daemon_startup_ms": round(median(raw["startup_ms"]), 3),
        "wake_proxy_ready_ms": round(median(raw["wake_proxy_ms"]), 3),
        "wake_upstream_ready_ms": round(median(raw["wake_upstream_ms"]), 3),
        "wake_application_ready_ms": round(median(raw["wake_application_ms"]), 3),
        "proxy_request_p50_ms": round(percentile(raw["request_ms"], 50), 3),
        "proxy_request_p95_ms": round(percentile(raw["request_ms"], 95), 3),
        "proxy_stream_mib_per_s": round(raw["stream_bytes"] / 1024**2 / raw["stream_seconds"], 2),
        "install_time_ms": round(raw["installer_wall_ms"], 2),
        "install_footprint_bytes": sum(raw["install_bytes"].values()),
        "install_dep_count": len(raw["installed_packages"]),
    }


def _validate_contract(name: str, contract: dict[str, Any], wake_samples: int) -> None:
    for key in ("check", "failed_check"):
        check = contract[key]
        if (not isinstance(check, dict) or set(check) != CHECK_FIELDS
                or check["id"] != "bench" or check["observation_source"] != "offline"):
            raise ValueError(f"{name}: missing or invalid contract observations for {key}")

    expected = {
        "failed_check_exit": 1,
        "passive_http": 503,
        "invalid_wake_http": dict.fromkeys(("nonnumeric", "missing", "empty", "duplicate"), 400),
        "wake_http": 303,
        "start_count": wake_samples,
        "proxy_response": "hello-sleepi",
    }
    failed = contract["failed_check"]["probe_error"]
    if (any(contract[key] != value for key, value in expected.items())
            or contract["cleanup_passed"] is not True
            or contract["check"]["idle_seconds"] != 0
            or contract["check"]["probe_error"] is not None
            or contract["failed_check"]["idle_seconds"] is not None
            or not isinstance(failed, dict)
            or set(failed) != {"kind", "message"}
            or failed["kind"] != "failed" or not isinstance(failed["message"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", str(contract["stream_sha256"]))):
        raise ValueError(f"{name}: contract observations do not match workload expectations")


def _number(value: object, *, positive: bool = False) -> bool:
    return (type(value) in (int, float) and math.isfinite(value)
            and (value > 0 if positive else value >= 0))


def _contract_differences(py: dict[str, Any], native: dict[str, Any]) -> list[dict[str, str]]:
    left, right = py, native
    return [
        {"area": key, "severity": "major", "detail": f"Python {left.get(key)!r}; Rust {right.get(key)!r}"}
        for key in sorted(set(left) | set(right)) if left.get(key) != right.get(key)
    ]


def validate_comparison_report(report: dict[str, object]) -> None:
    if report.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported schema_version")
    if not all(re.fullmatch(r"[0-9a-f]{40}", str(report.get(key))) for key in (
        "tested_revision", "python_reference_sha",
    )):
        raise ValueError("missing or invalid tested revisions")
    runtimes = report.get("runtimes")
    if not isinstance(runtimes, dict) or set(runtimes) != {"python", "rust"}:
        raise ValueError("runtimes must contain both 'python' and 'rust'")

    for name, data in runtimes.items():
        if not isinstance(data, dict):
            raise ValueError(f"{name}: missing runtime observations")
        samples = data.get("samples")
        if not isinstance(samples, dict) or set(samples) != SAMPLE_COUNTS:
            raise ValueError(f"{name}: missing or invalid workload sample map")
        if any(not _number(value, positive=True) or (key != "idle_seconds" and type(value) is not int)
               for key, value in samples.items()):
            raise ValueError(f"{name}: invalid workload sample values")
        observations = data.get("observations")
        if not isinstance(observations, dict):
            raise ValueError(f"{name}: missing raw observations")
        for field, count in OBSERVATION_COUNTS.items():
            values = observations.get(field)
            expected = samples[count] if isinstance(count, str) else count
            if not isinstance(values, list) or len(values) != expected or not all(map(_number, values)):
                raise ValueError(f"{name}: missing or invalid observations for {field}")
        for field in (
            "idle_cpu_ticks", "clock_ticks_per_second", "idle_actual_seconds", "stream_seconds",
            "stream_bytes", "installer_wall_ms",
        ):
            if not _number(observations.get(field), positive=field != "idle_cpu_ticks"):
                raise ValueError(f"{name}: missing or invalid observation for {field}")
        sizes = observations.get("install_bytes")
        if (not isinstance(sizes, dict) or set(sizes) != INSTALL_LOCATIONS
                or any(type(size) is not int or size < 0 for size in sizes.values())):
            raise ValueError(f"{name}: missing or invalid installation sizes")
        packages = observations.get("installed_packages")
        if (not isinstance(packages, list)
                or any(not isinstance(package, str) or not package for package in packages)
                or len(set(packages)) != len(packages)):
            raise ValueError(f"{name}: missing or invalid installed packages")
        for metric, expected in _metric_summaries(observations).items():
            if metric not in data:
                raise ValueError(f"{name}: missing metric {metric}")
            if not _number(data[metric]) or data[metric] != expected:
                raise ValueError(f"{name}: {metric} disagrees with raw observations")
        if observations["stream_bytes"] != samples["stream_mib"] * 1024**2:
            raise ValueError(f"{name}: stream workload was not completed")

    py, native = runtimes["python"], runtimes["rust"]
    if py["samples"] != native["samples"]:
        raise ValueError("unmatched workloads")
    # Check structure before comparing to avoid treating two absent observations as parity.
    for name, row in runtimes.items():
        contract = row.get("contract")
        if not isinstance(contract, dict) or set(contract) != CONTRACT_FIELDS:
            raise ValueError(f"{name}: missing or invalid contract observations")
    differences = _contract_differences(py["contract"], native["contract"])
    if differences:
        raise ValueError(f"unapproved contract differences: {differences}")
    for name, row in runtimes.items():
        _validate_contract(name, row["contract"], row["samples"]["wake_samples"])
    if report.get("contract_differences") != differences:
        raise ValueError("contract differences field disagrees with observations")


def exercise_validator_controls(report: dict[str, Any]) -> dict[str, str]:
    controls = [
        ("missing Python and Rust workload maps",
         lambda data: [row.pop("samples") for row in data["runtimes"].values()],
         "missing or invalid workload sample map"),
        ("different idle window",
         lambda data: data["runtimes"]["rust"]["samples"].update(idle_seconds=99.0),
         "unmatched workloads"),
        ("missing RSS metric",
         lambda data: data["runtimes"]["python"].pop("idle_rss_bytes"),
         "missing metric idle_rss_bytes"),
        ("missing wake observation",
         lambda data: data["runtimes"]["rust"]["observations"]["wake_upstream_ms"].pop(),
         "missing or invalid observations for wake_upstream_ms"),
        ("invalid request observation",
         lambda data: data["runtimes"]["python"]["observations"]["request_ms"].append(-1),
         "missing or invalid observations for request_ms"),
        ("both contract records missing",
         lambda data: [row["contract"].clear() for row in data["runtimes"].values()],
         "missing or invalid contract observations"),
        ("fabricated p95 summary",
         lambda data: [row.update(proxy_request_p95_ms=0.0) for row in data["runtimes"].values()],
         "proxy_request_p95_ms disagrees with raw observations"),
        ("unapproved wake response",
         lambda data: data["runtimes"]["rust"]["contract"].update(wake_http=500),
         "unapproved contract differences"),
    ]
    failures = {}
    for name, mutate, expected in controls:
        altered = deepcopy(report)
        mutate(altered)
        try:
            validate_comparison_report(altered)
        except ValueError as exc:
            if expected not in str(exc):
                raise AssertionError(f"{name}: expected {expected!r}, got {str(exc)!r}") from exc
            failures[name] = str(exc)
        else:
            raise AssertionError(f"{name}: validator accepted a known-bad report")
    return failures


def run_comparison(
    *,
    native_bin: Path,
    wheel_dir: Path,
    work_dir: Path,
    cli_samples: int = 5,
    startup_samples: int = 3,
    wake_samples: int = 3,
    request_samples: int = 50,
    stream_mib: int = 8,
    idle_seconds: float = 10.0,
) -> dict[str, object]:
    rows = {}
    proofs = {}
    installed = {}
    for runtime in ("python", "rust"):
        cmd, env, metrics, proof = _install(
            runtime, work_dir / f"{runtime}-home", native_bin, wheel_dir
        )
        proofs[runtime] = proof
        installed[runtime] = cmd, env
        rows[runtime] = _measure_runtime(
            name=runtime,
            cmd_prefix=cmd,
            work_dir=work_dir,
            env=env,
            install_metrics=metrics,
            cli_samples=cli_samples,
            startup_samples=startup_samples,
            wake_samples=wake_samples,
            request_samples=request_samples,
            stream_mib=stream_mib,
            idle_seconds=idle_seconds,
        )
    cleanup_controls = {}
    for runtime, (cmd, env) in installed.items():
        try:
            _measure_runtime(
                name=runtime,
                cmd_prefix=cmd,
                work_dir=work_dir / "bad-stream",
                env=env,
                install_metrics={},
                cli_samples=1,
                startup_samples=1,
                wake_samples=1,
                request_samples=1,
                stream_mib=1,
                idle_seconds=0.1,
                stream_byte=b"z",
            )
        except RuntimeError as exc:
            if "stream mismatch HTTP 200" not in str(exc):
                raise
            cleanup_controls[runtime] = {
                "result": str(exc),
                "both_ports_closed_after_failure": True,
            }
        else:
            raise RuntimeError(f"{runtime}: accepted known-bad stream")
    py_data, rs_data = rows["python"], rows["rust"]
    contract_diffs = _contract_differences(py_data["contract"], rs_data["contract"])

    report: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "tested_revision": git_revision(),
        "python_reference_sha": subprocess.check_output(
            ["git", "rev-parse", PYTHON_REF_SHA], cwd=REPO_ROOT, text=True, timeout=15
        ).strip(),
        "environment": {
            "os": platform.system(),
            "kernel": platform.release(),
            "arch": platform.machine(),
            "python_version": platform.python_version(),
        },
        "runtimes": {
            "python": py_data,
            "rust": rs_data,
        },
        "contract_differences": contract_diffs,
        "source_proofs": proofs,
        "cleanup_controls": cleanup_controls,
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run P22 matched Linux Python-vs-Rust comparison")
    parser.add_argument("--native-bin", required=True, type=Path, help="Path to native sleepi binary")
    parser.add_argument("--wheel-dir", required=True, type=Path, help="Offline Python reference wheelhouse")
    parser.add_argument("--output", required=True, type=Path, help="Output JSON report path")
    parser.add_argument("--work-dir", type=Path, default=None, help="Disposable scratch directory")
    args = parser.parse_args(argv)

    if args.work_dir is not None:
        args.work_dir.mkdir(parents=True, exist_ok=True)
        report = run_comparison(native_bin=args.native_bin.resolve(), wheel_dir=args.wheel_dir.resolve(), work_dir=args.work_dir)
    else:
        with tempfile.TemporaryDirectory(prefix="p22-cmp-") as tmp:
            report = run_comparison(native_bin=args.native_bin.resolve(), wheel_dir=args.wheel_dir.resolve(), work_dir=Path(tmp))

    try:
        validate_comparison_report(report)
        report["known_bad_controls"] = exercise_validator_controls(report)
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
