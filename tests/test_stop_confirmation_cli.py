import asyncio
import os
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from sleepi.activity import observation
from sleepi.config import load_config
from sleepi.dashboard import dashboard_app
from sleepi.operator import operator_snapshot
from sleepi.tui import _screen

from .conversion_support import Converter, enqueue, snapshot, verify_outputs
from .daemon_support import eventually
from .sleep_support import APP, idle, sleep_fixture
from .test_live_check_cli import check


class StopConfirmation(unittest.IsolatedAsyncioTestCase):
    async def candidate(self, fixture):
        (await fixture.next_poll()).set_result(idle(1800))

        async def confirmed_or_stopped():
            return not fixture.polls.empty() or fixture.counts()[1]

        await eventually(confirmed_or_stopped)
        self.assertEqual(fixture.counts(), (0, 0), "stopped without confirmation")
        return await fixture.next_poll()

    async def passive_views(self, fixture, reason):
        services = load_config(fixture.root / "sleepi.json")
        host = "127.0.0.1:8765"
        before = (fixture.counts(), fixture.poll_calls, fixture.health_calls)
        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(fixture.root)):
            async with TestClient(TestServer(dashboard_app(services, host))) as client:
                for poll in (1, 2):
                    response = await client.get(
                        f"/api/status?poll={poll}", headers={"Host": host}
                    )
                    row = (await response.json())["services"][0]
                    self.assertIn(reason, row["reason"])
                    rows = await operator_snapshot(services)
                    self.assertIn(reason, _screen(rows, "A"))
        self.assertEqual(before, (fixture.counts(), fixture.poll_calls, fixture.health_calls))

    async def test_request_job_and_failure_before_stop(self):
        async with (
            Converter().running() as app,
            sleep_fixture(handler=app.serve) as fixture,
        ):
            final = await self.candidate(fixture)
            self.assertEqual(await fixture.read(), (200, APP))
            final.set_result(idle(1800))
            row = await fixture.decision(1)
            self.assertFalse(row["request_veto_active"])
            self.assertEqual(row["decision"], "defer")
            await self.passive_views(fixture, "HTTP activity changed")
            rc, _, reports = await check(fixture)
            self.assertEqual(rc, 0)
            self.assertEqual(reports[0]["observation_source"], "live")
            self.assertEqual(reports[0]["decision"], "defer")

            final = await self.candidate(fixture)
            # Out-of-band producer. No request passes through the proxy.
            job = await enqueue("http://" + fixture.app_address, b"receipt")
            final.set_result(idle(observation(snapshot(app), max_age=5)))
            row = await fixture.decision(2)
            self.assertFalse(row["request_activity_changed"])
            self.assertEqual(row["decision"], "defer")
            await self.passive_views(fixture, "Service is active now.")

            final = await self.candidate(fixture)
            final.set_result(web.Response(status=503))
            self.assertEqual((await fixture.decision(3))["decision"], "defer")
            await self.passive_views(fixture, "Idle probe failed.")
            self.assertEqual(fixture.counts(), (0, 0))

            app.start.set()
            app.finish.set()
            await asyncio.wait_for(app.jobs.join(), 2)
            await verify_outputs(fixture.origin, {job: b"receipt"})
            await fixture.confirm_idle()
            await fixture.wait_for_pid("A-stop-1-pid")
            fixture.release_stop(1, "success")
            await fixture.wait_view('data-state="asleep"')
            await self.passive_views(fixture, "Idle for 1800 seconds")
            self.assertEqual(fixture.counts(), (0, 1))

            with self.assertRaisesRegex(AssertionError, "upload failed"):
                await enqueue(fixture.origin, b"unattended")
            self.assertEqual(fixture.counts(), (0, 1))
            fixture.allow_readiness.clear()
            await fixture.submit()
            async with asyncio.timeout(6):
                while 'data-state="failed"' not in (await fixture.read())[1]:
                    await asyncio.sleep(0.05)
            self.assertEqual(fixture.counts(), (1, 1))
            fixture.allow_readiness.set()
            await fixture.submit()
            await fixture.wait_view(APP)
            await verify_outputs(fixture.origin, {job: b"receipt"})
            self.assertEqual(fixture.counts(), (2, 1))

    async def test_http_only_control_stops_with_pending_job(self):
        async with (
            Converter().running() as app,
            sleep_fixture(handler=app.serve) as fixture,
        ):
            await enqueue(fixture.origin, b"queued")
            # A broken probe considers only open HTTP transfers.
            self.assertEqual(app.transfers, 0)
            await fixture.confirm_idle()
            await fixture.wait_for_pid("A-stop-1-pid")
            self.assertEqual(app.jobs.qsize(), 1)
            self.assertEqual(fixture.counts(), (0, 1))
            fixture.release_stop(1, "success")
            await fixture.wait_view('data-state="asleep"')
