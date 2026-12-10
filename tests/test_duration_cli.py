import asyncio
import json
import os
import time
import unittest

from .wake_support import ORIGINAL, WAKE, wake_fixture

SECOND = 1_000_000_000
READY = "<h1>A application</h1>"


def wake_events(fixture):
    return [
        json.loads(line.removeprefix("sleepi wake "))
        for line in (fixture.root / "daemon.log").read_text().splitlines()
        if line.startswith("sleepi wake ")
    ]


class DurationCLI(unittest.IsolatedAsyncioTestCase):
    def assert_timing(self, admitted, ready, number, seconds):
        for event, expected in ((admitted, "admitted"), (ready, "ready")):
            self.assertEqual(event["service"], "A")
            self.assertEqual(event["attempt"], number)
            self.assertEqual(event["event"], expected)
            self.assertEqual(event["seconds"], seconds)
        self.assertGreaterEqual(ready["ready_ns"], admitted["admitted_ns"])
        self.assertEqual(
            int(ready["deadline_ns"]) - ready["ready_ns"], seconds * SECOND
        )

    async def test_prefill_inherits_configured_and_default_idle_thresholds(self):
        for idle, expected in [(73, 73), (None, 1800)]:
            with self.subTest(idle=idle):
                async with wake_fixture(default=None, idle=idle) as fixture:
                    status, html = await fixture.read_a()
                    self.assertEqual(status, 503)
                    self.assertIn(f'name="seconds" value="{expected}"', html)
                    self.assertEqual(fixture.counts(), [0, 0, 0, 0])

    async def test_invalid_duration_does_not_admit_and_zero_is_a_full_wake(self):
        async with wake_fixture() as fixture:
            for value in ("", "-1", "1.5", "text", "1e2", " 1 ", "１２"):
                with self.subTest(value=value):
                    status, location, body = await fixture.submit(seconds=value)
                    self.assertEqual(status, 400)
                    self.assertIsNone(location)
                    self.assertIn("Enter a nonnegative whole number of seconds.", body)
                    self.assertEqual(fixture.counts(), [0, 0, 0, 0])
            for fields in ({}, {"seconds": ["1", "2"]}):
                async with fixture.session.post(
                    fixture.origin_a + WAKE, data={"return_to": ORIGINAL, **fields}
                ) as response:
                    self.assertEqual(response.status, 400)
                    self.assertIn('role="alert"', await response.text())
            self.assertEqual(wake_events(fixture), [])
            await fixture.start_app("ready")
            fixture.release_start()
            self.assertEqual((await fixture.submit(seconds=0))[:2], (303, ORIGINAL))
            await fixture.wait_state(READY)
            self.assert_timing(*wake_events(fixture), 1, 0)
            self.assertEqual(fixture.counts(), [1, 0, 0, 0])

    async def test_duration_preserves_large_whole_seconds(self):
        seconds = 10**400
        async with wake_fixture(default=seconds) as fixture:
            _, html = await fixture.read_a()
            self.assertIn(f'name="seconds" value="{seconds}"', html)
            await fixture.start_app("ready")
            fixture.release_start()
            self.assertEqual(
                (await fixture.submit(seconds=seconds))[:2], (303, ORIGINAL)
            )
            await fixture.wait_state(READY)
            self.assert_timing(*wake_events(fixture), 1, seconds)

    @unittest.skipUnless(
        os.environ.get("SLEEPI_CHROMIUM"),
        "set SLEEPI_CHROMIUM for installed Chromium gates",
    )
    async def test_browser_default_edit_and_reset_start_at_readiness(self):
        from playwright.async_api import async_playwright

        async with (
            wake_fixture(deadline=5) as fixture,
            async_playwright() as playwright,
        ):
            browser = await playwright.chromium.launch(
                executable_path=os.environ["SLEEPI_CHROMIUM"]
            )
            config = fixture.root / "sleepi.json"
            original_config = config.read_bytes()
            initial_pid = fixture.process.pid
            try:
                page = await browser.new_page()
                origin = fixture.origin_a + ORIGINAL
                for number, seconds in enumerate((41, 7, 41), 1):
                    self.assertEqual(
                        (await page.goto(origin, timeout=5000)).status, 503
                    )
                    field = page.get_by_label("Keep awake for at least")
                    self.assertEqual(await field.input_value(), "41")
                    if seconds != 41:
                        await field.fill(str(seconds))

                    click_ns = time.monotonic_ns()
                    await page.get_by_role("button", name="Wake service").click(
                        timeout=5000
                    )
                    await fixture.wait_starts(number)
                    start_ns = time.monotonic_ns()
                    self.assertEqual(page.url, origin)
                    admitted = wake_events(fixture)[-1]
                    self.assertEqual(admitted["seconds"], seconds)
                    self.assertGreaterEqual(admitted["admitted_ns"], click_ns)
                    self.assertLessEqual(admitted["admitted_ns"], start_ns)
                    self.assertEqual(
                        (await fixture.submit(seconds=seconds + 17))[:2],
                        (303, ORIGINAL),
                    )
                    self.assertEqual(wake_events(fixture)[-1], admitted)
                    self.assertEqual(fixture.counts(), [number, 0, 0, 0])

                    await fixture.start_app("hold")
                    fixture.release_start()
                    await asyncio.wait_for(fixture.probed.wait(), 1)
                    completed_ns = time.monotonic_ns()
                    self.assertTrue((fixture.root / "start-completed").exists())
                    self.assertIn('data-state="starting"', (await fixture.read_a())[1])
                    self.assertEqual(await fixture.read_b(), (201, "B application"))
                    await asyncio.sleep(0.4)
                    release_ns = time.monotonic_ns()
                    self.assertFalse(fixture.health_finished.is_set())
                    fixture.released.set()
                    await fixture.wait_state(READY)
                    ready = wake_events(fixture)[-1]
                    self.assert_timing(admitted, ready, number, seconds)
                    self.assertGreater(
                        ready["ready_ns"] - completed_ns, int(0.35 * SECOND)
                    )
                    self.assertGreaterEqual(ready["ready_ns"], release_ns)
                    self.assertLessEqual(ready["ready_ns"], time.monotonic_ns())
                    self.assertLess(ready["ready_ns"] - release_ns, SECOND)
                    await page.get_by_role("heading", name="A application").wait_for(
                        timeout=3000
                    )
                    self.assertEqual(page.url, origin)

                    await fixture.stop_app()
                    self.assertEqual(
                        (await fixture.wait_state('data-state="asleep"'))[0], 503
                    )
                    self.assertEqual(await fixture.read_b(), (201, "B application"))
                    self.assertEqual(fixture.counts(), [number, 0, 0, 0])
                    self.assertEqual(fixture.process.pid, initial_pid)
                    self.assertIsNone(fixture.process.returncode)
                    (fixture.root / "start-release").unlink()
                    (fixture.root / "start-completed").unlink()

                self.assertEqual(len(wake_events(fixture)), 6)
                self.assertEqual(config.read_bytes(), original_config)
            finally:
                await browser.close()
