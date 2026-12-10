import asyncio
import json
import os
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
from .wake_support import ORIGINAL, WAKE

SECOND = 1_000_000_000
APP = "A application"
WATCHDOG = 3

CONTROLLED_CLOCK = """\
import sys
from functools import partial
from pathlib import Path

if Path(sys.argv[0]).name == 'sleepi':
    import sleepi.daemon as daemon

    daemon.ServiceLifecycle = partial(
        daemon.ServiceLifecycle, clock_ns=lambda: int(Path('clock-ns').read_text())
    )
"""

STOP = """\
import os
import sys
import time
from pathlib import Path

service = sys.argv[1]
log = Path(f'{service}-stop')
with log.open('a') as actions:
    actions.write('stop\\n')
attempt = len(log.read_text().splitlines())
Path(f'{service}-stop-{attempt}-pid').write_text(str(os.getpid()))
release = Path(f'{service}-stop-{attempt}-release')
while not release.exists():
    time.sleep(0.01)
result = release.read_text()
if result in ('success', 'fail-unavailable'):
    Path(f'{service}-online').unlink()
raise SystemExit(0 if result == 'success' else 7)
"""

HELD_PROBE = """\
import os
import time
from pathlib import Path

Path('probe-pid').write_text(str(os.getpid()))
while True:
    time.sleep(0.01)
"""


class SleepFixture:
    def __init__(self, root):
        self.root = root
        self.app_address = listen_address()
        self.app_stack = AsyncExitStack()
        self.polls = asyncio.Queue()
        self.poll_calls = 0
        self.health_calls = 0
        self.allow_readiness = asyncio.Event()
        self.allow_readiness.set()

    async def upstream(self, request):
        if request.path == "/health":
            self.health_calls += 1
            await self.allow_readiness.wait()
            online = (self.root / "A-online").exists()
            return web.Response(status=204 if online else 503)
        if request.path == "/app-error":
            return web.Response(status=503, text="A application error")
        return web.Response(text=APP)

    async def idle(self, request):
        self.poll_calls += 1
        result = asyncio.get_running_loop().create_future()
        self.polls.put_nowait(result)
        return await result

    async def next_poll(self):
        return await asyncio.wait_for(self.polls.get(), WATCHDOG)

    async def start_upstream(self):
        await self.app_stack.enter_async_context(
            serve(self.upstream, address=self.app_address)
        )

    def advance(self, seconds, nanoseconds=0):
        temporary = self.root / "next-clock"
        temporary.write_text(str(seconds * SECOND + nanoseconds))
        temporary.replace(self.root / "clock-ns")

    async def read(self, path=ORIGINAL, *, method="GET"):
        async with self.session.request(method, self.origin + path) as response:
            return response.status, await response.text()

    async def wait_view(self, marker):
        async def observed():
            try:
                status, body = await self.read()
            except ClientError:
                return False
            return (status, body) if marker in body else False

        return await eventually(observed, WATCHDOG)

    async def submit(self, seconds=3600):
        fields = {"return_to": ORIGINAL, "seconds": str(seconds)}
        async with self.session.post(
            self.origin + WAKE, data=fields, allow_redirects=False
        ) as response:
            await response.read()
            return response.status, response.headers.get("Location")

    def logs(self):
        return (self.root / "daemon.log").read_text()

    def decisions(self):
        return [
            json.loads(line.removeprefix("sleepi idle "))
            for line in self.logs().splitlines()
            if line.startswith("sleepi idle ")
        ]

    async def decision(self, number):
        async def observed():
            return next(
                (item for item in self.decisions() if item["poll"] == number), None
            )

        return await eventually(observed, WATCHDOG)

    async def wait_for_pid(self, name):
        async def observed():
            path = self.root / name
            return path.exists() and path.read_text()

        return int(await eventually(observed, WATCHDOG))

    def release_stop(self, number, result):
        temporary = self.root / "next-stop-result"
        temporary.write_text(result)
        temporary.replace(self.root / f"A-stop-{number}-release")

    def counts(self):
        return tuple(
            action_count(self.root, "A", action) for action in ("start", "stop")
        )


@asynccontextmanager
async def sleep_fixture(
    *, initially_ready=True, threshold=1800, timeout=8, command_probe=False, stop=None
):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        fixture = SleepFixture(root)
        fixture.advance(0)
        (root / "sitecustomize.py").write_text(CONTROLLED_CLOCK)
        if initially_ready:
            (root / "A-online").touch()
        async with (
            fixture.app_stack,
            serve(fixture.idle) as idle_url,
            client() as session,
        ):
            await fixture.start_upstream()
            service = configured_service(root, "A", f"http://{fixture.app_address}")
            service["start"]["argv"][2] += "Path('A-online').touch()\n"
            service["stop"]["argv"] = stop or [sys.executable, "-c", STOP, "A"]
            probe = (
                {"type": "command", "argv": [sys.executable, "-c", HELD_PROBE]}
                if command_probe
                else {"type": "http", "url": idle_url + "/idle"}
            )
            service["idle"].update(
                probe=probe,
                after_seconds=threshold,
                poll_seconds=1,
                timeout_seconds=timeout,
            )
            service["wake"] = {"min_awake_seconds": 41}
            write_config(root, [service])
            fixture.session = session
            fixture.origin = "http://" + service["listen"]
            env = {**os.environ, "PYTHONPATH": str(root)}
            async with daemon(root, env=env) as process:
                fixture.process = process
                await fixture.wait_view(
                    APP if initially_ready else 'data-state="asleep"'
                )
                yield fixture
