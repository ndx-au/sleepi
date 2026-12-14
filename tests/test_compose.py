"""Docker-free checks and an opt-in private Compose rehearsal."""

import asyncio
import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from sleepi import compose
from sleepi.config import load_config
from sleepi.operator import operator_snapshot
from sleepi.state import SavedState, StateStore, read_boot_id

from .daemon_support import client, daemon, eventually, listen_address
from .support import write_config
from .wake_support import WAKE


def plan():
    return {
        "project": "trial" + uuid4().hex,
        "port": int(listen_address().split(":")[1]),
        "activity": ["/example/activity"],
        "after_seconds": 3,
        "alternate_routes": [],
        "schedules": [],
        "exclusive_ingress": True,
        "members": {
            "app": {"role": "app", "needs": ["worker", "db"]},
            "worker": {"role": "worker", "needs": ["queue"]},
            "queue": {"role": "dependency", "needs": []},
            "db": {"role": "shared", "needs": []},
            "peer": {"role": "peer", "needs": []},
        },
    }


def labels(group, name):
    spec = group["members"][name]
    return {
        "com.docker.compose.project": group["project"],
        "com.docker.compose.service": name,
        "com.docker.compose.oneoff": "False",
        "io.sleepi.role": spec["role"],
        "com.docker.compose.depends_on": ",".join(
            dep + ":service_healthy:false" for dep in spec["needs"]
        ),
    }


def verify_cycle(events):
    expected = [
        "start queue",
        "start worker",
        "start app",
        "stop app",
        "stop worker",
        "stop queue",
    ]
    if events != expected:
        raise AssertionError(events)


class ComposeChecks(unittest.TestCase):
    def setUp(self):
        self.group = plan()
        self.actions = []
        self.rows = {}
        for i, name in enumerate(self.group["members"]):
            self.rows[name] = {
                "Id": f"{i:064x}",
                "Config": {
                    "Labels": labels(self.group, name),
                    "Healthcheck": {"Test": ["CMD", "true"]},
                },
                "HostConfig": {
                    "RestartPolicy": {"Name": "no"},
                    "AutoRemove": False,
                    "NetworkMode": "bridge",
                    "PublishAllPorts": False,
                    "PortBindings": {
                        "80/tcp": [
                            {"HostIp": "127.0.0.1", "HostPort": str(self.group["port"])}
                        ]
                    }
                    if name == "app"
                    else {},
                },
                "State": {"Status": "running", "Health": {"Status": "healthy"}},
            }
        self.sample = {
            "observed_at": time.time(),
            "idle_seconds": {"app": 30, "queue": 30, "worker": 30},
        }
        self.enterContext(patch.object(compose, "output", self.command))

    def command(self, *args, **kwargs):
        if args[0] == "/example/activity":
            return json.dumps(self.sample)
        if args[1] == "ps":
            return "\n".join(c["Id"] for c in self.rows.values()).encode()
        if args[1] == "inspect":
            return json.dumps(list(self.rows.values()))
        action = args[1]
        name = next(name for name, c in self.rows.items() if c["Id"] == args[-1])
        self.actions.append(action + " " + name)
        self.rows[name]["State"]["Status"] = (
            "running" if action == "start" else "exited"
        )

    def test_before_actions(self):
        for key, value in [
            ("schedules", ["nightly"]),
            ("alternate_routes", ["direct"]),
            ("exclusive_ingress", False),
        ]:
            with self.assertRaises(ValueError):
                compose.run({**self.group, key: value}, "stop")
        members = self.group["members"]
        for role, needs in [
            ("dependency", ["worker"]),
            ("shared", []),
            ("dependency", ["ghost"]),
        ]:
            with (
                patch.dict(members, queue={"role": role, "needs": needs}),
                self.assertRaises(ValueError),
            ):
                compose.run(self.group, "stop")
        with (
            patch.dict(self.rows, clone=self.rows["worker"]),
            self.assertRaises(ValueError),
        ):
            compose.run(self.group, "stop")
        self.rows["worker"]["HostConfig"]["RestartPolicy"]["Name"] = "always"
        with self.assertRaises(ValueError):
            compose.run(self.group, "stop")
        self.assertEqual(self.actions, [])

    def test_worker_veto(self):
        self.sample["idle_seconds"]["worker"] = 0
        self.assertGreaterEqual(
            self.sample["idle_seconds"]["app"], self.group["after_seconds"]
        )
        with redirect_stdout(io.StringIO()) as report:
            compose.run(self.group, "idle")
        self.assertEqual(json.loads(report.getvalue()), {"idle_seconds": 0})
        with self.assertRaises(ValueError):
            compose.run(self.group, "stop")
        del self.sample["idle_seconds"]["worker"]
        with self.assertRaises(ValueError):
            compose.run(self.group, "stop")
        self.sample["idle_seconds"]["worker"] = 30
        self.sample["observed_at"] -= 20
        with self.assertRaises(ValueError):
            compose.run(self.group, "stop")
        self.assertEqual(self.actions, [])

    def test_unready_retry_and_event_controls(self):
        for member in ("app", "worker", "queue"):
            self.rows[member]["State"]["Status"] = "created"
        self.rows["queue"]["State"]["Health"]["Status"] = "unhealthy"
        with self.assertRaisesRegex(ValueError, "queue: unhealthy"):
            compose.run(self.group, "start")
        self.assertEqual(self.actions, ["start queue"])
        for action in ("ready", "absent", "stop"):
            with self.assertRaises(ValueError):
                compose.run(self.group, action)
        self.rows["queue"]["State"]["Health"]["Status"] = "healthy"
        compose.run(self.group, "start")
        compose.run(self.group, "start")
        compose.run(self.group, "stop")
        verify_cycle(self.actions)
        for bad in (
            self.actions[::-1],
            ["start app"] + self.actions,
            self.actions + ["stop db"],
        ):
            with self.assertRaises(AssertionError):
                verify_cycle(bad)


SERVER = """
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
import signal,sys,time
name = sys.argv[1]
def event(action):
    with Path('/data/events').open('a') as log:
        log.write(action+' '+name+'\\n')
def stop(*args):
    Path('/data/ready-'+name).unlink(missing_ok=True)
    event('stop')
    sys.exit()
signal.signal(signal.SIGTERM,stop)
event('start')
Path('/data/ready-'+name).touch()
if name=='app':
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(Path('/data/sentinel').read_bytes())
    HTTPServer(('0.0.0.0',8080),Handler).serve_forever()
elif name=='worker':
    if Path('/data/busy').exists():
        Path('/data/working').touch()
        while Path('/data/busy').exists():
            time.sleep(0.1)
        Path('/data/result').write_text(Path('/data/sentinel').read_text().upper())
        Path('/data/working').unlink()
    while True: time.sleep(1)
else:
    while True: time.sleep(1)
"""

ACTIVITY = """
import json,time
from pathlib import Path
busy = any(Path(__file__).with_name(flag).exists() for flag in ('busy','working'))
print(json.dumps({'observed_at':time.time(), 'idle_seconds':{'worker':0 if busy else 10,'app':10,'queue':10}}))
"""


def project(root, group):
    services = {}
    for name, spec in group["members"].items():
        services[name] = {
            "image": "python:3.13-slim",
            "pull_policy": "never",
            "restart": "no",
            "command": ["python", "-B", "/data/server.py", name],
            "labels": {"io.sleepi.role": spec["role"]},
            "depends_on": {
                dep: {"condition": "service_healthy"} for dep in spec["needs"]
            },
            "volumes": [f"{root}:/data"],
            "read_only": True,
            "mem_limit": "64m",
            "cpus": 0.2,
            "user": f"{os.getuid()}:{os.getgid()}",
            "environment": {"TMPDIR": "/data", "TEMP": "/data", "TMP": "/data"},
            "healthcheck": {
                "test": [
                    "CMD-SHELL",
                    f"test -f /data/ready-{name} && test ! -e /data/fail-{name}",
                ],
                "interval": "1s",
                "timeout": "3s",
                "retries": 6,
            },
        }
    services["app"]["ports"] = [f"127.0.0.1:{group['port']}:8080"]
    services["app"]["healthcheck"]["test"] = [
        "CMD",
        "python",
        "-c",
        "import socket; socket.create_connection(('127.0.0.1',8080))",
    ]
    (root / "compose.json").write_text(json.dumps({"services": services}))
    (root / "server.py").write_text(SERVER)
    (root / "activity.py").write_text(ACTIVITY)
    (root / "sentinel").write_text("retained")
    (root / "busy").touch()
    group["activity"] = [sys.executable, str(root / "activity.py")]
    (root / "plan.json").write_text(json.dumps(group))
    return [
        "docker",
        "compose",
        "-p",
        group["project"],
        "-f",
        str(root / "compose.json"),
    ]


def service(root, group):
    def command(action):
        return {
            "argv": [
                sys.executable,
                "-m",
                "sleepi.compose",
                str(root / "plan.json"),
                action,
            ]
        }

    return {
        "id": "docs",
        "listen": listen_address(),
        "upstream": f"http://127.0.0.1:{group['port']}",
        "idle": {
            "probe": {"type": "command", **command("idle")},
            "after_seconds": group["after_seconds"],
            "poll_seconds": 1,
            "timeout_seconds": 5,
        },
        "wake": {"min_awake_seconds": 0},
        "start": command("start"),
        "stop": command("stop"),
        "ready": {
            "probe": {"type": "command", **command("ready")},
            "absent_probe": command("absent"),
            "deadline_seconds": 25,
        },
        "on_boot": "restore",
    }


@unittest.skipUnless(
    os.getenv("SLEEPI_COMPOSE_TRIAL") == "1",
    "requires local Docker and python:3.13-slim",
)
class LiveCompose(unittest.IsolatedAsyncioTestCase):
    async def test_lifecycle(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        group = plan()
        commands = project(root, group)
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(root)))

        async def docker(*args):
            return await asyncio.to_thread(
                subprocess.run, [*commands, *args], check=True, timeout=60
            )

        self.addAsyncCleanup(docker, "down", "-t", "2")
        await docker("create", "--pull", "never")
        await docker("up", "-d", "--no-deps", "--wait", "db", "peer")
        settings = service(root, group)
        write_config(root, [settings])
        services = load_config(root / "sleepi.json")
        store = StateStore(root / "state")
        events = root / "events"

        def actions():
            return events.read_text().splitlines()[2:]

        initial = events.read_text().splitlines()
        self.assertEqual(set(initial), {"start db", "start peer"})

        async def wait(state):
            async def observed():
                row = (await operator_snapshot(services))[0]
                return row if row["state"] == state else None

            try:
                return await eventually(observed, 35)
            except TimeoutError:
                self.fail((state, (root / "daemon.log").read_text(), actions()))

        async with (
            daemon(root, "--state-dir", str(store.directory)),
            client() as session,
        ):
            url = "http://" + settings["listen"]
            await wait("asleep")
            self.assertEqual(actions(), [])

            async def wake():
                async with session.post(
                    url + WAKE,
                    data={"return_to": "/", "seconds": "0"},
                    allow_redirects=False,
                ) as r:
                    self.assertEqual(r.status, 303)

            failure = root / "fail-queue"
            failure.touch()
            await asyncio.gather(wake(), wake())
            row = await wait("failed")
            self.assertIn("failed", row["reason"].lower())
            self.assertEqual(actions(), ["start queue"])
            self.assertEqual(
                compose.status(
                    (await asyncio.to_thread(compose.inspect, group))["queue"]
                ),
                "unhealthy",
            )
            failure.unlink()

            async def recovered():
                return (
                    compose.status(
                        (await asyncio.to_thread(compose.inspect, group))["queue"]
                    )
                    == "healthy"
                )

            await eventually(recovered, 15)
            await asyncio.gather(wake(), wake())
            await wait("ready")
            async with session.get(url) as result:
                self.assertEqual(await result.text(), "retained")
            await asyncio.sleep(4)
            self.assertEqual(actions(), ["start queue", "start worker", "start app"])
            await wait("ready")
            self.assertTrue((root / "working").exists())
            self.assertIn('"decision": "defer"', (root / "daemon.log").read_text())
            (root / "busy").unlink()
            await wait("asleep")
            verify_cycle(actions())
            self.assertEqual((root / "result").read_text(), "RETAINED")
        # Partial stop/start observations must preserve the durable intent and
        # prevent replay, including when a saved boot differs from the host.
        settings["ready"]["deadline_seconds"] = 2
        write_config(root, [settings])
        services = load_config(root / "sleepi.json")
        await docker("start", "--wait", "queue")
        self.assertEqual(actions()[-1], "start queue")
        for transition, stable in (("starting", "asleep"), ("stopping", "ready")):
            if transition == "stopping":
                await asyncio.to_thread(compose.run, group, "start")
                await docker("stop", "app")
            for boot in (read_boot_id(), uuid4()):
                saved = SavedState(boot, stable, transition)
                store.save("docs", saved)
                before = actions()
                async with daemon(root, "--state-dir", str(store.directory)):
                    row = await wait("unavailable")
                    self.assertFalse(row["can_wake"])
                    self.assertIn("Recovery", row["reason"])
                    self.assertEqual(store.load("docs"), saved)
                    self.assertEqual(actions(), before)
        await asyncio.to_thread(compose.run, group, "start")
        async with client() as session, session.get(settings["upstream"]) as result:
            self.assertEqual(await result.text(), "retained")
        await asyncio.to_thread(compose.run, group, "stop")
        await asyncio.to_thread(compose.run, group, "absent")
        self.assertEqual(
            actions()[6:],
            [
                "start queue",
                "start worker",
                "start app",
                "stop app",
                "start app",
                "stop app",
                "stop worker",
                "stop queue",
            ],
        )
        final = await asyncio.to_thread(compose.inspect, group)
        for name in ("peer", "db"):
            self.assertEqual(compose.status(final[name]), "healthy")
        self.assertEqual((root / "sentinel").read_text(), "retained")
        self.assertEqual((root / "result").read_text(), "RETAINED")
        self.assertFalse({"stop db", "stop peer"}.intersection(actions()))
