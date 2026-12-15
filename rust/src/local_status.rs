//! Local operator status schema and cancellation eligibility classification
//! matching `src/sleepi/local_status.py` at `2bf28fc`.

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const LOCAL_STATUS_SCHEMA: u64 = 1;
pub const NDU_PROTOCOL_PIN: &str = "09d0941";

pub const LIFECYCLE_STATES: &[&str] = &[
    "checking",
    "asleep",
    "starting",
    "ready",
    "failed",
    "stopping",
    "unavailable",
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PendingWait {
    pub identity: String,
    pub generation: u64,
    pub reason: String,
    pub expires_ns: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PendingWaitSnapshot {
    pub identity: String,
    pub generation: u64,
    pub cancellation_eligible: Option<bool>,
    pub reason: String,
    pub expires_ns: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StatusClassification {
    Accept,
    Unknown,
    Reject,
}

impl StatusClassification {
    pub fn as_str(&self) -> &'static str {
        match self {
            StatusClassification::Accept => "accept",
            StatusClassification::Unknown => "unknown",
            StatusClassification::Reject => "reject",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CancelClassification {
    Accept,
    Reject,
}

impl CancelClassification {
    pub fn as_str(&self) -> &'static str {
        match self {
            CancelClassification::Accept => "accept",
            CancelClassification::Reject => "reject",
        }
    }
}

pub fn pending_wait_eligible(wait: Option<&PendingWaitSnapshot>) -> bool {
    matches!(
        wait,
        Some(PendingWaitSnapshot {
            cancellation_eligible: Some(true),
            ..
        })
    )
}

pub fn classify_status(row: &Value) -> StatusClassification {
    let Some(obj) = row.as_object() else {
        return StatusClassification::Reject;
    };
    let freshness = obj.get("freshness").and_then(Value::as_str);
    let state = obj.get("state").and_then(Value::as_str);
    if freshness == Some("unsupported") || state == Some("unsupported") {
        return StatusClassification::Unknown;
    }
    if obj.get("schema").and_then(Value::as_u64) != Some(LOCAL_STATUS_SCHEMA) {
        return StatusClassification::Unknown;
    }
    if state == Some("unreachable") || freshness == Some("unknown") {
        return StatusClassification::Unknown;
    }
    let Some(st) = state else {
        return StatusClassification::Reject;
    };
    if !LIFECYCLE_STATES.contains(&st) {
        return StatusClassification::Reject;
    }
    match obj.get("pending_wait") {
        None | Some(Value::Null) => StatusClassification::Accept,
        Some(Value::Object(wait)) => {
            if !wait.contains_key("cancellation_eligible") {
                return StatusClassification::Reject;
            }
            match wait.get("cancellation_eligible") {
                Some(Value::Null) | Some(Value::Bool(_)) => {}
                _ => return StatusClassification::Reject,
            }
            let id_ok = wait
                .get("identity")
                .and_then(Value::as_str)
                .map(|s| !s.is_empty())
                .unwrap_or(false);
            let gen_ok = wait
                .get("generation")
                .and_then(Value::as_u64)
                .map(|g| g >= 1)
                .unwrap_or(false);
            let reason_ok = wait.get("reason").and_then(Value::as_str).is_some();
            let exp_ok = wait.get("expires_ns").and_then(Value::as_u64).is_some();
            if id_ok && gen_ok && reason_ok && exp_ok {
                StatusClassification::Accept
            } else {
                StatusClassification::Reject
            }
        }
        _ => StatusClassification::Reject,
    }
}

/// Consumer-facing cancel outcome against a revalidated wait snapshot.
pub fn classify_cancel(
    wait_identity: &str,
    wait_generation: u64,
    current_wait: Option<&PendingWaitSnapshot>,
) -> CancelClassification {
    let Some(wait) = current_wait else {
        return CancelClassification::Reject;
    };
    if wait.identity == wait_identity
        && wait.generation == wait_generation
        && wait.cancellation_eligible == Some(true)
    {
        CancelClassification::Accept
    } else {
        CancelClassification::Reject
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classify_cancel_requires_exact_match_and_true_eligibility() {
        let wait = PendingWaitSnapshot {
            identity: "abc".into(),
            generation: 2,
            cancellation_eligible: Some(true),
            reason: "waiting".into(),
            expires_ns: 999,
        };
        assert_eq!(
            classify_cancel("abc", 2, Some(&wait)),
            CancelClassification::Accept
        );
        assert_eq!(
            classify_cancel("wrong", 2, Some(&wait)),
            CancelClassification::Reject
        );
        assert_eq!(
            classify_cancel("abc", 1, Some(&wait)),
            CancelClassification::Reject
        );
        let ineligible = PendingWaitSnapshot {
            cancellation_eligible: Some(false),
            ..wait
        };
        assert_eq!(
            classify_cancel("abc", 2, Some(&ineligible)),
            CancelClassification::Reject
        );
        assert_eq!(
            classify_cancel("abc", 2, None),
            CancelClassification::Reject
        );
    }
}
