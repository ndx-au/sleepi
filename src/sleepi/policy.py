"""Shared shutdown policy for a successful or failed probe and runtime observations."""

from dataclasses import dataclass
from typing import Literal

from .config import IdlePolicy


@dataclass(frozen=True)
class ShutdownObservations:
    idle_seconds: int | None
    remaining_min_awake_seconds: float | None = None
    request_veto_active: bool | None = None
    request_veto_revision: int | None = None
    request_activity_changed: bool = False


@dataclass(frozen=True)
class ShutdownDecision:
    outcome: Literal["defer", "conditional", "eligible"]
    reasons: tuple[str, ...]


def decide_shutdown(
    policy: IdlePolicy, observations: ShutdownObservations
) -> ShutdownDecision:
    """Evaluate one poll from caller-supplied observations without taking action."""
    idle = observations.idle_seconds
    if idle is None:
        return ShutdownDecision("defer", ("Idle probe failed.",))
    if idle == 0:
        return ShutdownDecision("defer", ("Service is active now.",))
    if idle < policy.after_seconds:
        return ShutdownDecision(
            "defer", ("Observed idle time is below the threshold.",)
        )

    remaining = observations.remaining_min_awake_seconds
    veto_active = observations.request_veto_active
    if remaining is not None and remaining > 0:
        return ShutdownDecision("defer", ("Minimum-awake interval remains.",))
    if policy.veto_inflight_requests and veto_active is True:
        return ShutdownDecision(
            "defer", ("An in-flight HTTP request vetoes shutdown.",)
        )

    if policy.veto_inflight_requests and observations.request_activity_changed:
        return ShutdownDecision(
            "defer", ("HTTP activity changed during the final idle check.",)
        )

    conditions = []
    if remaining is None:
        conditions.append("Minimum-awake interval must have expired.")
    if policy.veto_inflight_requests and veto_active is None:
        conditions.append("No in-flight HTTP request may veto shutdown.")
    if conditions:
        return ShutdownDecision("conditional", tuple(conditions))
    return ShutdownDecision("eligible", ("All shutdown conditions are met.",))
