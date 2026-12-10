"""Own the configured front doors for the life of the foreground daemon."""

import asyncio
import os
import signal
from contextlib import AsyncExitStack
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, web

from .config import ServiceConfig
from .lifecycle import ServiceLifecycle
from .proxy import HttpProxy


class FrontDoor:
    def __init__(self, config: ServiceConfig, client: ClientSession):
        self.lifecycle = ServiceLifecycle(config, client)
        self.proxy = HttpProxy(config.upstream, client)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        if self.lifecycle.state == "ready":
            return await self.proxy.forward(request)
        return web.Response(status=503, text="Upstream unavailable.\n")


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
            app = web.Application()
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
