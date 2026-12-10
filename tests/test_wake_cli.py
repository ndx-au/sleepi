import asyncio
import os
import time
import unittest

from .daemon_support import client, eventually
from .wake_support import ORIGINAL, WAKE, wake_fixture

ASLEEP = 'data-state="asleep"'
STARTING = 'data-state="starting"'
FAILED = 'data-state="failed"'
READY = "<h1>A application</h1>"


class WakeCLI(unittest.IsolatedAsyncioTestCase):
    async def assert_b(self, fixture, starts):
        self.assertEqual(await fixture.read_b(), (201, "B application"))
        self.assertEqual(fixture.counts(), [starts, 0, 0, 0])

    async def assert_state(self, fixture, marker):
        status, html = await fixture.read_a()
        self.assertEqual(status, 503)
        self.assertIn(marker, html)
        return html

    async def assert_submit(self, fixture, session=None):
        status, location, body = await fixture.submit(session)
        self.assertEqual((status, location), (303, ORIGINAL), body)

    async def test_passive_traffic_never_wakes(self):
        async with wake_fixture() as fixture:
            for method in ("GET", "GET", "POST", "POST"):
                status, html = await fixture.read_a(method=method, data=b"phone sync")
                self.assertEqual(status, 503)
                self.assertIn(ASLEEP, html)
                self.assertIn('value="41"', html)
                self.assertIn("Wake service", html)
                await self.assert_b(fixture, 0)
            for method in ("GET", "HEAD"):
                status, _ = await fixture.read_a(method=method, path=WAKE)
                self.assertEqual(status, 405)
            self.assertEqual(fixture.counts(), [0, 0, 0, 0])

    async def test_concurrent_wakes_wait_for_command_and_http_readiness(self):
        async with wake_fixture() as fixture:
            barrier = asyncio.Barrier(2)

            async def submit():
                async with client() as session:
                    await barrier.wait()
                    await self.assert_submit(fixture, session)

            await asyncio.wait_for(asyncio.gather(submit(), submit()), 2)
            await fixture.wait_starts(1)
            await self.assert_state(fixture, STARTING)
            await self.assert_b(fixture, 1)
            self.assertFalse((fixture.root / "start-completed").exists())
            await fixture.start_app("hold")
            fixture.release_start()
            await asyncio.wait_for(fixture.probed.wait(), 1)
            self.assertTrue((fixture.root / "start-completed").exists())
            async with fixture.session.get(
                f"http://{fixture.app_address}/direct"
            ) as direct:
                self.assertEqual(await direct.text(), READY)
            for _ in range(2):
                await self.assert_state(fixture, STARTING)
                await self.assert_b(fixture, 1)
            self.assertFalse(fixture.health_finished.is_set())
            self.assertNotIn(ORIGINAL, fixture.app_requests)
            fixture.released.set()
            self.assertEqual((await fixture.wait_state(READY))[0], 200)
            self.assertIn(ORIGINAL, fixture.app_requests)
            await self.assert_b(fixture, 1)
            await fixture.stop_app()
            self.assertEqual((await fixture.wait_state(ASLEEP))[0], 503)
            await self.assert_state(fixture, ASLEEP)
            await self.assert_b(fixture, 1)

    async def test_failed_start_is_latched_until_explicit_retry(self):
        async with wake_fixture() as fixture:
            await self.assert_submit(fixture)
            await fixture.wait_starts(1)
            await self.assert_state(fixture, STARTING)
            await self.assert_b(fixture, 1)
            await fixture.start_app("ready")
            fixture.release_start(17)
            status, page = await fixture.wait_state(FAILED)
            self.assertEqual(status, 503)
            self.assertIn("command exited with status 17", page)
            for _ in range(2):
                self.assertIn("Retry wake", await self.assert_state(fixture, FAILED))
                await self.assert_b(fixture, 1)
            self.assertEqual(fixture.app_requests, [])
            (fixture.root / "start-release").unlink()
            await self.assert_submit(fixture)
            await fixture.wait_starts(2)
            await self.assert_state(fixture, STARTING)
            await self.assert_b(fixture, 2)
            fixture.release_start()
            self.assertEqual((await fixture.wait_state(READY))[0], 200)
            await self.assert_b(fixture, 2)
            self.assertFalse((fixture.root / "overlap").exists())

    async def test_hung_start_deadline_kills_action_before_retry(self):
        async with wake_fixture(deadline=2) as fixture:
            begin = time.monotonic()
            await self.assert_submit(fixture)
            pid = await fixture.wait_starts(1)
            await self.assert_state(fixture, STARTING)
            await self.assert_b(fixture, 1)
            await fixture.start_app("ready")
            status, page = await fixture.wait_state(FAILED, timeout=2.75)
            self.assertEqual(status, 503)
            self.assertIn("Startup timed out", page)
            self.assertLess(time.monotonic() - begin, 2.75)
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
            self.assertFalse((fixture.root / "start-completed").exists())
            await self.assert_b(fixture, 1)
            await self.assert_state(fixture, FAILED)
            await self.assert_submit(fixture)
            await fixture.wait_starts(2)
            await self.assert_state(fixture, STARTING)
            await self.assert_b(fixture, 2)
            fixture.release_start()
            self.assertEqual((await fixture.wait_state(READY))[0], 200)
            await self.assert_b(fixture, 2)
            self.assertFalse((fixture.root / "overlap").exists())

    async def test_readiness_rejection_and_hung_probe_are_bounded(self):
        for mode in ("reject", "hold"):
            with self.subTest(mode=mode):
                async with wake_fixture(deadline=2) as fixture:
                    await fixture.start_app(mode)
                    fixture.release_start()
                    begin = time.monotonic()
                    await self.assert_submit(fixture)
                    await fixture.wait_starts(1)
                    await asyncio.wait_for(fixture.probed.wait(), 1)
                    await self.assert_state(fixture, STARTING)
                    await self.assert_b(fixture, 1)
                    status, page = await fixture.wait_state(FAILED, timeout=2.75)
                    self.assertEqual(status, 503)
                    self.assertIn("Startup timed out", page)
                    self.assertLess(time.monotonic() - begin, 2.75)
                    self.assertNotIn(ORIGINAL, fixture.app_requests)
                    await self.assert_b(fixture, 1)
                    fixture.mode = "ready"
                    fixture.released.set()
                    async with fixture.session.get(
                        f"http://{fixture.app_address}/health"
                    ) as health:
                        self.assertEqual(health.status, 204)
                    for _ in range(4):
                        await self.assert_state(fixture, FAILED)
                        await self.assert_b(fixture, 1)
                        await asyncio.sleep(0.075)
                    fixture.mode = "hold"
                    fixture.probed.clear()
                    fixture.released.clear()
                    await self.assert_submit(fixture)
                    await fixture.wait_starts(2)
                    await asyncio.wait_for(fixture.probed.wait(), 1)
                    await self.assert_state(fixture, STARTING)
                    await self.assert_b(fixture, 2)
                    fixture.released.set()
                    self.assertEqual((await fixture.wait_state(READY))[0], 200)
                    await self.assert_b(fixture, 2)

    async def test_readiness_command_exit_zero_uses_no_idle_json(self):
        async with wake_fixture(ready="command") as fixture:
            await fixture.start_app("reject")
            fixture.release_start()
            initial_probes = len(
                (fixture.root / "ready-attempts").read_text().splitlines()
            )
            await self.assert_submit(fixture)

            async def retried():
                attempts = (fixture.root / "ready-attempts").read_text().splitlines()
                return len(attempts) > initial_probes

            await eventually(retried)
            await self.assert_state(fixture, STARTING)
            await self.assert_b(fixture, 1)
            self.assertFalse(fixture.probed.is_set())
            (fixture.root / "ready-release").touch()
            self.assertEqual((await fixture.wait_state(READY))[0], 200)
            await self.assert_b(fixture, 1)
            self.assertFalse(fixture.probed.is_set())

    async def test_wake_redirect_keeps_submitted_paths_on_front_door(self):
        async with wake_fixture() as fixture:
            peer_authority = fixture.origin_b.removeprefix("http://")
            for path, location in (
                (fixture.origin_b + "/app", "/"),
                ("/\\app", "/"),
                ("/app#fragment", "/"),
                ("/app\n", "/"),
                ("/app/%2f?q=%23", "/app/%2f?q=%23"),
                (f"//{peer_authority}/app", f"/.//{peer_authority}/app"),
                ("///photos/album?filter=%2f", "/.///photos/album?filter=%2f"),
            ):
                with self.subTest(path=path):
                    async with fixture.session.post(
                        fixture.origin_a + WAKE,
                        data={"return_to": path, "seconds": "41"},
                        allow_redirects=False,
                    ) as response:
                        self.assertEqual(response.status, 303)
                        self.assertEqual(response.headers["Location"], location)
            await fixture.wait_starts(1)
            await self.assert_b(fixture, 1)

    @unittest.skipUnless(
        os.environ.get("SLEEPI_CHROMIUM"),
        "set SLEEPI_CHROMIUM for installed Chromium gates",
    )
    async def test_browser_wakes_at_exact_double_slash_path(self):
        from playwright.async_api import async_playwright

        async with (
            wake_fixture(deadline=8) as fixture,
            async_playwright() as playwright,
        ):
            browser = await playwright.chromium.launch(
                executable_path=os.environ["SLEEPI_CHROMIUM"]
            )
            try:
                page = await browser.new_page()
                path = "/" + ORIGINAL
                url = fixture.origin_a + path
                self.assertEqual((await page.goto(url, timeout=5000)).status, 503)
                self.assertEqual(page.url, url)
                self.assertEqual(
                    await page.locator("[name=return_to]").input_value(), path
                )
                await self.assert_b(fixture, 0)
                await page.get_by_role("button", name="Wake service").click(
                    timeout=5000
                )
                starting = page.get_by_role("heading", name="Service is starting")
                await starting.wait_for(timeout=2500)
                self.assertEqual(page.url, url)
                await fixture.wait_starts(1)
                await self.assert_b(fixture, 1)
                await fixture.start_app("hold")
                fixture.release_start()
                await asyncio.wait_for(fixture.probed.wait(), 1)
                self.assertEqual((await page.reload(timeout=2000)).status, 503)
                await starting.wait_for(timeout=1500)
                self.assertEqual(page.url, url)
                self.assertEqual(fixture.app_requests, [])
                await self.assert_b(fixture, 1)
                fixture.released.set()
                await page.get_by_role("heading", name="A application").wait_for(
                    timeout=3000
                )
                self.assertEqual(page.url, url)
                navigations = [
                    url for url in fixture.app_requests if url != "/favicon.ico"
                ]
                self.assertEqual(navigations, [path])
                await self.assert_b(fixture, 1)
            finally:
                await browser.close()

    @unittest.skipUnless(
        os.environ.get("SLEEPI_CHROMIUM"),
        "set SLEEPI_CHROMIUM for installed Chromium gates",
    )
    async def test_browser_wakes_and_recovers_at_the_original_url(self):
        from playwright.async_api import async_playwright

        async with wake_fixture() as fixture, async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=os.environ["SLEEPI_CHROMIUM"]
            )
            try:
                page = await browser.new_page()
                origin_url = fixture.origin_a + ORIGINAL
                self.assertEqual(
                    (await page.goto(origin_url, timeout=5000)).status, 503
                )
                self.assertEqual((await page.reload(timeout=5000)).status, 503)
                self.assertEqual(
                    await page.get_by_label("Keep awake for at least").input_value(),
                    "41",
                )
                self.assertEqual(fixture.counts(), [0, 0, 0, 0])
                await page.get_by_role("button", name="Wake service").click(
                    timeout=5000
                )
                await page.get_by_role("heading", name="Service is starting").wait_for(
                    timeout=2500
                )
                self.assertEqual(page.url, origin_url)
                await fixture.wait_starts(1)
                await self.assert_b(fixture, 1)
                await fixture.start_app("hold")
                fixture.release_start()
                await asyncio.wait_for(fixture.probed.wait(), 1)
                await page.get_by_role("heading", name="Service is starting").wait_for(
                    timeout=1500
                )
                await self.assert_b(fixture, 1)
                fixture.released.set()
                await page.get_by_role("heading", name="A application").wait_for(
                    timeout=3000
                )
                self.assertEqual(page.url, origin_url)
                await fixture.stop_app()
                await page.reload(timeout=5000)
                await page.get_by_role("heading", name="Service is asleep").wait_for(
                    timeout=2000
                )
                self.assertEqual(page.url, origin_url)
                await self.assert_b(fixture, 1)
                self.assertIsNone(fixture.process.returncode)
            finally:
                await browser.close()
