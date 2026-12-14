import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sleepi.activity import CHECKS

from .conversion_support import Converter, enqueue, snapshot, verify_outputs
from .daemon_support import eventually
from .sleep_support import sleep_fixture
from .test_live_check_cli import check


class Assessment(unittest.TestCase):
    def test_conflicting_assessment_blocks_onboarding(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "assessment.json"
            valid = json.dumps(dict.fromkeys(CHECKS, True))
            path.write_text('{"routes_covered":false,' + valid[1:])
            result = subprocess.run(
                [sys.executable, "-m", "sleepi.activity", "--assess", path],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("duplicate", result.stderr)

    def test_incomplete_assessment_blocks_onboarding(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "assessment.json"
            for missing in (
                None,
                "routes_covered",
                "clients_compatible",
                "workers_covered",
            ):
                record = dict.fromkeys(CHECKS, True)
                if missing:
                    record[missing] = False
                path.write_text(json.dumps(record))
                result = subprocess.run(
                    [sys.executable, "-m", "sleepi.activity", "--assess", path],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, int(bool(missing)))
                if missing:
                    self.assertIn(missing, result.stderr)


class ActivityCLI(unittest.IsolatedAsyncioTestCase):
    async def test_conflicting_queue_counts_defer_until_valid_snapshot(self):
        async with (
            Converter().running() as app,
            sleep_fixture(
                handler=app.serve, threshold=1, activity_file=True
            ) as fixture,
        ):
            path = fixture.root / "activity.json"
            receipt = await enqueue(fixture.origin, b"invoice")
            record = dict(snapshot(app), idle_seconds=300)
            self.assertEqual(record["queued"], 1)
            initial = len(fixture.decisions())
            path.write_text(json.dumps(record)[:-1] + ',"queued":0}')
            await asyncio.sleep(3.5)
            self.assertEqual(app.jobs.qsize(), 1)
            self.assertEqual(fixture.counts(), (0, 0))
            report = await fixture.decision(initial + 2)
            self.assertIsNotNone(report["probe_error"])
            self.assertEqual(report["decision"], "defer")
            rc, _, [row] = await check(fixture)
            self.assertEqual(rc, 1)
            self.assertIsNone(row["idle_seconds"])
            self.assertEqual(row["decision"], "defer")

            path.write_text(json.dumps(dict(snapshot(app), idle_seconds=300)))
            busy = await fixture.decision(len(fixture.decisions()) + 2, timeout=5)
            self.assertEqual(busy["idle_seconds"], 0)
            self.assertEqual(fixture.counts(), (0, 0))
            app.start.set()
            app.finish.set()
            await asyncio.wait_for(app.jobs.join(), 2)
            await verify_outputs(fixture.origin, {receipt: b"invoice"})
            await asyncio.sleep(1.1)
            path.write_text(json.dumps(snapshot(app)))
            await fixture.wait_for_pid("A-stop-1-pid")
            fixture.release_stop(1, "success")
            await fixture.wait_view('data-state="asleep"')
            self.assertEqual(fixture.counts(), (0, 1))

    async def test_background_activity_and_unknown_data(self):
        async with (
            Converter().running() as app,
            sleep_fixture(
                handler=app.serve, threshold=1, activity_file=True
            ) as fixture,
        ):
            path = fixture.root / "activity.json"

            async def defer(record, *, failure=False):
                if record is not None:
                    path.write_text(json.dumps(record))
                initial = len(fixture.decisions())
                await asyncio.sleep(1.05)
                report = await fixture.decision(initial + 2)
                self.assertEqual(report["decision"], "defer")
                self.assertEqual(report["idle_seconds"], None if failure else 0)
                rc, error, rows = await check(fixture)
                self.assertEqual(rc, int(failure), error)
                self.assertEqual(rows[0]["decision"], "defer")
                self.assertEqual(rows[0]["idle_seconds"], None if failure else 0)
                self.assertEqual(fixture.counts(), (0, 0))

            await defer(None, failure=True)
            await defer({"idle_seconds": 300}, failure=True)
            await defer(
                dict(snapshot(app), observed_at=1, idle_seconds=300), failure=True
            )
            await enqueue(fixture.origin, b"invoice")
            await defer(dict(snapshot(app), idle_seconds=300))
            app.start.set()
            await asyncio.wait_for(app.converting.wait(), 2)
            await defer(dict(snapshot(app), idle_seconds=300))
            app.finish.set()
            await asyncio.wait_for(app.jobs.join(), 2)
            app.download.clear()
            url = fixture.origin + "/fixture/jobs/1"
            async with fixture.session.get(url) as response:
                self.assertEqual(await response.content.readexactly(1), b"I")
                await defer(dict(snapshot(app), idle_seconds=300))
                app.download.set()
                self.assertEqual(await response.read(), b"NVOICE")

            release = asyncio.Event()

            async def chunks():
                yield b"se"
                await release.wait()
                yield b"cond"

            async def uploading():
                return app.transfers == 1

            task = asyncio.create_task(enqueue(fixture.origin, chunks()))
            try:
                await eventually(uploading)
                await defer(dict(snapshot(app), idle_seconds=300))
            finally:
                release.set()
                self.assertEqual(await task, 2)
            await asyncio.wait_for(app.jobs.join(), 2)
            await verify_outputs(fixture.origin, {1: b"invoice", 2: b"second"})
            await asyncio.sleep(1.1)
            path.write_text(json.dumps(snapshot(app)))
            await fixture.wait_for_pid("A-stop-1-pid")
            fixture.release_stop(1, "success")
            await fixture.wait_view('data-state="asleep"')
            self.assertEqual(fixture.counts(), (0, 1))
