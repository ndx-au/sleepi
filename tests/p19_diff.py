"""P19 deterministic black-box differential trace harness and baseline capture."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout, web

from .daemon_support import eventually, listen_address, serve
from .p15_baseline import git_revision, sample_process
from .support import CLI, fixture_args

FROZEN_PYTHON_SHA = "2bf28fc48f71b5cfa0965cb054026de6e953d613"
STREAM_BYTES = bytes((i % 251 for i in range(131072)))
STREAM_SHA256 = hashlib.sha256(STREAM_BYTES).hexdigest()

# Explicit normalization contract: only these documented nondeterministic
# fields may be normalized before strict equality comparison.
NORMALIZATION_RULES = {
    "temp_root": "Replace disposable temp directory path with <ROOT>.",
    "ephemeral_port": "Replace ephemeral loopback ports in URLs/listen strings with <PORT>.",
    "boot_id": "Replace host boot UUID in saved state with <BOOT_ID>.",
    "daemon_instance": "Replace per-launch daemon UUID with <DAEMON_INSTANCE>.",
    "timestamps_ns": "Replace monotonic nanosecond fields (ready_ns, observed_ns, decision_expires_ns) with <NS>.",
}


class DifferentialMismatchError(AssertionError):
    """Raised when two normalized differential traces diverge."""


@dataclass(frozen=True)
class TraceConfig:
    service_id: str = "diffsvc"
    idle_after_seconds: int = 60
    min_awake_seconds: int = 60
    stream_size_bytes: int = len(STREAM_BYTES)


def _normalize_text(text: str, root: str, ports: list[int]) -> str:
    out = text.replace(root, "<ROOT>")
    for port in ports:
        out = out.replace(f":{port}", ":<PORT>")
    return out


def normalize_trace(trace: dict[str, Any]) -> dict[str, Any]:
    """Normalize only documented nondeterministic fields in a captured trace."""
    meta = trace["meta"]
    root = meta["root"]
    ports = list(meta["ports"])

    cli_steps = []
    for step in trace["cli_steps"]:
        cli_steps.append(
            {
                "name": step["name"],
                "exit_code": step["exit_code"],
                "stdout": _normalize_text(step["stdout"], root, ports),
                "stderr": _normalize_text(step["stderr"], root, ports),
            }
        )

    state_record = dict(trace["state_record"])
    if "boot_id" in state_record:
        state_record["boot_id"] = "<BOOT_ID>"
    if isinstance(state_record.get("wake_hold"), dict):
        hold = dict(state_record["wake_hold"])
        if "ready_ns" in hold:
            hold["ready_ns"] = "<NS>"
        state_record["wake_hold"] = hold

    return {
        "schema": trace["schema"],
        "cli_steps": cli_steps,
        "http_steps": list(trace["http_steps"]),
        "stream": dict(trace["stream"]),
        "lifecycle_actions": list(trace["lifecycle_actions"]),
        "state_record": state_record,
    }


def compare_traces(trace_a: dict[str, Any], trace_b: dict[str, Any]) -> None:
    """Strictly compare two normalized traces, raising DifferentialMismatchError on diff."""
    norm_a = normalize_trace(trace_a)
    norm_b = normalize_trace(trace_b)
    _compare_value("trace", norm_a, norm_b)


def _compare_value(path: str, a: Any, b: Any) -> None:
    if type(a) is not type(b):
        raise DifferentialMismatchError(
            f"Type mismatch at {path}: {type(a).__name__} != {type(b).__name__} ({a!r} vs {b!r})"
        )
    if isinstance(a, dict):
        if a.keys() != b.keys():
            raise DifferentialMismatchError(
                f"Key mismatch at {path}: {sorted(a.keys())} != {sorted(b.keys())}"
            )
        for key in sorted(a.keys()):
            _compare_value(f"{path}.{key}", a[key], b[key])
        return
    if isinstance(a, list):
        if len(a) != len(b):
            raise DifferentialMismatchError(
                f"Length mismatch at {path}: {len(a)} != {len(b)} ({a!r} vs {b!r})"
            )
        for idx, (item_a, item_b) in enumerate(zip(a, b, strict=True)):
            _compare_value(f"{path}[{idx}]", item_a, item_b)
        return
    if a != b:
        raise DifferentialMismatchError(
            f"Value mismatch at {path}: {a!r} != {b!r}"
        )


async def _run_cli(args: list[str], *, cwd: Path, env: dict[str, str], executable: str = CLI) -> dict[str, Any]:
    proc = await asyncio.create_subprocess_exec(
        executable,
        *fixture_args(args),
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=10)
    return {
        "exit_code": proc.returncode,
        "stdout": stdout_b.decode("utf-8", errors="replace"),
        "stderr": stderr_b.decode("utf-8", errors="replace"),
    }


def _port_from_addr(addr: str) -> int:
    return int(addr.rsplit(":", 1)[1])


async def run_differential_trace(
    *,
    executable: str = CLI,
    config: TraceConfig = TraceConfig(),
) -> dict[str, Any]:
    """Execute the deterministic black-box trace against one disposable instance."""
    with TemporaryDirectory(prefix="sleepi-p19-diff-") as folder:
        root = Path(folder).resolve()
        runtime_dir = root / "run"
        runtime_dir.mkdir(mode=0o700)
        state_dir = root / "state"
        actions_log = root / "actions.log"

        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = str(runtime_dir)
        env["HOME"] = str(root)

        upstream_ready = False

        async def upstream_handler(request: web.Request) -> web.StreamResponse:
            if request.path == "/health":
                if upstream_ready:
                    return web.Response(status=200, text="ok")
                return web.Response(status=503, text="sleeping")
            if request.path == "/stream":
                resp = web.StreamResponse(status=200, reason="OK")
                resp.content_type = "application/octet-stream"
                await resp.prepare(request)
                for offset in range(0, len(STREAM_BYTES), 16384):
                    await resp.write(STREAM_BYTES[offset : offset + 16384])
                await resp.write_eof()
                return resp
            return web.Response(status=200, text="upstream-hello")

        async with serve(upstream_handler) as upstream_url:
            front_listen = listen_address()
            front_port = _port_from_addr(front_listen)
            upstream_port = _port_from_addr(upstream_url)

            start_script = root / "start.py"
            start_script.write_text(
                f"from pathlib import Path\n"
                f"with Path({str(actions_log)!r}).open('a', encoding='utf-8') as f:\n"
                f"    f.write('start\\n')\n",
                encoding="utf-8",
            )
            stop_script = root / "stop.py"
            stop_script.write_text(
                f"from pathlib import Path\n"
                f"with Path({str(actions_log)!r}).open('a', encoding='utf-8') as f:\n"
                f"    f.write('stop\\n')\n",
                encoding="utf-8",
            )
            idle_script = root / "idle.py"
            idle_script.write_text('print(\'{"idle_seconds": 0}\')\n', encoding="utf-8")
            absent_flag = root / "upstream_ready"
            absent_script = root / "absent.py"
            absent_script.write_text(
                f"from pathlib import Path\n"
                f"import sys\n"
                f"sys.exit(1 if Path({str(absent_flag)!r}).exists() else 0)\n",
                encoding="utf-8",
            )

            cfg_path = root / "config.json"
            cfg_doc = {
                "services": [
                    {
                        "id": config.service_id,
                        "listen": front_listen,
                        "upstream": upstream_url,
                        "idle": {
                            "probe": {"type": "command", "argv": [sys.executable, str(idle_script)]},
                            "after_seconds": config.idle_after_seconds,
                            "poll_seconds": 1,
                            "timeout_seconds": 5,
                            "veto_inflight_requests": True,
                        },
                        "wake": {"min_awake_seconds": config.min_awake_seconds},
                        "start": {"argv": [sys.executable, str(start_script)]},
                        "stop": {"argv": [sys.executable, str(stop_script)]},
                        "ready": {
                            "probe": {"type": "http", "url": f"{upstream_url}/health"},
                            "absent_probe": {"argv": [sys.executable, str(absent_script)]},
                            "deadline_seconds": 5,
                        },
                        "on_boot": "asleep",
                    }
                ]
            }
            cfg_path.write_text(json.dumps(cfg_doc), encoding="utf-8")

            # 1-3: CLI checks
            missing_cli = await _run_cli(
                ["--config", str(root / "missing.json"), "--check"],
                cwd=root,
                env=env,
                executable=executable,
            )
            bad_flag_cli = await _run_cli(
                ["--bogus-p19-flag"],
                cwd=root,
                env=env,
                executable=executable,
            )
            check_cli = await _run_cli(
                ["--config", str(cfg_path), "--check"],
                cwd=root,
                env=env,
                executable=executable,
            )

            cli_steps = [
                {"name": "missing_config", **missing_cli},
                {
                    "name": "invalid_flag",
                    "exit_code": bad_flag_cli["exit_code"],
                    "stdout": bad_flag_cli["stdout"],
                    # Normalize only usage/program name line endings if needed; keep error text
                    "stderr": bad_flag_cli["stderr"],
                },
                {"name": "offline_check", **check_cli},
            ]

            # 4: Start daemon & measure cold startup to asleep placeholder
            daemon_log = root / "daemon.log"
            t_daemon_start = time.monotonic_ns()
            with daemon_log.open("wb") as log_f:
                proc = await asyncio.create_subprocess_exec(
                    executable,
                    *fixture_args(["--config", str(cfg_path), "--state-dir", str(state_dir)]),
                    cwd=root,
                    env=env,
                    stdout=log_f,
                    stderr=log_f,
                )
            try:
                async with ClientSession(
                    auto_decompress=False, timeout=ClientTimeout(total=5)
                ) as session:
                    front_base = f"http://{front_listen}"

                    async def front_asleep():
                        try:
                            async with session.get(f"{front_base}/hello") as resp:
                                body = await resp.text()
                                if resp.status == 503 and 'data-state="asleep"' in body:
                                    return resp.status, body
                        except (OSError, ClientError):
                            return None
                        return None

                    passive_status, passive_body = await eventually(front_asleep, timeout=5)
                    cold_startup_ms = (time.monotonic_ns() - t_daemon_start) / 1_000_000.0

                    # Verify passive visit did not wake
                    actions_after_passive = (
                        actions_log.read_text(encoding="utf-8").splitlines()
                        if actions_log.exists()
                        else []
                    )

                    # 5: Manual wake + duplicate wake guard
                    t_wake_start = time.monotonic_ns()
                    async with session.post(
                        f"{front_base}/.sleepi/wake",
                        data={"seconds": str(config.min_awake_seconds), "return_to": "/hello"},
                        allow_redirects=False,
                    ) as wake_resp:
                        wake_status = wake_resp.status
                        wake_location = wake_resp.headers.get("Location")

                    # Second concurrent wake must not trigger a duplicate start
                    async with session.post(
                        f"{front_base}/.sleepi/wake",
                        data={"seconds": str(config.min_awake_seconds), "return_to": "/hello"},
                        allow_redirects=False,
                    ) as dup_wake_resp:
                        dup_wake_status = dup_wake_resp.status

                    # Mark upstream ready once start hook has fired
                    async def start_called():
                        if actions_log.exists() and "start" in actions_log.read_text(encoding="utf-8"):
                            return True
                        return False

                    await eventually(start_called, timeout=5)
                    absent_flag.write_text("1", encoding="utf-8")
                    upstream_ready = True

                    async def front_ready():
                        async with session.get(f"{front_base}/hello") as resp:
                            body = await resp.text()
                            if resp.status == 200 and body == "upstream-hello":
                                return resp.status, body
                        return None

                    ready_status, ready_body = await eventually(front_ready, timeout=5)
                    wake_to_ready_ms = (time.monotonic_ns() - t_wake_start) / 1_000_000.0

                    # 6: Streaming body fidelity + warm request latency
                    t_warm_start = time.monotonic_ns()
                    async with session.get(f"{front_base}/stream") as stream_resp:
                        stream_status = stream_resp.status
                        stream_data = await stream_resp.read()
                    warm_request_ms = (time.monotonic_ns() - t_warm_start) / 1_000_000.0

                    # 7: Brief settle to confirm no premature stop
                    await asyncio.sleep(0.15)
                    proc_sample = sample_process(proc.pid) if sys.platform == "linux" else {}
            finally:
                if proc.returncode is None:
                    proc.send_signal(signal.SIGTERM)
                    await asyncio.wait_for(proc.wait(), timeout=5)

            actions = (
                actions_log.read_text(encoding="utf-8").splitlines()
                if actions_log.exists()
                else []
            )
            state_digest = hashlib.sha256(config.service_id.encode("utf-8")).hexdigest()
            state_file = state_dir / f"{state_digest}.json"
            state_record = json.loads(state_file.read_text(encoding="utf-8"))

            return {
                "schema": "p19-diff-trace-v1",
                "meta": {
                    "root": str(root),
                    "ports": [front_port, upstream_port],
                    "executable": str(executable),
                    "reference_sha": FROZEN_PYTHON_SHA,
                },
                "cli_steps": cli_steps,
                "http_steps": [
                    {
                        "name": "passive_visit",
                        "status": passive_status,
                        "has_asleep_marker": 'data-state="asleep"' in passive_body,
                        "actions_snapshot": actions_after_passive,
                    },
                    {
                        "name": "manual_wake",
                        "status": wake_status,
                        "location": wake_location,
                    },
                    {
                        "name": "duplicate_wake",
                        "status": dup_wake_status,
                    },
                    {
                        "name": "ready_visit",
                        "status": ready_status,
                        "body": ready_body,
                    },
                ],
                "stream": {
                    "status": stream_status,
                    "byte_length": len(stream_data),
                    "sha256": hashlib.sha256(stream_data).hexdigest(),
                },
                "lifecycle_actions": actions,
                "state_record": state_record,
                "metrics": {
                    "cold_startup_ms": round(cold_startup_ms, 3),
                    "wake_to_ready_ms": round(wake_to_ready_ms, 3),
                    "warm_request_ms": round(warm_request_ms, 3),
                    "daemon_rss_bytes": proc_sample.get("rss_bytes"),
                    "daemon_own_cpu_ticks": proc_sample.get("own_cpu_ticks"),
                },
            }


async def run_double_replay_and_baseline() -> dict[str, Any]:
    """Run two disposable Python replays, verify zero diff, and capture cold/warm baselines."""
    run_1 = await run_differential_trace()
    run_2 = await run_differential_trace()
    compare_traces(run_1, run_2)

    return {
        "schema": "p19-baseline-v1",
        "provenance": {
            "frozen_python_sha": FROZEN_PYTHON_SHA,
            "repo_head_sha": git_revision(),
            "python_version": platform.python_version(),
            "os_platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "workload": {
                "service_id": "diffsvc",
                "stream_bytes": len(STREAM_BYTES),
                "stream_sha256": STREAM_SHA256,
                "min_awake_seconds": 60,
            },
        },
        "normalization_rules": NORMALIZATION_RULES,
        "double_replay_equal": True,
        "cold_baseline": {
            "cold_startup_ms": run_1["metrics"]["cold_startup_ms"],
            "wake_to_ready_ms": run_1["metrics"]["wake_to_ready_ms"],
            "daemon_rss_bytes": run_1["metrics"]["daemon_rss_bytes"],
        },
        "warm_baseline": {
            "warm_request_ms": run_2["metrics"]["warm_request_ms"],
            "stream_byte_length": run_2["stream"]["byte_length"],
            "stream_sha256": run_2["stream"]["sha256"],
            "daemon_rss_bytes": run_2["metrics"]["daemon_rss_bytes"],
        },
        "_sample_trace": run_1,
    }
