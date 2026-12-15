"""Readiness and lifecycle state for one configured service."""

import asyncio
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from time import monotonic, monotonic_ns
from typing import Literal
from uuid import UUID, uuid4

from aiohttp import ClientError, ClientSession

from .admission import AdmissionError, Reservation, reserve
from .commands import CommandError, run_command
from .config import Command, HttpProbe, ServiceConfig
from .policy import ShutdownDecision, ShutdownObservations, decide_shutdown
from .probe import ProbeError, observe_idle
from .recovery import UpstreamObservation, decide_restart
from .state import SavedState, StateStore, Transition, WakeHold

LOGGER = logging.getLogger(__name__)
READINESS_POLL_SECONDS = 0.2
NS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True)
class WakeAttempt:
    number: int
    seconds: int
    admitted_ns: int


@dataclass(frozen=True)
class IdlePoll:
    number: int
    ready_generation: int
    evaluated_ns: int
    observations: ShutdownObservations
    probe_error: dict[str, str] | None
    decision: ShutdownDecision


@dataclass(frozen=True)
class PendingWait:
    """One coalesced capacity wait visible to local status and cancel."""

    identity: str
    generation: int
    reason: str
    expires_ns: int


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
        store: StateStore,
        boot_id: UUID | None,
        clock_ns: Callable[[], int] = monotonic_ns,
    ):
        self.config = config
        self.client = client
        self.clock_ns = clock_ns
        self.daemon_instance = daemon_instance
        self.store = store
        self.boot_id = boot_id
        self._saved: SavedState | None = None
        self.lifecycle_error: str | None = None
        self._confirmed_absent = False
        self.state: Literal[
            "checking",
            "asleep",
            "starting",
            "ready",
            "failed",
            "stopping",
            "unavailable",
        ] = "checking"
        self.lifecycle_reason = "Checking upstream readiness and saved state."
        self.startup_error: str | None = None
        self.stop_error: str | None = None
        self.ready_generation = 0
        self.wake_hold: WakeHold | None = None
        self.last_idle_poll: IdlePoll | None = None
        self._attempt_number = 0
        self._poll_number = 0
        self._next_idle_poll_ns = 0
        self._transition: asyncio.Task[None] | None = None
        self._idle_worker: asyncio.Task[None] | None = None
        self._closing = False
        self.waiting_capacity = False
        self._wait_generation = 0
        self.pending_wait: PendingWait | None = None
        self._cleared_wait: tuple[PendingWait, str] | None = None

    def begin_recovery(self) -> None:
        self.state = "checking"
        self.lifecycle_reason = "Checking upstream readiness and saved state."
        self.startup_error = None
        self.stop_error = None
        self.last_idle_poll = None
        self._transition = asyncio.create_task(self._recover())

    async def _recover(self) -> None:
        saved = await asyncio.to_thread(self.store.load, self.config.id)
        if isinstance(saved, SavedState):
            self._saved = saved
            if saved.boot_id == self.boot_id and saved.transition == "starting":
                self.lifecycle_reason = "Reconciling an interrupted start."
                self.state = "starting"
        elif saved.kind != "missing":
            self._block_lifecycle(f"Saved state is {saved.kind}: {saved.detail}")
        if self.boot_id is None:
            self._block_lifecycle("Boot identity is unavailable.")

        observed: UpstreamObservation = "unknown"
        try:
            async with asyncio.timeout(self._startup_timeout):
                while (observed := await self._observe_upstream()) == "unknown":
                    await asyncio.sleep(READINESS_POLL_SECONDS)
        except TimeoutError:
            pass
        decision = decide_restart(
            saved,
            boot_id=self.boot_id,
            on_boot=self.config.on_boot,
            observed=observed,
            now_ns=self.clock_ns(),
        )
        LOGGER.info(
            "sleepi recovery %s",
            json.dumps(
                {
                    "service": self.config.id,
                    "daemon_instance": self.daemon_instance,
                    "boot_id": str(self.boot_id) if self.boot_id else None,
                    "on_boot": self.config.on_boot,
                    "observation": observed,
                    "reason": decision.reason,
                    "action": decision.action,
                }
            ),
        )
        if decision.action == "wait":
            self.startup_error = "Recovery could not confirm readiness or absence."
            self.state = "unavailable"
            self._confirmed_absent = False
        elif decision.action == "adopt_ready":
            self.lifecycle_reason = "Recovery confirmed upstream readiness."
            await self._confirm_ready(decision.wake_hold)
        elif decision.action == "adopt_asleep":
            self.lifecycle_reason = "Recovery confirmed the upstream is absent."
            await self._confirm_asleep()
        elif decision.action == "start":
            self.lifecycle_reason = "Boot policy requested an awake service."
            self.state = "starting"
            await self._start()
        elif decision.action == "stop":
            self.lifecycle_reason = "Boot policy requested a sleeping service."
            self.state = "stopping"
            self.wake_hold = None
            await self._stop()

    async def _observe_upstream(self) -> UpstreamObservation:
        if await is_ready(self.client, self.config.ready.probe):
            return "ready"
        absent_probe = self.config.ready.absent_probe
        if absent_probe is not None and await is_ready(self.client, absent_probe):
            return "absent"
        return "unknown"

    def _block_lifecycle(self, message: str) -> None:
        self.lifecycle_error = "Lifecycle actions are disabled until state is repaired."
        LOGGER.warning("Service %r: %s", self.config.id, message)

    async def _publish(self, record: SavedState) -> bool:
        if self.lifecycle_error:
            return False
        if self._saved == record:
            return True
        # State fsync can stall independently of the other services. A shutdown
        # waits for this publication before releasing the directory lock.
        task = asyncio.create_task(
            asyncio.to_thread(self.store.save, self.config.id, record)
        )
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise
        except (OSError, ValueError) as exc:
            self._block_lifecycle(f"Could not persist state: {exc}")
            return False
        self._saved = record
        return True

    async def _publish_intent(
        self, transition: Transition, attempt: WakeAttempt | None = None
    ) -> bool:
        if self.boot_id is None:
            return False
        return await self._publish(
            SavedState(
                self.boot_id,
                self._saved.stable if self._saved else None,
                transition,
                wake_hold=self.wake_hold if transition == "stopping" else None,
                pending_wake_seconds=attempt.seconds if attempt else None,
            )
        )

    async def _confirm_ready(self, hold: WakeHold | None = None) -> None:
        if self.boot_id is not None:
            await self._publish(SavedState(self.boot_id, "ready", wake_hold=hold))
        self.wake_hold = hold
        self._confirmed_absent = False
        self.ready_generation += 1
        self.last_idle_poll = None
        self.state = "ready"

    async def _confirm_asleep(self, *, stop_failed: bool = False) -> None:
        if self.boot_id is not None:
            await self._publish(SavedState(self.boot_id, "asleep"))
        self.wake_hold = None
        self._confirmed_absent = True
        self.state = "unavailable" if stop_failed else "asleep"

    @property
    def _startup_timeout(self) -> float:
        return min(self.config.ready.deadline_seconds, sys.float_info.max)

    @property
    def can_wake(self) -> bool:
        return (
            not self._closing
            and not self.lifecycle_error
            and (
                (self._confirmed_absent and self.state in ("asleep", "unavailable"))
                or self.state == "failed"
            )
        )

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
        self.lifecycle_reason = (
            "Explicit wake admitted. Waiting for startup and readiness."
        )
        self._attempt_number += 1
        attempt = WakeAttempt(self._attempt_number, seconds, self.clock_ns())
        self.state = "starting"
        self.startup_error = None
        self.stop_error = None
        self._log_wake("admitted", attempt, admitted_ns=attempt.admitted_ns)
        self._transition = asyncio.create_task(self._start(attempt))
        return True

    def _begin_wait(self, wait_seconds: int) -> None:
        self._wait_generation += 1
        wait = PendingWait(
            identity=uuid4().hex,
            generation=self._wait_generation,
            reason="Waiting for startup capacity.",
            expires_ns=self.clock_ns() + wait_seconds * NS_PER_SECOND,
        )
        self.pending_wait = wait
        self._cleared_wait = None
        self.waiting_capacity = True
        self.lifecycle_reason = wait.reason

    def _update_wait_reason(self, reason: str) -> None:
        if self.pending_wait is None:
            return
        self.pending_wait = replace(self.pending_wait, reason=reason)
        self.lifecycle_reason = reason

    def _clear_wait(self, clearance: str) -> None:
        if self.pending_wait is not None:
            self._cleared_wait = (self.pending_wait, clearance)
            self.pending_wait = None
        self.waiting_capacity = False

    def wait_cancellation_eligible(self) -> bool | None:
        """True only for a live pending wait; None when no wait is published."""
        wait = self.pending_wait
        if wait is None:
            return None
        if not self.waiting_capacity or self._transition is None:
            return False
        return wait.expires_ns > self.clock_ns()

    def cancel_wait(self, identity: str, generation: int) -> str | None:
        """Withdraw a matching eligible wait. Return a rejection reason or None."""
        wait = self.pending_wait
        if wait is None:
            if self._cleared_wait is not None:
                cleared, clearance = self._cleared_wait
                if cleared.identity == identity and cleared.generation == generation:
                    if clearance == "expired":
                        return "Wait expired."
                    if clearance == "cancelled":
                        return "Wait already cancelled."
                    if clearance == "completed":
                        return "Wait already completed."
                    return f"Wait no longer pending ({clearance})."
            return "No pending capacity wait."
        if wait.identity != identity:
            return "Wait identity mismatch."
        if wait.generation != generation:
            return "Wait generation mismatch."
        if wait.expires_ns <= self.clock_ns():
            self._clear_wait("expired")
            if self._transition is not None:
                self._transition.cancel()
            return "Wait expired."
        if not self.waiting_capacity or self._transition is None:
            return "Cancellation not eligible."
        transition = self._transition
        self._clear_wait("cancelled")
        if not transition.cancel():
            return "Wait already completed."
        return None

    def _capacity_progress(self, reason: str) -> None:
        self._update_wait_reason(reason)

    async def _start(self, attempt: WakeAttempt | None = None) -> None:
        config = self.config.admission
        if config is None:
            await self._launch(attempt)
            return

        self._begin_wait(config.wait_seconds)
        try:
            async with reserve(
                config,
                self.config.id,
                self.config.ready.deadline_seconds,
                self._capacity_progress,
            ) as reservation:
                self._clear_wait("completed")
                self.lifecycle_reason = "Capacity reserved. Confirming upstream state."
                await self._launch(attempt, reservation)
        except AdmissionError as exc:
            clearance = "expired" if "timed out" in str(exc) else "failed"
            self._clear_wait(clearance)
            self._fail(str(exc), retry=True)
        except asyncio.CancelledError:
            if self._closing:
                raise
            if self.pending_wait is not None:
                self._clear_wait("cancelled")
            self._fail("Capacity wait cancelled.", retry=True)
        finally:
            if self._transition is asyncio.current_task():
                if self.pending_wait is not None:
                    self._clear_wait("cleared")
                else:
                    self.waiting_capacity = False

    async def _launch(
        self, attempt: WakeAttempt | None, reservation: Reservation | None = None
    ) -> None:
        self._confirmed_absent = False
        if not await self._publish_intent("starting", attempt):
            self.state = "unavailable"
            return
        if reservation is not None:
            expires = reservation.expires
            # State publication or a long queue can outlive an observation.
            # Never replay a start until absence is positively confirmed.
            remaining = expires - monotonic() - self._startup_timeout
            observed = "unknown"
            if remaining > 0:
                try:
                    async with asyncio.timeout(remaining):
                        observed = await self._observe_upstream()
                except TimeoutError:
                    pass
            if observed == "ready":
                hold = WakeHold(attempt.seconds, self.clock_ns()) if attempt else None
                await self._confirm_ready(hold)
                self.lifecycle_reason = (
                    "Upstream became ready while waiting for capacity."
                )
                return
            if monotonic() + self._startup_timeout >= expires:
                self._fail("Startup reservation expired before launch.", retry=True)
                return
            if observed != "absent":
                self._fail("Cannot confirm absence before launch.", retry=True)
                return
            await reservation.confirm(self._startup_timeout)
            self.lifecycle_reason = "Capacity reserved. Waiting for readiness."
        try:
            async with asyncio.timeout(self._startup_timeout):
                await run_command(self.config.start)
                while not await is_ready(self.client, self.config.ready.probe):
                    await asyncio.sleep(READINESS_POLL_SECONDS)
        except CommandError as exc:
            self._fail(f"Start command failed ({exc}).", retry=attempt is not None)
        except TimeoutError:
            self._fail("Startup timed out.", retry=attempt is not None)
        else:
            hold = WakeHold(attempt.seconds, self.clock_ns()) if attempt else None
            await self._confirm_ready(hold)
            self.lifecycle_reason = (
                "Explicit wake reached readiness."
                if attempt
                else "Boot policy start reached readiness."
            )
            if attempt is not None and hold is not None:
                self._log_wake(
                    "ready",
                    attempt,
                    ready_ns=hold.ready_ns,
                    deadline_ns=str(Decimal(hold.deadline_ns)),
                )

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
            if not self._closing and not self.lifecycle_error and self.state == "ready":
                await self._evaluate_idle(observations)

    async def _evaluate_idle(
        self, observations: Callable[[int | None], ShutdownObservations]
    ) -> None:
        generation = self.ready_generation
        self.last_idle_poll = None
        # Only a candidate for shutdown needs a second, independent sample.
        # Keep accepting requests while it runs, then commit without yielding.
        revision = None
        for final in (False, True):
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

            observed = observations(idle_seconds)
            if final and observed.request_veto_revision != revision:
                observed = replace(observed, request_activity_changed=True)
            decision = decide_shutdown(self.config.idle, observed)
            if decision.outcome != "eligible":
                break
            revision = observed.request_veto_revision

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
            self.lifecycle_reason = (
                f"Idle for {idle_seconds} seconds (threshold {self.config.idle.after_seconds}); "
                "all shutdown conditions were met."
            )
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
            wake_deadline = self.wake_hold.deadline_ns if self.wake_hold else None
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
            "request_activity_changed": poll.observations.request_activity_changed,
            "probe_error": poll.probe_error,
            "decision": poll.decision.outcome,
            "decision_reasons": poll.decision.reasons,
        }

    async def _stop(self) -> None:
        if not await self._publish_intent("stopping"):
            await self._confirm_ready(self.wake_hold)
            return
        self.stop_error = None
        try:
            await run_command(self.config.stop)
        except CommandError as exc:
            self.stop_error = f"Stop command failed ({exc})."
            LOGGER.warning("Service %r: %s", self.config.id, self.stop_error)
        else:
            if self.config.ready.absent_probe is None:
                # A successful stop without an absence probe is an operator
                # contract that teardown has already completed.
                await self._stop_confirmed()
                return

        observed: UpstreamObservation = "unknown"
        try:
            async with asyncio.timeout(self._startup_timeout):
                observed = await self._observe_upstream()
        except TimeoutError:
            pass
        if observed == "absent" and self.stop_error is None:
            await self._stop_confirmed()
            return
        if self.stop_error is None:
            self.stop_error = "Stop returned successfully without confirming absence."
            LOGGER.warning("Service %r: %s", self.config.id, self.stop_error)
        if observed == "ready":
            await self._confirm_ready(self.wake_hold)
        elif observed == "absent":
            await self._confirm_asleep(stop_failed=True)
        else:
            self._confirmed_absent = False
            self.state = "unavailable"

    async def _stop_confirmed(self) -> None:
        self.stop_error = None
        await self._confirm_asleep()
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

    def _fail(self, message: str, *, retry: bool) -> None:
        self.startup_error = message
        self.state = "failed" if retry else "unavailable"
        LOGGER.warning("Service %r: %s", self.config.id, message)

    def connection_lost(self, generation: int) -> None:
        if self.state == "ready" and self.ready_generation == generation:
            self.begin_recovery()

    def remaining_min_awake_seconds(self) -> int | None:
        """Return remaining whole seconds rounded up for a known ready session."""
        if self.state != "ready":
            return None
        deadline = self.wake_hold.deadline_ns if self.wake_hold else None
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
