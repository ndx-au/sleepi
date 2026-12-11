import asyncio
import signal
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import ClientSession, ClientTimeout, web

from .support import CLI, fixture_args, service_config, write_config

WATCHDOG = 2


def listen_address():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{sock.getsockname()[1]}"


@asynccontextmanager
async def serve(handler, *, address=None):
    sock = socket.socket()
    with sock:
        host, port = address.split(":") if address else ("127.0.0.1", "0")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        app = web.Application()

        async def handle(request):
            return await handler(request)

        app.router.add_route("*", "/{path:.*}", handle)
        runner = web.AppRunner(app, auto_decompress=False, handler_cancellation=True)
        await runner.setup()
        try:
            await web.SockSite(runner, sock).start()
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            await runner.cleanup()


def configured_service(root, service_id, upstream, *, listen=None):
    service = service_config(service_id)
    service.update(
        upstream=upstream,
        listen=listen or listen_address(),
        ready={
            "probe": {"type": "http", "url": upstream + "/health"},
            "deadline_seconds": 3,
        },
    )
    for action in ("start", "stop"):
        service[action]["argv"][2] = (
            "from pathlib import Path\n"
            f"with Path({str(root / f'{service_id}-{action}')!r}).open('a') as log:\n"
            "    log.write('called\\n')\n"
        )
    return service


def action_count(root, service_id, action="start"):
    logfile = root / f"{service_id}-{action}"
    return len(logfile.read_text().splitlines()) if logfile.exists() else 0


async def eventually(predicate, timeout=WATCHDOG):
    async with asyncio.timeout(timeout):
        while not (result := await predicate()):
            await asyncio.sleep(0.025)
        return result


@asynccontextmanager
async def daemon(root, *args, env=None):
    with (root / "daemon.log").open("wb") as log:
        process = await asyncio.create_subprocess_exec(
            CLI, *fixture_args(args), cwd=root, stdout=log, stderr=log, env=env
        )
        try:
            yield process
        finally:
            if process.returncode is None:
                process.send_signal(signal.SIGTERM)
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except TimeoutError:
                    process.kill()
                    await process.wait()
                    raise AssertionError("Daemon did not shut down") from None


def client():
    return ClientSession(
        auto_decompress=False, timeout=ClientTimeout(total=2 * WATCHDOG)
    )


@asynccontextmanager
async def running_fixture(upstream_a, upstream_b):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        async with (
            serve(upstream_a) as a,
            serve(upstream_b) as b,
            client() as session,
        ):
            services = [
                configured_service(root, "A", a),
                configured_service(root, "B", b),
            ]
            write_config(root, services)
            async with daemon(root) as process:
                yield root, services, session, process
