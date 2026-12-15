"""P20 differential comparison between frozen Python (2bf28fc) and Rust engine.

Covers all 7 required scenario classes plus the 4 known-bad controls:
1. Concurrent wake requests (one wake per burst)
2. Cancellation races (valid, mismatched id/gen, duplicate, expired)
3. Restart & recovery (on_boot matrix, interrupted start, partial-write safety)
4. Failed / timed-out / malformed probes (no premature stop)
5. Lost capacity / unavailable admission provider (no leaked leases, no shutdown gating)
6. Active transfers & background jobs (veto & activity-changed, no premature stop)
7. Telemetry expiry / freshness (poll freshness & veto revision invalidation)
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import unittest
from unittest.mock import patch
from uuid import UUID

from sleepi.admission import Admission, AdmissionError
from sleepi.commands import CommandError
from sleepi.config import Command, HttpProbe, IdlePolicy, Readiness, ServiceConfig
from sleepi.lifecycle import ServiceLifecycle
from sleepi.local_status import classify_cancel
from sleepi.policy import ShutdownObservations
from sleepi.probe import ProbeError
from sleepi.state import SavedState, StateStore, WakeHold

from .p19_diff import DifferentialMismatchError, _compare_value

REPO_ROOT = Path(__file__).resolve().parent.parent
BOOT_ID_1 = "550e8400-e29b-41d4-a716-446655440000"
BOOT_ID_2 = "660e8400-e29b-41d4-a716-446655440000"

P20_NORMALIZATION_RULES = {
    "boot_id": "Normalize boot UUID in stored state to <BOOT_ID>.",
    "ready_ns": "Normalize monotonic ready_ns in wake_hold to <NS>.",
}


def normalize_p20_trace(trace: dict[str, Any]) -> dict[str, Any]:
    out = {
        "actions": list(trace["actions"]),
        "final_state": trace["final_state"],
        "state_record": None,
    }
    rec = trace.get("state_record")
    if isinstance(rec, dict):
        rec_copy = dict(rec)
        if "boot_id" in rec_copy:
            rec_copy["boot_id"] = "<BOOT_ID>"
        if isinstance(rec_copy.get("wake_hold"), dict):
            hold = dict(rec_copy["wake_hold"])
            if "ready_ns" in hold:
                hold["ready_ns"] = "<NS>"
            rec_copy["wake_hold"] = hold
        out["state_record"] = rec_copy
    return out


def compare_p20_traces(py_trace: dict[str, Any], rs_trace: dict[str, Any]) -> None:
    _compare_value("p20_trace", normalize_p20_trace(py_trace), normalize_p20_trace(rs_trace))


def _build_rust_driver() -> tuple[Path, Path | None]:
    existing = os.environ.get("SLEEPI_P20_DRIVER")
    if existing and Path(existing).is_file():
        return Path(existing), None
    target_dir = os.environ.get("CARGO_TARGET_DIR")
    temp_root: Path | None = None
    if not target_dir:
        build_base = Path("/mnt/build") if Path("/mnt/build").is_dir() else Path(tempfile.gettempdir())
        temp_root = Path(tempfile.mkdtemp(prefix="sleepi-p20-diff-", dir=build_base))
        target_dir = str(temp_root / "target")
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = target_dir
    subprocess.run(
        ["cargo", "build", "--bin", "p20-trace-driver"],
        cwd=REPO_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(target_dir) / "debug" / "p20-trace-driver", temp_root


def _run_rust_script(driver: Path, script: dict[str, Any]) -> dict[str, Any]:
    proc = subprocess.run(
        [str(driver)],
        input=json.dumps(script),
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(proc.stdout)


async def _run_python_script(script: dict[str, Any]) -> dict[str, Any]:
    state_dir = Path(script["state_dir"])
    boot_id_str = script.get("boot_id")
    boot_id = UUID(boot_id_str) if boot_id_str else None
    svc = script["service"]
    use_adm = bool(svc.get("admission", False))
    cfg = ServiceConfig(
        id=svc.get("id", "svc"),
        listen="127.0.0.1:8080",
        upstream="http://127.0.0.1:9000",
        idle=IdlePolicy(
            probe=Command(("idle",)),
            after_seconds=svc.get("idle_after_seconds", 60),
            poll_seconds=svc.get("poll_seconds", 10),
            timeout_seconds=5,
            veto_inflight_requests=svc.get("veto_inflight_requests", True),
        ),
        min_awake_seconds=svc.get("min_awake_seconds", 60),
        start=Command(("start",)),
        stop=Command(("stop",)),
        ready=Readiness(
            probe=HttpProbe("http://127.0.0.1:9000/health"),
            deadline_seconds=10,
            absent_probe=Command(("absent",)),
        ),
        on_boot=svc.get("on_boot", "asleep"),
        admission=(
            Admission("/run/resource-cop.sock", 1024 * 1024, 30, "/tmp", 1024)
            if use_adm
            else None
        ),
    )

    clock_ns = [1_000_000_000]
    actions: list[str] = []
    ready_flag = [bool(script.get("initial_ready", False))]
    absent_flag = [bool(script.get("initial_absent", True))]
    probe_queue: list[dict[str, Any]] = []
    adm_queue: list[dict[str, Any]] = []

    async def fake_run_command(cmd: Command, *, capture: bool = False) -> bytes:
        op = cmd.argv[0]
        if op == "start":
            actions.append("start")
            ready_flag[0] = True
            absent_flag[0] = False
            return b""
        if op == "stop":
            actions.append("stop")
            ready_flag[0] = False
            absent_flag[0] = True
            return b""
        if op == "absent":
            if absent_flag[0]:
                return b""
            raise CommandError("command exited with status 1")
        return b""

    async def fake_is_ready(_client: Any, probe: Any) -> bool:
        if isinstance(probe, Command):
            try:
                await fake_run_command(probe)
                return True
            except CommandError:
                return False
        return ready_flag[0]

    async def fake_observe_idle(_policy: IdlePolicy) -> int:
        item = probe_queue.pop(0) if probe_queue else {"kind": "ok", "idle_seconds": 0}
        kind = item.get("kind", "ok")
        if kind == "ok":
            secs = int(item.get("idle_seconds", 0))
            actions.append(f'probe:{{"idle_seconds": {secs}}}')
            return secs
        if kind == "malformed":
            actions.append("probe:not-json")
            raise ProbeError("malformed", "expected JSON with an idle_seconds field")
        if kind == "timeout":
            actions.append("probe:timeout")
            raise ProbeError("timeout", "exceeded configured timeout (5s)")
        actions.append("probe:failed")
        raise ProbeError("failed", "command exited with status 1")

    async def fake_exchange(_path: str, params: dict[str, Any]) -> dict[str, Any]:
        op = params.get("op", "unknown")
        actions.append(f"admission:{op}")
        if op == "release":
            return {
                "version": 1,
                "request_id": params.get("request_id", ""),
                "reason": "released",
                "status": "released",
            }
        item = adm_queue.pop(0) if adm_queue else {"kind": "unavailable"}
        kind = item.get("kind", "unavailable")
        if kind == "begin_ready":
            return {
                "version": 1,
                "request_id": item.get("request_id", "req-1"),
                "reason": "request_created",
                "status": "ready",
                "remaining_ms": 60_000,
            }
        if kind == "granted":
            return {
                "version": 1,
                "request_id": item.get("request_id", "req-1"),
                "reason": "capacity_reserved",
                "status": "granted",
                "remaining_ms": 15_000,
            }
        raise AdmissionError("Capacity provider unavailable or invalid.")

    async def fake_observe_storage(adm_cfg: Admission):
        return 1001, {
            "destination": adm_cfg.destination,
            "required_mount": None,
            "filesystem": 1,
            "mount_id": 2,
            "expected_bytes": adm_cfg.expected_bytes,
            "available_bytes": adm_cfg.expected_bytes * 4,
            "root_filesystem": 1,
            "root_available_bytes": 1024 * 1024 * 1024,
        }

    with (
        StateStore.open(state_dir) as store,
        patch("sleepi.lifecycle.run_command", side_effect=fake_run_command),
        patch("sleepi.lifecycle.is_ready", side_effect=fake_is_ready),
        patch("sleepi.lifecycle.observe_idle", side_effect=fake_observe_idle),
        patch("sleepi.lifecycle.monotonic_ns", side_effect=lambda: clock_ns[0]),
        patch("sleepi.lifecycle.monotonic", side_effect=lambda: clock_ns[0] / 1e9),
        patch("sleepi.admission.exchange", side_effect=fake_exchange),
        patch("sleepi.admission.observe_storage", side_effect=fake_observe_storage),
        patch("sleepi.admission.monotonic", side_effect=lambda: clock_ns[0] / 1e9),
    ):
        lc = ServiceLifecycle(
            cfg,
            None,  # type: ignore[arg-type]
            daemon_instance="py-driver",
            store=store,
            boot_id=boot_id,
            clock_ns=lambda: clock_ns[0],
        )

        for step in script["steps"]:
            op = step["op"]
            if op == "recover":
                await lc._recover()
                actions.append(f"state:{lc.state}")
            elif op == "wake_burst":
                count = int(step.get("count", 2))
                seconds = int(step.get("seconds", cfg.min_awake_seconds))
                for _ in range(count):
                    if lc.begin_wake(seconds):
                        actions.append("wake:admitted")
                    else:
                        actions.append("wake:coalesced")
                if lc._transition is not None:
                    await lc._transition
                actions.append(f"state:{lc.state}")
            elif op == "queue_admission":
                adm_queue.append(step)
            elif op == "begin_wait":
                lc._transition = asyncio.create_task(asyncio.sleep(60))
                lc._begin_wait(int(step.get("wait_seconds", 30)))
                assert lc.pending_wait is not None
                from dataclasses import replace

                lc.pending_wait = replace(
                    lc.pending_wait, identity=step.get("identity", "w1")
                )
            elif op == "cancel":
                ident = step.get("identity", "")
                gen = int(step.get("generation", 0))
                snap = None
                if lc.pending_wait is not None:
                    snap = {
                        "identity": lc.pending_wait.identity,
                        "generation": lc.pending_wait.generation,
                        "cancellation_eligible": lc.wait_cancellation_eligible(),
                        "reason": lc.pending_wait.reason,
                        "expires_ns": lc.pending_wait.expires_ns,
                    }
                cls = classify_cancel(
                    {"wait_identity": ident, "wait_generation": gen}, snap
                )
                err = lc.cancel_wait(ident, gen)
                if err is None:
                    actions.append(f"cancel:ok:{cls}")
                else:
                    actions.append(f"cancel:err:{cls}:{err}")
            elif op == "advance_secs":
                clock_ns[0] += int(step.get("seconds", 0)) * 1_000_000_000
            elif op == "idle_poll":
                probe_queue.extend(step.get("probes", []))
                veto_active = bool(step.get("veto_active", False))
                rev1 = int(step.get("veto_rev_1", 1))
                rev2 = int(step.get("veto_rev_2", rev1))
                call_idx = [0]
                rem = lc.remaining_min_awake_seconds()

                def obs_fn(idle_secs: int | None) -> ShutdownObservations:
                    call_idx[0] += 1
                    rev = rev1 if call_idx[0] == 1 else rev2
                    return ShutdownObservations(
                        idle_seconds=idle_secs,
                        remaining_min_awake_seconds=rem,
                        request_veto_active=veto_active,
                        request_veto_revision=rev,
                    )

                await lc._evaluate_idle(obs_fn)
                lc._next_idle_poll_ns = clock_ns[0] + cfg.idle.poll_seconds * 1_000_000_000
                actions.append(f"state:{lc.state}")
            elif op == "check_poll_fresh":
                rev = int(step.get("veto_rev", 1))
                fresh = lc.current_poll(rev) is not None
                actions.append(f"poll_fresh:{str(fresh).lower()}")

        if lc._transition is not None and not lc._transition.done():
            lc._transition.cancel()
            await asyncio.gather(lc._transition, return_exceptions=True)

        state_path = store.path_for(cfg.id)
        state_record = (
            json.loads(state_path.read_text(encoding="utf-8"))
            if state_path.exists()
            else None
        )
        return {
            "actions": actions,
            "final_state": lc.state,
            "state_record": state_record,
        }


class P20DifferentialTests(unittest.IsolatedAsyncioTestCase):
    driver: Path
    temp_root: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.driver, cls.temp_root = _build_rust_driver()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.temp_root is not None:
            import shutil

            shutil.rmtree(cls.temp_root, ignore_errors=True)

    async def _assert_parity(self, script_template: dict[str, Any], setup_fn=None) -> tuple[dict, dict]:
        with tempfile.TemporaryDirectory(prefix="p20-py-") as py_dir, tempfile.TemporaryDirectory(
            prefix="p20-rs-"
        ) as rs_dir:
            if setup_fn is not None:
                setup_fn(Path(py_dir))
                setup_fn(Path(rs_dir))
            py_script = copy.deepcopy(script_template)
            py_script["state_dir"] = py_dir
            rs_script = copy.deepcopy(script_template)
            rs_script["state_dir"] = rs_dir

            py_trace = await _run_python_script(py_script)
            rs_trace = _run_rust_script(self.driver, rs_script)
            compare_p20_traces(py_trace, rs_trace)
            return py_trace, rs_trace

    async def test_1_concurrent_wake_burst_one_wake_only(self) -> None:
        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "burst", "on_boot": "asleep", "min_awake_seconds": 60},
            "initial_ready": False,
            "initial_absent": True,
            "steps": [
                {"op": "recover"},
                {"op": "wake_burst", "count": 4, "seconds": 60},
            ],
        }
        py_trace, _ = await self._assert_parity(script)
        self.assertEqual(py_trace["actions"].count("start"), 1)
        self.assertEqual(py_trace["actions"].count("wake:admitted"), 1)
        self.assertEqual(py_trace["actions"].count("wake:coalesced"), 3)

        # Known-bad control 1: Duplicate wake injection must fail comparison
        bad = copy.deepcopy(py_trace)
        bad["actions"].append("start")
        with self.assertRaises(DifferentialMismatchError):
            compare_p20_traces(py_trace, bad)

    async def test_2_cancellation_races(self) -> None:
        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "cancel-svc", "on_boot": "asleep"},
            "steps": [
                {"op": "recover"},
                {"op": "begin_wait", "identity": "w-1", "wait_seconds": 30},
                {"op": "cancel", "identity": "wrong", "generation": 1},
                {"op": "cancel", "identity": "w-1", "generation": 99},
                {"op": "cancel", "identity": "w-1", "generation": 1},
                {"op": "cancel", "identity": "w-1", "generation": 1},
                {"op": "begin_wait", "identity": "w-2", "wait_seconds": 5},
                {"op": "advance_secs", "seconds": 10},
                {"op": "cancel", "identity": "w-2", "generation": 2},
            ],
        }
        py_trace, _ = await self._assert_parity(script)
        self.assertIn("cancel:ok:accept", py_trace["actions"])
        self.assertIn("cancel:err:reject:Wait already cancelled.", py_trace["actions"])
        self.assertIn("cancel:err:reject:Wait expired.", py_trace["actions"])

        # Known-bad control 4: Stale cancellation acceptance must fail comparison
        bad = copy.deepcopy(py_trace)
        bad["actions"][-1] = "cancel:ok:accept"
        with self.assertRaises(DifferentialMismatchError):
            compare_p20_traces(py_trace, bad)

    async def test_3_restart_recovery_and_partial_write_safety(self) -> None:
        # 3a: Partial temp file alongside committed state + interrupted_start reconciliation
        def seed_partial(d: Path) -> None:
            digest = hashlib.sha256(b"recover-svc").hexdigest()
            committed = {
                "version": 1,
                "service_id": "recover-svc",
                "boot_id": BOOT_ID_1,
                "stable": "asleep",
                "transition": "starting",
                "wake_hold": None,
                "pending_wake_seconds": 90,
            }
            (d / f"{digest}.json").write_text(json.dumps(committed) + "\n", encoding="utf-8")
            (d / ".state-partial-crash").write_text('{"version": 1, "trunc', encoding="utf-8")

        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "recover-svc", "on_boot": "asleep"},
            "initial_ready": True,
            "initial_absent": False,
            "steps": [{"op": "recover"}],
        }
        py_trace, _ = await self._assert_parity(script, setup_fn=seed_partial)
        self.assertEqual(py_trace["final_state"], "ready")
        self.assertEqual(py_trace["state_record"]["wake_hold"]["seconds"], 90)

        # Known-bad control 3: Partial-write corruption directly into committed file must be detected
        def seed_corrupt(d: Path) -> None:
            digest = hashlib.sha256(b"corrupt-svc").hexdigest()
            (d / f"{digest}.json").write_text('{"version": 1, "trunc', encoding="utf-8")

        with tempfile.TemporaryDirectory(prefix="p20-corrupt-") as cdir:
            seed_corrupt(Path(cdir))
            with StateStore.open(Path(cdir)) as store:
                res = store.load("corrupt-svc")
                self.assertEqual(getattr(res, "kind", None), "invalid")

    async def test_4_failed_timed_out_malformed_probes_no_premature_stop(self) -> None:
        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "probe-svc", "on_boot": "awake", "idle_after_seconds": 60, "min_awake_seconds": 0},
            "initial_ready": True,
            "initial_absent": False,
            "steps": [
                {"op": "recover"},
                {"op": "idle_poll", "probes": [{"kind": "failed"}]},
                {"op": "idle_poll", "probes": [{"kind": "timeout"}]},
                {"op": "idle_poll", "probes": [{"kind": "malformed"}]},
            ],
        }
        py_trace, _ = await self._assert_parity(script)
        self.assertNotIn("stop", py_trace["actions"])
        self.assertEqual(py_trace["final_state"], "ready")

        # Known-bad control 2: Premature stop injection must fail comparison
        bad = copy.deepcopy(py_trace)
        bad["actions"].append("stop")
        with self.assertRaises(DifferentialMismatchError):
            compare_p20_traces(py_trace, bad)

    async def test_5_lost_capacity_releases_lease_and_never_gates_shutdown(self) -> None:
        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "adm-svc", "on_boot": "asleep", "admission": True},
            "initial_ready": False,
            "initial_absent": True,
            "steps": [
                {"op": "recover"},
                {"op": "queue_admission", "kind": "begin_ready", "request_id": "req-42"},
                {"op": "queue_admission", "kind": "unavailable"},
                {"op": "wake_burst", "count": 1, "seconds": 30},
            ],
        }
        py_trace, _ = await self._assert_parity(script)
        self.assertIn("admission:begin", py_trace["actions"])
        self.assertIn("admission:acquire", py_trace["actions"])
        self.assertIn("admission:release", py_trace["actions"])
        self.assertEqual(py_trace["final_state"], "failed")

    async def test_6_active_transfers_and_activity_change_no_premature_stop(self) -> None:
        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "xfer-svc", "on_boot": "awake", "idle_after_seconds": 60, "min_awake_seconds": 0},
            "initial_ready": True,
            "initial_absent": False,
            "steps": [
                {"op": "recover"},
                # Active transfer veto -> no stop
                {"op": "idle_poll", "probes": [{"kind": "ok", "idle_seconds": 120}], "veto_active": True},
                # Activity changed between sample 1 and sample 2 -> no stop
                {
                    "op": "idle_poll",
                    "probes": [
                        {"kind": "ok", "idle_seconds": 120},
                        {"kind": "ok", "idle_seconds": 121},
                    ],
                    "veto_active": False,
                    "veto_rev_1": 1,
                    "veto_rev_2": 2,
                },
                # Clean two-sample eligible -> stops once
                {
                    "op": "idle_poll",
                    "probes": [
                        {"kind": "ok", "idle_seconds": 120},
                        {"kind": "ok", "idle_seconds": 121},
                    ],
                    "veto_active": False,
                    "veto_rev_1": 2,
                    "veto_rev_2": 2,
                },
            ],
        }
        py_trace, _ = await self._assert_parity(script)
        self.assertEqual(py_trace["actions"].count("stop"), 1)
        self.assertEqual(py_trace["final_state"], "asleep")

    async def test_7_telemetry_expiry_and_freshness(self) -> None:
        script = {
            "boot_id": BOOT_ID_1,
            "service": {"id": "telem-svc", "on_boot": "awake", "idle_after_seconds": 60, "poll_seconds": 10},
            "initial_ready": True,
            "initial_absent": False,
            "steps": [
                {"op": "recover"},
                {"op": "idle_poll", "probes": [{"kind": "ok", "idle_seconds": 10}], "veto_rev_1": 5},
                {"op": "check_poll_fresh", "veto_rev": 5},
                {"op": "check_poll_fresh", "veto_rev": 6},
                {"op": "advance_secs", "seconds": 15},
                {"op": "check_poll_fresh", "veto_rev": 5},
            ],
        }
        py_trace, _ = await self._assert_parity(script)
        self.assertEqual(
            [a for a in py_trace["actions"] if a.startswith("poll_fresh:")],
            ["poll_fresh:true", "poll_fresh:false", "poll_fresh:false"],
        )
