"""Own the configured front doors for the life of the foreground daemon."""

import asyncio
import os
import signal
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, web
from aiohttp.web_urldispatcher import _default_expect_handler

from .config import ServiceConfig
from .lifecycle import ServiceLifecycle
from .mesh_share import serve_mesh_summary
from .operator import _snapshot, serve_operator
from .policy import ShutdownObservations
from .proxy import HttpProxy, UpstreamUnreachable, websocket_handshake
from .state import StateStore, read_boot_id
from .status import serve_status
from .wake_page import WAKE_PATH, return_path, wake_page

WAKE_ADMISSION = "sleepi.wake_admission"


class FrontDoor:
    def __init__(
        self,
        config: ServiceConfig,
        client: ClientSession,
        daemon_instance: str,
        store: StateStore,
        boot_id: UUID | None,
    ):
        self.lifecycle = ServiceLifecycle(
            config,
            client,
            daemon_instance=daemon_instance,
            store=store,
            boot_id=boot_id,
        )
        self.proxy = HttpProxy(config.upstream, client)

    async def expect_request(self, request: web.Request) -> None:
        if request.method == "POST" and request.rel_url.path == WAKE_PATH:
            # Capture admission before aiohttp acknowledges the headers and
            # yields while sending the interim response.
            request[WAKE_ADMISSION] = self.lifecycle.wake_admission
        await _default_expect_handler(request)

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
        admission = request.get(WAKE_ADMISSION, self.lifecycle.wake_admission)
        form = await request.post()
        target = return_path(form.get("return_to"))
        if admission is not None and admission == self.lifecycle.wake_admission:
            values = form.getall("seconds", [])
            try:
                if (
                    len(values) != 1
                    or not values[0].isascii()
                    or not values[0].isdecimal()
                ):
                    raise ValueError
                seconds = int(values[0])
            except ValueError:
                return wake_page(
                    self.lifecycle,
                    target,
                    validation_error="Enter a nonnegative whole number of seconds.",
                )
            self.lifecycle.begin_wake(seconds)
        # Resolve on this origin first. The browser then removes the dot
        # segment, preserving the slashes of the original application path.
        location = f"/.{target}" if target.startswith("//") else target
        return web.Response(
            status=303, headers={"Location": location, "Cache-Control": "no-store"}
        )

    def shutdown_observations(self, idle_seconds: int | None) -> ShutdownObservations:
        return ShutdownObservations(
            idle_seconds,
            remaining_min_awake_seconds=self.lifecycle.remaining_min_awake_seconds(),
            request_veto_active=self.proxy.inflight_requests > 0,
            request_veto_revision=self.proxy.veto_revision,
        )

    def current_poll(self) -> tuple[dict, int] | None:
        return self.lifecycle.current_poll(self.proxy.veto_revision)


async def run_daemon(
    services: tuple[ServiceConfig, ...],
    state_dir: Path,
    *,
    mesh_share: bool = False,
) -> None:
    async with AsyncExitStack() as stack:
        store = stack.enter_context(StateStore.open(state_dir))
        try:
            boot_id = read_boot_id()
        except (OSError, ValueError):
            boot_id = None
        front_doors = []
        daemon_instance = uuid4().hex
        for service in services:
            client = await stack.enter_async_context(
                ClientSession(
                    auto_decompress=False,
                    cookie_jar=DummyCookieJar(),
                    timeout=ClientTimeout(total=None, connect=5, sock_read=30),
                    middlewares=(websocket_handshake,),
                )
            )
            front_door = FrontDoor(service, client, daemon_instance, store, boot_id)
            front_doors.append(front_door)
            app = web.Application(client_max_size=16 * 1024)
            app.router.add_route(
                "*",
                "/{path:.*}",
                front_door.handle,
                expect_handler=front_door.expect_request,
            )
            runner = web.AppRunner(
                app,
                auto_decompress=False,
                handler_cancellation=True,
                shutdown_timeout=2,
                access_log=None,
            )
            await runner.setup()
            stack.push_async_callback(runner.cleanup)
            address = urlsplit(f"//{service.listen}")
            await web.TCPSite(runner, address.hostname, address.port).start()

        for front_door in front_doors:
            await stack.enter_async_context(
                serve_status(front_door.lifecycle.config, front_door.current_poll)
            )

            await stack.enter_async_context(
                serve_operator(front_door.lifecycle, front_door.current_poll)
            )

        async def mesh_rows() -> list[dict]:
            return [
                _snapshot(door.lifecycle, door.current_poll) for door in front_doors
            ]

        await stack.enter_async_context(
            serve_mesh_summary(mesh_rows, enabled=mesh_share)
        )

        async def close_lifecycles() -> None:
            await asyncio.gather(*(door.lifecycle.close() for door in front_doors))

        stack.push_async_callback(close_lifecycles)
        stop = asyncio.Event()
        if os.name == "posix":
            loop = asyncio.get_running_loop()
            loop.add_signal_handler(signal.SIGTERM, stop.set)
            stack.callback(loop.remove_signal_handler, signal.SIGTERM)
        for front_door in front_doors:
            front_door.lifecycle.begin_recovery()
            front_door.lifecycle.start_idle_polling(front_door.shutdown_observations)
        await stop.wait()
