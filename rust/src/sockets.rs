//! Passive local Unix sockets (`<hash>.sock` status snapshot and `<hash>.op`
//! operator RPC) matching `src/sleepi/status.py` and `src/sleepi/operator.py`
//! at `2bf28fc`.

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::config::ServiceConfig;
use crate::local_status::{LOCAL_STATUS_SCHEMA, PendingWaitSnapshot, classify_cancel};
use crate::traits::Clock;

pub const STATUS_SCHEMA: u64 = 1;
pub const READ_TIMEOUT: Duration = Duration::from_millis(500);
pub const MAX_LINE_BYTES: usize = 64 * 1024;

/// Resolve `${XDG_RUNTIME_DIR:-/tmp}/sleepi-<uid>/`.
pub fn socket_dir() -> PathBuf {
    let base = std::env::var_os("XDG_RUNTIME_DIR")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp"));
    let uid = unsafe { libc::geteuid() };
    base.join(format!("sleepi-{uid}"))
}

/// Ensure socket directory exists with `0o700` and current-UID ownership.
pub fn ensure_socket_dir(dir: &Path) -> Result<(), String> {
    if !dir.exists() {
        fs::create_dir_all(dir).map_err(|e| format!("create socket dir {}: {e}", dir.display()))?;
        fs::set_permissions(dir, fs::Permissions::from_mode(0o700))
            .map_err(|e| format!("chmod socket dir {}: {e}", dir.display()))?;
    }
    verify_socket_dir(dir)
}

/// Verify socket directory is a real directory owned by current UID with `0o700`.
pub fn verify_socket_dir(dir: &Path) -> Result<(), String> {
    let meta =
        fs::symlink_metadata(dir).map_err(|e| format!("stat socket dir {}: {e}", dir.display()))?;
    if !meta.file_type().is_dir() {
        return Err(format!("{} is not a directory", dir.display()));
    }
    let uid = unsafe { libc::geteuid() };
    if meta.uid() != uid {
        return Err(format!(
            "{} is owned by uid {}, expected {uid}",
            dir.display(),
            meta.uid()
        ));
    }
    let mode = meta.mode() & 0o777;
    if mode & 0o077 != 0 {
        return Err(format!(
            "{} has unsafe permissions {:o}; expected 0700",
            dir.display(),
            mode
        ));
    }
    Ok(())
}

/// Compute `<sha256(service.listen)[:24]>` socket basename.
pub fn listen_hash(listen: &str) -> String {
    let digest = Sha256::digest(listen.as_bytes());
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    hex[..24].to_string()
}

/// Compute `<hash>.sock` path for a service.
pub fn status_socket_path(dir: &Path, listen: &str) -> PathBuf {
    dir.join(format!("{}.sock", listen_hash(listen)))
}

/// Compute `<hash>.op` path for a service.
pub fn operator_socket_path(dir: &Path, listen: &str) -> PathBuf {
    dir.join(format!("{}.op", listen_hash(listen)))
}

/// Compute config digest for `<hash>.sock` freshness matching.
pub fn service_config_digest(service: &ServiceConfig) -> String {
    let payload = json!({
        "id": service.id,
        "listen": service.listen,
        "upstream": service.upstream,
        "idle_after_seconds": service.idle.after_seconds,
        "min_awake_seconds": service.min_awake_seconds,
        "veto_inflight_requests": service.idle.veto_inflight_requests,
    });
    let bytes = serde_json::to_vec(&payload).unwrap_or_default();
    let digest = Sha256::digest(&bytes);
    digest.iter().map(|b| format!("{b:02x}")).collect()
}

/// Read a live `<hash>.sock` status frame if fresh and matching `config_digest`.
pub fn read_live_status_frame(
    sock_path: &Path,
    expected_config: &str,
    now_ns: u64,
) -> Option<Value> {
    let stream = UnixStream::connect(sock_path).ok()?;
    let _ = stream.set_read_timeout(Some(READ_TIMEOUT));
    let mut buf = Vec::new();
    let mut limited = stream.take((MAX_LINE_BYTES + 1) as u64);
    limited.read_to_end(&mut buf).ok()?;
    if buf.is_empty() || buf.len() > MAX_LINE_BYTES {
        return None;
    }
    let line = buf.split(|&b| b == b'\n').next()?;
    let frame: Value = serde_json::from_slice(line).ok()?;
    if frame.get("schema").and_then(Value::as_u64) != Some(STATUS_SCHEMA) {
        return None;
    }
    if frame.get("config").and_then(Value::as_str) != Some(expected_config) {
        return None;
    }
    let expires_ns = frame.get("expires_ns").and_then(Value::as_u64)?;
    if now_ns > expires_ns {
        return None;
    }
    frame.get("report").cloned()
}

/// Send an operator JSON-RPC request to `<hash>.op` and return the decoded JSON reply.
pub fn operator_rpc(sock_path: &Path, request: &Value) -> Result<Value, String> {
    let mut stream = UnixStream::connect(sock_path)
        .map_err(|e| format!("connect {}: {e}", sock_path.display()))?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let mut payload = serde_json::to_vec(request).map_err(|e| format!("serialize request: {e}"))?;
    payload.push(b'\n');
    stream
        .write_all(&payload)
        .map_err(|e| format!("write {}: {e}", sock_path.display()))?;
    stream
        .flush()
        .map_err(|e| format!("flush {}: {e}", sock_path.display()))?;

    let mut reader = BufReader::new(stream.take((MAX_LINE_BYTES + 1) as u64));
    let mut line = String::new();
    let n = reader
        .read_line(&mut line)
        .map_err(|e| format!("read {}: {e}", sock_path.display()))?;
    if n == 0 {
        return Err("empty operator response".to_string());
    }
    if line.len() > MAX_LINE_BYTES {
        return Err("operator response too large".to_string());
    }
    serde_json::from_str(line.trim()).map_err(|e| format!("invalid operator JSON: {e}"))
}

/// Build an unreachable `local-status-v1` row when `<hash>.op` cannot be reached.
pub fn unreachable_status_row(service: &ServiceConfig, _now_ns: u64) -> Value {
    json!({
        "schema": Value::Null,
        "id": service.id,
        "state": "unreachable",
        "reason": "daemon unreachable",
        "lifecycle_reason": Value::Null,
        "decision_reason": Value::Null,
        "remaining_min_awake_seconds": Value::Null,
        "min_awake_seconds": service.min_awake_seconds,
        "can_wake": false,
        "daemon_instance": Value::Null,
        "observed_ns": Value::Null,
        "freshness": "unknown",
        "decision": Value::Null,
        "decision_expires_ns": Value::Null,
        "pending_wait": Value::Null,
    })
}

/// Fetch `local-status-v1` snapshots for all configured services via `<hash>.op`.
pub fn operator_snapshot(services: &[ServiceConfig], dir: &Path, clock: &dyn Clock) -> Vec<Value> {
    let now_ns = clock.monotonic_ns();
    services
        .iter()
        .map(|svc| {
            let path = operator_socket_path(dir, &svc.listen);
            match operator_rpc(&path, &json!({"op": "status"})) {
                Ok(mut row) if row["id"].as_str() == Some(svc.id.as_str()) => {
                    if row["schema"].as_u64() != Some(LOCAL_STATUS_SCHEMA) {
                        let mut unsupported = unreachable_status_row(svc, now_ns);
                        unsupported["schema"] = row["schema"]
                            .as_i64()
                            .map(Value::from)
                            .unwrap_or(Value::Null);
                        unsupported["state"] = json!("unsupported");
                        unsupported["freshness"] = json!("unsupported");
                        unsupported["reason"] = json!("unsupported status schema");
                        return unsupported;
                    }
                    if !valid_live_status(&row, svc) {
                        return unreachable_status_row(svc, now_ns);
                    }
                    if row["decision_expires_ns"]
                        .as_u64()
                        .is_some_and(|expires| clock.monotonic_ns() >= expires)
                    {
                        row["decision"] = Value::Null;
                        row["reason"] = row["lifecycle_reason"].clone();
                        row["decision_reason"] = Value::Null;
                        row["decision_expires_ns"] = Value::Null;
                    }
                    row
                }
                _ => unreachable_status_row(svc, now_ns),
            }
        })
        .collect()
}

fn valid_live_status(row: &Value, service: &ServiceConfig) -> bool {
    row["min_awake_seconds"].as_u64() == Some(service.min_awake_seconds)
        && matches!(
            row["state"].as_str(),
            Some(
                "checking"
                    | "asleep"
                    | "starting"
                    | "ready"
                    | "failed"
                    | "stopping"
                    | "unavailable"
            )
        )
        && row["reason"].is_string()
        && row["can_wake"].is_boolean()
        && row["daemon_instance"]
            .as_str()
            .is_some_and(|id| !id.is_empty())
        && row["observed_ns"].is_u64()
        && row
            .get("remaining_min_awake_seconds")
            .is_some_and(|value| value.is_null() || value.is_u64())
        && row.get("pending_wait").is_some_and(|value| {
            value.is_null()
                || (value.get("cancellation_eligible").is_some()
                    && serde_json::from_value::<PendingWaitSnapshot>(value.clone())
                        .is_ok_and(|wait| !wait.identity.is_empty() && wait.generation > 0))
        })
}

/// Request wake for `service` via `<hash>.op`.
pub fn operator_wake(service: &ServiceConfig, dir: &Path, seconds: u64) -> Result<Value, String> {
    let path = operator_socket_path(dir, &service.listen);
    let reply = operator_rpc(&path, &json!({"op": "wake", "seconds": seconds}))?;
    if reply.get("ok").and_then(Value::as_bool) == Some(true) {
        Ok(reply)
    } else {
        let msg = reply
            .get("error")
            .and_then(Value::as_str)
            .unwrap_or("wake rejected");
        Err(msg.to_string())
    }
}

/// Request cancel of a pending capacity wait for `service` via `<hash>.op`.
pub fn operator_cancel(service: &ServiceConfig, dir: &Path) -> Result<Value, String> {
    let path = operator_socket_path(dir, &service.listen);
    let status = operator_rpc(&path, &json!({"op": "status"}))?;
    let wait = status
        .get("pending_wait")
        .and_then(Value::as_object)
        .ok_or_else(|| format!("service '{}' has no pending wait", service.id))?;
    let identity = wait
        .get("identity")
        .and_then(Value::as_str)
        .ok_or_else(|| "pending_wait missing identity".to_string())?;
    let generation = wait
        .get("generation")
        .and_then(Value::as_u64)
        .ok_or_else(|| "pending_wait missing generation".to_string())?;
    let reply = operator_rpc(
        &path,
        &json!({
            "op": "cancel",
            "wait_identity": identity,
            "wait_generation": generation,
        }),
    )?;
    if reply.get("ok").and_then(Value::as_bool) == Some(true) {
        Ok(reply)
    } else {
        let msg = reply
            .get("error")
            .and_then(Value::as_str)
            .unwrap_or("cancel rejected");
        Err(msg.to_string())
    }
}

/// Send a versioned bound action. There is no retry or fallback to legacy ops.
pub fn operator_bound_action(
    service: &ServiceConfig,
    dir: &Path,
    request: &Value,
) -> Result<Value, String> {
    let reply = operator_rpc(&operator_socket_path(dir, &service.listen), request)?;
    if reply["ok"].as_bool() == Some(true) {
        Ok(reply)
    } else {
        Err(reply["error"]
            .as_str()
            .unwrap_or("bound action rejected")
            .to_owned())
    }
}

pub fn valid_operator_identity(identity: &str) -> bool {
    !identity.is_empty()
        && !identity.starts_with('-')
        && identity.len() <= 64
        && identity
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"_.-".contains(&byte))
}

/// Handle to a running Unix-socket server thread.
pub struct SocketServerHandle {
    stop: Arc<AtomicBool>,
    path: PathBuf,
    join: Option<JoinHandle<()>>,
}

impl SocketServerHandle {
    pub fn stop(mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = UnixStream::connect(&self.path);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
        let _ = fs::remove_file(&self.path);
    }
}

impl Drop for SocketServerHandle {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = UnixStream::connect(&self.path);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
        let _ = fs::remove_file(&self.path);
    }
}

/// Spawn a read-only `<hash>.sock` status server.
pub fn spawn_status_server<F>(path: PathBuf, provider: F) -> Result<SocketServerHandle, String>
where
    F: Fn() -> Value + Send + Sync + 'static,
{
    if let Some(parent) = path.parent() {
        ensure_socket_dir(parent)?;
    }
    let _ = fs::remove_file(&path);
    let listener = UnixListener::bind(&path)
        .map_err(|e| format!("bind status socket {}: {e}", path.display()))?;
    let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
    let _ = listener.set_nonblocking(true);

    let stop = Arc::new(AtomicBool::new(false));
    let stop_clone = Arc::clone(&stop);
    let path_clone = path.clone();

    let join = thread::spawn(move || {
        while !stop_clone.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((mut stream, _)) => {
                    let frame = provider();
                    if let Ok(mut bytes) = serde_json::to_vec(&frame) {
                        bytes.push(b'\n');
                        let _ = stream.write_all(&bytes);
                        let _ = stream.flush();
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(20));
                }
                Err(_) => break,
            }
        }
        let _ = fs::remove_file(&path_clone);
    });

    Ok(SocketServerHandle {
        stop,
        path,
        join: Some(join),
    })
}

/// Handler trait for `<hash>.op` operator RPCs.
pub trait OperatorHandler: Send + Sync + 'static {
    fn status(&self) -> Value;
    fn wake(&self, seconds: u64) -> Result<(), String>;
    fn cancel(&self, wait_identity: &str, wait_generation: u64) -> Result<(), String>;
    fn wake_bound(&self, _instance: &str, _seconds: u64) -> Result<(), String> {
        Err("bound wake unsupported".into())
    }
    fn cancel_bound(
        &self,
        _instance: &str,
        _identity: &str,
        _generation: u64,
    ) -> Result<(), String> {
        Err("bound cancel unsupported".into())
    }
}

/// Validate a cancel request against current `local-status-v1` snapshot using
/// `local_status::classify_cancel`.
pub fn validate_cancel_against_status(
    current_status: &Value,
    wait_identity: &str,
    wait_generation: u64,
    now_ns: u64,
) -> Result<(), String> {
    let wait: Option<PendingWaitSnapshot> = current_status
        .get("pending_wait")
        .filter(|v| !v.is_null())
        .and_then(|v| serde_json::from_value(v.clone()).ok());
    if let Some(ref w) = wait
        && now_ns >= w.expires_ns
    {
        return Err("cancel rejected: pending_wait expired".to_string());
    }
    let classification = classify_cancel(wait_identity, wait_generation, wait.as_ref());
    if classification == crate::local_status::CancelClassification::Accept {
        Ok(())
    } else {
        Err("cancel rejected: stale or ineligible pending_wait".to_string())
    }
}

/// Spawn a `<hash>.op` operator RPC server.
pub fn spawn_operator_server<H: OperatorHandler>(
    path: PathBuf,
    handler: Arc<H>,
) -> Result<SocketServerHandle, String> {
    if let Some(parent) = path.parent() {
        ensure_socket_dir(parent)?;
    }
    let _ = fs::remove_file(&path);
    let listener = UnixListener::bind(&path)
        .map_err(|e| format!("bind operator socket {}: {e}", path.display()))?;
    let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
    let _ = listener.set_nonblocking(true);

    let stop = Arc::new(AtomicBool::new(false));
    let stop_clone = Arc::clone(&stop);
    let path_clone = path.clone();

    let join = thread::spawn(move || {
        while !stop_clone.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    let h = Arc::clone(&handler);
                    thread::spawn(move || handle_operator_conn(stream, h));
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(20));
                }
                Err(_) => break,
            }
        }
        let _ = fs::remove_file(&path_clone);
    });

    Ok(SocketServerHandle {
        stop,
        path,
        join: Some(join),
    })
}

fn handle_operator_conn<H: OperatorHandler>(mut stream: UnixStream, handler: Arc<H>) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let Ok(read_stream) = stream.try_clone() else {
        return;
    };
    let mut reader = BufReader::new(read_stream.take((MAX_LINE_BYTES + 1) as u64));
    let mut line = String::new();
    let Ok(n) = reader.read_line(&mut line) else {
        return;
    };
    if n == 0 || line.len() > MAX_LINE_BYTES {
        return;
    }

    let reply = match serde_json::from_str::<Value>(line.trim()) {
        Ok(req) => match req.get("op").and_then(Value::as_str) {
            Some("status") => handler.status(),
            Some("wake-bound-v1" | "cancel-bound-v1") => {
                let instance = req["daemon_instance"]
                    .as_str()
                    .filter(|id| valid_operator_identity(id));
                let outcome = match (req["op"].as_str(), instance) {
                    (Some("wake-bound-v1"), Some(instance)) => req["seconds"]
                        .as_u64()
                        .ok_or_else(|| "bound wake requires seconds".to_string())
                        .and_then(|seconds| handler.wake_bound(instance, seconds)),
                    (Some("cancel-bound-v1"), Some(instance)) => {
                        match (
                            req["wait_identity"].as_str(),
                            req["wait_generation"].as_u64(),
                        ) {
                            (Some(id), Some(generation))
                                if generation > 0 && valid_operator_identity(id) =>
                            {
                                handler.cancel_bound(instance, id, generation)
                            }
                            _ => Err("bound cancel requires wait identity and generation".into()),
                        }
                    }
                    _ => Err("bound action requires daemon instance".into()),
                };
                match outcome {
                    Ok(()) => json!({"ok": true}),
                    Err(error) => json!({"ok": false, "error": error}),
                }
            }
            Some("wake") => match req.get("seconds").and_then(Value::as_u64) {
                Some(secs) => match handler.wake(secs) {
                    Ok(()) => json!({"ok": true}),
                    Err(e) => json!({"ok": false, "error": e}),
                },
                None => json!({"ok": false, "error": "wake requires nonnegative integer seconds"}),
            },
            Some("cancel") => {
                let id = req.get("wait_identity").and_then(Value::as_str);
                let wait_gen = req.get("wait_generation").and_then(Value::as_u64);
                match (id, wait_gen) {
                    (Some(wait_id), Some(wait_gen)) => match handler.cancel(wait_id, wait_gen) {
                        Ok(()) => json!({"ok": true}),
                        Err(e) => json!({"ok": false, "error": e}),
                    },
                    _ => json!({
                        "ok": false,
                        "error": "cancel requires wait_identity and wait_generation"
                    }),
                }
            }
            _ => json!({"ok": false, "error": "unsupported operator op"}),
        },
        Err(e) => json!({"ok": false, "error": format!("invalid JSON: {e}")}),
    };

    if let Ok(mut bytes) = serde_json::to_vec(&reply) {
        bytes.push(b'\n');
        let _ = stream.write_all(&bytes);
        let _ = stream.flush();
    }
}
