//! Resource Cop `startup_lease` v1 admission client matching
//! `src/sleepi/admission.py` at `2bf28fc`. Never consulted for shutdown.

use std::fmt;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::activity::read_activity_json;
use crate::config::AdmissionConfig;
use crate::traits::{AdmissionClient, Clock, StorageObserver};

static RPC_IDS: AtomicU64 = AtomicU64::new(1);
pub const MAX_LINE_BYTES: usize = 8192;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AdmissionError(pub String);

impl fmt::Display for AdmissionError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for AdmissionError {}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct StorageEstimate {
    pub destination: String,
    pub required_mount: Option<String>,
    pub filesystem: u64,
    pub mount_id: u64,
    pub expected_bytes: u64,
    pub available_bytes: u64,
    pub root_filesystem: u64,
    pub root_available_bytes: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AdmissionReply {
    pub version: u64,
    pub request_id: String,
    pub reason: String,
    pub status: String,
    pub remaining_ms: Option<u64>,
    pub retry_ms: Option<u64>,
}

/// Validate an admission `acquire`/`begin` reply: returns `Ok(0)` for a clean
/// grant or `Ok(retry_ms)` for a bounded deferral.
pub fn validate_reply(reply: &AdmissionReply, lifetime_ms: u64) -> Result<u64, AdmissionError> {
    if reply.version != 1 {
        return Err(AdmissionError(
            "Capacity provider unavailable or invalid.".into(),
        ));
    }
    if reply.status == "granted" {
        let Some(rem) = reply.remaining_ms else {
            return Err(AdmissionError(
                "Capacity provider unavailable or invalid.".into(),
            ));
        };
        if reply.reason == "capacity_reserved"
            && reply.retry_ms.is_none()
            && rem >= 1
            && rem <= lifetime_ms
        {
            return Ok(0);
        }
        return Err(AdmissionError(
            "Capacity provider unavailable or invalid.".into(),
        ));
    }
    if reply.status == "retry" {
        let Some(retry) = reply.retry_ms else {
            return Err(AdmissionError(
                "Capacity provider unavailable or invalid.".into(),
            ));
        };
        if reply.remaining_ms.is_none() && (1..=3_600_000).contains(&retry) {
            return Ok(retry);
        }
    }
    Err(AdmissionError(
        "Capacity provider unavailable or invalid.".into(),
    ))
}

#[derive(Debug, Clone)]
pub struct Reservation {
    pub config: AdmissionConfig,
    pub request_id: String,
    pub ttl_s: u64,
    pub storage: StorageEstimate,
    pub inode: u64,
    pub expires_ns: u64,
}

impl Reservation {
    /// Re-confirm reservation right before launch without extending the first grant.
    pub fn confirm(
        &self,
        deadline_seconds: u64,
        clock: &dyn Clock,
        client: &dyn AdmissionClient,
        storage_obs: &dyn StorageObserver,
    ) -> Result<(), AdmissionError> {
        let sent_ns = clock.monotonic_ns();
        let req = json!({
            "version": 1,
            "op": "acquire",
            "request_id": self.request_id,
            "ram_bytes": self.config.memory_bytes,
            "ttl_s": self.ttl_s,
            "storage": self.storage,
        });
        let reply = client.exchange(&self.config.socket, &req)?;
        if validate_reply(&reply, self.ttl_s * 1000)? != 0 {
            return Err(AdmissionError(
                "Capacity provider unavailable or invalid.".into(),
            ));
        }
        let (inode, current) = storage_obs.observe_storage(&self.config)?;
        if inode != self.inode
            || current.destination != self.storage.destination
            || current.mount_id != self.storage.mount_id
            || current.filesystem != self.storage.filesystem
            || current.root_filesystem != self.storage.root_filesystem
            || current.available_bytes < self.config.expected_bytes
            || current.root_available_bytes == 0
        {
            return Err(AdmissionError(
                "Startup storage changed or lacks space.".into(),
            ));
        }
        let rem_ns = reply.remaining_ms.unwrap_or(0).saturating_mul(1_000_000);
        let effective_expires = self.expires_ns.min(sent_ns.saturating_add(rem_ns));
        let now_plus_deadline = clock
            .monotonic_ns()
            .saturating_add(deadline_seconds.saturating_mul(1_000_000_000));
        if now_plus_deadline >= effective_expires {
            return Err(AdmissionError(
                "Startup reservation expired before launch.".into(),
            ));
        }
        Ok(())
    }

    /// Best-effort release of the reservation.
    pub fn release(&self, client: &dyn AdmissionClient) -> Result<(), AdmissionError> {
        let reply = client.exchange(
            &self.config.socket,
            &json!({
                "version": 1,
                "request_id": self.request_id,
                "op": "release",
            }),
        )?;
        if reply.status != "released" {
            return Err(AdmissionError(
                "Capacity provider unavailable or invalid.".into(),
            ));
        }
        Ok(())
    }
}

/// Production Unix-socket JSON-RPC 2.0 `startup_lease` client (`1s` timeout, `8192`-byte limit).
#[derive(Debug, Default)]
pub struct UnixAdmissionClient;

impl AdmissionClient for UnixAdmissionClient {
    fn exchange(&self, socket: &str, params: &Value) -> Result<AdmissionReply, AdmissionError> {
        let seq = RPC_IDS.fetch_add(1, Ordering::Relaxed);
        let msg = json!({
            "jsonrpc": "2.0",
            "schema_version": 1,
            "id": seq,
            "method": "startup_lease",
            "params": params,
        });
        let err = || AdmissionError("Capacity provider unavailable or invalid.".into());

        let mut stream = UnixStream::connect(socket).map_err(|_| err())?;
        let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
        let _ = stream.set_write_timeout(Some(Duration::from_secs(1)));

        let mut encoded = serde_json::to_vec(&msg).map_err(|_| err())?;
        encoded.push(b'\n');
        stream.write_all(&encoded).map_err(|_| err())?;
        stream.flush().map_err(|_| err())?;

        let mut reader = BufReader::new(stream);
        let mut line = Vec::new();
        let n = reader.read_until(b'\n', &mut line).map_err(|_| err())?;
        if n == 0 || line.len() > MAX_LINE_BYTES || !line.ends_with(b"\n") {
            return Err(err());
        }
        let doc = read_activity_json(&line).map_err(|_| err())?;
        let obj = doc.as_object().ok_or_else(err)?;
        if obj.len() != 4
            || obj.get("jsonrpc").and_then(Value::as_str) != Some("2.0")
            || obj.get("schema_version").and_then(Value::as_u64) != Some(1)
            || obj.get("id").and_then(Value::as_u64) != Some(seq)
        {
            return Err(err());
        }
        let res = obj
            .get("result")
            .and_then(Value::as_object)
            .ok_or_else(err)?;
        let version = res.get("version").and_then(Value::as_u64).ok_or_else(err)?;
        let request_id = res
            .get("request_id")
            .and_then(Value::as_str)
            .ok_or_else(err)?
            .to_string();
        let reason = res
            .get("reason")
            .and_then(Value::as_str)
            .filter(|r| !r.is_empty() && r.len() <= 160 && r.chars().all(|c| !c.is_control()))
            .ok_or_else(err)?
            .to_string();
        let status = res
            .get("status")
            .and_then(Value::as_str)
            .ok_or_else(err)?
            .to_string();
        let remaining_ms = res.get("remaining_ms").and_then(Value::as_u64);
        let retry_ms = res.get("retry_ms").and_then(Value::as_u64);

        Ok(AdmissionReply {
            version,
            request_id,
            reason,
            status,
            remaining_ms,
            retry_ms,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validate_reply_enforces_grant_and_retry_bounds() {
        let granted = AdmissionReply {
            version: 1,
            request_id: "req-1".into(),
            reason: "capacity_reserved".into(),
            status: "granted".into(),
            remaining_ms: Some(15_000),
            retry_ms: None,
        };
        assert_eq!(validate_reply(&granted, 20_000).unwrap(), 0);
        assert!(validate_reply(&granted, 10_000).is_err());

        let retry = AdmissionReply {
            version: 1,
            request_id: "req-1".into(),
            reason: "busy".into(),
            status: "retry".into(),
            remaining_ms: None,
            retry_ms: Some(250),
        };
        assert_eq!(validate_reply(&retry, 20_000).unwrap(), 250);
    }
}
