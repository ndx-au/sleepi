"""Readiness and lifecycle state for one configured service."""

import asyncio
import os
import signal
from typing import Literal

from aiohttp import ClientError, ClientSession

from .config import Command, HttpProbe, ServiceConfig


class CommandError(Exception):
    """A configured action could not be run successfully."""


async def run_command(command: Command) -> None:
    """Run argv directly, killing and reaping a cancelled action."""
    try:
        process = await asyncio.create_subprocess_exec(
            *command.argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
    except (OSError, ValueError) as exc:
        raise CommandError(
            f"could not run command ({exc.strerror if isinstance(exc, OSError) else exc})"
        ) from exc
    try:
        status = await process.wait()
    except asyncio.CancelledError:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        await process.wait()
        raise
    if status:
        raise CommandError(f"command exited with status {status}")


async def is_ready(client: ClientSession, probe: Command | HttpProbe) -> bool:
    try:
        if isinstance(probe, Command):
            await run_command(probe)
            return True
        async with client.get(
            probe.url,
            allow_redirects=False,
        ) as response:
            return 200 <= response.status < 300
    except (CommandError, ClientError, TimeoutError, ValueError, UnicodeError):
        return False


class ServiceLifecycle:
    def __init__(self, config: ServiceConfig, client: ClientSession):
        self.config = config
        self.client = client
        self.state: Literal["checking", "asleep", "ready"] = "checking"
        self._transition: asyncio.Task | None = None

    def observe_initial_readiness(self) -> None:
        self._transition = asyncio.create_task(self._observe_initial_readiness())

    async def _observe_initial_readiness(self) -> None:
        try:
            async with asyncio.timeout(self.config.ready.deadline_seconds):
                ready = await is_ready(self.client, self.config.ready.probe)
        except TimeoutError:
            ready = False
        self.state = "ready" if ready else "asleep"

    async def close(self) -> None:
        if self._transition is not None:
            self._transition.cancel()
            await asyncio.gather(self._transition, return_exceptions=True)
