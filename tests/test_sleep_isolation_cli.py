import asyncio
import unittest

from .sleep_support import APP, idle, sleep_fixture
from .wake_support import ORIGINAL

PEER_REQUEST_SECONDS = 0.8


class SleepIsolationCLI(unittest.IsolatedAsyncioTestCase):
    async def assert_peer_response(self, peer):
        async with asyncio.timeout(PEER_REQUEST_SECONDS):
            self.assertEqual(await peer.read(), (201, "B application"))

    async def peer_reports_busy(self, peer, number):
        (await peer.next_poll()).set_result(idle(0))
        report = await peer.decision(number)
        self.assertEqual(report["service"], "B")
        self.assertEqual(report["idle_seconds"], 0)
        self.assertEqual(report["remaining_min_awake_seconds"], 0)
        self.assertIsNone(report["probe_error"])
        self.assertEqual(report["decision_reasons"], ["Service is active now."])
        self.assertEqual(peer.counts(), (0, 0))

    async def test_peer_responds_and_polls_during_http_and_command_probe_timeouts(self):
        for command_probe in (False, True):
            for peer_first in (False, True):
                with self.subTest(command_probe=command_probe, peer_first=peer_first):
                    async with sleep_fixture(
                        peer=True,
                        peer_first=peer_first,
                        command_probe=command_probe,
                        timeout=4,
                    ) as fixture:
                        peer = fixture.peer
                        if command_probe:
                            await fixture.wait_for_pid("A-probe-pid")
                        else:
                            await fixture.next_poll()
                        self.assertEqual(fixture.decisions(), [])
                        await self.assert_peer_response(peer)
                        await self.peer_reports_busy(peer, 1)
                        await self.peer_reports_busy(peer, 2)
                        self.assertEqual(fixture.decisions(), [])

                        failed = await fixture.decision(1, timeout=5)
                        self.assertEqual(failed["service"], "A")
                        self.assertEqual(failed["decision"], "defer")
                        self.assertEqual(failed["probe_error"]["kind"], "timeout")
                        self.assertEqual(fixture.counts(), (0, 0))
                        await self.assert_peer_response(peer)
                        await self.peer_reports_busy(peer, 3)
                        if command_probe:
                            (fixture.root / "A-probe-release").write_text(
                                '{"idle_seconds": 5}'
                            )
                        else:
                            (await fixture.next_poll()).set_result(idle(5))
                        recovered = await fixture.decision(2)
                        self.assertEqual(recovered["service"], "A")
                        self.assertEqual(recovered["idle_seconds"], 5)
                        self.assertIsNone(recovered["probe_error"])
                        self.assertEqual(fixture.counts(), (0, 0))
                        self.assertEqual(peer.counts(), (0, 0))

    async def test_peer_stays_ready_during_held_stop_failure_and_retry(self):
        for peer_first in (False, True):
            with self.subTest(peer_first=peer_first):
                async with sleep_fixture(peer=True, peer_first=peer_first) as fixture:
                    peer = fixture.peer
                    (await fixture.next_poll()).set_result(idle(1800))
                    await fixture.wait_for_pid("A-stop-1-pid")
                    await fixture.wait_view('data-state="stopping"')
                    await self.assert_peer_response(peer)
                    await self.peer_reports_busy(peer, 1)
                    await self.peer_reports_busy(peer, 2)
                    self.assertIn('data-state="stopping"', (await fixture.read())[1])
                    self.assertEqual(fixture.counts(), (0, 1))

                    fixture.release_stop(1, "fail-ready")
                    await fixture.wait_view(APP)
                    self.assertIn("Service 'A': Stop command failed", fixture.logs())
                    self.assertNotIn("Service 'B': Stop command failed", fixture.logs())
                    await self.assert_peer_response(peer)
                    await self.peer_reports_busy(peer, 3)
                    (await fixture.next_poll()).set_result(idle(1800))
                    await fixture.wait_for_pid("A-stop-2-pid")
                    await self.assert_peer_response(peer)
                    fixture.release_stop(2, "success")
                    await fixture.wait_view('data-state="asleep"')
                    await self.assert_peer_response(peer)
                    self.assertEqual(fixture.counts(), (0, 2))
                    self.assertEqual(peer.counts(), (0, 0))

    async def test_peer_sleeps_and_wakes_before_other_stop_is_released(self):
        for peer_first in (False, True):
            with self.subTest(peer_first=peer_first):
                async with sleep_fixture(peer=True, peer_first=peer_first) as fixture:
                    peer = fixture.peer
                    (await fixture.next_poll()).set_result(idle(1800))
                    await fixture.wait_for_pid("A-stop-1-pid")
                    await fixture.wait_view('data-state="stopping"')
                    await self.assert_peer_response(peer)
                    await self.peer_reports_busy(peer, 1)
                    (await peer.next_poll()).set_result(idle(1800))
                    await peer.wait_for_pid("B-stop-1-pid")
                    self.assertEqual((await peer.decision(2))["decision"], "eligible")
                    await peer.wait_view('data-state="stopping"')
                    peer.release_stop(1, "success")
                    await peer.wait_view('data-state="asleep"')
                    self.assertEqual(peer.counts(), (0, 1))
                    self.assertEqual(await peer.submit(seconds=41), (303, ORIGINAL))
                    self.assertEqual(
                        await peer.wait_view("B application"), (201, "B application")
                    )
                    self.assertEqual(peer.counts(), (1, 1))

                    self.assertIn('data-state="stopping"', (await fixture.read())[1])
                    self.assertFalse((fixture.root / "A-stop-1-release").exists())
                    self.assertEqual(fixture.counts(), (0, 1))
                    self.assertEqual(fixture.poll_calls, 1)
                    fixture.release_stop(1, "success")
                    await fixture.wait_view('data-state="asleep"')
                    await self.assert_peer_response(peer)
