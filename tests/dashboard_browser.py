"""Run with python -m tests.dashboard_browser in an installed Sleepi + Playwright env."""

import asyncio
import os
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import ClientConnectionError, web
from playwright.async_api import async_playwright, expect

from .daemon_support import (
    action_count,
    client,
    configured_service,
    daemon,
    eventually,
    listen_address,
    serve,
)
from .support import CLI, write_config


async def exercise(root):
    requests = []

    async def upstream(request):
        requests.append(request.raw_path)
        return web.Response(text="fixture")

    async with AsyncExitStack() as stack:
        base = await stack.enter_async_context(serve(upstream))
        services = [configured_service(root, name, base) for name in ("alpha", "beta")]
        for service in services:
            name = service["id"]
            service["wake"] = {"min_awake_seconds": 37}
            service["ready"] = {
                "probe": {"type": "command", "argv": ["test", "-f", name + "-ready"]},
                "absent_probe": {"argv": ["test", "!", "-f", name + "-ready"]},
                "deadline_seconds": 3,
            }
            extra = (
                "Path('alpha-ready').touch()"
                if name == "alpha"
                else "raise SystemExit(7)"
            )
            service["start"]["argv"][2] += extra
        write_config(root, services)
        supervisor = await stack.enter_async_context(daemon(root))
        session = await stack.enter_async_context(client())
        listen = listen_address()
        url = "http://" + listen
        # Inspect only the fixture process's listening sockets, including the default port.
        if Path("/proc/net/tcp").exists():

            async def only_front_doors():
                proc = Path(f"/proc/{supervisor.pid}")
                try:
                    sockets = {os.readlink(fd) for fd in (proc / "fd").iterdir()}
                except FileNotFoundError:
                    return False
                ports = {
                    int(row[1].split(":")[1], 16)
                    for table in ("tcp", "tcp6")
                    if (proc / "net" / table).exists()
                    for line in (proc / "net" / table).read_text().splitlines()[1:]
                    if (row := line.split())[3] == "0A"
                    and f"socket:[{row[9]}]" in sockets
                }
                return ports == {int(s["listen"].split(":")[1]) for s in services}

            await eventually(only_front_doors, timeout=8)
        try:
            await session.get(url)
        except ClientConnectionError:
            pass
        else:
            raise AssertionError("operator port already open")
        process = await asyncio.create_subprocess_exec(
            CLI,
            "dashboard",
            "--config",
            str(root / "sleepi.json"),
            "--listen",
            listen,
            cwd=root,
        )
        try:

            async def available():
                try:
                    async with session.get(url) as result:
                        return result.status == 200
                except ClientConnectionError:
                    return False

            await eventually(available, timeout=8)
            pw = await stack.enter_async_context(async_playwright())
            browser = await pw.chromium.launch(
                executable_path=os.environ.get("CHROMIUM_BIN")
            )
            stack.push_async_callback(browser.close)
            page = await browser.new_page(viewport={"width": 375, "height": 750})

            def records():
                return {
                    p.name: p.read_bytes()
                    for p in (root / "sleepi.json.state").glob("*.json")
                }

            before = records()
            assert len(before) == 2
            await page.goto(url)
            a, b = [
                page.get_by_role("article").filter(
                    has=page.get_by_role("heading", name=n)
                )
                for n in ("alpha", "beta")
            ]
            wake = a.get_by_role("button")
            await expect(wake).to_be_enabled()
            await page.reload()
            await expect(wake).to_be_enabled()
            assert await page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth"
            )
            reply = await page.request.get(url + "/api/wake?id=alpha&seconds=9")
            assert reply.status == 405
            assert not requests and not any(
                action_count(root, s["id"]) for s in services
            )

            async def replay(route):
                await route.fulfill(json={"poll": "prior-poll", "services": []})

            await page.route("**/api/status?*", replay)
            await expect(wake).to_be_disabled()
            await expect(
                page.get_by_text("Dashboard status unavailable.", exact=False)
            ).to_be_visible()
            await page.unroute("**/api/status?*", replay)
            await expect(wake).to_be_enabled()

            await a.get_by_role("spinbutton").fill("-1")
            await wake.click()
            assert not await a.get_by_role("spinbutton").evaluate(
                "el => el.validity.valid"
            )
            assert not any(
                action_count(root, s["id"], action)
                for s in services
                for action in ("start", "stop")
            )
            assert records() == before
            await a.get_by_role("spinbutton").fill("90")
            await wake.click()
            await expect(a.get_by_text("ready", exact=True)).to_be_visible()
            assert action_count(root, "alpha") == 1 and action_count(root, "beta") == 0
            await b.get_by_role("button").click()
            await expect(b.get_by_text("failed", exact=True)).to_be_visible()
            assert action_count(root, "beta") == 1
            assert not requests
            visitor = "http://" + services[0]["listen"]
            reply = await page.request.post(
                visitor + "/api/wake", data={"id": "beta", "seconds": 8}
            )
            assert await reply.text() == "fixture" and requests == ["/api/wake"]
            assert action_count(root, "beta") == 1
            supervisor.terminate()
            await supervisor.wait()
            await expect(b.locator("dd").first).to_have_text("daemon unreachable")
            await expect(b.get_by_role("button")).to_be_disabled()
            await expect(a.get_by_role("button")).to_be_disabled()
            await expect(a.locator("dd").first).to_have_text("daemon unreachable")
            await stack.enter_async_context(daemon(root))
            await expect(a.locator("dd").first).to_have_text("ready")
            assert action_count(root, "alpha") == action_count(root, "beta") == 1
            print(
                "Browser passed: passive views, stale replay, targeted success/failure, visitor isolation, disconnect and reconnect."
            )
        finally:
            if process.returncode is None:
                process.terminate()
                await process.wait()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        asyncio.run(exercise(Path(folder)))
