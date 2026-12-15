//! Durable per-service state storage, exclusive directory locking, strict
//! schema v1 decoding, and atomic replacement matching `src/sleepi/state.py`.

use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::activity::read_activity_json;
use crate::boot::parse_uuid_str;

pub const SCHEMA_VERSION: u64 = 1;
static TEMP_COUNTER: AtomicU64 = AtomicU64::new(1);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum StableState {
    Ready,
    Asleep,
}

impl StableState {
    pub fn as_str(&self) -> &'static str {
        match self {
            StableState::Ready => "ready",
            StableState::Asleep => "asleep",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Transition {
    Starting,
    Stopping,
}

impl Transition {
    pub fn as_str(&self) -> &'static str {
        match self {
            Transition::Starting => "starting",
            Transition::Stopping => "stopping",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WakeHold {
    pub seconds: u64,
    pub ready_ns: u64,
}

impl WakeHold {
    pub fn new(seconds: u64, ready_ns: u64) -> Self {
        Self { seconds, ready_ns }
    }

    pub fn deadline_ns(&self) -> u64 {
        self.ready_ns
            .saturating_add(self.seconds.saturating_mul(1_000_000_000))
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SavedState {
    pub boot_id: String,
    pub stable: Option<StableState>,
    pub transition: Option<Transition>,
    pub wake_hold: Option<WakeHold>,
    pub pending_wake_seconds: Option<u64>,
}

impl SavedState {
    pub fn new(
        boot_id: String,
        stable: Option<StableState>,
        transition: Option<Transition>,
        wake_hold: Option<WakeHold>,
        pending_wake_seconds: Option<u64>,
    ) -> Result<Self, String> {
        let normalized_boot = parse_uuid_str(&boot_id, "boot_id")
            .map_err(|_| "boot ID must be a UUID".to_string())?;
        if stable.is_none() && transition.is_none() {
            return Err("record needs a confirmed state or a transition".to_string());
        }
        if wake_hold.is_some()
            && (stable != Some(StableState::Ready) || transition == Some(Transition::Starting))
        {
            return Err("wake hold requires a confirmed ready session".to_string());
        }
        if pending_wake_seconds.is_some() && transition != Some(Transition::Starting) {
            return Err("pending wake duration requires a starting transition".to_string());
        }
        Ok(Self {
            boot_id: normalized_boot,
            stable,
            transition,
            wake_hold,
            pending_wake_seconds,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StateReadErrorKind {
    Missing,
    Unreadable,
    Invalid,
}

impl StateReadErrorKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            StateReadErrorKind::Missing => "missing",
            StateReadErrorKind::Unreadable => "unreadable",
            StateReadErrorKind::Invalid => "invalid",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StateReadError {
    pub kind: StateReadErrorKind,
    pub detail: String,
}

/// Compute `<sha256(service_id)>.json` filename matching Python `StateStore.path_for`.
pub fn state_filename(service_id: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(service_id.as_bytes());
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(64 + 5);
    for b in digest {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{b:02x}");
    }
    hex.push_str(".json");
    hex
}

/// Exclusive-locked durable state directory.
pub struct StateStore {
    pub directory: PathBuf,
    _lock_fd: OwnedFd,
}

impl StateStore {
    /// Create `directory` (`0o700`), open with `O_RDONLY | O_DIRECTORY | O_NOFOLLOW`,
    /// acquire non-blocking `flock(LOCK_EX | LOCK_NB)`, and `fsync` parent directory.
    pub fn open(directory: impl AsRef<Path>) -> io::Result<Self> {
        let dir = directory.as_ref().to_path_buf();
        fs::DirBuilder::new()
            .mode(0o700)
            .recursive(false)
            .create(&dir)
            .or_else(|e| {
                if e.kind() == io::ErrorKind::AlreadyExists {
                    Ok(())
                } else {
                    Err(e)
                }
            })?;

        let c_path = std::ffi::CString::new(dir.as_os_str().as_bytes())
            .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
        let raw_fd = unsafe {
            libc::open(
                c_path.as_ptr(),
                libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
            )
        };
        if raw_fd < 0 {
            return Err(io::Error::last_os_error());
        }
        let lock_fd = unsafe { OwnedFd::from_raw_fd(raw_fd) };

        let rc = unsafe { libc::flock(lock_fd.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
        if rc != 0 {
            let err = io::Error::last_os_error();
            if err.kind() == io::ErrorKind::WouldBlock {
                return Err(io::Error::new(
                    io::ErrorKind::WouldBlock,
                    format!("state directory already in use: {}", dir.display()),
                ));
            }
            return Err(err);
        }

        if let Some(parent) = dir.parent()
            && !parent.as_os_str().is_empty()
        {
            fsync_dir(parent)?;
        }

        Ok(Self {
            directory: dir,
            _lock_fd: lock_fd,
        })
    }

    pub fn path_for(&self, service_id: &str) -> PathBuf {
        self.directory.join(state_filename(service_id))
    }

    pub fn load(&self, service_id: &str) -> Result<SavedState, StateReadError> {
        let path = self.path_for(service_id);
        let file = match OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW)
            .open(&path)
        {
            Ok(f) => f,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                return Err(StateReadError {
                    kind: StateReadErrorKind::Missing,
                    detail: e.to_string(),
                });
            }
            Err(e) => {
                return Err(StateReadError {
                    kind: StateReadErrorKind::Unreadable,
                    detail: e.to_string(),
                });
            }
        };

        let meta = file.metadata().map_err(|e| StateReadError {
            kind: StateReadErrorKind::Unreadable,
            detail: e.to_string(),
        })?;
        if (meta.mode() & libc::S_IFMT) != libc::S_IFREG {
            return Err(StateReadError {
                kind: StateReadErrorKind::Unreadable,
                detail: format!("not a regular file: {}", path.display()),
            });
        }

        let mut raw = Vec::new();
        let mut reader = file;
        reader.read_to_end(&mut raw).map_err(|e| StateReadError {
            kind: StateReadErrorKind::Unreadable,
            detail: e.to_string(),
        })?;

        decode_state(&raw, service_id).map_err(|detail| StateReadError {
            kind: StateReadErrorKind::Invalid,
            detail,
        })
    }

    /// Atomic temp-file write + `fsync` + `rename` + directory `fsync`.
    pub fn save(&self, service_id: &str, state: &SavedState) -> io::Result<()> {
        let mut obj = Map::new();
        obj.insert("boot_id".into(), Value::String(state.boot_id.clone()));
        obj.insert(
            "stable".into(),
            match state.stable {
                Some(s) => Value::String(s.as_str().into()),
                None => Value::Null,
            },
        );
        obj.insert(
            "transition".into(),
            match state.transition {
                Some(t) => Value::String(t.as_str().into()),
                None => Value::Null,
            },
        );
        obj.insert(
            "wake_hold".into(),
            match &state.wake_hold {
                Some(h) => {
                    let mut hm = Map::new();
                    hm.insert("seconds".into(), Value::Number(h.seconds.into()));
                    hm.insert("ready_ns".into(), Value::Number(h.ready_ns.into()));
                    Value::Object(hm)
                }
                None => Value::Null,
            },
        );
        obj.insert(
            "pending_wake_seconds".into(),
            match state.pending_wake_seconds {
                Some(s) => Value::Number(s.into()),
                None => Value::Null,
            },
        );
        obj.insert("version".into(), Value::Number(SCHEMA_VERSION.into()));
        obj.insert("service_id".into(), Value::String(service_id.to_string()));

        let mut encoded = serde_json::to_vec(&Value::Object(obj))
            .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
        encoded.push(b'\n');

        let target = self.path_for(service_id);
        let seq = TEMP_COUNTER.fetch_add(1, Ordering::Relaxed);
        let temp_path = self
            .directory
            .join(format!(".state-{}-{}", std::process::id(), seq));

        let write_res = (|| -> io::Result<()> {
            let mut tmp = OpenOptions::new()
                .write(true)
                .create_new(true)
                .mode(0o600)
                .open(&temp_path)?;
            tmp.write_all(&encoded)?;
            tmp.flush()?;
            tmp.sync_all()?;
            drop(tmp);
            fs::rename(&temp_path, &target)?;
            fsync_dir(&self.directory)?;
            Ok(())
        })();

        if write_res.is_err() {
            let _ = fs::remove_file(&temp_path);
        }
        write_res
    }
}

fn fsync_dir(dir: &Path) -> io::Result<()> {
    let f = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_DIRECTORY)
        .open(dir)?;
    f.sync_all()
}

/// Strictly decode a schema v1 state record, rejecting duplicate keys and
/// unexpected/missing fields.
pub fn decode_state(raw: &[u8], service_id: &str) -> Result<SavedState, String> {
    let val = read_activity_json(raw)?;
    let obj = val
        .as_object()
        .ok_or_else(|| "invalid state record fields".to_string())?;
    let expected: HashSet<&str> = [
        "version",
        "service_id",
        "boot_id",
        "stable",
        "transition",
        "wake_hold",
        "pending_wake_seconds",
    ]
    .into_iter()
    .collect();
    let actual: HashSet<&str> = obj.keys().map(String::as_str).collect();
    if actual != expected {
        return Err("invalid state record fields".to_string());
    }
    if obj.get("version").and_then(Value::as_u64) != Some(SCHEMA_VERSION) {
        return Err("unsupported state schema version".to_string());
    }
    if obj.get("service_id").and_then(Value::as_str) != Some(service_id) {
        return Err("state record belongs to a different service".to_string());
    }
    let boot_id = obj
        .get("boot_id")
        .and_then(Value::as_str)
        .ok_or_else(|| "boot ID field must be a string".to_string())?
        .to_string();

    let stable = match obj.get("stable") {
        Some(Value::Null) => None,
        Some(Value::String(s)) if s == "ready" => Some(StableState::Ready),
        Some(Value::String(s)) if s == "asleep" => Some(StableState::Asleep),
        _ => return Err("invalid stable state".to_string()),
    };

    let transition = match obj.get("transition") {
        Some(Value::Null) => None,
        Some(Value::String(s)) if s == "starting" => Some(Transition::Starting),
        Some(Value::String(s)) if s == "stopping" => Some(Transition::Stopping),
        _ => return Err("invalid transition".to_string()),
    };

    let wake_hold = match obj.get("wake_hold") {
        Some(Value::Null) => None,
        Some(Value::Object(hm)) => {
            if hm.len() != 2 || !hm.contains_key("seconds") || !hm.contains_key("ready_ns") {
                return Err("invalid wake hold fields".to_string());
            }
            let seconds = hm
                .get("seconds")
                .and_then(Value::as_u64)
                .ok_or_else(|| "wake hold requires nonnegative integer timing".to_string())?;
            let ready_ns = hm
                .get("ready_ns")
                .and_then(Value::as_u64)
                .ok_or_else(|| "wake hold requires nonnegative integer timing".to_string())?;
            Some(WakeHold::new(seconds, ready_ns))
        }
        _ => return Err("invalid wake hold fields".to_string()),
    };

    let pending_wake_seconds =
        match obj.get("pending_wake_seconds") {
            Some(Value::Null) => None,
            Some(Value::Number(n)) => Some(n.as_u64().ok_or_else(|| {
                "pending wake duration requires a starting transition".to_string()
            })?),
            _ => return Err("pending wake duration requires a starting transition".to_string()),
        };

    SavedState::new(boot_id, stable, transition, wake_hold, pending_wake_seconds)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let base = std::env::temp_dir().join(format!(
            "sleepi-state-test-{name}-{}-{}",
            std::process::id(),
            TEMP_COUNTER.fetch_add(1, Ordering::Relaxed)
        ));
        let _ = fs::remove_dir_all(&base);
        base
    }

    #[test]
    fn flock_rejects_second_writer_and_atomic_save_survives_partial_temp() {
        let dir = temp_dir("lock");
        let store1 = StateStore::open(&dir).unwrap();
        let err = StateStore::open(&dir).err().unwrap();
        assert_eq!(err.kind(), io::ErrorKind::WouldBlock);

        let boot = "550e8400-e29b-41d4-a716-446655440000".to_string();
        let state = SavedState::new(
            boot.clone(),
            Some(StableState::Ready),
            None,
            Some(WakeHold::new(60, 1_000_000_000)),
            None,
        )
        .unwrap();
        store1.save("demo", &state).unwrap();

        // Simulate leftover partial temp file in state directory.
        fs::write(dir.join(".state-partial-999"), b"{\"version\": 1, \"trunc").unwrap();

        let loaded = store1.load("demo").unwrap();
        assert_eq!(loaded, state);

        drop(store1);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn rejects_duplicate_keys_and_corrupt_state() {
        let dup = br#"{"version":1,"version":1,"service_id":"demo","boot_id":"550e8400-e29b-41d4-a716-446655440000","stable":"asleep","transition":null,"wake_hold":null,"pending_wake_seconds":null}"#;
        assert!(decode_state(dup, "demo").is_err());

        let corrupt = br#"{"version":1,"service_id":"demo","boot_id":"550e8400-e29b-41d4-a716-446655440000","stable":"ready""#;
        assert!(decode_state(corrupt, "demo").is_err());
    }
}
