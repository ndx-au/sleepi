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


def idle(seconds):
    return web.json_response({"idle_seconds": seconds})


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
import sys
import time
from pathlib import Path

service = sys.argv[1]
Path(f'{service}-probe-pid').write_text(str(os.getpid()))
release = Path(f'{service}-probe-release')
while not release.exists():
    time.sleep(0.01)
print(release.read_text())
"""


class SleepFixture:
    def __init__(self, root, service_id, extra_handler=None):
        self.root = root
        self.service_id = service_id
        self.app_body = f"{service_id} application"
        self.extra_handler = extra_handler
        self.app_address = listen_address()
        self.app_stack = AsyncExitStack()
        self.polls = asyncio.Queue()
        self.poll_calls = 0
        self.idle_override = None
        self.health_calls = 0
        self.allow_readiness = asyncio.Event()
        self.allow_readiness.set()

    async def upstream(self, request):
        if request.path == "/health":
            self.health_calls += 1
            await self.allow_readiness.wait()
            online = (self.root / f"{self.service_id}-online").exists()
            return web.Response(status=204 if online else 503)
        if request.path == "/app-error":
            return web.Response(status=503, text=f"{self.app_body} error")
        if self.extra_handler is not None and request.path.startswith("/fixture/"):
            return await self.extra_handler(request)
        return web.Response(
            status=201 if self.service_id == "B" else 200, text=self.app_body
        )

    async def idle(self, request):
        self.poll_calls += 1
        if self.idle_override is not None:
            return self.idle_override()
        result = asyncio.get_running_loop().create_future()
        self.polls.put_nowait(result)
        return await result

    async def next_poll(self, timeout=WATCHDOG):
        return await asyncio.wait_for(self.polls.get(), timeout)

    async def confirm_idle(self, seconds=1800):
        for _ in range(2):
            (await self.next_poll()).set_result(idle(seconds))

    async def start_upstream(self):
        await self.app_stack.enter_async_context(
            serve(self.upstream, address=self.app_address)
        )

    async def stop_upstream(self):
        await self.app_stack.aclose()
        (self.root / f"{self.service_id}-online").unlink()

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
        reports = (
            json.loads(line.removeprefix("sleepi idle "))
            for line in self.logs().splitlines()
            if line.startswith("sleepi idle ")
        )
        return [report for report in reports if report["service"] == self.service_id]

    async def decision(self, number, *, timeout=WATCHDOG):
        async def observed():
            return next(
                (item for item in self.decisions() if item["poll"] == number), None
            )

        return await eventually(observed, timeout)

    async def wait_for_pid(self, name):
        async def observed():
            path = self.root / name
            return path.exists() and path.read_text()

        return int(await eventually(observed, WATCHDOG))

    def release_stop(self, number, result):
        temporary = self.root / "next-stop-result"
        temporary.write_text(result)
        temporary.replace(self.root / f"{self.service_id}-stop-{number}-release")

    def counts(self):
        return tuple(
            action_count(self.root, self.service_id, action)
            for action in ("start", "stop")
        )


async def configure_sleep_service(
    stack,
    session,
    root,
    service_id,
    *,
    initially_ready=True,
    threshold=1800,
    timeout=8,
    command_probe=False,
    activity_file=False,
    stop=None,
    handler=None,
    veto=None,
    poll_seconds=1,
):
    fixture = SleepFixture(root, service_id, handler)
    await stack.enter_async_context(fixture.app_stack)
    stack.callback(fixture.allow_readiness.set)
    if initially_ready:
        (root / f"{service_id}-online").touch()
    await fixture.start_upstream()
    service = configured_service(root, service_id, f"http://{fixture.app_address}")
    service["ready"]["absent_probe"] = {
        "argv": [
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; raise SystemExit(Path(sys.argv[1]).exists())",
            f"{service_id}-online",
        ]
    }
    service["start"]["argv"][2] += f"Path({f'{service_id}-online'!r}).touch()\n"
    service["stop"]["argv"] = stop or [sys.executable, "-c", STOP, service_id]
    if activity_file:
        probe = {
            "type": "command",
            "argv": [sys.executable, "-m", "sleepi.activity", "--max-age", "5",
                     str(root / "activity.json")],
        }
    elif command_probe:
        probe = {
            "type": "command",
            "argv": [sys.executable, "-c", HELD_PROBE, service_id],
        }
    else:
        idle_url = await stack.enter_async_context(serve(fixture.idle))
        probe = {"type": "http", "url": idle_url + "/idle"}
    service["idle"].update(
        probe=probe,
        after_seconds=threshold,
        poll_seconds=poll_seconds,
        timeout_seconds=timeout,
    )
    if veto is not None:
        service["idle"]["veto_inflight_requests"] = veto
    service["wake"] = {"min_awake_seconds": 41}
    fixture.session = session
    fixture.origin = "http://" + service["listen"]
    return fixture, service


@asynccontextmanager
async def sleep_fixture(
    *,
    initially_ready=True,
    threshold=1800,
    timeout=8,
    command_probe=False,
    activity_file=False,
    stop=None,
    peer=False,
    peer_first=False,
    handler=None,
    peer_handler=None,
    veto=None,
    poll_seconds=1,
    peer_poll_seconds=1,
    peer_veto=None,
):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "sitecustomize.py").write_text(CONTROLLED_CLOCK)
        async with AsyncExitStack() as stack:
            session = await stack.enter_async_context(client())
            fixture, service = await configure_sleep_service(
                stack,
                session,
                root,
                "A",
                initially_ready=initially_ready,
                threshold=threshold,
                timeout=timeout,
                command_probe=command_probe,
                activity_file=activity_file,
                stop=stop,
                handler=handler,
                veto=veto,
                poll_seconds=poll_seconds,
            )
            fixture.advance(0)
            services = [service]
            if peer:
                fixture.peer, peer_service = await configure_sleep_service(
                    stack,
                    session,
                    root,
                    "B",
                    handler=peer_handler,
                    poll_seconds=peer_poll_seconds,
                    veto=peer_veto,
                )
                services.append(peer_service)
                if peer_first:
                    services.reverse()
            write_config(root, services)
            fixture.env = {
                **os.environ,
                "PYTHONPATH": str(root),
                "XDG_RUNTIME_DIR": str(root),
            }
            async with daemon(root, env=fixture.env) as process:
                fixture.process = process
                await fixture.wait_view(
                    APP if initially_ready else 'data-state="asleep"'
                )
                if peer:
                    await fixture.peer.wait_view(fixture.peer.app_body)
                yield fixture
