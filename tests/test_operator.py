import asyncio
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from sleepi.config import load_config
from sleepi.operator import _path, operator_snapshot, operator_wake
from sleepi.status import _fingerprint, private_listener

from .daemon_support import daemon, eventually
from .sleep_support import idle, sleep_fixture
from .test_duration_cli import wake_events
from .wake_support import wake_fixture


async def wait_state(service, state):
    async def observed():
        (row,) = await operator_snapshot((service,))
        return row if row["state"] == state else None

    return await eventually(observed)


class Operator(unittest.IsolatedAsyncioTestCase):
    async def test_admission_and_failed_start_retry(self):
        async with wake_fixture() as f:
            a, b = load_config(f.root / "sleepi.json")
            rows = await operator_snapshot((a, b))
            self.assertEqual([row["state"] for row in rows], ["asleep", "ready"])
            self.assertIn("absent", rows[0]["reason"])
            self.assertEqual(rows[0]["remaining_min_awake_seconds"], 0)
            self.assertIsNone(rows[0]["decision"])
            for seconds in (True, -1, 1.5, "1"):
                with self.assertRaises(ValueError):
                    await operator_wake(a, seconds)
            for other in (replace(a, id="unknown"), replace(a, min_awake_seconds=100)):
                with self.assertRaises(ValueError):
                    await operator_wake(other, 10)
            self.assertEqual(f.counts(), [0, 0, 0, 0])
            await asyncio.gather(operator_wake(a, 41), operator_wake(a, 41))
            await f.wait_starts(1)
            row = await wait_state(a, "starting")
            self.assertIn("Explicit wake", row["reason"])
            self.assertIsNone(row["remaining_min_awake_seconds"])
            self.assertEqual((await f.read_b())[0], 201)
            f.release_start(7)
            failed = await wait_state(a, "failed")
            self.assertTrue(failed["can_wake"])
            self.assertIn("status 7", failed["reason"])
            (f.root / "start-release").unlink()
            await operator_wake(a, 12)
            await f.wait_starts(2)
            await operator_wake(a, 99)
            await f.start_app("ready")
            f.release_start()
            ready = await wait_state(a, "ready")
            self.assertEqual(ready["remaining_min_awake_seconds"], 12)
            event = wake_events(f)[-1]
            self.assertEqual(int(event["deadline_ns"]) - event["ready_ns"], 12 * 10**9)
            expected = [2, 0, 0, 0]
            self.assertEqual(f.counts(), expected)
            for logfile in ("A-start", "B-start"):
                path = f.root / logfile
                original = path.read_bytes() if path.exists() else None
                with path.open("a") as stream:
                    stream.write("injected\n")
                with self.assertRaises(AssertionError):
                    self.assertEqual(f.counts(), expected)
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    async def test_status_has_no_application_or_state_side_effects_and_rejects_replay(
        self,
    ):
        async with wake_fixture() as f:
            services = load_config(f.root / "sleepi.json")
            a, _ = services
            await operator_wake(a, 60)
            await f.start_app("ready")
            f.release_start()
            await wait_state(a, "ready")

            def observations():
                saved = f.root / "sleepi.json.state"
                return (
                    list(f.app_requests),
                    f.counts(),
                    [
                        (p.name, p.read_bytes(), p.stat().st_mtime_ns)
                        for p in sorted(saved.glob("*.json"))
                    ],
                )

            baseline = observations()
            self.assertTrue(baseline[2])
            for _ in range(5):
                row, _ = await operator_snapshot(services)
                self.assertEqual(observations(), baseline)
            await f.read_a()
            with self.assertRaises(AssertionError):
                self.assertEqual(observations(), baseline)

            f.process.terminate()
            await f.process.wait()
            self.assertTrue(
                all(
                    r["state"] == "unreachable"
                    for r in await operator_snapshot(services)
                )
            )
            with self.assertRaises(OSError):
                await operator_wake(a, 5)

            def replay(reader, writer):
                writer.write(
                    json.dumps(
                        {"nonce": "old", "config": _fingerprint(a), "row": row}
                    ).encode()
                    + b"\n"
                )
                writer.close()

            async with private_listener(_path(a), replay, a.id):
                (stale,) = await operator_snapshot((a,))
                self.assertEqual(stale["state"], "unreachable")
                self.assertFalse(stale["can_wake"])
            async with daemon(f.root):
                fresh = await wait_state(a, "ready")
                self.assertNotEqual(row["daemon_instance"], fresh["daemon_instance"])
                self.assertIsNone(fresh["decision"])
                self.assertIn("Recovery", fresh["reason"])

    async def test_idle_stop_preserves_trigger_without_exposing_an_expired_decision(
        self,
    ):
        async with sleep_fixture(threshold=4) as f:
            (a,) = load_config(f.root / "sleepi.json")
            with patch.dict(os.environ, XDG_RUNTIME_DIR=str(f.root)):
                (await f.next_poll()).set_result(idle(2))
                await f.decision(1)
                (row,) = await operator_snapshot((a,))
                self.assertEqual(row["decision"], "defer")
                self.assertIn("threshold", row["reason"])
                (await f.next_poll()).set_result(idle(9))
                row = await wait_state(a, "stopping")
                self.assertIn("Idle for 9 seconds", row["reason"])
                self.assertIsNone(row["decision"])
                f.release_stop(1, "success")
                row = await wait_state(a, "asleep")
                self.assertIn("threshold 4", row["reason"])
                self.assertIsNone(row["decision"])
                self.assertEqual(row["remaining_min_awake_seconds"], 0)
