"""Readiness and lifecycle state for one configured service."""

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from time import monotonic_ns
from typing import Literal

from aiohttp import ClientError, ClientSession

from .config import Command, HttpProbe, ServiceConfig

LOGGER = logging.getLogger(__name__)
READINESS_POLL_SECONDS = 0.2
NS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True)
class WakeAttempt:
    number: int
    seconds: int
    admitted_ns: int
    ready_ns: int | None = None

    @property
    def deadline_ns(self) -> int | None:
        if self.ready_ns is None:
            return None
        return self.ready_ns + self.seconds * NS_PER_SECOND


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
    def __init__(
        self,
        config: ServiceConfig,
        client: ClientSession,
        *,
        clock_ns: Callable[[], int] = monotonic_ns,
    ):
        self.config = config
        self.client = client
        self.clock_ns = clock_ns
        self.state: Literal["checking", "asleep", "starting", "ready", "failed"] = (
            "checking"
        )
        self.startup_error: str | None = None
        self.ready_generation = 0
        self.wake_attempt: WakeAttempt | None = None
        self._attempt_number = 0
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

    def begin_wake(self, seconds: int) -> bool:
        """Admit one explicit wake while on the front door's event loop."""
        if self.state not in ("asleep", "failed"):
            return False
        self._attempt_number += 1
        attempt = WakeAttempt(self._attempt_number, seconds, self.clock_ns())
        self.wake_attempt = attempt
        self.state = "starting"
        self.startup_error = None
        self._log_wake("admitted", attempt, admitted_ns=attempt.admitted_ns)
        self._transition = asyncio.create_task(self._wake(attempt))
        return True

    async def _wake(self, attempt: WakeAttempt) -> None:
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
            attempt = replace(attempt, ready_ns=self.clock_ns())
            self.ready_generation += 1
            self.wake_attempt = attempt
            self.state = "ready"
            self._log_wake(
                "ready",
                attempt,
                ready_ns=attempt.ready_ns,
                deadline_ns=str(Decimal(attempt.deadline_ns)),
            )

    def _log_wake(self, event: str, attempt: WakeAttempt, **timing) -> None:
        LOGGER.info(
            "sleepi wake %s",
            json.dumps(
                {
                    "service": self.config.id,
                    "attempt": attempt.number,
                    "event": event,
                    "seconds": attempt.seconds,
                    **timing,
                }
            ),
        )

    def _fail(self, message: str) -> None:
        self.startup_error = message
        self.state = "failed"
        LOGGER.warning("Service %r: %s", self.config.id, message)

    def connection_lost(self, generation: int) -> None:
        if self.state == "ready" and self.ready_generation == generation:
            self.state = "asleep"
            self.wake_attempt = None

    def remaining_min_awake_seconds(self) -> int | None:
        """Return remaining whole seconds rounded up for a known ready session."""
        if self.state != "ready":
            return None
        deadline = self.wake_attempt.deadline_ns if self.wake_attempt else None
        if deadline is None:
            return 0
        remaining_ns = max(0, deadline - self.clock_ns())
        return (remaining_ns + NS_PER_SECOND - 1) // NS_PER_SECOND

    async def close(self) -> None:
        if self._transition is not None:
            if not self._transition.cancelling():
                self._transition.cancel()
            await asyncio.gather(self._transition, return_exceptions=True)
