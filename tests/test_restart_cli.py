import asyncio
import json
import os
import sys
import unittest
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from aiohttp import ClientError, web

from sleepi.state import SavedState, StateReadError, StateStore, WakeHold, read_boot_id

from .daemon_support import (
    action_count,
    client,
    configured_service,
    daemon,
    eventually,
    listen_address,
    serve,
)
from .sleep_support import CONTROLLED_CLOCK, SECOND
from .support import CLI, write_config
from .wake_support import ORIGINAL, WAKE

ASLEEP = 'data-state="asleep"'
STARTING = 'data-state="starting"'
STOPPING = 'data-state="stopping"'
UNAVAILABLE = 'data-state="unavailable"'
PRIOR_BOOT = UUID("8aca55d2-df5d-4664-9718-a990beaec870")

ACTION = """\
import os
import sys
import time
from pathlib import Path

action = sys.argv[1]
with Path(f'A-{action}').open('a') as events:
    events.write(f'{action}\\n')
Path(f'{action}-pid').write_text(str(os.getpid()))
while not Path(f'{action}-release').exists():
    time.sleep(0.01)
"""

PUBLICATION_CONTROL = """\
if Path(sys.argv[0]).name == 'sleepi':
    import json
    import os
    import time

    boundary = os.environ.get("SLEEPI_TEST_PUBLISH")
    replace = os.replace

    def interrupted(source, target):
        if boundary and Path(source).name.startswith('.state-'):
            record = json.loads(Path(source).read_bytes())
            if record["service_id"] == "A":
                if boundary == "deny-intent" and record["transition"] == "starting":
                    raise PermissionError("injected publication failure")
                if record["wake_hold"] is not None and record["transition"] is None:
                    if boundary == "hold":
                        Path("publishing").touch()
                        while not Path("publish-release").exists():
                            time.sleep(0.01)
                    else:
                        if boundary == "after":
                            replace(source, target)
                        os._exit(73)
        replace(source, target)

    os.replace = interrupted
"""


class RestartFixture:
    def __init__(self, root, session, a, b):
        self.root = root
        self.session = session
        self.a = a
        self.b = b
        self.store = StateStore(root / "persist")
        self.store.directory.mkdir()
        self.app_stack = AsyncExitStack()
        self.app_address = a["upstream"].removeprefix("http://")
        self.ready = False
        self.env = {**os.environ, "PYTHONPATH": str(root), "XDG_RUNTIME_DIR": str(root)}
        self.advance(0)
        self.idle(0)

    @asynccontextmanager
    async def run(self, *, boundary=None):
        self.configure("operator.json")
        env = (
            self.env
            if boundary is None
            else {**self.env, "SLEEPI_TEST_PUBLISH": boundary}
        )
        async with daemon(
            self.root,
            "--config",
            "operator.json",
            "--state-dir",
            self.store.directory,
            env=env,
        ) as process:
            yield process

    def configure(self, name):
        write_config(self.root, [self.a, self.b], name)

    async def app(self, request):
        if request.path == "/health":
            return web.Response(status=204 if self.ready else 503)
        return web.Response(text="A application")

    async def upstream_start(self, *, ready):
        self.ready = ready
        (self.root / "A-present").touch()
        await self.app_stack.enter_async_context(
            serve(self.app, address=self.app_address)
        )

    async def upstream_stop(self):
        await self.app_stack.aclose()
        (self.root / "A-present").unlink(missing_ok=True)

    async def read(self, service, path=ORIGINAL, method="GET"):
        async with self.session.request(
            method, "http://" + service["listen"] + path
        ) as r:
            return r.status, await r.text()

    async def wait_view(self, marker, service=None):
        async def observed():
            try:
                status, body = await self.read(service or self.a)
            except ClientError:
                return None
            return (status, body) if marker in body else None

        return await eventually(observed, 5)

    async def submit(self, seconds=12):
        async with self.session.post(
            "http://" + self.a["listen"] + WAKE,
            data={"return_to": ORIGINAL, "seconds": str(seconds)},
            allow_redirects=False,
        ) as response:
            return response.status, response.headers.get("Location")

    async def entered(self, action):
        pidfile = self.root / f"{action}-pid"

        async def pid():
            return pidfile.exists() and pidfile.read_text()

        return int(await eventually(pid))

    def release(self, action):
        (self.root / f"{action}-release").touch()

    def counts(self, service="A"):
        return tuple(
            action_count(self.root, service, action) for action in ("start", "stop")
        )

    def set_value(self, file, value):
        temporary = self.root / f".{file}"
        temporary.write_text(str(value))
        temporary.replace(self.root / file)

    def advance(self, seconds):
        self.set_value("clock-ns", seconds * SECOND)

    def idle(self, seconds):
        self.set_value("idle-a", json.dumps({"idle_seconds": seconds}))

    def _logs(self, name, service="A"):
        prefix = f"sleepi {name} "
        for line in (self.root / "daemon.log").read_text().splitlines():
            if line.startswith(prefix):
                event = json.loads(line.removeprefix(prefix))
                if event["service"] == service:
                    yield event

    async def event(self, name, predicate=lambda _: True):
        async def observed():
            return next((event for event in self._logs(name) if predicate(event)), None)

        return await eventually(observed, 5)

    async def check(self, *args):
        check = await asyncio.create_subprocess_exec(
            CLI,
            "--check",
            "--config",
            "operator.json",
            *args,
            cwd=self.root,
            env=self.env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(check.communicate(), 5)
        return (
            check.returncode,
            [json.loads(line) for line in stdout.splitlines()],
            stderr,
        )


@asynccontextmanager
async def restart_fixture(policy="restore"):
    with TemporaryDirectory(prefix="sleepi-restart-") as folder:
        root = Path(folder)
        (root / "sitecustomize.py").write_text(CONTROLLED_CLOCK + PUBLICATION_CONTROL)

        async def peer(request):
            if request.path == "/health":
                return web.Response(status=204)
            return web.Response(status=201, text="B application")

        async with AsyncExitStack() as stack:
            session = await stack.enter_async_context(client())
            b_url = await stack.enter_async_context(serve(peer))
            a = configured_service(root, "A", f"http://{listen_address()}")
            b = configured_service(root, "B", b_url)
            a["on_boot"] = policy
            a["ready"]["absent_probe"] = {
                "argv": [
                    sys.executable,
                    "-c",
                    "from pathlib import Path; raise SystemExit(Path('A-present').exists())",
                ]
            }
            a["idle"].update(
                probe={
                    "type": "command",
                    "argv": [sys.executable, "-c", "print(open('idle-a').read())"],
                },
                after_seconds=10,
                poll_seconds=1,
            )
            for action in ("start", "stop"):
                a[action]["argv"] = [sys.executable, "-c", ACTION, action]
            fixture = RestartFixture(root, session, a, b)
            stack.push_async_callback(fixture.upstream_stop)
            yield fixture


class RestartCLI(unittest.IsolatedAsyncioTestCase):
    async def assert_peer(self, fixture):
        self.assertEqual(
            await fixture.wait_view("B application", fixture.b), (201, "B application")
        )
        self.assertEqual(fixture.counts("B"), (0, 0))

    def assert_recovery(self, event, reason, observation, action):
        self.assertEqual(
            (event["reason"], event["observation"], event["action"]),
            (reason, observation, action),
        )
        self.assertEqual(event["boot_id"], str(read_boot_id()))

    async def test_interrupted_actions_and_same_boot_hold(self):
        async with restart_fixture() as f:
            boot = read_boot_id()
            async with f.run() as original:
                self.assertEqual((await f.wait_view(ASLEEP))[0], 503)
                first = await f.event("recovery")
                self.assert_recovery(first, "missing", "absent", "adopt_asleep")
                self.assertEqual(f.store.load("A"), SavedState(boot, "asleep"))
                self.assertEqual(await f.submit(), (303, ORIGINAL))
                launcher = await f.entered("start")
                await f.upstream_start(ready=False)
                self.assertEqual((await f.wait_view(STARTING))[0], 503)
                self.assertEqual(
                    f.store.load("A"),
                    SavedState(boot, "asleep", "starting", pending_wake_seconds=12),
                )
                self.assertEqual(f.counts(), (1, 0))
            self.assertEqual(original.returncode, 0)
            with self.assertRaises(ProcessLookupError):
                os.kill(launcher, 0)

            f.a["on_boot"] = "asleep"
            f.advance(7)
            async with f.run() as recovery:
                self.assertNotEqual(recovery.pid, original.pid)
                self.assertEqual((await f.wait_view(STARTING))[0], 503)
                await self.assert_peer(f)
                async with f.session.get(f.a["upstream"] + "/health") as response:
                    self.assertEqual(response.status, 503)
                self.assertEqual(
                    await asyncio.gather(f.submit(), f.submit()), [(303, ORIGINAL)] * 2
                )
                self.assertEqual(
                    f.counts(), (1, 0), "unfinished start must not be replayed"
                )
                f.ready = True
                self.assertEqual(
                    await f.wait_view("A application"), (200, "A application")
                )
                event = await f.event("recovery")
                self.assert_recovery(event, "interrupted_start", "ready", "adopt_ready")
                self.assertNotEqual(event["daemon_instance"], first["daemon_instance"])
                self.assertEqual(
                    f.store.load("A"),
                    SavedState(boot, "ready", wake_hold=WakeHold(12, 7 * SECOND)),
                )
                self.assertEqual(
                    f.counts(), (1, 0), "ready same-boot recovery must not apply asleep"
                )
                await self.assert_peer(f)

            f.advance(18)
            f.idle(10)
            async with f.run() as restart:
                self.assertNotEqual(restart.pid, recovery.pid)
                self.assertEqual(
                    await f.wait_view("A application"), (200, "A application")
                )
                self.assert_recovery(
                    await f.event("recovery"), "same_boot", "ready", "adopt_ready"
                )
                poll = await f.event("idle")
                self.assertEqual(
                    (poll["remaining_min_awake_seconds"], poll["decision"]),
                    (1, "defer"),
                )
                self.assertEqual(
                    f.counts(),
                    (1, 0),
                    "wake hold must survive until its original expiry",
                )
                self.assertEqual(f.store.load("A").wake_hold, WakeHold(12, 7 * SECOND))
                f.advance(19)
                stopper = await f.entered("stop")
                self.assertEqual((await f.wait_view(STOPPING))[0], 503)
                await f.upstream_stop()
                with self.assertRaises(ClientError):
                    await f.session.get(f.a["upstream"])
                self.assertEqual(
                    f.store.load("A"),
                    SavedState(boot, "ready", "stopping", WakeHold(12, 7 * SECOND)),
                )
                await self.assert_peer(f)
            with self.assertRaises(ProcessLookupError):
                os.kill(stopper, 0)

            f.a["on_boot"] = "awake"
            async with f.run():
                self.assertEqual((await f.wait_view(ASLEEP))[0], 503)
                self.assert_recovery(
                    await f.event("recovery"),
                    "interrupted_stop",
                    "absent",
                    "adopt_asleep",
                )
                self.assertEqual(f.store.load("A"), SavedState(boot, "asleep"))
                self.assertEqual((await f.read(f.a, method="POST"))[0], 503)
                self.assertEqual(
                    f.counts(), (1, 1), "completed teardown must not be replayed"
                )
                await self.assert_peer(f)

    async def test_changed_record_boot_converges_once_from_confirmed_observations(self):
        for policy, previous, present, expected in (
            ("awake", "asleep", False, "start"),
            ("asleep", "ready", True, "stop"),
            ("restore", "ready", False, "start"),
            ("restore", "asleep", False, "adopt_asleep"),
            ("awake", "asleep", True, "adopt_ready"),
        ):
            with self.subTest(policy=policy, previous=previous, present=present):
                async with restart_fixture(policy) as f:
                    hold = WakeHold(100, 100 * SECOND) if previous == "ready" else None
                    f.store.save("A", SavedState(PRIOR_BOOT, previous, wake_hold=hold))
                    if present:
                        await f.upstream_start(ready=True)
                    async with f.run():
                        event = await f.event("recovery")
                        self.assert_recovery(
                            event,
                            "new_boot",
                            "ready" if present else "absent",
                            expected,
                        )
                        if expected in ("start", "stop"):
                            await f.entered(expected)
                            stable = f.store.load("A")
                            transition = {"start": "starting", "stop": "stopping"}[
                                expected
                            ]
                            self.assertEqual(
                                stable, SavedState(read_boot_id(), previous, transition)
                            )
                            self.assertEqual(
                                (
                                    await f.wait_view(
                                        STARTING if expected == "start" else STOPPING
                                    )
                                )[0],
                                503,
                            )
                            self.assertEqual(
                                await asyncio.gather(f.submit(), f.submit()),
                                [(303, ORIGINAL)] * 2,
                            )
                            await self.assert_peer(f)
                            if expected == "start":
                                await f.upstream_start(ready=False)
                                self.assertEqual((await f.read(f.a))[0], 503)
                                f.ready = True
                            else:
                                await f.upstream_stop()
                            f.release(expected)
                        ready = expected in ("start", "adopt_ready")
                        self.assertEqual(
                            (await f.wait_view("A application" if ready else ASLEEP))[
                                0
                            ],
                            200 if ready else 503,
                        )
                        self.assertEqual(
                            f.store.load("A"),
                            SavedState(read_boot_id(), "ready" if ready else "asleep"),
                        )
                        self.assertEqual(
                            f.counts(),
                            (int(expected == "start"), int(expected == "stop")),
                        )
                        await self.assert_peer(f)

    async def test_unknown_observation_preserves_interrupted_intent(self):
        async with restart_fixture("awake") as f:
            state = SavedState(
                read_boot_id(), "asleep", "starting", pending_wake_seconds=12
            )
            f.store.save("A", state)
            f.a["ready"]["deadline_seconds"] = 1
            await f.upstream_start(ready=False)
            async with f.run():
                self.assertEqual((await f.wait_view(STARTING))[0], 503)
                await self.assert_peer(f)
                status, body = await f.wait_view(UNAVAILABLE)
                self.assertEqual(status, 503)
                self.assertNotIn("<form", body)
                self.assert_recovery(
                    await f.event("recovery"), "interrupted_start", "unknown", "wait"
                )
                await f.submit()
                self.assertEqual(f.counts(), (0, 0))
                self.assertEqual(f.store.load("A"), state)
                await self.assert_peer(f)

    async def test_corrupt_and_unreadable_records_disable_actions_without_affecting_peer(
        self,
    ):
        for kind in ("invalid", "unreadable"):
            with self.subTest(kind=kind):
                async with restart_fixture("asleep") as f:
                    path = f.store.path_for("A")
                    path.write_bytes(b"{invalid record")
                    if kind == "unreadable":
                        if os.geteuid() == 0:
                            self.skipTest(
                                "run as the unprivileged daemon user for EACCES"
                            )
                        path.chmod(0)
                    await f.upstream_start(ready=True)
                    f.idle(100)
                    async with f.run():
                        self.assert_recovery(
                            await f.event("recovery"), kind, "ready", "adopt_ready"
                        )
                        self.assertEqual(
                            await f.wait_view("A application"), (200, "A application")
                        )
                        await self.assert_peer(f)
                        await f.submit()
                        await asyncio.sleep(1.2)
                        self.assertEqual(
                            f.counts(),
                            (0, 0),
                            "damaged history must not authorize a stop",
                        )
                        error = f.store.load("A")
                        self.assertIsInstance(error, StateReadError)
                        self.assertEqual(error.kind, kind)
                        if kind == "unreadable":
                            path.chmod(0o600)
                        self.assertEqual(path.read_bytes(), b"{invalid record")

    async def test_check_leaves_seeded_and_absent_state_untouched(self):
        async with restart_fixture() as f, f.run():
            self.assertEqual((await f.wait_view(ASLEEP))[0], 503)
            await self.assert_peer(f)
            records = {
                entry: (entry.stat().st_ino, entry.read_bytes())
                for entry in f.store.directory.iterdir()
            }
            absent = f.root / "no-state"
            for args in (
                ("--state-dir", f.store.directory),
                ("--state-dir", absent),
                (),
            ):
                code, reports, stderr = await f.check(*args)
                self.assertEqual(code, 0, stderr)
                self.assertEqual([report["id"] for report in reports], ["A", "B"])
                self.assertEqual(
                    {
                        entry: (entry.stat().st_ino, entry.read_bytes())
                        for entry in f.store.directory.iterdir()
                    },
                    records,
                )
                self.assertFalse(absent.exists())
                self.assertFalse((f.root / "operator.json.state").exists())
                self.assertEqual(f.counts(), (0, 0))
                await self.assert_peer(f)

    async def test_process_crash_at_stable_publication_leaves_complete_record(self):
        for boundary in ("before", "after"):
            with self.subTest(boundary=boundary):
                async with restart_fixture() as f:
                    async with f.run(boundary=boundary) as process:
                        await f.wait_view(ASLEEP)
                        await f.submit()
                        await f.entered("start")
                        await f.upstream_start(ready=True)
                        await self.assert_peer(f)
                        f.release("start")
                        self.assertEqual(await asyncio.wait_for(process.wait(), 5), 73)
                    if boundary == "before":
                        expected = SavedState(
                            read_boot_id(),
                            "asleep",
                            "starting",
                            pending_wake_seconds=12,
                        )
                    else:
                        expected = SavedState(
                            read_boot_id(), "ready", wake_hold=WakeHold(12, 0)
                        )
                    self.assertEqual(
                        f.store.load("A"),
                        expected,
                        "stable-record publication must be atomic",
                    )
                    async with f.run():
                        self.assertEqual(
                            await f.wait_view("A application"), (200, "A application")
                        )
                        self.assertEqual(f.counts(), (1, 0))
                        await self.assert_peer(f)

    async def test_first_initialization_can_apply_explicit_policy(self):
        async with restart_fixture("awake") as f, f.run():
            self.assert_recovery(
                await f.event("recovery"), "missing", "absent", "start"
            )
            await f.entered("start")
            self.assertEqual(
                f.store.load("A"), SavedState(read_boot_id(), None, "starting")
            )
            self.assertEqual((await f.wait_view(STARTING))[0], 503)
            await self.assert_peer(f)
            await f.upstream_start(ready=True)
            f.release("start")
            self.assertEqual(await f.wait_view("A application"), (200, "A application"))
            self.assertEqual(f.counts(), (1, 0))
            self.assertEqual(f.store.load("A"), SavedState(read_boot_id(), "ready"))

    async def test_intent_publication_failure_prevents_command_entry(self):
        async with restart_fixture() as f, f.run(boundary="deny-intent"):
            await f.wait_view(ASLEEP)
            await f.submit()
            status, body = await f.wait_view(UNAVAILABLE)
            self.assertEqual(status, 503)
            self.assertIn("Lifecycle actions are disabled", body)
            self.assertNotIn("<form", body)
            self.assertEqual(f.counts(), (0, 0))
            self.assertEqual(f.store.load("A"), SavedState(read_boot_id(), "asleep"))
            await self.assert_peer(f)

    async def test_peer_serves_during_held_stable_publication(self):
        async with restart_fixture() as f, f.run(boundary="hold"):
            await f.wait_view(ASLEEP)
            await f.submit()
            await f.entered("start")
            await f.upstream_start(ready=True)
            f.release("start")

            async def publishing():
                return (f.root / "publishing").exists()

            try:
                await eventually(publishing)
                self.assertEqual((await f.wait_view(STARTING))[0], 503)
                await self.assert_peer(f)
                self.assertEqual(f.store.load("A").transition, "starting")
            finally:
                (f.root / "publish-release").touch()
            self.assertEqual(await f.wait_view("A application"), (200, "A application"))
            self.assertEqual(f.counts(), (1, 0))

    async def test_daemon_default_uses_selected_config_path(self):
        async with restart_fixture() as f:
            config_dir = f.root / "config"
            config_dir.mkdir()
            f.configure("config/operator.json")
            async with daemon(f.root, "--config", "config/operator.json", env=f.env):
                self.assertEqual((await f.wait_view(ASLEEP))[0], 503)
                await self.assert_peer(f)
                default_store = StateStore(config_dir / "operator.json.state")
                self.assertEqual(
                    default_store.load("A"), SavedState(read_boot_id(), "asleep")
                )
                self.assertFalse((f.root / "operator.json.state").exists())
