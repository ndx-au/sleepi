//! Activity JSON decoding (rejecting duplicate keys) and idle probe adapters
//! matching `src/sleepi/activity_json.py`, `src/sleepi/activity.py`, and
//! `src/sleepi/probe.py` at `2bf28fc`.

use std::fmt;
use std::time::Duration;

use serde::de::{self, DeserializeSeed, MapAccess, SeqAccess, Visitor};
use serde_json::{Map, Value};

use crate::commands::CommandError;
use crate::config::{IdlePolicy, ProbeSpec};
use crate::traits::{Clock, CommandRunner, HttpProbeClient, HttpProbeError};

pub const CHECKS: &[&str] = &[
    "routes_covered",
    "schedules_covered",
    "workers_covered",
    "transfers_covered",
    "clients_compatible",
    "stop_guarded",
];

/// Strict JSON decoder that rejects duplicate object keys at any depth.
pub fn read_activity_json(data: &[u8]) -> Result<Value, String> {
    let mut de = serde_json::Deserializer::from_slice(data);
    let val = UniqueValueSeed
        .deserialize(&mut de)
        .map_err(|e| e.to_string())?;
    de.end().map_err(|e| e.to_string())?;
    Ok(val)
}

struct UniqueValueSeed;

impl<'de> DeserializeSeed<'de> for UniqueValueSeed {
    type Value = Value;

    fn deserialize<D>(self, deserializer: D) -> Result<Self::Value, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        deserializer.deserialize_any(UniqueValueVisitor)
    }
}

struct UniqueValueVisitor;

impl<'de> Visitor<'de> for UniqueValueVisitor {
    type Value = Value;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("any valid JSON value without duplicate object keys")
    }

    fn visit_bool<E>(self, v: bool) -> Result<Self::Value, E> {
        Ok(Value::Bool(v))
    }

    fn visit_i64<E>(self, v: i64) -> Result<Self::Value, E> {
        Ok(Value::Number(v.into()))
    }

    fn visit_u64<E>(self, v: u64) -> Result<Self::Value, E> {
        Ok(Value::Number(v.into()))
    }

    fn visit_f64<E>(self, v: f64) -> Result<Self::Value, E>
    where
        E: de::Error,
    {
        serde_json::Number::from_f64(v)
            .map(Value::Number)
            .ok_or_else(|| E::custom(format!("invalid JSON constant {v}")))
    }

    fn visit_str<E>(self, v: &str) -> Result<Self::Value, E> {
        Ok(Value::String(v.to_string()))
    }

    fn visit_string<E>(self, v: String) -> Result<Self::Value, E> {
        Ok(Value::String(v))
    }

    fn visit_none<E>(self) -> Result<Self::Value, E> {
        Ok(Value::Null)
    }

    fn visit_unit<E>(self) -> Result<Self::Value, E> {
        Ok(Value::Null)
    }

    fn visit_seq<A>(self, mut seq: A) -> Result<Self::Value, A::Error>
    where
        A: SeqAccess<'de>,
    {
        let mut vec = Vec::new();
        while let Some(elem) = seq.next_element_seed(UniqueValueSeed)? {
            vec.push(elem);
        }
        Ok(Value::Array(vec))
    }

    fn visit_map<A>(self, mut map: A) -> Result<Self::Value, A::Error>
    where
        A: MapAccess<'de>,
    {
        let mut obj = Map::new();
        while let Some(key) = map.next_key::<String>()? {
            if obj.contains_key(&key) {
                return Err(de::Error::custom("duplicate JSON field"));
            }
            let value = map.next_value_seed(UniqueValueSeed)?;
            obj.insert(key, value);
        }
        Ok(Value::Object(obj))
    }
}

pub fn assess(record: &Value) -> Result<(), String> {
    let obj = record
        .as_object()
        .ok_or_else(|| "expected an assessment object".to_string())?;
    let blockers: Vec<&str> = CHECKS
        .iter()
        .copied()
        .filter(|&k| obj.get(k) != Some(&Value::Bool(true)))
        .collect();
    if !blockers.is_empty() {
        return Err(format!(
            "automatic sleep blocked by {}",
            blockers.join(", ")
        ));
    }
    Ok(())
}

pub fn observation(record: &Value, max_age: f64, clock: &dyn Clock) -> Result<u64, String> {
    let obj = record
        .as_object()
        .ok_or_else(|| "expected an activity object".to_string())?;
    let get_nonneg = |key: &str| -> Result<u64, String> {
        match obj.get(key) {
            Some(Value::Number(n)) => n
                .as_u64()
                .ok_or_else(|| format!("missing or invalid {key}")),
            _ => Err(format!("missing or invalid {key}")),
        }
    };
    let observed_at = get_nonneg("observed_at")?;
    let queued = get_nonneg("queued")?;
    let workers = get_nonneg("workers")?;
    let transfers = get_nonneg("transfers")?;
    let idle_seconds = get_nonneg("idle_seconds")?;

    let age = clock.unix_time_secs() - (observed_at as f64);
    if !(0.0..=max_age).contains(&age) {
        return Err("expired or future activity snapshot".to_string());
    }
    if queued > 0 || workers > 0 || transfers > 0 {
        return Ok(0);
    }
    Ok(idle_seconds)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProbeErrorKind {
    Failed,
    Timeout,
    Malformed,
}

impl ProbeErrorKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            ProbeErrorKind::Failed => "failed",
            ProbeErrorKind::Timeout => "timeout",
            ProbeErrorKind::Malformed => "malformed",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProbeError {
    pub kind: ProbeErrorKind,
    pub message: String,
}

impl ProbeError {
    pub fn new(kind: ProbeErrorKind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: message.into(),
        }
    }
}

impl fmt::Display for ProbeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for ProbeError {}

pub fn parse_idle(output: &[u8]) -> Result<u64, ProbeError> {
    let doc = read_activity_json(output).map_err(|_| {
        ProbeError::new(
            ProbeErrorKind::Malformed,
            "expected JSON with an idle_seconds field",
        )
    })?;
    let value = doc.as_object().and_then(|o| o.get("idle_seconds"));
    match value {
        Some(Value::Number(n)) => n.as_u64().ok_or_else(|| {
            ProbeError::new(
                ProbeErrorKind::Malformed,
                "idle_seconds must be a nonnegative integer",
            )
        }),
        _ => Err(ProbeError::new(
            ProbeErrorKind::Malformed,
            "idle_seconds must be a nonnegative integer",
        )),
    }
}

pub fn observe_idle(
    policy: &IdlePolicy,
    runner: &dyn CommandRunner,
    http: &dyn HttpProbeClient,
) -> Result<u64, ProbeError> {
    let timeout = Duration::from_secs(policy.timeout_seconds);
    let output = match &policy.probe {
        ProbeSpec::Command(cmd) => runner.run(cmd, true, Some(timeout)).map_err(|e| match e {
            CommandError::Timeout => ProbeError::new(
                ProbeErrorKind::Timeout,
                format!("exceeded configured timeout ({}s)", policy.timeout_seconds),
            ),
            other => ProbeError::new(ProbeErrorKind::Failed, other.to_string()),
        })?,
        ProbeSpec::Http(probe) => {
            let resp = http.get(&probe.url, timeout).map_err(|e| match e {
                HttpProbeError::Timeout => ProbeError::new(
                    ProbeErrorKind::Timeout,
                    format!("exceeded configured timeout ({}s)", policy.timeout_seconds),
                ),
                HttpProbeError::Failed(msg) => ProbeError::new(ProbeErrorKind::Failed, msg),
            })?;
            if !(200..300).contains(&resp.status) {
                return Err(ProbeError::new(
                    ProbeErrorKind::Failed,
                    format!("HTTP status {}", resp.status),
                ));
            }
            resp.body
        }
    };
    parse_idle(&output)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::traits::FakeClock;

    #[test]
    fn parse_idle_accepts_nonneg_int_and_rejects_bool_float_negative_duplicate() {
        assert_eq!(parse_idle(br#"{"idle_seconds": 0}"#).unwrap(), 0);
        assert_eq!(parse_idle(br#"{"idle_seconds": 42}"#).unwrap(), 42);
        assert_eq!(
            parse_idle(br#"{"idle_seconds": true}"#).unwrap_err().kind,
            ProbeErrorKind::Malformed
        );
        assert_eq!(
            parse_idle(br#"{"idle_seconds": -1}"#).unwrap_err().kind,
            ProbeErrorKind::Malformed
        );
        assert_eq!(
            parse_idle(br#"{"idle_seconds": 1.5}"#).unwrap_err().kind,
            ProbeErrorKind::Malformed
        );
        assert_eq!(
            parse_idle(br#"{"idle_seconds": 10, "idle_seconds": 20}"#)
                .unwrap_err()
                .kind,
            ProbeErrorKind::Malformed
        );
    }

    #[test]
    fn observation_respects_busy_signals_and_max_age() {
        let clock = FakeClock::new(0, 1000);
        let active = read_activity_json(
            br#"{"observed_at": 995, "queued": 0, "workers": 1, "transfers": 0, "idle_seconds": 999}"#,
        )
        .unwrap();
        assert_eq!(observation(&active, 10.0, &clock).unwrap(), 0);

        let idle = read_activity_json(
            br#"{"observed_at": 995, "queued": 0, "workers": 0, "transfers": 0, "idle_seconds": 120}"#,
        )
        .unwrap();
        assert_eq!(observation(&idle, 10.0, &clock).unwrap(), 120);

        let stale = read_activity_json(
            br#"{"observed_at": 900, "queued": 0, "workers": 0, "transfers": 0, "idle_seconds": 120}"#,
        )
        .unwrap();
        assert!(observation(&stale, 10.0, &clock).is_err());
    }
}
