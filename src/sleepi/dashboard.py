"""Opt-in HTTP operator console. All observations and mutations use operator IPC."""

import asyncio
import ipaddress
import re

from aiohttp import web

from . import operator
from .config import ServiceConfig
from .dashboard_page import PAGE, SCRIPT


def _listener(listen):
    match = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|localhost|[0-9.]+):([0-9]{1,5})", listen)
    if not match or not 1 <= int(match[2]) <= 65535:
        raise ValueError(
            "dashboard listener must be a private IP:port or localhost:port"
        )
    host = match[1].strip("[]")
    if host != "localhost":
        address = ipaddress.ip_address(host)
        private = (
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "100.64.0.0/10",
            "fc00::/7",
        )
        if not (
            address.is_loopback
            or any(address in ipaddress.ip_network(n) for n in private)
        ):
            raise ValueError(
                "dashboard listener must be loopback or a private network address"
            )
        host = str(address)
    port = int(match[2])
    authority = f"[{host}]" if ":" in host else host
    return host, port, authority if port == 80 else f"{authority}:{port}"


def dashboard_app(services, authority):
    by_id = {service.id: service for service in services}

    @web.middleware
    async def boundary(request, handler):
        hosts = request.headers.getall("Host", [])
        origins = request.headers.getall("Origin", [])
        if (
            hosts != [authority]
            or (origins or request.method == "POST")
            and origins != [f"http://{authority}"]
        ):
            raise web.HTTPForbidden()
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise web.HTTPForbidden()
        return await handler(request)

    async def headers(request, response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
        )

    async def index(request):
        return web.Response(text=PAGE, content_type="text/html")

    async def script(request):
        return web.Response(text=SCRIPT, content_type="application/javascript")

    async def snapshot(request):
        nonce = request.query.get("poll", "")
        if not re.fullmatch(r"[a-zA-Z0-9-]{1,80}", nonce):
            raise web.HTTPBadRequest(text="Missing poll identifier")
        rows = await operator.operator_snapshot(services)
        return web.json_response({"poll": nonce, "services": rows})

    async def wake(request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="Expected JSON") from None
        if not isinstance(body, dict) or set(body) != {"id", "seconds"}:
            raise web.HTTPBadRequest(text="Expected a service ID and seconds")
        service = by_id.get(body["id"]) if isinstance(body["id"], str) else None
        if service is None:
            raise web.HTTPNotFound(text="Unknown service")
        seconds = body["seconds"]
        if type(seconds) is not int or not 0 <= seconds <= 9007199254740991:
            raise web.HTTPBadRequest(text="Use a nonnegative whole number of seconds")
        try:
            await operator.operator_wake(service, seconds)
        except ValueError as exc:
            raise web.HTTPConflict(text=str(exc)) from None
        except OSError:
            raise web.HTTPServiceUnavailable(text="daemon unreachable") from None
        return web.Response(status=202, text="Wake accepted")

    app = web.Application(middlewares=[boundary], client_max_size=4096)
    app.on_response_prepare.append(headers)
    app.router.add_get("/", index)
    app.router.add_get("/dashboard.js", script)
    app.router.add_get("/api/status", snapshot)
    app.router.add_post("/api/wake", wake)
    return app


async def run_dashboard(
    services: tuple[ServiceConfig, ...], listen: str = "127.0.0.1:8765"
) -> None:
    host, port, authority = _listener(listen)
    runner = web.AppRunner(dashboard_app(services, authority), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port).start()
        await asyncio.Future()
    finally:
        await runner.cleanup()
