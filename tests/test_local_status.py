"""P13 local status schema and cancellation revalidation."""

import asyncio
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sleepi.config import load_config
from sleepi.local_status import (
    LOCAL_STATUS_SCHEMA,
    classify_cancel,
    classify_status,
    pending_wait_eligible,
)
from sleepi.operator import (
    _path,
    operator_cancel,
    operator_snapshot,
    operator_wake,
)
from sleepi.status import _fingerprint, private_listener

from .daemon_support import action_count, daemon, eventually
from .startup_provider import Provider
from .support import CLI, write_config
from .test_admission import service
from .test_operator import wait_state
from .wake_support import wake_fixture


class LocalStatusSchema(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root)))
        self.socket = self.root / "capacity"
        self.provider = Provider()
        self.server = await asyncio.start_unix_server(self.provider.serve, self.socket)
        await self.enterAsyncContext(self.server)
        self.entries = [service(self.root, name, self.socket) for name in "AB"]
        self.config = self.root / "sleepi.json"

    async def launch(self):
        write_config(self.root, self.entries)
        self.a, self.b = load_config(self.config)
        self.process = await self.enterAsyncContext(daemon(self.root))
        await wait_state(self.a, "asleep")
        await wait_state(self.b, "asleep")

    async def cli(self, *args, expected=0):
        proc = await asyncio.create_subprocess_exec(
            CLI,
            "--config",
            self.config,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), 4)
        self.assertEqual(proc.returncode, expected, err)
        return out

    async def test_versioned_status_exposes_wait_and_stays_passive(self):
        await self.launch()
        asleep = json.loads(await self.cli("status"))
        self.assertEqual([row["schema"] for row in asleep], [LOCAL_STATUS_SCHEMA] * 2)
        self.assertEqual([row["pending_wait"] for row in asleep], [None, None])
        self.assertEqual([classify_status(row) for row in asleep], ["accept", "accept"])
        self.assertEqual(self.provider.trace, [])

        await operator_wake(self.a, 60)

        async def a_started():
            return action_count(self.root, "A")

        await eventually(a_started)
        await operator_wake(self.b, 60)

        async def waiting():
            (row,) = await operator_snapshot((self.b,))
            wait = row.get("pending_wait")
            return (
                wait
                if isinstance(wait, dict) and "slot_full" in wait["reason"]
                else None
            )

        wait = await eventually(waiting)
        self.assertEqual(wait["cancellation_eligible"], True)
        self.assertIsInstance(wait["identity"], str)
        self.assertGreaterEqual(wait["generation"], 1)
        rows = json.loads(await self.cli("status"))
        self.assertEqual(rows[1]["pending_wait"]["identity"], wait["identity"])
        self.assertEqual(rows[1]["pending_wait"]["generation"], wait["generation"])
        self.assertIsNone(rows[0]["pending_wait"])
        self.assertEqual(action_count(self.root, "B"), 0)
        self.assertEqual(action_count(self.root, "B", "stop"), 0)

        starts = action_count(self.root, "A")
        begins = sum(1 for _, req, _ in self.provider.trace if req.get("op") == "begin")
        for _ in range(5):
            again = json.loads(await self.cli("status"))
            self.assertEqual(again[1]["pending_wait"]["identity"], wait["identity"])
            self.assertEqual(again[1]["pending_wait"]["generation"], wait["generation"])
            self.assertEqual(action_count(self.root, "A"), starts)
            self.assertEqual(action_count(self.root, "B"), 0)
            self.assertEqual(action_count(self.root, "A", "stop"), 0)
            self.assertEqual(action_count(self.root, "B", "stop"), 0)
            # Status must not open a new capacity ticket.
            self.assertEqual(
                sum(1 for _, req, _ in self.provider.trace if req.get("op") == "begin"),
                begins,
            )
        # Known-bad control: a status-side-effect that starts B fails the same check.
        (self.root / "B-start").write_text("called\n")
        with self.assertRaises(AssertionError):
            self.assertEqual(action_count(self.root, "B"), 0)

    async def test_unsupported_schema_and_unreachable_are_distinct(self):
        async with wake_fixture() as f:
            services = load_config(f.root / "sleepi.json")
            a = services[0]
            live = (await operator_snapshot((a,)))[0]
            self.assertEqual(live["schema"], LOCAL_STATUS_SCHEMA)
            self.assertEqual(classify_status(live), "accept")
            self.assertIsNone(live["pending_wait"])

            f.process.terminate()
            await f.process.wait()
            unreachable = (await operator_snapshot((a,)))[0]
            self.assertEqual(unreachable["state"], "unreachable")
            self.assertEqual(unreachable["freshness"], "unknown")
            self.assertEqual(classify_status(unreachable), "unknown")

            async def handle(reader, writer):
                request = json.loads(await reader.readline())
                row = {
                    "schema": 99,
                    "id": a.id,
                    "state": "asleep",
                    "reason": "stale schema",
                    "lifecycle_reason": "stale schema",
                    "decision_reason": None,
                    "remaining_min_awake_seconds": 0,
                    "min_awake_seconds": a.min_awake_seconds,
                    "can_wake": True,
                    "daemon_instance": "forged",
                    "observed_ns": 1,
                    "freshness": "live",
                    "decision": None,
                    "decision_expires_ns": None,
                    "pending_wait": None,
                }
                writer.write(
                    json.dumps(
                        {
                            "nonce": request["nonce"],
                            "config": _fingerprint(a),
                            "row": row,
                        }
                    ).encode()
                    + b"\n"
                )
                await writer.drain()
                writer.close()

            async with private_listener(_path(a), handle, a.id):
                unsupported = (await operator_snapshot((a,)))[0]
                self.assertEqual(unsupported["state"], "unsupported")
                self.assertEqual(unsupported["freshness"], "unsupported")
                self.assertEqual(unsupported["schema"], 99)
                self.assertEqual(classify_status(unsupported), "unknown")
                self.assertNotEqual(unsupported["state"], unreachable["state"])

    async def test_cancel_revalidates_identity_generation_and_duplicates(self):
        await self.launch()
        await operator_wake(self.a, 60)

        async def a_started():
            return action_count(self.root, "A")

        await eventually(a_started)
        await operator_wake(self.b, 60)

        async def waiting():
            (row,) = await operator_snapshot((self.b,))
            wait = row.get("pending_wait")
            return (
                wait
                if isinstance(wait, dict) and wait.get("cancellation_eligible") is True
                else None
            )

        first = await eventually(waiting)
        with self.assertRaises(ValueError) as mismatched:
            await operator_cancel(
                self.b,
                wait_identity="not-" + first["identity"],
                wait_generation=first["generation"],
            )
        self.assertIn("identity", str(mismatched.exception).lower())
        with self.assertRaises(ValueError) as stale_gen:
            await operator_cancel(
                self.b,
                wait_identity=first["identity"],
                wait_generation=first["generation"] + 5,
            )
        self.assertIn("generation", str(stale_gen.exception).lower())
        self.assertEqual(
            classify_cancel(
                {
                    "wait_identity": first["identity"],
                    "wait_generation": first["generation"],
                },
                first,
            ),
            "accept",
        )
        await operator_cancel(
            self.b,
            wait_identity=first["identity"],
            wait_generation=first["generation"],
        )
        failed = await wait_state(self.b, "failed")
        self.assertIn("cancelled", failed["reason"])
        self.assertIsNone(failed["pending_wait"])
        self.assertEqual(action_count(self.root, "B"), 0)
        with self.assertRaises(ValueError) as duplicate:
            await operator_cancel(
                self.b,
                wait_identity=first["identity"],
                wait_generation=first["generation"],
            )
        self.assertIn("cancelled", str(duplicate.exception).lower())

        # A newer wait must not be cleared by the stale snapshot.
        await operator_wake(self.b, 60)
        second = await eventually(waiting)
        self.assertNotEqual(second["identity"], first["identity"])
        self.assertGreater(second["generation"], first["generation"])
        with self.assertRaises(ValueError) as stale:
            await operator_cancel(
                self.b,
                wait_identity=first["identity"],
                wait_generation=first["generation"],
            )
        self.assertTrue(
            "identity" in str(stale.exception).lower()
            or "generation" in str(stale.exception).lower()
            or "pending" in str(stale.exception).lower()
        )
        (row,) = await operator_snapshot((self.b,))
        self.assertEqual(row["pending_wait"]["identity"], second["identity"])
        self.assertTrue(pending_wait_eligible(row["pending_wait"]))
        await operator_cancel(self.b)
        await wait_state(self.b, "failed")
        self.assertEqual(action_count(self.root, "B"), 0)
        (self.root / "A-ready").touch()
        await wait_state(self.a, "ready")

    async def test_cancel_rejects_after_start_and_expiry(self):
        self.entries[1]["admission"]["wait_seconds"] = 1
        await self.launch()
        await operator_wake(self.a, 60)

        async def a_started():
            return action_count(self.root, "A")

        await eventually(a_started)
        # A has started: cancel must not stop it.
        await self.cli("cancel", "A", expected=1)
        self.assertEqual(action_count(self.root, "A"), 1)
        self.assertEqual(action_count(self.root, "A", "stop"), 0)

        await operator_wake(self.b, 60)

        async def captured():
            (row,) = await operator_snapshot((self.b,))
            wait = row.get("pending_wait")
            return wait if isinstance(wait, dict) else None

        wait = await eventually(captured)
        await wait_state(self.b, "failed")
        with self.assertRaises(ValueError) as expired:
            await operator_cancel(
                self.b,
                wait_identity=wait["identity"],
                wait_generation=wait["generation"],
            )
        message = str(expired.exception).lower()
        self.assertTrue(
            "expired" in message or "pending" in message or "eligible" in message
        )
        self.assertEqual(action_count(self.root, "B"), 0)
        (self.root / "A-ready").touch()
        await wait_state(self.a, "ready")
        self.assertEqual(action_count(self.root, "A", "stop"), 0)


class LocalStatusExamples(unittest.TestCase):
    def test_fixture_vectors_match_consumer_rules(self):
        root = (
            Path(__file__).resolve().parents[1] / "docs" / "ops-man" / "local-status-v1"
        )
        self.assertTrue(root.is_dir(), root)
        for path in sorted(root.glob("*.json")):
            if path.name == "manifest.json":
                continue
            payload = json.loads(path.read_text())
            expected = payload["expected_consumer"]
            if "status" in payload:
                self.assertEqual(
                    classify_status(payload["status"]), expected, path.name
                )
                wait = payload["status"].get("pending_wait")
                if payload.get("forbid_missing_eligible_as_true"):
                    self.assertFalse(pending_wait_eligible(wait))
            if "cancel" in payload:
                self.assertEqual(
                    classify_cancel(payload["cancel"], payload.get("current_wait")),
                    expected,
                    path.name,
                )
