"""Readiness and lifecycle state for one configured service."""

import asyncio
import logging
import os
import signal
import sys
from typing import Literal

from aiohttp import ClientError, ClientSession

from .config import Command, HttpProbe, ServiceConfig

LOGGER = logging.getLogger(__name__)
READINESS_POLL_SECONDS = 0.2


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
        raise CommandError(f"could not run command ({type(exc).__name__})") from exc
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
        self.state: Literal["checking", "asleep", "starting", "ready", "failed"] = (
            "checking"
        )
        self.startup_error: str | None = None
        self.ready_generation = 0
        self._transition: asyncio.Task | None = None

    def observe_initial_readiness(self) -> None:
        self._transition = asyncio.create_task(self._observe_initial_readiness())

    async def _observe_initial_readiness(self) -> None:
        try:
            async with asyncio.timeout(self._startup_timeout):
                ready = await is_ready(self.client, self.config.ready.probe)
        except TimeoutError:
            ready = False
        self.state = "ready" if ready else "asleep"

    @property
    def _startup_timeout(self) -> float:
        return min(self.config.ready.deadline_seconds, sys.float_info.max)

    def begin_wake(self) -> bool:
        """Admit one explicit wake while on the front door's event loop."""
        if self.state not in ("asleep", "failed"):
            return False
        self.state = "starting"
        self.startup_error = None
        self._transition = asyncio.create_task(self._wake())
        return True

    async def _wake(self) -> None:
        try:
            async with asyncio.timeout(self._startup_timeout):
                await run_command(self.config.start)
                while not await is_ready(self.client, self.config.ready.probe):
                    await asyncio.sleep(READINESS_POLL_SECONDS)
        except CommandError as exc:
            self._fail(f"Start command failed ({exc}).")
        except TimeoutError:
            self._fail("Startup timed out.")
        else:
            self.ready_generation += 1
            self.state = "ready"

    def _fail(self, message: str) -> None:
        self.startup_error = message
        self.state = "failed"
        LOGGER.warning("Service %r: %s", self.config.id, message)

    def connection_lost(self, generation: int) -> None:
        if self.state == "ready" and self.ready_generation == generation:
            self.state = "asleep"

    async def close(self) -> None:
        if self._transition is not None:
            if not self._transition.cancelling():
                self._transition.cancel()
            await asyncio.gather(self._transition, return_exceptions=True)
