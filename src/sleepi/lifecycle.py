"""Readiness and lifecycle state for one configured service."""

import asyncio
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from time import monotonic_ns
from typing import Literal

from aiohttp import ClientError, ClientSession

from .commands import CommandError, run_command
from .config import Command, HttpProbe, ServiceConfig
from .policy import ShutdownDecision, ShutdownObservations, decide_shutdown
from .probe import ProbeError, observe_idle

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


@dataclass(frozen=True)
class IdlePoll:
    number: int
    ready_generation: int
    evaluated_ns: int
    observations: ShutdownObservations
    probe_error: dict[str, str] | None
    decision: ShutdownDecision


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
        daemon_instance: str,
        clock_ns: Callable[[], int] = monotonic_ns,
    ):
        self.config = config
        self.client = client
        self.clock_ns = clock_ns
        self.daemon_instance = daemon_instance
        self.state: Literal[
            "checking",
            "asleep",
            "starting",
            "ready",
            "failed",
            "stopping",
            "unavailable",
        ] = "checking"
        self.startup_error: str | None = None
        self.stop_error: str | None = None
        self.ready_generation = 0
        self.wake_attempt: WakeAttempt | None = None
        self.last_idle_poll: IdlePoll | None = None
        self._attempt_number = 0
        self._poll_number = 0
        self._next_idle_poll_ns = 0
        self._transition: asyncio.Task[None] | None = None
        self._idle_worker: asyncio.Task[None] | None = None
        self._closing = False

    def observe_initial_readiness(self) -> None:
        self._transition = asyncio.create_task(self._observe_initial_readiness())

    async def _observe_initial_readiness(self) -> None:
        ready = await self._check_readiness()
        if ready:
            self._mark_ready()
        else:
            self.state = "asleep"

    async def _check_readiness(self) -> bool:
        try:
            async with asyncio.timeout(self._startup_timeout):
                return await is_ready(self.client, self.config.ready.probe)
        except TimeoutError:
            return False

    @property
    def _startup_timeout(self) -> float:
        return min(self.config.ready.deadline_seconds, sys.float_info.max)

    @property
    def can_wake(self) -> bool:
        return not self._closing and self.state in ("asleep", "failed", "unavailable")

    @property
    def wake_admission(self) -> tuple[int, int] | None:
        """Identify the current wakeable state before reading a visitor's form."""
        if self.can_wake:
            return self.ready_generation, self._attempt_number
        return None

    def begin_wake(self, seconds: int) -> bool:
        """Admit one explicit wake while on the front door's event loop."""
        if not self.can_wake:
            return False
        self._attempt_number += 1
        attempt = WakeAttempt(self._attempt_number, seconds, self.clock_ns())
        self.wake_attempt = attempt
        self.state = "starting"
        self.startup_error = None
        self.stop_error = None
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
            self.wake_attempt = attempt
            self._mark_ready()
            self._log_wake(
                "ready",
                attempt,
                ready_ns=attempt.ready_ns,
                deadline_ns=str(Decimal(attempt.deadline_ns)),
            )

    def _mark_ready(self) -> None:
        self.ready_generation += 1
        self.last_idle_poll = None
        self.state = "ready"

    def start_idle_polling(
        self, observations: Callable[[int | None], ShutdownObservations]
    ) -> None:
        self._idle_worker = asyncio.create_task(self._poll_idle(observations))

    async def _poll_idle(
        self, observations: Callable[[int | None], ShutdownObservations]
    ) -> None:
        interval = min(self.config.idle.poll_seconds, sys.float_info.max)
        interval_ns = self.config.idle.poll_seconds * NS_PER_SECOND
        while not self._closing:
            # Wait one interval after work ends. Slow probes and stops never
            # accumulate ticks that could authorize a later transition.
            self._next_idle_poll_ns = monotonic_ns() + interval_ns
            await asyncio.sleep(interval)
            if not self._closing and self.state == "ready":
                await self._evaluate_idle(observations)

    async def _evaluate_idle(
        self, observations: Callable[[int | None], ShutdownObservations]
    ) -> None:
        generation = self.ready_generation
        self.last_idle_poll = None
        error = None
        try:
            idle_seconds = await observe_idle(self.config.idle)
        except ProbeError as exc:
            idle_seconds = None
            error = {"kind": exc.kind, "message": str(exc)}

        if (
            self._closing
            or self.state != "ready"
            or generation != self.ready_generation
        ):
            return

        # Proxy admission, observation, and committing to stop all run on
        # this event loop. Do not yield between sampling the veto and stopping.
        observed = observations(idle_seconds)
        decision = decide_shutdown(self.config.idle, observed)
        self._poll_number += 1
        poll = IdlePoll(
            self._poll_number, generation, self.clock_ns(), observed, error, decision
        )
        self.last_idle_poll = poll
        LOGGER.log(
            logging.WARNING if poll.probe_error else logging.INFO,
            "sleepi idle %s",
            json.dumps(self._poll_report(poll)),
        )
        if decision.outcome == "eligible":
            self.state = "stopping"
            self.last_idle_poll = None
            await self._stop()

    def current_poll(self, veto_revision: int) -> tuple[dict, int] | None:
        poll = self.last_idle_poll
        now = monotonic_ns()
        if (
            poll is None
            or self.state != "ready"
            or poll.ready_generation != self.ready_generation
            or now >= self._next_idle_poll_ns
            or (
                self.config.idle.veto_inflight_requests
                and poll.observations.request_veto_revision != veto_revision
            )
        ):
            return None

        expires_ns = min(self._next_idle_poll_ns, 2**63 - 1)
        if poll.observations.remaining_min_awake_seconds:
            wake_deadline = self.wake_attempt.deadline_ns if self.wake_attempt else None
            if wake_deadline is None:
                return None
            awake_ns = wake_deadline - self.clock_ns()
            if awake_ns <= 0:
                return None
            expires_ns = min(expires_ns, now + awake_ns)
        return self._poll_report(poll), expires_ns

    def _poll_report(self, poll: IdlePoll) -> dict:
        return {
            "service": self.config.id,
            "daemon_instance": self.daemon_instance,
            "poll": poll.number,
            "ready_generation": poll.ready_generation,
            "evaluated_ns": poll.evaluated_ns,
            "idle_seconds": poll.observations.idle_seconds,
            "idle_after_seconds": self.config.idle.after_seconds,
            "remaining_min_awake_seconds": poll.observations.remaining_min_awake_seconds,
            "veto_inflight_requests": self.config.idle.veto_inflight_requests,
            "request_veto_active": poll.observations.request_veto_active,
            "probe_error": poll.probe_error,
            "decision": poll.decision.outcome,
            "decision_reasons": poll.decision.reasons,
        }

    async def _stop(self) -> None:
        try:
            await run_command(self.config.stop)
        except CommandError as exc:
            self.stop_error = f"Stop command failed ({exc})."
            LOGGER.warning("Service %r: %s", self.config.id, self.stop_error)
            if await self._check_readiness():
                self._mark_ready()
            else:
                self.wake_attempt = None
                self.state = "unavailable"
        else:
            self.stop_error = None
            self.wake_attempt = None
            self.state = "asleep"
            LOGGER.info("Service %r: Stop command succeeded.", self.config.id)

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
            self.last_idle_poll = None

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
        self._closing = True
        self.last_idle_poll = None
        tasks = [
            task for task in (self._transition, self._idle_worker) if task is not None
        ]
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
