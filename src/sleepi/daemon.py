"""Own the configured front doors for the life of the foreground daemon."""

import asyncio
import os
import signal
from contextlib import AsyncExitStack
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, web

from .config import ServiceConfig
from .lifecycle import ServiceLifecycle
from .proxy import HttpProxy, UpstreamUnreachable
from .wake_page import WAKE_PATH, return_path, wake_page


class FrontDoor:
    def __init__(self, config: ServiceConfig, client: ClientSession):
        self.lifecycle = ServiceLifecycle(config, client)
        self.proxy = HttpProxy(config.upstream, client)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        if request.rel_url.path == WAKE_PATH:
            if request.method == "POST":
                return await self.wake(request)
            return web.Response(status=405, headers={"Allow": "POST"})
        if self.lifecycle.state == "ready":
            generation = self.lifecycle.ready_generation
            try:
                return await self.proxy.forward(request)
            except UpstreamUnreachable:
                self.lifecycle.connection_lost(generation)
                if self.lifecycle.state == "ready":
                    return web.Response(status=503, text="Upstream unavailable.\n")
        return wake_page(self.lifecycle, return_path(request.raw_path))

    async def wake(self, request: web.Request) -> web.Response:
        if request.content_type != "application/x-www-form-urlencoded":
            return web.Response(status=415, text="Submit the Sleepi wake form.\n")
        form = await request.post()
        target = return_path(form.get("return_to"))
        self.lifecycle.begin_wake()
        return web.Response(
            status=303, headers={"Location": target, "Cache-Control": "no-store"}
        )


async def run_daemon(services: tuple[ServiceConfig, ...]) -> None:
    async with AsyncExitStack() as stack:
        front_doors = []
        for service in services:
            client = await stack.enter_async_context(
                ClientSession(
                    auto_decompress=False,
                    cookie_jar=DummyCookieJar(),
                    timeout=ClientTimeout(total=None, connect=5, sock_read=30),
                )
            )
            front_door = FrontDoor(service, client)
            front_doors.append(front_door)
            app = web.Application(client_max_size=16 * 1024)
            app.router.add_route("*", "/{path:.*}", front_door.handle)
            runner = web.AppRunner(
                app,
                auto_decompress=False,
                handler_cancellation=True,
                shutdown_timeout=2,
            )
            await runner.setup()
            stack.push_async_callback(runner.cleanup)
            stack.push_async_callback(front_door.lifecycle.close)
            address = urlsplit(f"//{service.listen}")
            await web.TCPSite(runner, address.hostname, address.port).start()

        for front_door in front_doors:
            front_door.lifecycle.observe_initial_readiness()

        stop = asyncio.Event()
        if os.name == "posix":
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGTERM, stop.set)
            stack.callback(loop.remove_signal_handler, signal.SIGTERM)
        await stop.wait()
