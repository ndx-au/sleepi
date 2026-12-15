"""P14 mesh aggregate export, opt-in share, and peer isolation."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sleepi.config import load_config, load_mesh_share
from sleepi.mesh_share import (
    apply_peer_frame,
    mesh_share_enabled,
    mesh_summary_path,
    read_mesh_summary,
    reject_control,
)
from sleepi.mesh_summary import (
    MESH_SUMMARY_VERSION,
    NDU_PROTOCOL_PIN,
    MeshSummaryError,
    STALE_AFTER_MS,
    consumer_counts,
    export_document,
    freshness,
    provider_from_rows,
    redact_provider,
)
from sleepi.operator import operator_wake

from .daemon_support import action_count, daemon, eventually
from .sleep_support import sleep_fixture
from .startup_provider import Provider
from .support import CLI, write_config
from .test_admission import service
from .test_operator import wait_state
from .test_veto_cli import FIRST, LAST, HeldTransfer, observed
from .wake_support import wake_fixture

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "mesh" / "summary-v1"


def _listening_tcp_ports() -> set[int]:
    ports: set[int] = set()
    try:
        with open("/proc/net/tcp", encoding="utf-8") as stream:
            lines = stream.readlines()[1:]
        with open("/proc/net/tcp6", encoding="utf-8") as stream:
            lines += stream.readlines()[1:]
    except OSError:
        return ports
    for line in lines:
        parts = line.split()
        if len(parts) < 4 or parts[3] != "0A":
            continue
        local = parts[1]
        port_hex = local.rsplit(":", 1)[-1]
        ports.add(int(port_hex, 16))
    return ports


class MeshSummaryUnit(unittest.TestCase):
    def test_pin_and_provider_shape_match_ndu_fixture(self):
        self.assertEqual(NDU_PROTOCOL_PIN, "09d0941")
        pinned = json.loads((FIXTURES / "pinned-ndu-summary.json").read_text())
        self.assertEqual(pinned["version"], MESH_SUMMARY_VERSION)
        sleepi = pinned["providers"]["sleepi"]
        self.assertEqual(set(sleepi), {"age_ms", "awake", "asleep"})
        self.assertEqual(redact_provider(sleepi), sleepi)

    def test_mixed_counts_and_privacy_fail_closed(self):
        rows = [
            {"state": "ready", "observed_ns": 1_000_000_000},
            {"state": "asleep", "observed_ns": 1_000_000_000},
            {"state": "starting", "observed_ns": 1_000_000_000},
        ]
        provider = provider_from_rows(rows, now_ns=1_100_000_000)
        self.assertEqual(provider, {"age_ms": 100, "awake": 2, "asleep": 1})
        document = export_document(rows, now_ns=1_100_000_000)
        self.assertEqual(consumer_counts(document), ("live", 2, 1))

        with self.assertRaises(MeshSummaryError):
            redact_provider(
                {"age_ms": 1, "awake": 1, "asleep": 0, "id": "named", "url": "http://x"}
            )
        forbidden = json.loads((FIXTURES / "privacy-forbidden.json").read_text())
        with self.assertRaises(MeshSummaryError):
            redact_provider(forbidden["providers"]["sleepi"])

    def test_missing_and_stale_stay_unknown(self):
        self.assertIsNone(
            provider_from_rows(
                [{"state": "ready", "observed_ns": 1}, {"state": "unreachable"}]
            )
        )
        absent = json.loads((FIXTURES / "absent-provider.json").read_text())
        self.assertEqual(consumer_counts(absent), ("unknown", None, None))
        stale = json.loads((FIXTURES / "stale-provider.json").read_text())
        state, awake, asleep = consumer_counts(stale)
        self.assertEqual(state, "stale")
        self.assertIsNone(awake)
        self.assertIsNone(asleep)
        self.assertGreater(
            stale["providers"]["sleepi"]["age_ms"], STALE_AFTER_MS
        )
        self.assertEqual(freshness(None), "unknown")
        # Known-bad: coercing absence to zeros must fail the unknown gate.
        with self.assertRaises(AssertionError):
            self.assertEqual(consumer_counts(absent), ("live", 0, 0))


class MeshSummaryCli(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root)))
        self.socket = self.root / "capacity"
        self.provider = Provider()
        self.server = await asyncio.start_unix_server(self.provider.serve, self.socket)
        await self.enterAsyncContext(self.server)
        self.entries = [service(self.root, name, self.socket) for name in "AB"]
        self.config = self.root / "sleepi.json"

    async def launch(self, *, mesh_share: bool = False):
        document = {"services": self.entries}
        if mesh_share:
            document["mesh"] = {"share": True}
        self.config.write_text(json.dumps(document), encoding="utf-8")
        self.a, self.b = load_config(self.config)
        self.assertEqual(load_mesh_share(self.config), mesh_share)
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
        self.assertEqual(proc.returncode, expected, err.decode())
        return out

    async def test_summary_matches_states_and_stays_passive(self):
        await self.launch()
        before_starts = (
            action_count(self.root, "A"),
            action_count(self.root, "B"),
        )
        before_stops = (
            action_count(self.root, "A", "stop"),
            action_count(self.root, "B", "stop"),
        )
        document = json.loads(await self.cli("summary"))
        self.assertEqual(document["version"], 1)
        self.assertEqual(
            set(document["providers"]["sleepi"]), {"age_ms", "awake", "asleep"}
        )
        self.assertEqual(document["providers"]["sleepi"]["awake"], 0)
        self.assertEqual(document["providers"]["sleepi"]["asleep"], 2)
        self.assertEqual(consumer_counts(document), ("live", 0, 2))

        await operator_wake(self.a, 60)

        async def a_ready():
            return action_count(self.root, "A") > before_starts[0]

        await eventually(a_ready)
        mixed = json.loads(await self.cli("summary"))
        self.assertEqual(mixed["providers"]["sleepi"]["awake"], 1)
        self.assertEqual(mixed["providers"]["sleepi"]["asleep"], 1)
        self.assertEqual(
            (action_count(self.root, "A"), action_count(self.root, "B")),
            (action_count(self.root, "A"), before_starts[1]),
        )
        self.assertEqual(
            (
                action_count(self.root, "A", "stop"),
                action_count(self.root, "B", "stop"),
            ),
            before_stops,
        )
        # Known-bad control: embedding a name in an export fails privacy.
        with self.assertRaises(MeshSummaryError):
            redact_provider(
                {
                    **mixed["providers"]["sleepi"],
                    "id": self.a.id,
                    "listen": self.a.listen,
                }
            )

    async def test_default_config_opens_no_mesh_listener(self):
        await self.launch(mesh_share=False)
        self.assertFalse(mesh_share_enabled(json.loads(self.config.read_text())))
        path = mesh_summary_path()
        self.assertIsNotNone(path)
        self.assertFalse(path.exists())
        self.assertIsNone(await read_mesh_summary())
        before_ports = _listening_tcp_ports()
        await self.cli("summary")
        self.assertEqual(_listening_tcp_ports(), before_ports)
        # Known-bad: a default run that created the mesh socket must fail.
        with self.assertRaises(AssertionError):
            self.assertTrue(path.exists())

    async def test_opt_in_share_and_withdraw(self):
        await self.launch(mesh_share=True)
        path = mesh_summary_path()

        async def published():
            return path if path is not None and path.exists() else None

        await eventually(published)
        document = await read_mesh_summary()
        self.assertIsNotNone(document)
        self.assertEqual(consumer_counts(document), ("live", 0, 2))

        # Admission and service wake remain operable with mesh sharing enabled.
        before_a = action_count(self.root, "A")
        await operator_wake(self.a, 60)

        async def a_woke():
            return action_count(self.root, "A") > before_a

        await eventually(a_woke)
        updated = await read_mesh_summary()
        self.assertEqual(consumer_counts(updated), ("live", 1, 1))

        self.process.send_signal(__import__("signal").SIGTERM)
        await asyncio.wait_for(self.process.wait(), 5)

        async def withdrawn():
            return path if not path.exists() else None

        await eventually(withdrawn)
        self.assertIsNone(await read_mesh_summary())

    async def test_control_rejected_on_mesh_surface(self):
        await self.launch(mesh_share=True)
        path = mesh_summary_path()
        async def published():
            return path if path is not None and path.exists() else None

        await eventually(published)
        before = (action_count(self.root, "A"), action_count(self.root, "B"))
        for payload in (
            {"op": "wake", "seconds": 30},
            {"op": "cancel"},
            {"op": "sleep"},
            {"wake": True},
        ):
            self.assertIsNotNone(reject_control(payload))
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write((json.dumps(payload) + "\n").encode())
            await writer.drain()
            response = json.loads(await reader.readline())
            writer.close()
            self.assertFalse(response.get("ok"))
            self.assertIn("error", response)
        self.assertEqual(
            (action_count(self.root, "A"), action_count(self.root, "B")), before
        )
        # Known-bad: treating a wake peer frame as authorized must fail.
        with self.assertRaises(AssertionError):
            self.assertIsNone(reject_control({"op": "wake"}))


class MeshPeerIsolation(unittest.IsolatedAsyncioTestCase):
    async def test_failed_peer_during_transfer(self):
        transfer = HeldTransfer("upload")
        async with sleep_fixture(handler=transfer.upstream) as fixture:

            async def upload():
                async with fixture.session.post(
                    fixture.origin + "/fixture/upload", data=transfer.send()
                ) as response:
                    return response.status, await response.read()

            task = asyncio.create_task(upload())
            try:
                await observed(transfer.first)
                before = fixture.counts()
                document = export_document(
                    [
                        {"state": "ready", "observed_ns": 1},
                        {"state": "asleep", "observed_ns": 1},
                    ]
                )
                peers = (
                    {"status": "failed", "op": "wake", "seconds": 1},
                    {"status": "stalled"},
                    {"status": "malformed", "providers": {"sleepi": {"age_ms": 1}}},
                    {"op": "sleep"},
                    {"providers": {"sleepi": {"age_ms": 1, "awake": "bad"}}},
                )
                for peer in peers:
                    self.assertIs(apply_peer_frame(document, peer), document)
                    self.assertEqual(fixture.counts(), before)
                    self.assertFalse(transfer.uploaded.is_set())

                transfer.release.set()
                await observed(transfer.uploaded)
                transfer.respond.set()
                self.assertEqual(await task, (201, FIRST + LAST))
                self.assertEqual(fixture.counts(), before)
                # Peer B remains untouched across the injection cases.
                self.assertEqual(action_count(fixture.root, "B"), 0)
                self.assertEqual(action_count(fixture.root, "B", "stop"), 0)
                # Known-bad: a peer frame that authorizes wake must fail reject_control.
                with self.assertRaises(AssertionError):
                    self.assertIsNone(reject_control({"op": "wake"}))
            finally:
                transfer.release.set()
                transfer.respond.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_failed_peer_during_cold_start(self):
        async with wake_fixture() as fixture:
            before = fixture.counts()
            document = {"version": 1, "providers": {"sleepi": {"age_ms": 1, "awake": 0, "asleep": 2}}}
            await fixture.start_app("accept")
            status, location, _ = await fixture.submit(seconds=12)
            self.assertEqual(status, 303)
            self.assertEqual(location, "/photos/album?filter=recent")
            start_pid = await fixture.wait_starts(1)
            # Inject failed peers while start is held.
            for peer in (
                {"status": "failed", "op": "cancel"},
                {"op": "sleep"},
                {"status": "malformed"},
            ):
                self.assertIs(apply_peer_frame(document, peer), document)
                self.assertEqual(fixture.counts()[0], before[0] + 1)
                self.assertEqual(action_count(fixture.root, "B"), 0)
                self.assertTrue((fixture.root / "start-pid").read_text())
                self.assertEqual(int((fixture.root / "start-pid").read_text()), start_pid)

            fixture.release_start(0)
            (fixture.root / "ready-release").write_text("1")
            await fixture.wait_state("<h1>A application</h1>")
            self.assertEqual(fixture.counts()[0], before[0] + 1)
            self.assertEqual(action_count(fixture.root, "B"), 0)
            self.assertEqual(action_count(fixture.root, "B", "stop"), 0)
            # Known-bad: peer-induced duplicate start would fail this check.
            with self.assertRaises(AssertionError):
                self.assertEqual(fixture.counts()[0], before[0] + 2)


class MeshConfig(unittest.TestCase):
    def test_mesh_share_defaults_false(self):
        self.assertFalse(mesh_share_enabled({"services": []}))
        self.assertFalse(mesh_share_enabled({"mesh": {"share": False}}))
        self.assertTrue(mesh_share_enabled({"mesh": {"share": True}}))
        self.assertFalse(mesh_share_enabled({"mesh": {"share": "yes"}}))


if __name__ == "__main__":
    unittest.main()
