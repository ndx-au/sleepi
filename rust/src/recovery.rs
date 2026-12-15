//! Startup recovery policy matching `src/sleepi/recovery.py` at `2bf28fc`.

use crate::config::OnBoot;
use crate::state::{
    SavedState, StableState, StateReadError, StateReadErrorKind, Transition, WakeHold,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UpstreamObservation {
    Ready,
    Absent,
    Unknown,
}

impl UpstreamObservation {
    pub fn as_str(&self) -> &'static str {
        match self {
            UpstreamObservation::Ready => "ready",
            UpstreamObservation::Absent => "absent",
            UpstreamObservation::Unknown => "unknown",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RestartAction {
    AdoptReady,
    AdoptAsleep,
    Wait,
    Start,
    Stop,
}

impl RestartAction {
    pub fn as_str(&self) -> &'static str {
        match self {
            RestartAction::AdoptReady => "adopt_ready",
            RestartAction::AdoptAsleep => "adopt_asleep",
            RestartAction::Wait => "wait",
            RestartAction::Start => "start",
            RestartAction::Stop => "stop",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RestartReason {
    SameBoot,
    InterruptedStart,
    InterruptedStop,
    NewBoot,
    UnknownBoot,
    Missing,
    Invalid,
    Unreadable,
}

impl RestartReason {
    pub fn as_str(&self) -> &'static str {
        match self {
            RestartReason::SameBoot => "same_boot",
            RestartReason::InterruptedStart => "interrupted_start",
            RestartReason::InterruptedStop => "interrupted_stop",
            RestartReason::NewBoot => "new_boot",
            RestartReason::UnknownBoot => "unknown_boot",
            RestartReason::Missing => "missing",
            RestartReason::Invalid => "invalid",
            RestartReason::Unreadable => "unreadable",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RestartDecision {
    pub action: RestartAction,
    pub reason: RestartReason,
    pub wake_hold: Option<WakeHold>,
}

pub fn decide_restart(
    saved: Result<&SavedState, &StateReadError>,
    boot_id: Option<&str>,
    on_boot: OnBoot,
    observed: UpstreamObservation,
    now_ns: u64,
) -> RestartDecision {
    let mut apply_policy = false;
    let mut same_boot: Option<&SavedState> = None;
    let mut target: Option<StableState> = None;

    let reason = match saved {
        Err(err) => {
            apply_policy = err.kind == StateReadErrorKind::Missing && boot_id.is_some();
            match err.kind {
                StateReadErrorKind::Missing => RestartReason::Missing,
                StateReadErrorKind::Invalid => RestartReason::Invalid,
                StateReadErrorKind::Unreadable => RestartReason::Unreadable,
            }
        }
        Ok(state) => match boot_id {
            None => RestartReason::UnknownBoot,
            Some(bid) if state.boot_id != bid => {
                apply_policy = true;
                target = state.stable;
                RestartReason::NewBoot
            }
            Some(_) => {
                same_boot = Some(state);
                match state.transition {
                    Some(Transition::Starting) => RestartReason::InterruptedStart,
                    Some(Transition::Stopping) => RestartReason::InterruptedStop,
                    None => RestartReason::SameBoot,
                }
            }
        },
    };

    if apply_policy && on_boot != OnBoot::Restore {
        target = Some(if on_boot == OnBoot::Awake {
            StableState::Ready
        } else {
            StableState::Asleep
        });
    }

    if observed == UpstreamObservation::Unknown {
        return RestartDecision {
            action: RestartAction::Wait,
            reason,
            wake_hold: None,
        };
    }
    if observed == UpstreamObservation::Absent {
        return RestartDecision {
            action: if target == Some(StableState::Ready) {
                RestartAction::Start
            } else {
                RestartAction::AdoptAsleep
            },
            reason,
            wake_hold: None,
        };
    }
    if target == Some(StableState::Asleep) {
        return RestartDecision {
            action: RestartAction::Stop,
            reason,
            wake_hold: None,
        };
    }

    let mut hold = None;
    if let Some(sb) = same_boot {
        hold = sb.wake_hold.clone();
        if let Some(pending) = sb.pending_wake_seconds {
            hold = Some(WakeHold::new(pending, now_ns));
        }
    }
    RestartDecision {
        action: RestartAction::AdoptReady,
        reason,
        wake_hold: hold,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn restart_matrix_matches_python() {
        let boot1 = "550e8400-e29b-41d4-a716-446655440000";
        let boot2 = "660e8400-e29b-41d4-a716-446655440000";

        let missing = StateReadError {
            kind: StateReadErrorKind::Missing,
            detail: "no file".into(),
        };
        let d = decide_restart(
            Err(&missing),
            Some(boot1),
            OnBoot::Awake,
            UpstreamObservation::Absent,
            100,
        );
        assert_eq!(d.action, RestartAction::Start);
        assert_eq!(d.reason, RestartReason::Missing);

        // New boot with restore targets prior stable state
        let saved_ready =
            SavedState::new(boot1.into(), Some(StableState::Ready), None, None, None).unwrap();
        let d_restore = decide_restart(
            Ok(&saved_ready),
            Some(boot2),
            OnBoot::Restore,
            UpstreamObservation::Absent,
            100,
        );
        assert_eq!(d_restore.action, RestartAction::Start);
        assert_eq!(d_restore.reason, RestartReason::NewBoot);

        // Interrupted start observed ready converts pending_wake_seconds to WakeHold(pending, now_ns)
        let saved_int = SavedState::new(
            boot1.into(),
            Some(StableState::Asleep),
            Some(Transition::Starting),
            None,
            Some(120),
        )
        .unwrap();
        let d_int = decide_restart(
            Ok(&saved_int),
            Some(boot1),
            OnBoot::Asleep,
            UpstreamObservation::Ready,
            5_000_000_000,
        );
        assert_eq!(d_int.action, RestartAction::AdoptReady);
        assert_eq!(d_int.reason, RestartReason::InterruptedStart);
        assert_eq!(d_int.wake_hold, Some(WakeHold::new(120, 5_000_000_000)));
    }
}
