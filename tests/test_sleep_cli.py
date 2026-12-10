import asyncio
import os
import signal
import unittest
from urllib.parse import urlsplit

from aiohttp import web

from .daemon_support import eventually
from .sleep_support import APP, WATCHDOG, idle, sleep_fixture
from .wake_support import ORIGINAL, WAKE


class AutomaticSleepCLI(unittest.IsolatedAsyncioTestCase):
    async def assert_defer(self, fixture, number, reason, seconds, *, remaining=0):
        report = await fixture.decision(number)
        self.assertEqual(report["service"], "A")
        self.assertEqual(report["decision"], "defer")
        self.assertEqual(report["decision_reasons"], [reason])
        self.assertEqual(report["idle_seconds"], seconds)
        self.assertEqual(report["remaining_min_awake_seconds"], remaining)
        self.assertEqual(fixture.counts()[1], 0)
        self.assertEqual(await fixture.read(), (200, APP))
        return report

    async def test_split_wake_from_stopping_window_cannot_start_after_stop(self):
        for outcome, next_state in (
            ("success", "asleep"),
            ("fail-unavailable", "unavailable"),
        ):
            with self.subTest(outcome=outcome):
                async with sleep_fixture() as fixture:
                    (await fixture.next_poll()).set_result(idle(1800))
                    await fixture.wait_for_pid("A-stop-1-pid")
                    await fixture.wait_view('data-state="stopping"')

                    origin = urlsplit(fixture.origin)
                    reader, writer = await asyncio.open_connection(
                        origin.hostname, origin.port
                    )
                    try:
                        form = b"seconds=41&return_to=%2Fphotos"
                        writer.write(
                            (
                                f"POST {WAKE} HTTP/1.1\r\nHost: {origin.netloc}\r\n"
                                "Content-Type: application/x-www-form-urlencoded\r\n"
                                f"Content-Length: {len(form)}\r\n"
                                "Expect: 100-continue\r\nConnection: close\r\n\r\n"
                            ).encode()
                        )
                        await writer.drain()
                        async with asyncio.timeout(WATCHDOG):
                            self.assertIn(
                                b"100 Continue", await reader.readuntil(b"\r\n\r\n")
                            )
                            writer.write(form[:9])
                            await writer.drain()
                            self.assertEqual(fixture.counts(), (0, 1))
                            fixture.release_stop(1, outcome)
                            await fixture.wait_view(f'data-state="{next_state}"')
                            writer.write(form[9:])
                            await writer.drain()
                            response = await reader.read()
                        self.assertTrue(response.startswith(b"HTTP/1.1 303"), response)
                        self.assertIn(b"Location: /photos\r\n", response)
                        self.assertNotIn("sleepi wake ", fixture.logs())
                        self.assertIn(
                            f'data-state="{next_state}"', (await fixture.read())[1]
                        )
                        self.assertEqual(fixture.counts(), (0, 1))

                        self.assertEqual(
                            await fixture.submit(seconds=41), (303, ORIGINAL)
                        )
                        self.assertEqual(await fixture.wait_view(APP), (200, APP))
                        self.assertEqual(fixture.counts(), (1, 1))
                    finally:
                        writer.close()
                        await writer.wait_closed()

    async def test_same_url_wake_and_sleep_after_activity_at_minute_55(self):
        async with sleep_fixture(initially_ready=False) as fixture:
            fixture.allow_readiness.clear()
            self.assertEqual(await fixture.submit(), (303, ORIGINAL))
            await fixture.wait_view('data-state="starting"')
            self.assertEqual(fixture.poll_calls, 0)
            fixture.advance(90)
            fixture.allow_readiness.set()
            self.assertEqual(await fixture.wait_view(APP), (200, APP))

            poll = await fixture.next_poll()
            fixture.advance(90 + 55 * 60 - 1)
            poll.set_result(idle(1800))
            await self.assert_defer(
                fixture, 1, "Minimum-awake interval remains.", 1800, remaining=301
            )

            for number, elapsed, value in (
                (2, 55 * 60, 0),  # Foreground activity resets the idle signal.
                (3, 60 * 60, 300),  # The wake interval has elapsed but idle has not.
                (4, 85 * 60 - 1, 1799),
            ):
                fixture.advance(90 + elapsed)
                poll = await fixture.next_poll()
                poll.set_result(idle(value))
                await self.assert_defer(
                    fixture,
                    number,
                    "Service is active now."
                    if value == 0
                    else "Observed idle time is below the threshold.",
                    value,
                    remaining=300 if number == 2 else 0,
                )

            fixture.advance(90 + 85 * 60)
            (await fixture.next_poll()).set_result(idle(1800))
            await fixture.wait_for_pid("A-stop-1-pid")
            decision = await fixture.decision(5)
            self.assertEqual(
                (decision["idle_seconds"], decision["decision"]), (1800, "eligible")
            )
            self.assertEqual(fixture.counts(), (1, 1))
            self.assertEqual((await fixture.wait_view('data-state="stopping"'))[0], 503)

            # Multi-tick hold followed by several wakes must not queue work.
            self.assertEqual(
                await asyncio.gather(*(fixture.submit() for _ in range(3))),
                [(303, ORIGINAL)] * 3,
            )
            await asyncio.sleep(2.1)
            self.assertEqual(fixture.poll_calls, 5)
            self.assertEqual(fixture.counts(), (1, 1))
            fixture.release_stop(1, "success")
            status, page = await fixture.wait_view('data-state="asleep"')
            self.assertEqual(status, 503)
            self.assertIn('name="seconds" value="41"', page)
            self.assertEqual((await fixture.read(method="POST"))[0], 503)
            await asyncio.sleep(1.1)
            self.assertEqual(fixture.counts(), (1, 1))
            self.assertEqual(fixture.poll_calls, 5)
            self.assertEqual(await fixture.submit(seconds=41), (303, ORIGINAL))
            self.assertEqual(await fixture.wait_view(APP), (200, APP))
            self.assertEqual(fixture.counts(), (2, 1))

    async def test_fresh_failure_timeout_and_malformed_replace_success(self):
        for kind in ("failed", "timeout", "malformed"):
            with self.subTest(kind=kind):
                async with sleep_fixture(initially_ready=False, timeout=1) as fixture:
                    await fixture.submit(seconds=2)
                    await fixture.wait_view(APP)
                    (await fixture.next_poll()).set_result(idle(1800))
                    first = await self.assert_defer(
                        fixture, 1, "Minimum-awake interval remains.", 1800, remaining=2
                    )
                    fixture.advance(2, -1)
                    (await fixture.next_poll()).set_result(idle(1800))
                    await self.assert_defer(
                        fixture, 2, "Minimum-awake interval remains.", 1800, remaining=1
                    )

                    fixture.advance(2)
                    failing = await fixture.next_poll()
                    if kind == "failed":
                        failing.set_result(web.Response(status=502))
                    if kind == "malformed":
                        failing.set_result(web.Response(text="not JSON"))
                    report = await self.assert_defer(
                        fixture, 3, "Idle probe failed.", None
                    )
                    self.assertEqual(report["probe_error"]["kind"], kind)
                    self.assertTrue(report["probe_error"]["message"])
                    self.assertEqual(
                        report["ready_generation"], first["ready_generation"]
                    )

                    (await fixture.next_poll()).set_result(idle(1800))
                    await fixture.wait_for_pid("A-stop-1-pid")
                    fixture.release_stop(1, "success")
                    await fixture.wait_view('data-state="asleep"')
                    self.assertEqual(fixture.counts(), (1, 1))

    async def test_initial_ready_active_zero_and_no_poll_replay(self):
        async with sleep_fixture(threshold=0) as fixture:
            poll = await fixture.next_poll()
            await asyncio.sleep(2.1)
            self.assertEqual((fixture.poll_calls, fixture.counts()), (1, (0, 0)))
            self.assertEqual(fixture.decisions(), [])
            poll.set_result(
                idle(0)
            )  # The operator's probe models a busy background job.
            await self.assert_defer(fixture, 1, "Service is active now.", 0)
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(fixture.polls.get(), 0.4)
            (await fixture.next_poll()).set_result(idle(1))
            await fixture.wait_for_pid("A-stop-1-pid")
            self.assertEqual(
                (await fixture.decision(2))["remaining_min_awake_seconds"], 0
            )
            fixture.release_stop(1, "success")
            await fixture.wait_view('data-state="asleep"')
            self.assertEqual(fixture.counts(), (0, 1))

    async def test_late_poll_cannot_stop_replacement_ready_session(self):
        async with sleep_fixture() as fixture:
            retired = await fixture.next_poll()
            await fixture.app_stack.aclose()
            await fixture.wait_view('data-state="asleep"')
            await fixture.start_upstream()
            await fixture.submit(seconds=0)
            await fixture.wait_view(APP)
            retired.set_result(idle(1800))
            current = await fixture.next_poll()
            self.assertEqual(fixture.decisions(), [])
            self.assertEqual(fixture.counts(), (1, 0))
            current.set_result(idle(1800))
            await fixture.wait_for_pid("A-stop-1-pid")
            self.assertEqual((await fixture.decision(1))["ready_generation"], 2)
            fixture.release_stop(1, "success")
            await fixture.wait_view('data-state="asleep"')

    async def test_failed_stop_checks_readiness_then_retries_on_fresh_poll(self):
        async with sleep_fixture() as fixture:
            (await fixture.next_poll()).set_result(idle(1800))
            await fixture.wait_for_pid("A-stop-1-pid")
            fixture.allow_readiness.clear()
            fixture.release_stop(1, "fail-ready")

            async def rechecking():
                return fixture.health_calls == 2

            await eventually(rechecking, WATCHDOG)
            self.assertIn(
                "Stop command failed (command exited with status 7).", fixture.logs()
            )
            self.assertIn('data-state="stopping"', (await fixture.read())[1])
            self.assertNotIn("Stop command succeeded", fixture.logs())
            self.assertEqual(fixture.counts(), (0, 1))
            self.assertEqual(fixture.poll_calls, 1)
            fixture.allow_readiness.set()
            await fixture.wait_view(APP)
            self.assertEqual(
                await fixture.read("/app-error"), (503, "A application error")
            )
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(fixture.polls.get(), 0.4)
            (await fixture.next_poll()).set_result(idle(1799))
            self.assertEqual((await fixture.decision(2))["decision"], "defer")
            self.assertEqual(fixture.counts(), (0, 1))
            (await fixture.next_poll()).set_result(idle(1800))
            await fixture.wait_for_pid("A-stop-2-pid")
            fixture.release_stop(2, "success")
            await fixture.wait_view('data-state="asleep"')
            self.assertEqual(fixture.counts(), (0, 2))

    async def test_failed_stop_with_unavailable_upstream_allows_deliberate_wake(self):
        async with sleep_fixture() as fixture:
            (await fixture.next_poll()).set_result(idle(1800))
            await fixture.wait_for_pid("A-stop-1-pid")
            fixture.release_stop(1, "fail-unavailable")
            status, html = await fixture.wait_view('data-state="unavailable"')
            self.assertEqual(status, 503)
            self.assertIn("Stop command failed (command exited with status 7).", html)
            self.assertNotIn("Stop command succeeded", fixture.logs())
            self.assertIn('name="seconds" value="41"', html)
            self.assertEqual((await fixture.read(method="POST"))[0], 503)
            self.assertEqual(fixture.counts(), (0, 1))
            await fixture.submit(seconds=41)
            self.assertEqual(await fixture.wait_view(APP), (200, APP))
            self.assertEqual(fixture.counts(), (1, 1))

    async def test_stop_launch_failure_is_logged_and_readiness_is_rechecked(self):
        async with sleep_fixture(stop=["./sleepi-test-missing-command"]) as fixture:
            (await fixture.next_poll()).set_result(idle(1800))

            async def rechecked():
                return fixture.health_calls == 2

            await eventually(rechecked, WATCHDOG)
            self.assertIn(
                "Stop command failed (could not run command (FileNotFoundError)).",
                fixture.logs(),
            )
            self.assertNotIn("Stop command succeeded", fixture.logs())
            await fixture.wait_view(APP)
            self.assertEqual(fixture.counts(), (0, 0))

    @unittest.skipUnless(
        os.name == "posix", "requires a graceful SIGTERM and PID check"
    )
    async def test_graceful_shutdown_reaps_owned_probe_and_stop_children(self):
        for command_probe in (True, False):
            with self.subTest(command_probe=command_probe):
                async with sleep_fixture(command_probe=command_probe) as fixture:
                    if command_probe:
                        pid = await fixture.wait_for_pid("A-probe-pid")
                    else:
                        (await fixture.next_poll()).set_result(idle(1800))
                        pid = await fixture.wait_for_pid("A-stop-1-pid")
                    os.kill(pid, 0)
                    fixture.process.send_signal(signal.SIGTERM)
                    self.assertEqual(
                        await asyncio.wait_for(fixture.process.wait(), WATCHDOG), 0
                    )
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        pass
                    else:
                        os.kill(pid, signal.SIGKILL)
                        self.fail(
                            f"Owned command {pid} was still alive after daemon exit"
                        )
                    self.assertEqual(fixture.counts(), (0, int(not command_probe)))
                    self.assertEqual(len(fixture.decisions()), int(not command_probe))
                    self.assertNotIn("Stop command succeeded", fixture.logs())
