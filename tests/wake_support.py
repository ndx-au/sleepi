import asyncio
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import ClientError, web

from .daemon_support import (
    action_count,
    client,
    configured_service,
    daemon,
    eventually,
    listen_address,
    serve,
)
from .support import write_config

ORIGINAL = "/photos/album?filter=recent"
WAKE = "/.sleepi/wake"

START = """\
import os
import time
from pathlib import Path

log, lock = Path('A-start'), Path('start-pid')
if lock.exists():
    try:
        os.kill(int(lock.read_text()), 0)
    except ProcessLookupError:
        pass
    else:
        Path('overlap').touch()
lock.write_text(str(os.getpid()))
with log.open('a') as actions:
    actions.write('start\\n')
while not Path('start-release').exists():
    time.sleep(0.01)
Path('start-completed').touch()
raise SystemExit(int(Path('start-release').read_text()))
"""

READY = """\
from pathlib import Path

with Path('ready-attempts').open('a') as attempts:
    attempts.write('probe\\n')
raise SystemExit(0 if Path('ready-release').exists() else 1)
"""


class WakeFixture:
    def __init__(self, root):
        self.root = root
        self.mode = "reject"
        self.app_address = listen_address()
        self.app_stack = AsyncExitStack()
        self.probed = asyncio.Event()
        self.released = asyncio.Event()
        self.health_finished = asyncio.Event()
        self.app_requests = []

    async def app_a(self, request):
        if request.path == "/health":
            self.probed.set()
            if self.mode == "hold":
                await self.released.wait()
            self.health_finished.set()
            return web.Response(status=204 if self.mode != "reject" else 503)
        self.app_requests.append(request.raw_path)
        return web.Response(content_type="text/html", text="<h1>A application</h1>")

    async def app_b(self, request):
        if request.path == "/health":
            return web.Response(status=204)
        return web.Response(status=201, text="B application")

    async def start_app(self, mode="reject"):
        self.mode = mode
        self.probed.clear()
        self.released.clear()
        self.health_finished.clear()
        (self.root / "A-present").touch()
        await self.app_stack.enter_async_context(
            serve(self.app_a, address=self.app_address)
        )

    async def stop_app(self):
        # Let any held fixture request finish before closing the upstream socket.
        self.released.set()
        await self.app_stack.aclose()
        (self.root / "A-present").unlink(missing_ok=True)

    def release_start(self, status=0):
        (self.root / "start-release").write_text(str(status))

    async def wait_starts(self, count):
        async def observed():
            pid = self.root / "start-pid"
            return action_count(self.root, "A") >= count and pid.read_text()

        return int(await eventually(observed))

    def counts(self):
        return [
            action_count(self.root, service, verb)
            for service in ("A", "B")
            for verb in ("start", "stop")
        ]

    async def read_a(self, *, method="GET", path=ORIGINAL, **kwargs):
        async with self.session.request(
            method, self.origin_a + path, **kwargs
        ) as response:
            return response.status, await response.text()

    async def submit(self, session=None, *, seconds=41):
        fields = {"return_to": ORIGINAL, "seconds": str(seconds)}
        async with (session or self.session).post(
            self.origin_a + WAKE, data=fields, allow_redirects=False
        ) as response:
            return (
                response.status,
                response.headers.get("Location"),
                await response.text(),
            )

    async def wait_state(self, marker, *, timeout=2):
        async def observed():
            try:
                status, html = await self.read_a()
            except ClientError:
                return False
            return (status, html) if marker in html else False

        return await eventually(observed, timeout)

    async def read_b(self):
        async with asyncio.timeout(1):
            async with self.session.get(self.origin_b + ORIGINAL) as response:
                return response.status, await response.text()


@asynccontextmanager
async def wake_fixture(*, deadline=3, ready="http", default=41, idle=None):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        fixture = WakeFixture(root)
        async with serve(fixture.app_b) as b, client() as session:
            fixture.session = session
            service_a = configured_service(root, "A", f"http://{fixture.app_address}")
            service_b = configured_service(root, "B", b)
            service_a["start"]["argv"] = [sys.executable, "-c", START]
            service_a["ready"]["deadline_seconds"] = deadline
            service_a["ready"]["absent_probe"] = {
                "argv": [
                    sys.executable,
                    "-c",
                    "from pathlib import Path; raise SystemExit(Path('A-present').exists())",
                ]
            }
            if default is not None:
                service_a["wake"] = {"min_awake_seconds": default}
            if idle is not None:
                service_a["idle"]["after_seconds"] = idle
            if ready == "command":
                service_a["ready"]["probe"] = {
                    "type": "command",
                    "argv": [sys.executable, "-c", READY],
                }
            write_config(root, [service_a, service_b])
            fixture.origin_a = f"http://{service_a['listen']}"
            fixture.origin_b = f"http://{service_b['listen']}"
            async with daemon(root) as process:
                fixture.process = process
                try:
                    await fixture.wait_state('data-state="asleep"')
                    yield fixture
                finally:
                    await fixture.stop_app()
