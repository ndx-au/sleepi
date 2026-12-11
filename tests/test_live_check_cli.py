import asyncio
import json
import os
import unittest
from contextlib import asynccontextmanager
from time import monotonic_ns
from unittest.mock import patch

from aiohttp import web

from sleepi.config import load_config
from sleepi.status import status_path

from .sleep_support import APP, idle, sleep_fixture
from .support import CLI, fixture_args, write_config
from .test_veto_cli import FIRST, LAST, HeldTransfer


def socket_path(fixture):
    config = load_config(fixture.root / "sleepi.json")
    service = next(service for service in config if service.id == fixture.service_id)
    with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(fixture.root)}):
        return status_path(service)


async def check(fixture, *args):
    process = await asyncio.create_subprocess_exec(
        CLI,
        "--check",
        *fixture_args(args),
        cwd=fixture.root,
        env=fixture.env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await asyncio.wait_for(process.communicate(), 4)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return (
        process.returncode,
        error.decode(),
        [json.loads(line) for line in output.splitlines()],
    )


async def read_wire(path):
    reader, writer = await asyncio.open_unix_connection(path)
    try:
        return json.loads(await asyncio.wait_for(reader.readline(), 1))
    finally:
        writer.close()
        await writer.wait_closed()


@asynccontextmanager
async def replace_status(path, payload=None, *, partial=False, wait=False):
    original = path.with_suffix(".hidden")
    path.rename(original)
    clients = []
    server = None

    def connected(_reader, writer):
        clients.append(writer)
        if not wait:
            data = json.dumps(payload).encode() if payload is not None else b""
            writer.write(data + (b"" if partial else b"\n"))
            writer.close()

    try:
        if payload is None and not wait:
            yield
        else:
            server = await asyncio.start_unix_server(connected, path)
            yield
    finally:
        if server is not None:
            server.close()
        for writer in clients:
            writer.close()
            await writer.wait_closed()
        if server is not None:
            await server.wait_closed()
        original.replace(path)


@unittest.skipUnless(os.name == "posix", "live status uses Unix sockets")
class LiveCheckCLI(unittest.IsolatedAsyncioTestCase):
    def assert_matches(self, report, decision):
        self.assertEqual(report["observation_source"], "live")
        self.assertEqual(report["id"], decision["service"])
        for field in (
            "daemon_instance",
            "poll",
            "ready_generation",
            "evaluated_ns",
            "idle_seconds",
            "remaining_min_awake_seconds",
            "idle_after_seconds",
            "veto_inflight_requests",
            "decision",
            "decision_reasons",
            "probe_error",
        ):
            self.assertEqual(report[field], decision[field], field)
        veto = (
            decision["request_veto_active"]
            if decision["veto_inflight_requests"]
            else "not_applicable"
        )
        self.assertEqual(report["request_veto_active"], veto)

    def assert_offline(self, report, *, idle_seconds=1800, decision="conditional"):
        self.assertEqual(report["observation_source"], "offline")
        self.assertEqual(report["remaining_min_awake_seconds"], "unknown")
        self.assertEqual(report["request_veto_active"], "unknown")
        self.assertEqual(report["idle_seconds"], idle_seconds)
        self.assertEqual(report["decision"], decision)
        self.assertNotIn("poll", report)

    async def test_later_service_refreshes_after_held_earlier_fallback(self):
        for expire in (False, True):
            with self.subTest(expire=expire):
                transfer = HeldTransfer("response")
                async with sleep_fixture(
                    peer=True, peer_handler=transfer.upstream, peer_poll_seconds=2
                ) as a:
                    b = a.peer
                    state = a.root / "sleepi.state.json"
                    state.write_bytes(b"seeded\n")
                    async with b.session.get(b.origin + "/fixture/body") as response:
                        try:
                            self.assertEqual(
                                await response.content.readexactly(len(FIRST)), FIRST
                            )
                            held_a = await a.next_poll()
                            (await b.next_poll()).set_result(idle(1800))
                            self.assertTrue(
                                (await b.decision(1))["request_veto_active"]
                            )
                            expires = (await read_wire(socket_path(b)))["expires_ns"]
                            checking = asyncio.create_task(check(a))
                            try:
                                fallback_a = await a.next_poll(timeout=1)
                                self.assertFalse(held_a.done())
                                self.assertLess(monotonic_ns(), expires)
                                transfer.release.set()
                                self.assertEqual(await response.read(), LAST)
                                if expire:
                                    held_b = await b.next_poll()
                                    self.assertGreaterEqual(monotonic_ns(), expires)
                                    self.assertFalse(held_b.done())
                                async with asyncio.timeout(1):
                                    while True:
                                        (
                                            reader,
                                            writer,
                                        ) = await asyncio.open_unix_connection(
                                            socket_path(b)
                                        )
                                        try:
                                            if not await reader.read():
                                                break
                                        finally:
                                            writer.close()
                                            await writer.wait_closed()
                                        await asyncio.sleep(0.01)
                                before = b.poll_calls
                                b.idle_override = lambda: idle(1800)
                                fallback_a.set_result(idle(1800))
                                code, diagnostics, reports = await checking
                                self.assertEqual((code, diagnostics), (0, ""))
                                if not expire:
                                    self.assertLess(monotonic_ns(), expires)
                                self.assertEqual(
                                    [report["id"] for report in reports], ["A", "B"]
                                )
                                for report in reports:
                                    self.assert_offline(report)
                                self.assertEqual(b.poll_calls, before + 1)
                                self.assertEqual(
                                    (a.counts(), b.counts()), ((0, 0), (0, 0))
                                )
                                self.assertEqual(state.read_bytes(), b"seeded\n")
                            finally:
                                checking.cancel()
                                await asyncio.gather(checking, return_exceptions=True)
                        finally:
                            transfer.release.set()

    async def test_live_check_matches_daemon_during_a_real_transfer(self):
        transfer = HeldTransfer("response")
        async with sleep_fixture(
            handler=transfer.upstream,
            peer=True,
            peer_veto=False,
            poll_seconds=2,
            peer_poll_seconds=2,
        ) as fixture:
            peer = fixture.peer
            state = fixture.root / "sleepi.state.json"
            state.write_bytes(b'{"A":"ready"}\n')
            try:
                async with fixture.session.get(
                    fixture.origin + "/fixture/stream"
                ) as response:
                    self.assertEqual(
                        await response.content.readexactly(len(FIRST)), FIRST
                    )
                    (await fixture.next_poll()).set_result(idle(1800))
                    (await peer.next_poll()).set_result(idle(0))
                    first, second = await fixture.decision(1), await peer.decision(1)
                    self.assertEqual(
                        first["decision_reasons"],
                        ["An in-flight HTTP request vetoes shutdown."],
                    )
                    fixture.idle_override = lambda: idle(0)
                    peer.idle_override = lambda: idle(1877)
                    code, stderr, reports = await check(fixture)
                    self.assertEqual((code, stderr), (0, ""))
                    self.assertEqual([report["id"] for report in reports], ["A", "B"])
                    self.assert_matches(reports[0], first)
                    self.assert_matches(reports[1], second)
                    self.assertEqual(
                        first["daemon_instance"], second["daemon_instance"]
                    )
                    self.assertEqual((fixture.poll_calls, peer.poll_calls), (1, 1))
                    self.assertEqual(state.read_bytes(), b'{"A":"ready"}\n')
                    self.assertEqual(
                        (fixture.counts(), peer.counts()), ((0, 0), (0, 0))
                    )
                    transfer.release.set()
                    self.assertEqual(await response.read(), LAST)
            finally:
                transfer.release.set()

    async def test_edited_wake_deadline_and_next_poll_retire_snapshots(self):
        async with sleep_fixture(initially_ready=False, poll_seconds=2) as fixture:
            await fixture.submit(seconds=90)
            await fixture.wait_view(APP)
            fixture.advance(10)
            (await fixture.next_poll()).set_result(idle(1800))
            first = await fixture.decision(1)
            code, _, [report] = await check(fixture)
            self.assertEqual(code, 0)
            self.assert_matches(report, first)
            self.assertEqual(
                (report["min_awake_seconds"], report["remaining_min_awake_seconds"]),
                (41, 80),
            )
            self.assertEqual(fixture.poll_calls, 1)

            fixture.advance(90)
            fixture.idle_override = lambda: idle(1800)
            code, _, [report] = await check(fixture)
            fixture.idle_override = None
            self.assertEqual(code, 0)
            self.assert_offline(report)
            self.assertEqual(fixture.poll_calls, 2)

            (await fixture.next_poll()).set_result(idle(0))
            latest = await fixture.decision(2)
            code, _, [report] = await check(fixture)
            self.assertEqual(code, 0)
            self.assert_matches(report, latest)
            held = await fixture.next_poll()
            fixture.idle_override = lambda: idle(1800)
            code, _, [report] = await check(fixture)
            self.assertEqual(code, 0)
            self.assert_offline(report)
            self.assertFalse(held.done())
            self.assertEqual(fixture.poll_calls, 5)
            self.assertEqual(fixture.counts(), (1, 0))

    async def test_veto_edges_and_a_replacement_ready_session_retire_snapshots(self):
        transfer = HeldTransfer("response")
        async with sleep_fixture(handler=transfer.upstream, poll_seconds=3) as fixture:
            (await fixture.next_poll(timeout=5)).set_result(idle(0))
            first = await fixture.decision(1)
            _, _, [report] = await check(fixture)
            self.assert_matches(report, first)
            try:
                async with fixture.session.get(
                    fixture.origin + "/fixture/body"
                ) as response:
                    self.assertEqual(
                        await response.content.readexactly(len(FIRST)), FIRST
                    )
                    transfer.release.set()
                    self.assertEqual(await response.read(), LAST)
                # The veto returned to zero. The earlier decision is still retired.
                fixture.idle_override = lambda: idle(1800)
                _, _, [report] = await check(fixture)
                fixture.idle_override = None
                self.assert_offline(report)
                self.assertEqual(fixture.poll_calls, 2)

                (await fixture.next_poll(timeout=5)).set_result(idle(0))
                second = await fixture.decision(2)
                _, _, [report] = await check(fixture)
                self.assert_matches(report, second)
                await fixture.stop_upstream()
                await fixture.wait_view('data-state="asleep"')
                await fixture.start_upstream()
                await fixture.submit(seconds=0)
                await fixture.wait_view(APP)
                fixture.idle_override = lambda: idle(1800)
                _, _, [report] = await check(fixture)
                self.assert_offline(report)
                self.assertEqual(fixture.poll_calls, 4)
            finally:
                transfer.release.set()

    async def test_unavailable_status_falls_back_per_service(self):
        async with sleep_fixture(
            peer=True, peer_veto=False, poll_seconds=6, peer_poll_seconds=6
        ) as fixture:
            peer = fixture.peer
            (await fixture.next_poll(timeout=8)).set_result(idle(0))
            (await peer.next_poll(timeout=8)).set_result(idle(0))
            await fixture.decision(1)
            b = await peer.decision(1)
            path = socket_path(fixture)
            payload = await read_wire(path)
            config_path = fixture.root / "sleepi.json"
            configs = json.loads(config_path.read_text())["services"]
            configs[0]["ready"]["deadline_seconds"] += 1
            write_config(fixture.root, configs, "alternate.json")
            fixture.idle_override = lambda: idle(1800)
            for fault in (
                "config",
                "absent",
                "expired",
                "partial",
                "missing",
                "wrong-service",
                "held",
            ):
                with self.subTest(fault=fault):
                    before = fixture.poll_calls
                    if fault == "config":
                        code, stderr, reports = await check(
                            fixture, "--config", "alternate.json"
                        )
                    else:
                        variant = json.loads(json.dumps(payload))
                        if fault == "expired":
                            variant["expires_ns"] = 1
                        if fault == "missing":
                            del variant["report"]["request_veto_active"]
                        if fault == "wrong-service":
                            variant["report"]["service"] = "B"
                        async with replace_status(
                            path,
                            variant if fault != "absent" else None,
                            partial=fault == "partial",
                            wait=fault == "held",
                        ):
                            code, stderr, reports = await check(fixture)
                            self.assertEqual(await fixture.read(), (200, APP))
                            self.assertEqual(await peer.read(), (201, "B application"))
                    self.assertEqual((code, stderr), (0, ""))
                    self.assertEqual([report["id"] for report in reports], ["A", "B"])
                    self.assert_offline(reports[0])
                    self.assert_matches(reports[1], b)
                    self.assertEqual(fixture.poll_calls, before + 1)
                    self.assertEqual(peer.poll_calls, 1)
            self.assertEqual((fixture.counts(), peer.counts()), ((0, 0), (0, 0)))
            self.assertFalse((fixture.root / "sleepi.state.json").exists())

    async def test_live_probe_failure_is_not_retried_and_offline_failure_still_fails(
        self,
    ):
        async with sleep_fixture(
            peer=True, poll_seconds=3, peer_poll_seconds=3
        ) as fixture:
            peer = fixture.peer
            state = fixture.root / "sleepi.state.json"
            state.write_bytes(b"seed\n")
            (await fixture.next_poll(timeout=5)).set_result(
                web.Response(text="invalid")
            )
            (await peer.next_poll(timeout=5)).set_result(idle(0))
            failed, b = await fixture.decision(1), await peer.decision(1)
            fixture.idle_override = lambda: idle(0)
            code, stderr, [first, other] = await check(fixture)
            self.assertEqual(code, 1)
            self.assertIn("service 'A': probe malformed", stderr)
            self.assert_matches(first, failed)
            self.assert_matches(other, b)
            self.assertEqual((fixture.poll_calls, peer.poll_calls), (1, 1))

            fixture.idle_override = lambda: web.Response(status=502)
            async with replace_status(socket_path(fixture)):
                code, stderr, [first, other] = await check(fixture)
                self.assertEqual(code, 1)
                self.assertIn("service 'A': probe failed: HTTP status 502", stderr)
                self.assert_offline(first, idle_seconds=None, decision="defer")
                self.assert_matches(other, b)
                self.assertEqual((fixture.poll_calls, peer.poll_calls), (2, 1))
                self.assertEqual(await fixture.read(), (200, APP))
                self.assertEqual(await peer.read(), (201, "B application"))
            self.assertEqual(state.read_bytes(), b"seed\n")
            self.assertEqual((fixture.counts(), peer.counts()), ((0, 0), (0, 0)))
