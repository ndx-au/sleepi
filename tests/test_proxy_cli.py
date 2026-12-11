import asyncio
import gzip
import json
import os
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory

from aiohttp import ClientError, ClientPayloadError, web
from yarl import URL

from sleepi.proxy import HttpProxy

from .daemon_support import (
    WATCHDOG,
    action_count,
    client,
    configured_service,
    daemon,
    eventually,
    running_fixture,
    serve,
)
from .support import CLI, fixture_args, reports, write_config

UPLOAD = (b"first upload part", b" + second upload part")
DOWNLOAD = (b"first response part", b" + second response part")
ENCODED = gzip.compress(b"written gzip bytes")


class Application:
    def __init__(self, name):
        self.name = name
        self.upload_first = asyncio.Event()
        self.download_first = asyncio.Event()
        self.finish_download = asyncio.Event()
        self.requests = []

    async def __call__(self, request):
        path = request.path.removeprefix("/base")
        self.requests.append(request.raw_path)
        match path:
            case "/health":
                return web.Response(status=204)
            case "/app":
                return web.Response(
                    content_type="text/html",
                    text=f'<h1>{self.name}</h1><script src="/asset.js"></script>',
                )
            case "/asset.js":
                return web.Response(
                    content_type="text/javascript",
                    text=f"document.body.dataset.app = '{self.name}'",
                )
            case "/redirect":
                return web.Response(
                    status=307, headers={"Location": "/app"}, text="follow manually"
                )
            case "/error":
                return web.Response(
                    status=503,
                    text=f"{self.name} application error",
                    headers={"Retry-After": "17"},
                )
            case "/encoded":
                return web.Response(
                    status=206,
                    body=ENCODED,
                    headers=[
                        ("Content-Encoding", "gzip"),
                        ("Set-Cookie", "one=1; Path=/"),
                        ("Set-Cookie", "two=2; Path=/"),
                        ("Connection", "X-Upstream-Hop"),
                        ("X-Upstream-Hop", "remove me"),
                    ],
                )
            case "/upload":
                first = await request.content.readexactly(len(UPLOAD[0]))
                self.upload_first.set()
                return web.Response(body=first + await request.read())
            case "/download":
                response = web.StreamResponse()
                await response.prepare(request)
                await response.write(DOWNLOAD[0])
                self.download_first.set()
                await self.finish_download.wait()
                await response.write(DOWNLOAD[1])
                return response
            case "/abort":
                request.transport.abort()
                return web.Response()
            case "/truncate":
                response = web.StreamResponse(headers={"Content-Length": "99"})
                await response.prepare(request)
                await response.write(DOWNLOAD[0])
                self.download_first.set()
                await self.finish_download.wait()
                request.transport.abort()
                return response
            case _:
                return web.json_response(
                    {
                        "name": self.name,
                        "method": request.method,
                        "target": request.raw_path,
                        "body": (await request.read()).hex(),
                        "content_encoding": request.headers.get("Content-Encoding"),
                        "hop": request.headers.get("X-Client-Hop"),
                    },
                    status=201,
                )


async def check_result(root, *args):
    args = fixture_args(args)
    process = await asyncio.create_subprocess_exec(
        CLI,
        "--check",
        *args,
        cwd=root,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 8)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    return CompletedProcess(
        [CLI, "--check", *args], process.returncode, stdout.decode(), stderr.decode()
    )


class ProxyCLI(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def fixture(self):
        a, b = Application("app A"), Application("app B")
        async with running_fixture(a, b) as (root, services, session, process):
            a_url, b_url = (f"http://{item['listen']}" for item in services)
            await self.wait_ready(session, a_url)
            await self.wait_ready(session, b_url)
            yield root, services, session, a, b, a_url, b_url
            self.assertIsNone(process.returncode, (root / "daemon.log").read_text())
            self.assert_actions(root)

    async def wait_ready(self, session, origin):
        async def response_ready():
            try:
                async with session.get(origin + "/app") as response:
                    return response.status == 200
            except ClientError:
                return False

        await eventually(response_ready)

    def assert_actions(self, root):
        self.assertEqual(
            [
                action_count(root, app, action)
                for app in ("A", "B")
                for action in ("start", "stop")
            ],
            [0, 0, 0, 0],
        )

    async def assert_b(self, session, b_url):
        async with asyncio.timeout(WATCHDOG):
            async with session.get(b_url + "/app") as response:
                self.assertEqual(response.status, 200)
                self.assertIn("<h1>app B</h1>", await response.text())

    async def test_proxy_routes_and_preserves_http(self):
        async with self.fixture() as (_, _, session, a, _, a_url, b_url):
            await self.assert_b(session, b_url)
            target = "/echo/%2f%23?name=%2B&name=%252B"
            async with session.post(
                URL(a_url + target, encoded=True),
                data=ENCODED,
                headers={
                    "Content-Encoding": "gzip",
                    "Connection": "X-Client-Hop",
                    "X-Client-Hop": "remove me",
                },
            ) as response:
                self.assertEqual(response.status, 201)
                self.assertEqual(
                    await response.json(),
                    {
                        "name": "app A",
                        "method": "POST",
                        "target": target,
                        "body": ENCODED.hex(),
                        "content_encoding": "gzip",
                        "hop": None,
                    },
                )
            async with session.get(
                a_url + "/redirect", allow_redirects=False
            ) as response:
                self.assertEqual(response.status, 307)
                self.assertEqual(response.headers["Location"], "/app")
                self.assertEqual(await response.text(), "follow manually")
            async with session.get(a_url + "/error") as response:
                self.assertEqual(response.status, 503)
                self.assertEqual(response.headers["Retry-After"], "17")
                self.assertEqual(await response.text(), "app A application error")
            async with session.get(a_url + "/encoded") as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Content-Encoding"], "gzip")
                self.assertEqual(
                    response.headers.getall("Set-Cookie"),
                    ["one=1; Path=/", "two=2; Path=/"],
                )
                self.assertNotIn("X-Upstream-Hop", response.headers)
                self.assertEqual(await response.read(), ENCODED)
            async with session.head(a_url + "/encoded") as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(int(response.headers["Content-Length"]), len(ENCODED))
                self.assertEqual(await response.read(), b"")
            self.assertIn(target, a.requests)

    async def test_installed_cli_explicit_config_and_prefixed_target(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            async with (
                serve(Application("default")) as a,
                serve(Application("explicit")) as b,
                client() as session,
            ):
                service = configured_service(root, "default", a)
                explicit = configured_service(
                    root, "explicit", b, listen=service["listen"]
                )
                explicit["upstream"] += "/base/?fixed=%2b"
                write_config(root, [service])
                write_config(root, [explicit], "chosen.json")
                async with daemon(root, "--config", "chosen.json"):
                    origin = f"http://{service['listen']}"
                    await self.wait_ready(session, origin)
                    async with session.get(
                        URL(origin + "/echo/%2f?q=%23", encoded=True)
                    ) as response:
                        result = await response.json()
                        self.assertEqual(result["name"], "explicit")
                        self.assertEqual(
                            result["target"],
                            "/base/echo/%2f?fixed=%2b&q=%23",
                        )
                process = await asyncio.create_subprocess_exec(
                    CLI,
                    "--config",
                    "missing.json",
                    cwd=root,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await asyncio.wait_for(process.communicate(), WATCHDOG)
                self.assertEqual(process.returncode, 1)
                self.assertIn(b"config error", stderr)
                self.assertIn(b"missing.json", stderr)

    async def test_configured_unicode_prefix_is_encoded_before_forwarding(self):
        async def echo(request):
            return web.Response(text=request.raw_path)

        mixed_target = (
            "/base/%C3%A9/%2f/%41/echo/%2f?fixed=%2b%2f&label=%C3%A9t%C3%A9&q=%23"
        )
        async with serve(echo) as upstream, client() as session:
            for prefix, expected in (
                (
                    "/base/é?fixed=été",
                    "/base/%C3%A9/echo/%2f?fixed=%C3%A9t%C3%A9&q=%23",
                ),
                ("/base/%C3%A9/%2f/%41?fixed=%2b%2f&label=%C3%A9t%C3%A9", mixed_target),
                ("/base/é/%2f/%41?fixed=%2b%2f&label=été", mixed_target),
            ):
                with self.subTest(prefix=prefix), TemporaryDirectory() as folder:
                    root = Path(folder)
                    service = configured_service(root, "unicode", upstream)
                    service["upstream"] += prefix
                    write_config(root, [service])
                    target = URL(
                        f"http://{service['listen']}/echo/%2f?q=%23", encoded=True
                    )

                    async def fetch(target=target):
                        try:
                            async with session.get(target) as response:
                                return (
                                    (response.status, await response.text())
                                    if response.status != 503
                                    else False
                                )
                        except ClientError:
                            return False

                    async with daemon(root):
                        self.assertEqual(await eventually(fetch), (200, expected))

    async def test_configured_upstream_preserves_authority_semantics(self):
        async with client() as session:
            for host, expected in (
                ("TÉST.example", "xn--tst-bma.example"),
                ("[::1]", "[::1]"),
            ):
                with self.subTest(host=host):
                    upstream = HttpProxy(
                        f"http://é%41:p%3a@{host}:8080/é/%2f?tag=%41", session
                    ).upstream
                    self.assertEqual(
                        upstream.raw_authority, f"%C3%A9%41:p%3a@{expected}:8080"
                    )
                    self.assertEqual(upstream.user, "éA")
                    self.assertEqual(upstream.password, "p:")

    async def test_upload_first_bytes_arrive_before_client_eof(self):
        async with self.fixture() as (_, _, session, a, _, a_url, b_url):
            release = asyncio.Event()

            async def body():
                yield UPLOAD[0]
                await release.wait()
                yield UPLOAD[1]

            async def upload():
                async with session.post(a_url + "/upload", data=body()) as response:
                    self.assertEqual(response.status, 200)
                    return await response.read()

            task = asyncio.create_task(upload())
            try:
                try:
                    await asyncio.wait_for(a.upload_first.wait(), WATCHDOG)
                except TimeoutError:
                    self.fail(
                        "Upstream did not see first upload part before client EOF"
                    )
                self.assertFalse(release.is_set())
                await self.assert_b(session, b_url)
            finally:
                release.set()
                received = await task
            self.assertEqual(received, b"".join(UPLOAD))

    async def test_response_first_bytes_arrive_before_upstream_eof(self):
        async with self.fixture() as (_, _, session, a, _, a_url, b_url):

            async def download():
                async with session.get(a_url + "/download") as response:
                    self.assertEqual(response.status, 200)
                    first = await response.content.readexactly(len(DOWNLOAD[0]))
                    self.assertEqual(first, DOWNLOAD[0])
                    self.assertTrue(a.download_first.is_set())
                    self.assertFalse(a.finish_download.is_set())
                    await self.assert_b(session, b_url)
                    a.finish_download.set()
                    return first + await response.read()

            try:
                self.assertEqual(
                    await asyncio.wait_for(download(), WATCHDOG), b"".join(DOWNLOAD)
                )
            except TimeoutError:
                self.fail("Client did not see first response part before upstream EOF")
            finally:
                a.finish_download.set()

    async def test_transport_failures_leave_the_proxy_responsive(self):
        async with self.fixture() as (_, _, session, a, _, a_url, b_url):
            async with asyncio.timeout(WATCHDOG):
                async with session.get(a_url + "/abort") as response:
                    self.assertEqual(response.status, 503)
                    self.assertEqual(await response.text(), "Upstream unavailable.\n")
                self.assertEqual(a.requests.count("/abort"), 1)
                async with session.get(a_url + "/truncate") as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(
                        await response.content.readexactly(len(DOWNLOAD[0])),
                        DOWNLOAD[0],
                    )
                    await self.assert_b(session, b_url)
                    a.finish_download.set()
                    with self.assertRaises(ClientPayloadError):
                        await response.read()
                await self.wait_ready(session, a_url)
                await self.assert_b(session, b_url)

    async def test_check_with_daemon_listeners_occupied_is_read_only(self):
        async with self.fixture() as (root, services, session, _, _, a_url, b_url):
            for service in services:
                service["idle"]["probe"]["argv"][2] = (
                    "print('{\"idle_seconds\": 1800}')"
                )
            write_config(root, services)
            chosen = json.loads((root / "sleepi.json").read_text())["services"]
            for service in chosen:
                service["id"] += "-explicit"
            write_config(root, chosen, "chosen.json")
            state = root / "sleepi.state.json"
            for seeded in (True, False):
                with self.subTest(seeded=seeded):
                    if seeded:
                        state.write_bytes(b"prior state\n")
                    else:
                        state.unlink()
                    for args, suffix in [
                        ((), ""),
                        (("--config", "chosen.json"), "-explicit"),
                    ]:
                        result = await check_result(root, *args)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stderr, "")
                        observations = reports(result)
                        self.assertEqual(
                            [report["id"] for report in observations],
                            ["A" + suffix, "B" + suffix],
                        )
                        for observation in observations:
                            self.assertEqual(observation["idle_after_seconds"], 1800)
                            self.assertEqual(observation["idle_seconds"], 1800)
                            self.assertEqual(
                                observation["remaining_min_awake_seconds"], "unknown"
                            )
                            self.assertEqual(
                                observation["request_veto_active"], "unknown"
                            )
                            self.assertEqual(observation["decision"], "conditional")
                    self.assertEqual(state.exists(), seeded)
                    if seeded:
                        self.assertEqual(state.read_bytes(), b"prior state\n")
            chosen[0]["idle"]["probe"]["argv"] = [
                sys.executable,
                "-c",
                "raise SystemExit(17)",
            ]
            write_config(root, chosen, "chosen.json")
            result = await check_result(root, "--config", "chosen.json")
            self.assertEqual(result.returncode, 1)
            self.assertIn("command exited with status 17", result.stderr)
            self.assertEqual(
                [report["decision"] for report in reports(result)],
                ["defer", "conditional"],
            )
            self.assertFalse(state.exists())
            await self.wait_ready(session, a_url)
            await self.assert_b(session, b_url)

    @unittest.skipUnless(
        os.environ.get("SLEEPI_CHROMIUM"),
        "set SLEEPI_CHROMIUM for installed Chromium gates",
    )
    async def test_real_browser_keeps_each_front_door_origin(self):
        from playwright.async_api import async_playwright

        async with (
            self.fixture() as (_, _, _, _, _, a_url, b_url),
            async_playwright() as playwright,
        ):
            browser = await playwright.chromium.launch(
                executable_path=os.environ["SLEEPI_CHROMIUM"]
            )
            try:
                page = await browser.new_page()
                for origin, name in [(a_url, "app A"), (b_url, "app B")]:
                    async with page.expect_response(
                        origin + "/asset.js", timeout=5000
                    ) as asset:
                        await page.goto(origin + "/app", timeout=5000)
                    self.assertEqual((await asset.value).status, 200)
                    self.assertEqual(page.url, origin + "/app")
                    self.assertEqual(await page.locator("h1").text_content(), name)
                    self.assertEqual(
                        await page.locator("body").get_attribute("data-app"), name
                    )
            finally:
                await browser.close()
