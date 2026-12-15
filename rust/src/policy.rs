//! Shared shutdown policy matching `src/sleepi/policy.py` at `2bf28fc`.

use crate::config::IdlePolicy;

#[derive(Debug, Clone, PartialEq)]
#[derive(Default)]
pub struct ShutdownObservations {
    pub idle_seconds: Option<u64>,
    pub remaining_min_awake_seconds: Option<f64>,
    pub request_veto_active: Option<bool>,
    pub request_veto_revision: Option<u64>,
    pub request_activity_changed: bool,
}


#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShutdownOutcome {
    Defer,
    Conditional,
    Eligible,
}

impl ShutdownOutcome {
    pub fn as_str(&self) -> &'static str {
        match self {
            ShutdownOutcome::Defer => "defer",
            ShutdownOutcome::Conditional => "conditional",
            ShutdownOutcome::Eligible => "eligible",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShutdownDecision {
    pub outcome: ShutdownOutcome,
    pub reasons: Vec<&'static str>,
}

/// Evaluate one poll from caller-supplied observations without taking action.
pub fn decide_shutdown(
    policy: &IdlePolicy,
    observations: &ShutdownObservations,
) -> ShutdownDecision {
    let Some(idle) = observations.idle_seconds else {
        return ShutdownDecision {
            outcome: ShutdownOutcome::Defer,
            reasons: vec!["Idle probe failed."],
        };
    };
    if idle == 0 {
        return ShutdownDecision {
            outcome: ShutdownOutcome::Defer,
            reasons: vec!["Service is active now."],
        };
    }
    if idle < policy.after_seconds {
        return ShutdownDecision {
            outcome: ShutdownOutcome::Defer,
            reasons: vec!["Observed idle time is below the threshold."],
        };
    }

    let remaining = observations.remaining_min_awake_seconds;
    let veto_active = observations.request_veto_active;
    if let Some(rem) = remaining
        && rem > 0.0 {
            return ShutdownDecision {
                outcome: ShutdownOutcome::Defer,
                reasons: vec!["Minimum-awake interval remains."],
            };
        }
    if policy.veto_inflight_requests && veto_active == Some(true) {
        return ShutdownDecision {
            outcome: ShutdownOutcome::Defer,
            reasons: vec!["An in-flight HTTP request vetoes shutdown."],
        };
    }
    if policy.veto_inflight_requests && observations.request_activity_changed {
        return ShutdownDecision {
            outcome: ShutdownOutcome::Defer,
            reasons: vec!["HTTP activity changed during the final idle check."],
        };
    }

    let mut conditions = Vec::new();
    if remaining.is_none() {
        conditions.push("Minimum-awake interval must have expired.");
    }
    if policy.veto_inflight_requests && veto_active.is_none() {
        conditions.push("No in-flight HTTP request may veto shutdown.");
    }
    if !conditions.is_empty() {
        return ShutdownDecision {
            outcome: ShutdownOutcome::Conditional,
            reasons: conditions,
        };
    }
    ShutdownDecision {
        outcome: ShutdownOutcome::Eligible,
        reasons: vec!["All shutdown conditions are met."],
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{CommandSpec, ProbeSpec};

    fn policy(after_seconds: u64, veto: bool) -> IdlePolicy {
        IdlePolicy {
            probe: ProbeSpec::Command(CommandSpec {
                argv: vec!["/bin/true".to_string()],
            }),
            after_seconds,
            poll_seconds: 60,
            timeout_seconds: 5,
            veto_inflight_requests: veto,
        }
    }

    #[test]
    fn truth_table_matches_python() {
        let p = policy(60, true);
        assert_eq!(
            decide_shutdown(&p, &ShutdownObservations::default()),
            ShutdownDecision {
                outcome: ShutdownOutcome::Defer,
                reasons: vec!["Idle probe failed."],
            }
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(0),
                    ..Default::default()
                }
            )
            .outcome,
            ShutdownOutcome::Defer
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(59),
                    ..Default::default()
                }
            )
            .outcome,
            ShutdownOutcome::Defer
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(60),
                    remaining_min_awake_seconds: Some(1.0),
                    request_veto_active: Some(false),
                    ..Default::default()
                }
            )
            .reasons,
            vec!["Minimum-awake interval remains."]
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(60),
                    remaining_min_awake_seconds: Some(0.0),
                    request_veto_active: Some(true),
                    ..Default::default()
                }
            )
            .reasons,
            vec!["An in-flight HTTP request vetoes shutdown."]
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(60),
                    remaining_min_awake_seconds: Some(0.0),
                    request_veto_active: Some(false),
                    request_activity_changed: true,
                    ..Default::default()
                }
            )
            .reasons,
            vec!["HTTP activity changed during the final idle check."]
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(60),
                    remaining_min_awake_seconds: None,
                    request_veto_active: None,
                    ..Default::default()
                }
            ),
            ShutdownDecision {
                outcome: ShutdownOutcome::Conditional,
                reasons: vec![
                    "Minimum-awake interval must have expired.",
                    "No in-flight HTTP request may veto shutdown.",
                ],
            }
        );
        assert_eq!(
            decide_shutdown(
                &p,
                &ShutdownObservations {
                    idle_seconds: Some(60),
                    remaining_min_awake_seconds: Some(0.0),
                    request_veto_active: Some(false),
                    ..Default::default()
                }
            ),
            ShutdownDecision {
                outcome: ShutdownOutcome::Eligible,
                reasons: vec!["All shutdown conditions are met."],
            }
        );
    }
}
