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
from sleepi.operator import operator_cancel, operator_snapshot, operator_wake

from .daemon_support import action_count, client, configured_service, daemon, eventually
from .startup_provider import Provider
from .support import CLI, write_config
from .test_operator import wait_state


def service(root, name, socket):
    entry = configured_service(root, name, "http://127.0.0.1:1")
    entry["admission"] = {
        "socket": str(socket),
        "memory_bytes": 2**30,
        "wait_seconds": 10,
        "destination": str(root),
        "expected_bytes": 1048576 + ord(name),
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
    return entry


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
            self.entries.append(service(self.root, name, self.socket))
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
            if req.get("storage", {}).get("expected_bytes") == 1048576 + ord(service)
        ]

    async def wait_release(self):
        # State becomes visible before the separate release round trip.
        async def released():
            return self.provider.holder is None

        await eventually(released, timeout=1.1)

    def check_trace(self):
        a = self.requests("A")
        b = self.requests("B")
        self.assertEqual(len(a), 2)
        self.assertEqual(a[0][1], a[1][1])
        self.assertEqual(b[-1][1], b[-2][1])
        self.assertGreaterEqual(len(b), 3)
        self.assertEqual(len({req["request_id"] for _, req, _ in b}), 1)
        for (start, _, reply), (end, _, _) in itertools.pairwise(b[:-1]):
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
        self.provider.trace.append((0, {"op": "acquire"}, {}))
        with self.assertRaises(AssertionError):
            self.assertEqual(self.provider.trace, [])
        self.provider.trace.clear()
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
            self.assertIn("slot_full", rows[1]["reason"])
            async with session.get(f"http://{self.b.listen}/") as response:
                self.assertIn("Waiting for startup capacity", await response.text())
            self.assertEqual(action_count(self.root, "B"), 0)
            (self.root / "A-ready").touch()
            await wait_state(self.a, "ready")
            await eventually(lambda: self.count("B"))
            (self.root / "B-ready").touch()
            await wait_state(self.b, "ready")
            await self.wait_release()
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

    async def test_pressure_cannot_stop_ready_service(self):
        await self.launch()
        await operator_wake(self.a, 60)
        await eventually(lambda: self.count("A"))
        (self.root / "A-ready").touch()
        await wait_state(self.a, "ready")
        await self.wait_release()
        self.provider.fault = "pressure"
        await operator_wake(self.b, 60)

        async def waiting():
            (row,) = await operator_snapshot((self.b,))
            return "memory_pressure" in row["reason"]

        await eventually(waiting)
        await operator_cancel(self.b)
        await wait_state(self.b, "failed")
        await wait_state(self.a, "ready")
        self.assertEqual(action_count(self.root, "A", "stop"), 0)
        self.assertEqual(action_count(self.root, "B"), 0)

    async def test_disabled_and_configuration(self):
        service = self.entries[0]
        for change in [
            {"memory_bytes": True},
            {"socket": "relative"},
            {"wait_seconds": 3601},
            {"destination": "relative"},
            {"expected_bytes": False},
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

    async def test_unavailable_expired_and_lost_replies(self):
        await self.launch()
        for fault in (
            "drop",
            "expired",
            "version",
            "wrong_id",
            "timeout",
            "duplicate",
            "duplicate_outer",
            "wrong_rpc",
            "short",
            "restart",
        ):
            self.provider.fault = fault
            await operator_wake(self.a, 10)
            result = await wait_state(self.a, "failed")
            self.assertTrue(result["can_wake"])
            self.assertEqual(action_count(self.root, "A"), 0)
            self.assertIsNone(self.provider.holder)
            self.assertEqual(self.provider.trace[-1][1]["op"], "release")
        self.server.close()
        await self.server.wait_closed()
        await operator_wake(self.a, 10)
        self.assertIn("unavailable", (await wait_state(self.a, "failed"))["reason"])
        self.assertEqual(action_count(self.root, "A"), 0)

    async def test_cancellation_while_acquire_in_flight(self):
        await self.launch()
        self.provider.fault = "timeout"
        await operator_wake(self.a, 10)

        async def granted():
            return self.provider.holder

        await eventually(granted)
        await operator_cancel(self.a)
        self.assertIn("cancelled", (await wait_state(self.a, "failed"))["reason"])
        self.assertIsNone(self.provider.holder)
        self.assertEqual(action_count(self.root, "A"), 0)

    async def test_start_failure_and_unexpected_state(self):
        self.entries[0]["start"]["argv"][2] += "raise SystemExit(7)\n"
        await self.launch()
        await operator_wake(self.a, 10)
        self.assertIn("status 7", (await wait_state(self.a, "failed"))["reason"])
        await self.wait_release()
        self.assertIsNone(self.provider.holder)
        (self.root / "A-pending").touch()
        await operator_wake(self.a, 10)
        self.assertIn("absence", (await wait_state(self.a, "failed"))["reason"])
        await self.wait_release()
        (self.root / "A-ready").touch()
        await operator_wake(self.a, 10)
        await wait_state(self.a, "ready")
        await self.wait_release()
        self.assertEqual(action_count(self.root, "A"), 1)
        self.assertIsNone(self.provider.holder)

    async def test_interrupted_holder_expires_without_replay(self):
        self.entries[0]["ready"]["deadline_seconds"] = 2
        await self.launch()
        await operator_wake(self.a, 10)
        await eventually(lambda: self.count("A"))
        # SIGKILL only the disposable test daemon while its readiness is pending.
        self.process.kill()
        await self.process.wait()
        self.assertIsNotNone(self.provider.holder)
        (self.root / "A-ready").touch()
        async with daemon(self.root):
            await wait_state(self.a, "ready")
            await wait_state(self.b, "asleep")
            self.assertEqual(len(self.requests("A")), 2)
            await operator_wake(self.b, 10)
            await eventually(lambda: self.count("B"), timeout=10)
            (self.root / "B-ready").touch()
            await wait_state(self.b, "ready")
            await self.wait_release()
            self.check_trace()
            self.assertGreaterEqual(
                self.requests("B")[-1][0] - self.requests("A")[0][0], 7
            )


@unittest.skipUnless(
    os.environ.get("SLEEPI_RESOURCE_COPD"), "optional isolated Resource Cop v1 pairing"
)
class PairedAdmission(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root)))
        self.socket = self.root / "runtime" / "daemon.sock"
        proc = self.root / "proc"
        (proc / "pressure").mkdir(parents=True)
        (proc / "meminfo").write_text(
            "MemTotal: 33554432 kB\nMemAvailable: 25165824 kB\n"
        )
        (proc / "vmstat").write_text("pswpin 0\npswpout 0\n")
        (proc / "pressure/io").write_text(
            "some avg10=0 avg60=0 avg300=0 total=100000\nfull avg10=0 avg60=0 avg300=0 total=0\n"
        )
        (proc / "diskstats").write_text("8 0 sda 1 0 4 0 1 0 4 0 0 200 300\n")
        child = await asyncio.create_subprocess_exec(
            os.environ["SLEEPI_RESOURCE_COPD"],
            "--socket",
            self.socket,
            "--proc-root",
            proc,
            "--incidents-dir",
            self.root / "history",
            "--disable-governor",
            env={
                **os.environ,
                "HOME": str(self.root),
                "XDG_STATE_HOME": str(self.root),
            },
            cwd=self.root,
        )

        async def cleanup():
            if child.returncode is None:
                child.terminate()
                try:
                    await asyncio.wait_for(child.wait(), 5)
                except TimeoutError:
                    child.kill()
                    await child.wait()

        self.addAsyncCleanup(cleanup)

        async def online():
            self.assertIsNone(child.returncode)
            return self.socket.exists()

        await eventually(online, timeout=5)

    async def consumer(self, name):
        directory = self.root / name
        directory.mkdir()
        entry = service(directory, name, self.socket)
        write_config(directory, [entry])
        (config,) = load_config(directory / "sleepi.json")
        process = await self.enterAsyncContext(daemon(directory))
        await wait_state(config, "asleep")
        return process, config

    async def holders(self):
        # An independent, read-only observation from the paired daemon.
        example = json.loads(
            (Path(__file__).parents[1] / "docs/startup-v1.json").read_text()
        )
        query = example["begin"] | {
            "method": "budget",
            "params": {
                "kind": "build",
                "storage": example["acquire"]["params"]["storage"],
            },
        }
        async with asyncio.timeout(2):
            reader, writer = await asyncio.open_unix_connection(self.socket)
            try:
                writer.write(json.dumps(query).encode() + b"\n")
                await writer.drain()
                budget = json.loads(await reader.readline())["result"]
                return [
                    lease["pid"]
                    for lease in budget["active_leases"]
                    if lease["slot"] == "startup"
                ]
            finally:
                writer.close()

    def verify_trace(self, trace):
        self.assertEqual(
            [row[2:] for row in trace],
            [(["A"], 1, 0), (["A"], 1, 0), (["B"], 1, 1), ([], 1, 1)],
        )
        self.assertTrue(all(a[0] <= b[0] for a, b in itertools.pairwise(trace)))

    async def cycle(self, interrupt):
        holder, a = await self.consumer("A")
        waiter, b = await self.consumer("B")
        names = {holder.pid: "A", waiter.pid: "B"}
        trace = []
        loop = asyncio.get_running_loop()
        start = loop.time()

        async def record(event):
            owners = [names[pid] for pid in await self.holders()]
            trace.append(
                (
                    round((loop.time() - start) * 1000),
                    event,
                    owners,
                    await launched("A"),
                    await launched("B"),
                )
            )

        async def launched(name):
            return action_count(self.root / name, name)

        async def waiting():
            (row,) = await operator_snapshot((b,))
            self.assertEqual(await launched("B"), 0)
            return "slot_full" in row["reason"]

        await operator_wake(a, 60)
        await eventually(lambda: launched("A"), timeout=5)
        await record("A started")
        await operator_wake(b, 60)
        await eventually(waiting, timeout=5)
        await asyncio.sleep(0.35)
        self.assertTrue(await waiting())
        await record("B waiting slot_full")
        if interrupt:
            holder.kill()
            await holder.wait()
        else:
            (self.root / "A" / "A-ready").touch()
            await wait_state(a, "ready")
        await eventually(lambda: launched("B"), timeout=6)
        await record("A interrupted, B started" if interrupt else "A ready, B started")
        (self.root / "B" / "B-ready").touch()
        await wait_state(b, "ready")

        async def free():
            return not await self.holders()

        await eventually(free)
        await record("B ready, released")
        print("ms, event, observed holders, starts A/B", trace)
        self.verify_trace(trace)
        for index, bad in [
            (1, (["A", "B"], 1, 1)),
            (2, (["B"], 1, 2)),
            (3, (["B"], 1, 1)),
        ]:
            changed = trace.copy()
            changed[index] = changed[index][:2] + bad
            with self.assertRaises(AssertionError):
                self.verify_trace(changed)
        for name in "AB":
            self.assertEqual(await launched(name), 1)
            self.assertEqual(action_count(self.root / name, name, "stop"), 0)

    async def test_ready_release(self):
        await self.cycle(False)

    async def test_interrupted_holder(self):
        await self.cycle(True)
