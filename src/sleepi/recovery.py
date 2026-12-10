"""Decide what startup may do with saved state and a live observation."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from .state import SavedState, StateReadError, WakeHold

# A readiness failure alone is "unknown". An "absent" observation must rule out
# a surviving launcher or an upstream that is still coming up.
UpstreamObservation = Literal["ready", "absent", "unknown"]


@dataclass(frozen=True)
class RestartDecision:
    action: Literal["adopt_ready", "adopt_asleep", "wait", "start", "stop"]
    reason: Literal[
        "same_boot",
        "interrupted_start",
        "interrupted_stop",
        "new_boot",
        "unknown_boot",
        "missing",
        "invalid",
        "unreadable",
    ]
    wake_hold: WakeHold | None = None


def decide_restart(
    saved: SavedState | StateReadError,
    *,
    boot_id: UUID | None,
    on_boot: Literal["awake", "asleep", "restore"],
    observed: UpstreamObservation,
    now_ns: int,
) -> RestartDecision:
    """Return a decision without probing, writing state, or running commands.

    A known first initialization can honor an explicit policy. After a
    reboot restore targets the prior confirmed stable state. A same-boot
    restart reconciles by observation and never repeats the saved action.
    Same-boot ready observations retain the hold for the configured service.
    Keep probing a waiting service within a bounded recovery window, with
    this original record, before publishing recovery failure or a stable state.
    """
    apply_policy = False
    same_boot = None
    target = None
    if isinstance(saved, StateReadError):
        reason = saved.kind
        apply_policy = saved.kind == "missing" and boot_id is not None
    elif boot_id is None:
        reason = "unknown_boot"
    elif saved.boot_id != boot_id:
        reason = "new_boot"
        apply_policy = True
        target = saved.stable
    else:
        same_boot = saved
        if saved.transition == "starting":
            reason = "interrupted_start"
        elif saved.transition == "stopping":
            reason = "interrupted_stop"
        else:
            reason = "same_boot"

    if apply_policy and on_boot != "restore":
        target = "ready" if on_boot == "awake" else "asleep"
    if observed == "unknown":
        return RestartDecision("wait", reason)
    if observed == "absent":
        return RestartDecision("start" if target == "ready" else "adopt_asleep", reason)
    if target == "asleep":
        return RestartDecision("stop", reason)

    hold = None
    if same_boot is not None:
        hold = same_boot.wake_hold
        if same_boot.pending_wake_seconds is not None:
            # Readiness is confirmed now for the first time since admission.
            hold = WakeHold(same_boot.pending_wake_seconds, now_ns)
    return RestartDecision("adopt_ready", reason, hold)
