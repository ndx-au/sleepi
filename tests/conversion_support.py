"""A bounded, loopback-only conversion workload for the installed proxy."""

import asyncio
from contextlib import asynccontextmanager
from time import monotonic

from aiohttp import web

from .daemon_support import client


class Converter:
    def __init__(self):
        self.jobs = asyncio.Queue(maxsize=8)
        self.outputs = {}
        self.accepted = 0
        self.converting = asyncio.Event()
        self.start = asyncio.Event()
        self.finish = asyncio.Event()
        self.download = asyncio.Event()
        self.download.set()
        self.transfers = 0
        self.last_activity = monotonic()

    async def serve(self, request):
        self.transfers += 1
        try:
            if request.method == "POST" and request.path == "/fixture/jobs":
                data = await request.read()
                if self.jobs.full() or self.accepted >= 8:
                    raise web.HTTPServiceUnavailable()
                self.accepted += 1
                self.jobs.put_nowait((self.accepted, data))
                return web.json_response({"id": self.accepted}, status=202)
            number = int(request.path.rsplit("/", 1)[1])
            if number not in self.outputs:
                raise web.HTTPNotFound()
            data = self.outputs[number]
            response = web.StreamResponse()
            await response.prepare(request)
            await response.write(data[:1])
            await self.download.wait()
            await response.write(data[1:])
            await response.write_eof()
            return response
        finally:
            self.transfers -= 1
            self.last_activity = monotonic()

    async def worker(self):
        await self.start.wait()
        while True:
            number, data = await self.jobs.get()
            self.converting.set()
            await self.finish.wait()
            self.outputs[number] = data.upper()
            self.last_activity = monotonic()
            self.converting.clear()
            self.jobs.task_done()

    @asynccontextmanager
    async def running(self):
        async with asyncio.TaskGroup() as group:
            worker = group.create_task(self.worker())
            try:
                yield self
            finally:
                self.download.set()
                worker.cancel()


async def enqueue(origin, data):
    # Each client disconnects as soon as it has its receipt.
    async with client() as session, session.post(
        origin + "/fixture/jobs", data=data
    ) as response:
        if response.status != 202:
            raise AssertionError(f"upload failed ({response.status})")
        return (await response.json())["id"]


async def verify_outputs(origin, accepted):
    async with client() as session:
        for number, data in accepted.items():
            async with session.get(f"{origin}/fixture/jobs/{number}") as response:
                if response.status != 200 or await response.read() != data.upper():
                    raise AssertionError(f"lost or corrupt job {number}")


def snapshot(app):
    from time import time

    return {
        "observed_at": int(time()),
        "queued": app.jobs.qsize(),
        "workers": int(app.converting.is_set()),
        "transfers": app.transfers,
        "idle_seconds": int(monotonic() - app.last_activity),
    }
