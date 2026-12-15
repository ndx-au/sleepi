//! Testable time and external-effect traits for deterministic policy,
//! lifecycle, and recovery execution.

use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use crate::admission::{AdmissionError, AdmissionReply, StorageEstimate};
use crate::boot::BootIdentityUnavailable;
use crate::commands::CommandError;
use crate::config::{AdmissionConfig, CommandSpec};

/// Monotonic and wall-clock time source.
pub trait Clock: Send + Sync {
    /// Monotonic nanoseconds (equivalent to Python `time.monotonic_ns()`).
    fn monotonic_ns(&self) -> u64;

    /// Unix epoch seconds (equivalent to Python `time.time()`).
    fn unix_time_secs(&self) -> f64;
}

/// Production clock backed by the OS.
#[derive(Debug, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn monotonic_ns(&self) -> u64 {
        #[cfg(unix)]
        {
            let mut ts = libc::timespec {
                tv_sec: 0,
                tv_nsec: 0,
            };
            let rc = unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) };
            if rc == 0 {
                return (ts.tv_sec as u64)
                    .saturating_mul(1_000_000_000)
                    .saturating_add(ts.tv_nsec as u64);
            }
        }
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos() as u64
    }

    fn unix_time_secs(&self) -> f64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs_f64()
    }
}

/// Deterministic clock for unit tests and differential trace replay.
#[derive(Debug)]
pub struct FakeClock {
    mono_ns: AtomicU64,
    unix_secs: AtomicU64,
}

impl FakeClock {
    pub fn new(mono_ns: u64, unix_secs: u64) -> Self {
        Self {
            mono_ns: AtomicU64::new(mono_ns),
            unix_secs: AtomicU64::new(unix_secs),
        }
    }

    pub fn set_monotonic_ns(&self, ns: u64) {
        self.mono_ns.store(ns, Ordering::SeqCst);
    }

    pub fn advance_ns(&self, delta_ns: u64) {
        self.mono_ns.fetch_add(delta_ns, Ordering::SeqCst);
        self.unix_secs
            .fetch_add(delta_ns / 1_000_000_000, Ordering::SeqCst);
    }

    pub fn advance_secs(&self, delta_secs: u64) {
        self.advance_ns(delta_secs.saturating_mul(1_000_000_000));
    }
}

impl Clock for FakeClock {
    fn monotonic_ns(&self) -> u64 {
        self.mono_ns.load(Ordering::SeqCst)
    }

    fn unix_time_secs(&self) -> f64 {
        self.unix_secs.load(Ordering::SeqCst) as f64
    }
}

/// Subprocess execution effect trait.
pub trait CommandRunner: Send + Sync {
    fn run(
        &self,
        command: &CommandSpec,
        capture: bool,
        timeout: Option<Duration>,
    ) -> Result<Vec<u8>, CommandError>;
}

/// HTTP probe response for `HttpProbeClient`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpProbeResponse {
    pub status: u16,
    pub body: Vec<u8>,
}

/// HTTP probe failure classification.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HttpProbeError {
    Timeout,
    Failed(String),
}

/// HTTP GET probe client effect trait.
pub trait HttpProbeClient: Send + Sync {
    fn get(&self, url: &str, timeout: Duration) -> Result<HttpProbeResponse, HttpProbeError>;
}

/// Platform boot UUID provider effect trait.
pub trait BootIdentityProvider: Send + Sync {
    fn read_boot_id(&self) -> Result<String, BootIdentityUnavailable>;
}

/// Filesystem storage observer for startup admission.
pub trait StorageObserver: Send + Sync {
    fn observe_storage(
        &self,
        config: &AdmissionConfig,
    ) -> Result<(u64, StorageEstimate), AdmissionError>;
}

/// Startup capacity admission JSON-RPC client trait.
pub trait AdmissionClient: Send + Sync {
    fn exchange(
        &self,
        socket: &str,
        params: &serde_json::Value,
    ) -> Result<AdmissionReply, AdmissionError>;
}
