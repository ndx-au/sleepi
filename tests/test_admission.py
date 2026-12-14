"""Installed command and proxy tests with a private provider and no live workloads."""

import asyncio
import itertools
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sleepi.config import ConfigError, load_config
from sleepi.operator import operator_snapshot, operator_wake

from .daemon_support import action_count, client, configured_service, daemon, eventually
from .startup_provider import Provider
from .support import CLI, write_config
from .test_operator import wait_state


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root)))
        self.socket = self.root / "capacity"
        self.provider = Provider()
        self.server = await asyncio.start_unix_server(self.provider.serve, self.socket)
        await self.enterAsyncContext(self.server)
        self.entries = []
        for name in "AB":
            entry = configured_service(self.root, name, "http://127.0.0.1:1")
            entry["admission"] = {
                "socket": str(self.socket),
                "memory_bytes": 2**30,
                "wait_seconds": 10,
            }
            entry["ready"] = {
                "deadline_seconds": 15,
                "probe": {
                    "type": "command",
                    "argv": [
                        sys.executable,
                        "-c",
                        f"import os; exit(not os.path.exists('{name}-ready'))",
                    ],
                },
                "absent_probe": {
                    "argv": [
                        sys.executable,
                        "-c",
                        f"import os; exit(os.path.exists('{name}-pending'))",
                    ]
                },
            }
            self.entries.append(entry)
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

    async def count(self, service):
        return action_count(self.root, service)

    def requests(self, service):
        return [
            (t, req, reply)
            for t, req, reply in self.provider.trace
            if req.get("service") == service
        ]

    def check_trace(self):
        a = self.requests("A")
        b = self.requests("B")
        self.assertEqual(len(a), 1)
        self.assertGreaterEqual(len(b), 2)
        self.assertEqual(len({req["request_id"] for _, req, _ in b}), 1)
        for (start, _, reply), (end, _, _) in itertools.pairwise(b):
            self.assertGreaterEqual(end - start, reply["retry_ms"] / 1000 - 0.005)
        for service in "AB":
            self.assertEqual(action_count(self.root, service), 1)
            self.assertEqual(action_count(self.root, service, "stop"), 0)
        self.assertIsNone(self.provider.holder)

    async def test_wake_paths_and_controls(self):
        await self.launch()
        rows = json.loads(await self.cli("status"))
        self.assertEqual([r["state"] for r in rows], ["asleep", "asleep"])
        self.assertEqual(self.provider.trace, [])
        async with client() as session:
            async with session.post(
                f"http://{self.a.listen}/.sleepi/wake",
                data={"seconds": "60"},
                allow_redirects=False,
            ) as response:
                self.assertEqual(response.status, 303)
            await asyncio.gather(operator_wake(self.a, 61), self.cli("wake", "A"))
            await eventually(lambda: self.count("A"))
            await self.cli("wake", "B")

            async def waiting():
                return len(self.requests("B")) >= 2

            await eventually(waiting)
            rows = json.loads(await self.cli("status"))
            self.assertIn("slot busy", rows[1]["reason"])
            async with session.get(f"http://{self.b.listen}/") as response:
                self.assertIn("Waiting for startup capacity", await response.text())
            self.assertEqual(action_count(self.root, "B"), 0)
            (self.root / "A-ready").touch()
            await wait_state(self.a, "ready")
            await eventually(lambda: self.count("B"))
            (self.root / "B-ready").touch()
            await wait_state(self.b, "ready")
        self.check_trace()
        # Feed duplicate requests, early retries, duplicate starts and a
        # leaked reservation through exactly the same assertions.
        self.provider.trace.append(self.requests("A")[0])
        with self.assertRaises(AssertionError):
            self.check_trace()
        self.provider.trace.pop()
        old = self.provider.trace.copy()
        t, req, reply = self.requests("B")[0]
        self.provider.trace.insert(
            self.provider.trace.index((t, req, reply)), (t, req, reply)
        )
        with self.assertRaises(AssertionError):
            self.check_trace()
        self.provider.trace = old
        self.provider.holder = "leak"
        with self.assertRaises(AssertionError):
            self.check_trace()
        self.provider.holder = None
        (self.root / "B-start").write_text("called\ncalled\n")
        with self.assertRaises(AssertionError):
            self.check_trace()

    async def test_cancel_during_wait_and_timeout(self):
        self.entries[1]["admission"]["wait_seconds"] = 1
        await self.launch()
        await operator_wake(self.a, 10)
        await eventually(lambda: self.count("A"))
        await self.cli("cancel", "A", expected=1)
        await operator_wake(self.b, 10)
        await self.cli("cancel", "B")
        self.assertIn("cancelled", (await wait_state(self.b, "failed"))["reason"])
        self.assertIsNotNone(self.provider.holder)
        await operator_wake(self.b, 10)
        self.assertIn("timed out", (await wait_state(self.b, "failed"))["reason"])
        self.assertEqual(action_count(self.root, "B"), 0)
        (self.root / "A-ready").touch()
        await wait_state(self.a, "ready")

    async def test_disabled_and_configuration(self):
        service = self.entries[0]
        for change in [
            {"memory_bytes": True},
            {"socket": "relative"},
            {"wait_seconds": 3601},
        ]:
            with patch.dict(service["admission"], change):
                write_config(self.root, self.entries)
                with self.assertRaises(ConfigError):
                    load_config(self.config)
        service.pop("admission")
        await self.launch()
        await self.cli("wake", "A")
        await eventually(lambda: self.count("A"))
        (self.root / "A-ready").touch()
        await wait_state(self.a, "ready")
        await operator_snapshot((self.a, self.b))
        self.assertEqual(self.provider.trace, [])
