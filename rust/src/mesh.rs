//! Versioned Sleepi aggregate for opt-in mesh publication (`summary-v1`)
//! matching `src/sleepi/mesh_summary.py` and `src/sleepi/mesh_share.py` at `2bf28fc`.

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde_json::{Map, Value, json};

use crate::sockets::ensure_socket_dir;
use crate::traits::Clock;

pub const NDU_PROTOCOL_PIN: &str = "1a5dc00";
pub const MESH_SUMMARY_VERSION: u64 = 1;
pub const PROVIDER_NAME: &str = "sleepi";
pub const MAX_FRAME_BYTES: usize = 16 * 1024;
pub const SAMPLE_INTERVAL_MS: u64 = 5_000;
pub const STALE_AFTER_MS: u64 = 3 * SAMPLE_INTERVAL_MS;
pub const EXPIRE_AFTER_MS: u64 = 12 * SAMPLE_INTERVAL_MS;

pub const ASLEEP_STATES: &[&str] = &["asleep"];
pub const AWAKE_STATES: &[&str] = &["ready", "starting", "stopping", "checking", "failed"];

pub const FORBIDDEN_KEYS: &[&str] = &[
    "id",
    "name",
    "names",
    "service",
    "services",
    "listen",
    "port",
    "ports",
    "url",
    "urls",
    "upstream",
    "path",
    "paths",
    "argv",
    "command",
    "queue",
    "queues",
    "action",
    "actions",
    "wake",
    "cancel",
    "sleep",
    "hostname",
    "address",
    "addresses",
    "token",
    "tokens",
    "journal",
    "environment",
    "env",
    "peer",
    "session",
];

pub const CONTROL_OPS: &[&str] = &["wake", "cancel", "sleep", "stop", "start"];

pub fn mesh_socket_path(dir: &Path) -> PathBuf {
    dir.join("mesh-summary.sock")
}

pub fn classify_bucket(state: Option<&str>) -> Option<&'static str> {
    let s = state?;
    if ASLEEP_STATES.contains(&s) {
        Some("asleep")
    } else if AWAKE_STATES.contains(&s) {
        Some("awake")
    } else {
        None
    }
}

/// Fail-closed recursive check for any `FORBIDDEN_KEYS` at any nesting depth.
pub fn validate_no_forbidden_keys(value: &Value) -> Result<(), String> {
    match value {
        Value::Object(map) => {
            for (k, v) in map {
                if FORBIDDEN_KEYS.contains(&k.as_str()) {
                    return Err(format!("forbidden key in mesh summary: {k}"));
                }
                validate_no_forbidden_keys(v)?;
            }
            Ok(())
        }
        Value::Array(arr) => {
            for item in arr {
                validate_no_forbidden_keys(item)?;
            }
            Ok(())
        }
        _ => Ok(()),
    }
}

/// Validate a `summary-v1` document fail-closed.
pub fn validate_summary_document(doc: &Value) -> Result<(), String> {
    validate_no_forbidden_keys(doc)?;
    let obj = doc
        .as_object()
        .ok_or_else(|| "mesh summary document must be an object".to_string())?;
    for k in obj.keys() {
        if k != "version" && k != "providers" {
            return Err(format!("unexpected top-level key in mesh summary: {k}"));
        }
    }
    if obj.get("version").and_then(Value::as_u64) != Some(MESH_SUMMARY_VERSION) {
        return Err("mesh summary version must be 1".to_string());
    }
    let providers = obj
        .get("providers")
        .and_then(Value::as_object)
        .ok_or_else(|| "mesh summary providers must be an object".to_string())?;
    if let Some(sleepi) = providers.get(PROVIDER_NAME) {
        let p = sleepi
            .as_object()
            .ok_or_else(|| "providers.sleepi must be an object".to_string())?;
        for k in p.keys() {
            if k != "age_ms" && k != "awake" && k != "asleep" {
                return Err(format!("unexpected providers.sleepi key: {k}"));
            }
        }
        if p.get("age_ms").and_then(Value::as_u64).is_none()
            || p.get("awake").and_then(Value::as_u64).is_none()
            || p.get("asleep").and_then(Value::as_u64).is_none()
        {
            return Err("providers.sleepi fields must be nonnegative integers".to_string());
        }
    }
    Ok(())
}

/// Build a `summary-v1` document from `local-status-v1` rows.
/// If any row is unknown/unreachable, `providers` is `{}` (absent provider;
/// missing never becomes zero).
pub fn summary_document_from_rows(
    rows: Option<&[Value]>,
    now_ns: u64,
    sampled_ns: Option<u64>,
    allow_empty: bool,
) -> Value {
    let Some(rows) = rows else {
        return json!({ "version": MESH_SUMMARY_VERSION, "providers": {} });
    };
    if rows.is_empty() {
        if !allow_empty {
            return json!({ "version": MESH_SUMMARY_VERSION, "providers": {} });
        }
        let sample = sampled_ns.unwrap_or(now_ns);
        let age_ms = now_ns.saturating_sub(sample) / 1_000_000;
        return json!({
            "version": MESH_SUMMARY_VERSION,
            "providers": {
                "sleepi": {
                    "age_ms": age_ms,
                    "awake": 0,
                    "asleep": 0,
                }
            }
        });
    }

    let mut awake: u64 = 0;
    let mut asleep: u64 = 0;
    let mut newest: Option<u64> = None;

    for row in rows {
        let Some(obj) = row.as_object() else {
            return json!({ "version": MESH_SUMMARY_VERSION, "providers": {} });
        };
        let state = obj.get("state").and_then(Value::as_str);
        match classify_bucket(state) {
            Some("awake") => awake += 1,
            Some("asleep") => asleep += 1,
            _ => return json!({ "version": MESH_SUMMARY_VERSION, "providers": {} }),
        }
        if let Some(obs) = obj.get("observed_ns").and_then(Value::as_u64) {
            newest = Some(newest.map_or(obs, |cur| cur.max(obs)));
        }
    }

    let sample = sampled_ns.or(newest).unwrap_or(now_ns);
    let age_ms = now_ns.saturating_sub(sample) / 1_000_000;
    json!({
        "version": MESH_SUMMARY_VERSION,
        "providers": {
            "sleepi": {
                "age_ms": age_ms,
                "awake": awake,
                "asleep": asleep,
            }
        }
    })
}

/// Monotonic sample-age tracker: preserves the last valid sample's `captured_ns`
/// across failed/unknown retries so `age_ms` grows monotonically and never resets
/// to 0 on retry.
#[derive(Debug, Default)]
pub struct MeshSampleTracker {
    last_sample: Option<(u64, u64, u64)>, // (captured_ns, awake, asleep)
}

impl MeshSampleTracker {
    pub fn new() -> Self {
        Self { last_sample: None }
    }

    pub fn update(&mut self, rows: Option<&[Value]>, now_ns: u64) -> Value {
        if let Some(rows) = rows
            && !rows.is_empty()
        {
            let mut awake = 0u64;
            let mut asleep = 0u64;
            let mut newest: Option<u64> = None;
            let mut valid = true;
            for row in rows {
                let Some(obj) = row.as_object() else {
                    valid = false;
                    break;
                };
                match classify_bucket(obj.get("state").and_then(Value::as_str)) {
                    Some("awake") => awake += 1,
                    Some("asleep") => asleep += 1,
                    _ => {
                        valid = false;
                        break;
                    }
                }
                if let Some(obs) = obj.get("observed_ns").and_then(Value::as_u64) {
                    newest = Some(newest.map_or(obs, |cur| cur.max(obs)));
                }
            }
            if valid {
                let captured = newest.unwrap_or(now_ns);
                self.last_sample = Some((captured, awake, asleep));
            }
        }

        if let Some((captured_ns, awake, asleep)) = self.last_sample {
            let age_ms = now_ns.saturating_sub(captured_ns) / 1_000_000;
            if age_ms <= EXPIRE_AFTER_MS {
                return json!({
                    "version": MESH_SUMMARY_VERSION,
                    "providers": {
                        "sleepi": {
                            "age_ms": age_ms,
                            "awake": awake,
                            "asleep": asleep,
                        }
                    }
                });
            }
        }

        json!({
            "version": MESH_SUMMARY_VERSION,
            "providers": Map::new(),
        })
    }
}

/// Validate an incoming request on `mesh-summary.sock`.
/// Accepts `{"op": "summary"}`, `{"op": "snapshot"}`, or `{}` (no `op`).
/// Rejects control ops (`wake`, `cancel`, `sleep`, `stop`, `start`) and control fields.
pub fn validate_mesh_request(req: &Value) -> Result<(), String> {
    let obj = req
        .as_object()
        .ok_or_else(|| "mesh request must be a JSON object".to_string())?;
    for k in obj.keys() {
        if k != "op" {
            return Err(format!("unexpected field in mesh request: {k}"));
        }
    }
    if let Some(op) = obj.get("op") {
        let op_str = op
            .as_str()
            .ok_or_else(|| "mesh request op must be a string".to_string())?;
        if CONTROL_OPS.contains(&op_str) || (op_str != "summary" && op_str != "snapshot") {
            return Err(format!("control or unsupported op rejected: {op_str}"));
        }
    }
    Ok(())
}

/// Dedicated handle for the opt-in mesh summary server.
pub struct MeshServerHandle {
    stop: Arc<AtomicBool>,
    path: PathBuf,
    join: Option<thread::JoinHandle<()>>,
}

impl MeshServerHandle {
    pub fn stop(mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = UnixStream::connect(&self.path);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
        let _ = fs::remove_file(&self.path);
    }
}

impl Drop for MeshServerHandle {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = UnixStream::connect(&self.path);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
        let _ = fs::remove_file(&self.path);
    }
}

/// Spawn the opt-in `mesh-summary.sock` Unix-socket server.
pub fn spawn_mesh_server_handle<F>(
    path: PathBuf,
    clock: Arc<dyn Clock>,
    rows_provider: F,
) -> Result<MeshServerHandle, String>
where
    F: Fn() -> Option<Vec<Value>> + Send + Sync + 'static,
{
    if let Some(parent) = path.parent() {
        ensure_socket_dir(parent)?;
    }
    let _ = fs::remove_file(&path);
    let listener = UnixListener::bind(&path)
        .map_err(|e| format!("bind mesh socket {}: {e}", path.display()))?;
    let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
    let _ = listener.set_nonblocking(true);

    let stop = Arc::new(AtomicBool::new(false));
    let stop_clone = Arc::clone(&stop);
    let path_clone = path.clone();
    let tracker = Arc::new(Mutex::new(MeshSampleTracker::new()));
    let provider = Arc::new(rows_provider);

    let join = thread::spawn(move || {
        while !stop_clone.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    let t = Arc::clone(&tracker);
                    let p = Arc::clone(&provider);
                    let c = Arc::clone(&clock);
                    thread::spawn(move || handle_mesh_conn(stream, t, p, c));
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(20));
                }
                Err(_) => break,
            }
        }
        let _ = fs::remove_file(&path_clone);
    });

    Ok(MeshServerHandle {
        stop,
        path,
        join: Some(join),
    })
}

fn handle_mesh_conn<F>(
    mut stream: UnixStream,
    tracker: Arc<Mutex<MeshSampleTracker>>,
    provider: Arc<F>,
    clock: Arc<dyn Clock>,
) where
    F: Fn() -> Option<Vec<Value>> + Send + Sync + 'static,
{
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let Ok(read_stream) = stream.try_clone() else {
        return;
    };
    let mut reader = BufReader::new(read_stream.take((MAX_FRAME_BYTES + 1) as u64));
    let mut line = String::new();
    let Ok(n) = reader.read_line(&mut line) else {
        return;
    };
    if n == 0 || line.len() > MAX_FRAME_BYTES {
        return;
    }

    let reply = match serde_json::from_str::<Value>(line.trim()) {
        Ok(req) => match validate_mesh_request(&req) {
            Ok(()) => {
                let rows = provider();
                let now_ns = clock.monotonic_ns();
                let doc = {
                    let mut guard = tracker.lock().unwrap();
                    guard.update(rows.as_deref(), now_ns)
                };
                match validate_summary_document(&doc) {
                    Ok(()) => json!({"ok": true, "document": doc}),
                    Err(e) => json!({"ok": false, "error": e}),
                }
            }
            Err(e) => json!({"ok": false, "error": e}),
        },
        Err(e) => json!({"ok": false, "error": format!("invalid JSON: {e}")}),
    };

    if let Ok(mut bytes) = serde_json::to_vec(&reply)
        && bytes.len() < MAX_FRAME_BYTES
    {
        bytes.push(b'\n');
        let _ = stream.write_all(&bytes);
        let _ = stream.flush();
    }
}

/// Query `mesh-summary.sock` as a client.
pub fn query_mesh_socket(path: &Path, request: &Value) -> Result<Value, String> {
    let mut stream =
        UnixStream::connect(path).map_err(|e| format!("connect {}: {e}", path.display()))?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let mut bytes = serde_json::to_vec(request).map_err(|e| e.to_string())?;
    bytes.push(b'\n');
    stream.write_all(&bytes).map_err(|e| e.to_string())?;
    stream.flush().map_err(|e| e.to_string())?;

    let mut reader = BufReader::new(stream.take((MAX_FRAME_BYTES + 1) as u64));
    let mut line = String::new();
    let n = reader.read_line(&mut line).map_err(|e| e.to_string())?;
    if n == 0 {
        return Err("empty mesh response".to_string());
    }
    serde_json::from_str(line.trim()).map_err(|e| e.to_string())
}
