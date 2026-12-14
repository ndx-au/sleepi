import asyncio
import unittest

from .conversion_support import Converter, enqueue, verify_outputs
from .sleep_support import sleep_fixture


class ConversionCLI(unittest.IsolatedAsyncioTestCase):
    async def test_disconnected_submitters(self):
        async with (
            Converter().running() as app,
            sleep_fixture(handler=app.serve) as fixture,
        ):
            receipts = {}
            for data in (b"first document", b"second document"):
                receipts[await enqueue(fixture.origin, data)] = data
            self.assertEqual(list(receipts), [1, 2])
            self.assertEqual(app.jobs.qsize(), 2)
            self.assertEqual(app.outputs, {})
            app.start.set()
            app.finish.set()
            await asyncio.wait_for(app.jobs.join(), 2)
            await verify_outputs(fixture.origin, receipts)
            del app.outputs[2]
            with self.assertRaisesRegex(AssertionError, "lost or corrupt job 2"):
                await verify_outputs(fixture.origin, receipts)

    async def test_unattended_api_client(self):
        async with sleep_fixture(initially_ready=False) as fixture:
            with self.assertRaisesRegex(AssertionError, "upload failed"):
                await enqueue(fixture.origin, b"cannot click wake")
            self.assertIn('data-state="asleep"', (await fixture.read())[1])
            self.assertEqual(fixture.counts(), (0, 0))
