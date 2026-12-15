//! Foreground daemon wiring startup recovery, passive Unix sockets
//! (`<hash>.sock`, `<hash>.op`), opt-in `mesh-summary.sock`, and per-service
//! HTTP front-door proxies.

use std::io::{self, Read};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde_json::{Value, json};

use crate::activity::{ProbeError, observe_idle};
use crate::admission::{
    AdmissionError, StartupTicket, SystemStorageObserver, UnixAdmissionClient, acquire,
    validate_reply,
};
use crate::boot::LinuxProcSource;
use crate::commands::ProcessCommandRunner;
use crate::config::{ProbeSpec, ServiceConfig};
use crate::http_client::StdHttpProbeClient;
use crate::lifecycle::{LifecycleState, NS_PER_SECOND, is_ready};
use crate::local_status::LOCAL_STATUS_SCHEMA;
use crate::mesh::{MeshServerHandle, mesh_socket_path, spawn_mesh_server_handle};
use crate::policy::{ShutdownObservations, ShutdownOutcome, decide_shutdown};
use crate::proxy::{
    FrontDoorController, FrontDoorHandle, FrontDoorState, InflightTracker, spawn_front_door,
};
use crate::recovery::{RestartAction, UpstreamObservation, decide_restart};
use crate::sockets::{
    OperatorHandler, STATUS_SCHEMA, SocketServerHandle, ensure_socket_dir, operator_socket_path,
    service_config_digest, spawn_operator_server, spawn_status_server, status_socket_path,
    validate_cancel_against_status,
};
use crate::state::{
    SavedState, StableState, StateReadError, StateReadErrorKind, StateStore, Transition, WakeHold,
};
use crate::traits::{AdmissionClient, BootIdentityProvider, Clock, SystemClock};

static SIG_STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn handle_signal(_sig: libc::c_int) {
    SIG_STOP.store(true, Ordering::SeqCst);
}

fn new_daemon_instance(mut entropy: impl Read) -> io::Result<String> {
    let mut nonce = [0_u8; 16];
    entropy.read_exact(&mut nonce)?;
    Ok(nonce.iter().map(|byte| format!("{byte:02x}")).collect())
}

struct ServiceRuntime {
    config: ServiceConfig,
    state: Mutex<LiveState>,
    inflight: Arc<InflightTracker>,
    clock: Arc<SystemClock>,
    daemon_instance: String,
    wake_admission: AtomicU64,
    generation: AtomicU64,
    store: Option<Arc<StateStore>>,
    boot_id: Option<String>,
}

struct LiveState {
    lifecycle_state: LifecycleState,
    reason: String,
    wake_hold: Option<WakeHold>,
    saved: Option<SavedState>,
    state_error: Option<String>,
    last_idle: Option<Result<u64, ProbeError>>,
    last_decision: Option<String>,
    last_decision_reasons: Vec<String>,
    last_observed_ns: u64,
    http_activity_seen: u64,
    pending_wait: Option<Value>,
    wait_cancelled: bool,
}

impl ServiceRuntime {
    fn new(
        config: ServiceConfig,
        clock: Arc<SystemClock>,
        daemon_instance: String,
        store: Option<Arc<StateStore>>,
        boot_id: Option<String>,
    ) -> Self {
        let now_ns = clock.monotonic_ns();
        Self {
            config,
            state: Mutex::new(LiveState {
                lifecycle_state: LifecycleState::Checking,
                reason: "initialized".to_string(),
                wake_hold: None,
                saved: None,
                state_error: None,
                last_idle: None,
                last_decision: None,
                last_decision_reasons: Vec::new(),
                last_observed_ns: now_ns,
                http_activity_seen: 0,
                pending_wait: None,
                wait_cancelled: false,
            }),
            inflight: Arc::new(InflightTracker::new()),
            clock,
            daemon_instance,
            wake_admission: AtomicU64::new(1),
            generation: AtomicU64::new(1),
            store,
            boot_id,
        }
    }

    fn observe_upstream(&self) -> UpstreamObservation {
        let runner = ProcessCommandRunner;
        let http = StdHttpProbeClient;
        if is_ready(&self.config.ready.probe, &runner, &http) {
            return UpstreamObservation::Ready;
        }
        if let Some(absent) = &self.config.ready.absent_probe
            && is_ready(&ProbeSpec::Command(absent.clone()), &runner, &http)
        {
            return UpstreamObservation::Absent;
        }
        UpstreamObservation::Unknown
    }

    fn boot_initialize(self: &Arc<Self>) {
        let loaded = self.store.as_ref().map_or_else(
            || {
                Err(StateReadError {
                    kind: StateReadErrorKind::Missing,
                    detail: "no durable state store configured".into(),
                })
            },
            |store| store.load(&self.config.id),
        );
        {
            let mut st = self.state.lock().unwrap();
            match &loaded {
                Ok(record) => st.saved = Some(record.clone()),
                Err(err) if err.kind != StateReadErrorKind::Missing => Self::block_state(
                    &mut st,
                    format!("Saved state is {}: {}", err.kind.as_str(), err.detail),
                ),
                Err(_) => {}
            }
            if self.boot_id.is_none() {
                Self::block_state(&mut st, "Boot identity is unavailable.".to_string());
            }
        }

        let deadline = self.deadline(self.config.ready.deadline_seconds);
        let observed = loop {
            if SIG_STOP.load(Ordering::SeqCst) {
                return;
            }
            let observed = self.observe_upstream();
            if observed != UpstreamObservation::Unknown || self.clock.monotonic_ns() >= deadline {
                break observed;
            }
            thread::sleep(Duration::from_millis(100));
        };
        let decision = decide_restart(
            loaded.as_ref(),
            self.boot_id.as_deref(),
            self.config.on_boot,
            observed,
            self.clock.monotonic_ns(),
        );

        let mut st = self.state.lock().unwrap();
        match decision.action {
            RestartAction::AdoptReady => {
                self.confirm_ready(&mut st, decision.wake_hold, "Recovery confirmed readiness.");
            }
            RestartAction::AdoptAsleep => {
                self.confirm_asleep(&mut st, "Recovery confirmed upstream absence.");
            }
            RestartAction::Wait => {
                st.lifecycle_state = LifecycleState::Unavailable;
                st.reason = "Recovery could not confirm readiness or absence.".into();
                st.last_observed_ns = self.clock.monotonic_ns();
            }
            RestartAction::Start => {
                if self.begin_start(&mut st, None).unwrap_or(false) {
                    drop(st);
                    let _ = self.finish_start(None);
                }
            }
            RestartAction::Stop => {
                if self.begin_stop(&mut st, "Boot policy requested a sleeping service.") {
                    drop(st);
                    self.finish_stop();
                }
            }
        }
    }

    fn deadline(&self, seconds: u64) -> u64 {
        self.clock
            .monotonic_ns()
            .saturating_add(seconds.saturating_mul(NS_PER_SECOND))
    }

    fn block_state(st: &mut LiveState, message: String) {
        st.reason = message.clone();
        st.state_error = Some(message);
    }

    fn persist(
        &self,
        st: &mut LiveState,
        stable: Option<StableState>,
        transition: Option<Transition>,
        hold: Option<WakeHold>,
        pending_wake_seconds: Option<u64>,
    ) -> bool {
        if st.state_error.is_some() {
            return false;
        }
        let (Some(store), Some(boot_id)) = (&self.store, &self.boot_id) else {
            return false;
        };
        let result = SavedState::new(
            boot_id.clone(),
            stable,
            transition,
            hold,
            pending_wake_seconds,
        )
        .and_then(|record| {
            if st.saved.as_ref() != Some(&record) {
                store
                    .save(&self.config.id, &record)
                    .map_err(|err| err.to_string())?;
            }
            Ok(record)
        });
        match result {
            Ok(record) => {
                st.saved = Some(record);
                true
            }
            Err(err) => {
                Self::block_state(st, format!("Could not persist state: {err}"));
                false
            }
        }
    }

    fn confirm_ready(&self, st: &mut LiveState, hold: Option<WakeHold>, reason: &str) {
        st.lifecycle_state = LifecycleState::Ready;
        st.wake_hold = hold.clone();
        st.last_observed_ns = self.clock.monotonic_ns();
        st.reason = reason.into();
        self.generation.fetch_add(1, Ordering::SeqCst);
        self.persist(st, Some(StableState::Ready), None, hold, None);
    }

    fn confirm_asleep(&self, st: &mut LiveState, reason: &str) {
        st.lifecycle_state = LifecycleState::Asleep;
        st.wake_hold = None;
        st.last_observed_ns = self.clock.monotonic_ns();
        st.reason = reason.into();
        self.persist(st, Some(StableState::Asleep), None, None, None);
    }

    fn persist_start(&self, st: &mut LiveState, seconds: Option<u64>) -> bool {
        let stable = st.saved.as_ref().and_then(|record| record.stable);
        self.persist(st, stable, Some(Transition::Starting), None, seconds)
    }

    fn begin_start(&self, st: &mut LiveState, seconds: Option<u64>) -> Result<bool, String> {
        if let Some(err) = &st.state_error {
            return Err(err.clone());
        }
        let now = self.clock.monotonic_ns();
        match st.lifecycle_state {
            LifecycleState::Ready => {
                let Some(seconds) = seconds else {
                    return Ok(false);
                };
                let hold = WakeHold::new(seconds, now);
                if st
                    .wake_hold
                    .as_ref()
                    .is_none_or(|old| old.deadline_ns() < hold.deadline_ns())
                {
                    self.persist(st, Some(StableState::Ready), None, Some(hold.clone()), None);
                    if let Some(err) = &st.state_error {
                        return Err(err.clone());
                    }
                    st.wake_hold = Some(hold);
                }
                st.last_observed_ns = now;
                Ok(false)
            }
            LifecycleState::Starting => Ok(false),
            LifecycleState::Checking if seconds.is_some() => Err("checking upstream state".into()),
            LifecycleState::Asleep | LifecycleState::Failed | LifecycleState::Checking => {
                if self.config.admission.is_none() && !self.persist_start(st, seconds) {
                    return Err(st.reason.clone());
                }
                st.lifecycle_state = LifecycleState::Starting;
                st.reason = if self.config.admission.is_some() {
                    "Checking startup capacity.".into()
                } else {
                    "waking".into()
                };
                st.last_observed_ns = now;
                let generation = self.wake_admission.fetch_add(1, Ordering::SeqCst);
                if let Some(policy) = &self.config.admission {
                    st.wait_cancelled = false;
                    st.pending_wait = Some(json!({
                        "identity": format!("{}-{now}-{generation}", self.daemon_instance),
                        "generation": generation,
                        "expires_ns": now.saturating_add(policy.wait_seconds.saturating_mul(NS_PER_SECOND)),
                        "reason": st.reason,
                        "cancellation_eligible": true,
                    }));
                }
                Ok(true)
            }
            other => Err(format!("cannot wake from state {}", other.as_str())),
        }
    }

    fn finish_start(&self, seconds: Option<u64>) -> Result<(), String> {
        if self.config.admission.is_none() {
            return self.launch_start(seconds, false);
        }
        match self.admit_start(seconds) {
            Ok(()) => Ok(()),
            Err(error) => {
                let mut st = self.state.lock().unwrap();
                st.pending_wait = None;
                st.last_observed_ns = self.clock.monotonic_ns();
                if st.wait_cancelled {
                    st.lifecycle_state = LifecycleState::Asleep;
                    st.reason = "Capacity wait cancelled.".into();
                    return Ok(());
                }
                st.lifecycle_state = LifecycleState::Failed;
                st.reason = error.0.clone();
                Err(error.0)
            }
        }
    }

    fn admit_start(&self, seconds: Option<u64>) -> Result<(), AdmissionError> {
        let policy = self
            .config
            .admission
            .as_ref()
            .expect("admission configured");
        let client = UnixAdmissionClient;
        let observer = SystemStorageObserver;
        let deadline = self
            .state
            .lock()
            .unwrap()
            .pending_wait
            .as_ref()
            .and_then(|wait| wait["expires_ns"].as_u64())
            .ok_or_else(|| AdmissionError("Capacity wait cancelled.".into()))?;
        let ttl_ms = self
            .config
            .ready
            .deadline_seconds
            .saturating_add(5)
            .saturating_mul(1000);
        let mut ticket = None;
        let reservation = loop {
            let now = self.clock.monotonic_ns();
            if self.state.lock().unwrap().wait_cancelled {
                return Err(AdmissionError("Capacity wait cancelled.".into()));
            }
            if SIG_STOP.load(Ordering::SeqCst) || now >= deadline {
                return Err(AdmissionError("Startup capacity wait timed out.".into()));
            }
            let delay = if let Some(owned) = &ticket {
                let owned: &StartupTicket<'_> = owned;
                match acquire(
                    policy,
                    &owned.identity,
                    self.config.ready.deadline_seconds,
                    self.clock.as_ref(),
                    &client,
                    &observer,
                )? {
                    Ok(reservation) => break reservation,
                    Err(delay) => delay,
                }
            } else {
                let reply =
                    client.exchange(&policy.socket, &json!({"version": 1, "op": "begin"}))?;
                if reply.status == "ready" {
                    ticket = Some(StartupTicket {
                        config: policy,
                        client: &client,
                        identity: reply.request_id,
                    });
                    continue;
                }
                validate_reply(&reply, ttl_ms)?
            };
            let retry_at = self
                .clock
                .monotonic_ns()
                .saturating_add(delay.saturating_mul(1_000_000));
            let until = deadline.min(retry_at);
            while self.clock.monotonic_ns() < until
                && !SIG_STOP.load(Ordering::SeqCst)
                && !self.state.lock().unwrap().wait_cancelled
            {
                thread::sleep(Duration::from_nanos(
                    until
                        .saturating_sub(self.clock.monotonic_ns())
                        .min(100_000_000),
                ));
            }
        };
        self.check_capacity_wait(&self.state.lock().unwrap(), deadline)?;

        match self.observe_upstream() {
            UpstreamObservation::Ready => {
                let hold =
                    seconds.map(|duration| WakeHold::new(duration, self.clock.monotonic_ns()));
                let mut st = self.state.lock().unwrap();
                self.check_capacity_wait(&st, deadline)?;
                st.pending_wait = None;
                self.confirm_ready(
                    &mut st,
                    hold,
                    "Upstream became ready while waiting for capacity.",
                );
                return Ok(());
            }
            UpstreamObservation::Absent => {}
            UpstreamObservation::Unknown => {
                return Err(AdmissionError(
                    "Cannot confirm absence before launch.".into(),
                ));
            }
        }
        reservation.confirm(
            self.config.ready.deadline_seconds,
            self.clock.as_ref(),
            &client,
            &observer,
        )?;
        {
            let mut st = self.state.lock().unwrap();
            // Claim launch under the same lock that validates cancellation. A
            // cancellation accepted during either provider RPC wins this race.
            self.check_capacity_wait(&st, deadline)?;
            st.pending_wait = None;
            if !self.persist_start(&mut st, seconds) {
                return Err(AdmissionError(st.reason.clone()));
            }
            st.reason = "Capacity reserved. Waiting for readiness.".into();
        }
        // Keep the ticket alive until the launch and its readiness check complete.
        let result = self.launch_start(seconds, true).map_err(AdmissionError);
        drop(ticket);
        result
    }

    fn check_capacity_wait(&self, st: &LiveState, deadline: u64) -> Result<(), AdmissionError> {
        if st.wait_cancelled {
            return Err(AdmissionError("Capacity wait cancelled.".into()));
        }
        if self.clock.monotonic_ns() >= deadline || SIG_STOP.load(Ordering::SeqCst) {
            return Err(AdmissionError("Startup capacity wait timed out.".into()));
        }
        Ok(())
    }

    fn launch_start(&self, seconds: Option<u64>, admitted: bool) -> Result<(), String> {
        let runner = ProcessCommandRunner;
        let http = StdHttpProbeClient;
        let window = self.config.ready.deadline_seconds;
        let launch_deadline = self.deadline(window);
        let command_timeout = if admitted { window } else { window.max(5) };
        let result = crate::traits::CommandRunner::run(
            &runner,
            &self.config.start,
            false,
            Some(Duration::from_secs(command_timeout)),
        );
        let failure = match result {
            Err(err) => format!("start failed: {err}"),
            Ok(_) => {
                let deadline = if admitted {
                    launch_deadline
                } else {
                    self.deadline(window)
                };
                while self.clock.monotonic_ns() <= deadline && !SIG_STOP.load(Ordering::SeqCst) {
                    if is_ready(&self.config.ready.probe, &runner, &http) {
                        let hold = seconds
                            .map(|seconds| WakeHold::new(seconds, self.clock.monotonic_ns()));
                        self.confirm_ready(&mut self.state.lock().unwrap(), hold, "ready");
                        return Ok(());
                    }
                    thread::sleep(Duration::from_millis(100));
                }
                "readiness deadline exceeded".into()
            }
        };
        // A failed or interrupted start is not a confirmed stable observation.
        // Keep its intent on disk so a later daemon can reconcile upstream state.
        let mut st = self.state.lock().unwrap();
        st.lifecycle_state = LifecycleState::Failed;
        st.reason = failure.clone();
        st.last_observed_ns = self.clock.monotonic_ns();
        Err(failure)
    }

    fn trigger_wake(self: &Arc<Self>, seconds: u64, token: Option<u64>) -> Result<(), String> {
        let mut st = self.state.lock().unwrap();
        if token.is_some_and(|token| self.wake_admission.load(Ordering::SeqCst) != token) {
            return Ok(());
        }
        if self.begin_start(&mut st, Some(seconds))? {
            let me = Arc::clone(self);
            thread::spawn(move || {
                let _ = me.finish_start(Some(seconds));
            });
        }
        Ok(())
    }

    fn begin_stop(&self, st: &mut LiveState, reason: &str) -> bool {
        let stable = st.saved.as_ref().and_then(|record| record.stable);
        let hold = st.wake_hold.clone();
        if !self.persist(st, stable, Some(Transition::Stopping), hold, None) {
            return false;
        }
        st.lifecycle_state = LifecycleState::Stopping;
        st.reason = reason.into();
        true
    }

    fn finish_stop(&self) {
        let runner = ProcessCommandRunner;
        let result = crate::traits::CommandRunner::run(
            &runner,
            &self.config.stop,
            false,
            Some(Duration::from_secs(30)),
        );
        let observed = self.observe_upstream();
        let mut st = self.state.lock().unwrap();
        match observed {
            UpstreamObservation::Absent => self.confirm_asleep(&mut st, "asleep"),
            UpstreamObservation::Ready => {
                let hold = st.wake_hold.clone();
                self.confirm_ready(&mut st, hold, "Stop did not leave the upstream absent.");
            }
            UpstreamObservation::Unknown => {
                st.lifecycle_state = LifecycleState::Unavailable;
                st.reason = "Stop could not confirm readiness or absence.".into();
                st.last_observed_ns = self.clock.monotonic_ns();
            }
        }
        if let Err(err) = result {
            st.reason = format!("stop failed: {err}");
        }
    }

    fn remaining_hold_ns(&self, st: &LiveState, now_ns: u64) -> Option<u64> {
        (st.lifecycle_state == LifecycleState::Ready).then(|| {
            st.wake_hold
                .as_ref()
                .map_or(0, |hold| hold.deadline_ns().saturating_sub(now_ns))
        })
    }

    fn poll_idle_once(self: &Arc<Self>) {
        let is_ready_state = {
            let st = self.state.lock().unwrap();
            st.lifecycle_state == LifecycleState::Ready && st.state_error.is_none()
        };
        if !is_ready_state {
            return;
        }

        let before_activity = self.inflight.total_http();
        let runner = ProcessCommandRunner;
        let http = StdHttpProbeClient;
        let obs = observe_idle(&self.config.idle, &runner, &http);
        let after_activity = self.inflight.total_http();
        let now_ns = self.clock.monotonic_ns();

        let should_stop = {
            let mut st = self.state.lock().unwrap();
            if st.lifecycle_state != LifecycleState::Ready {
                return;
            }
            let remaining = self
                .remaining_hold_ns(&st, now_ns)
                .map(|ns| ns as f64 / NS_PER_SECOND as f64);
            let veto_active = if self.config.idle.veto_inflight_requests {
                Some(self.inflight.active_http() > 0)
            } else {
                None
            };
            let idle_seconds = obs.as_ref().ok().copied();
            let dec = decide_shutdown(
                &self.config.idle,
                &ShutdownObservations {
                    idle_seconds,
                    remaining_min_awake_seconds: remaining,
                    request_veto_active: veto_active,
                    request_activity_changed: after_activity != before_activity
                        || after_activity != st.http_activity_seen,
                    request_veto_revision: None,
                },
            );
            st.http_activity_seen = after_activity;
            st.last_idle = Some(obs);
            st.last_decision = Some(dec.outcome.as_str().to_string());
            st.last_decision_reasons = dec.reasons.iter().map(|s| (*s).to_string()).collect();
            st.last_observed_ns = now_ns;
            dec.outcome == ShutdownOutcome::Eligible && self.begin_stop(&mut st, "idle shutdown")
        };

        if should_stop {
            self.finish_stop();
        }
    }

    fn status_frame(&self) -> Value {
        let now_ns = self.clock.monotonic_ns();
        let st = self.state.lock().unwrap();
        let remaining = self
            .remaining_hold_ns(&st, now_ns)
            .map(|ns| json!(ns.div_ceil(NS_PER_SECOND)))
            .unwrap_or_else(|| json!("unknown"));
        let veto_active = if self.config.idle.veto_inflight_requests {
            Value::Bool(self.inflight.active_http() > 0)
        } else {
            Value::String("not_applicable".to_string())
        };
        let (idle_seconds, probe_error) = match &st.last_idle {
            Some(Ok(secs)) => (Value::Number((*secs).into()), Value::Null),
            Some(Err(e)) => (
                Value::Null,
                json!({"kind": e.kind.as_str(), "message": e.message}),
            ),
            None => (Value::Null, Value::Null),
        };
        let report = json!({
            "id": self.config.id,
            "idle_seconds": idle_seconds,
            "probe_error": probe_error,
            "idle_after_seconds": self.config.idle.after_seconds,
            "min_awake_seconds": self.config.min_awake_seconds,
            "remaining_min_awake_seconds": remaining,
            "veto_inflight_requests": self.config.idle.veto_inflight_requests,
            "request_veto_active": veto_active,
            "decision": st.last_decision.as_deref().unwrap_or("defer"),
            "decision_reasons": st.last_decision_reasons,
            "observation_source": "live",
            "daemon_instance": self.daemon_instance,
            "state": st.lifecycle_state.as_str(),
        });
        let expires_ns = now_ns.saturating_add(
            self.config
                .idle
                .poll_seconds
                .saturating_mul(2)
                .max(10)
                .saturating_mul(NS_PER_SECOND),
        );
        json!({
            "schema": STATUS_SCHEMA,
            "config": service_config_digest(&self.config),
            "expires_ns": expires_ns,
            "report": report,
        })
    }

    fn local_status_snapshot(&self) -> Value {
        let st = self.state.lock().unwrap();
        let now_ns = self.clock.monotonic_ns();
        let remaining = if st.lifecycle_state == LifecycleState::Asleep {
            Some(0)
        } else {
            self.remaining_hold_ns(&st, now_ns)
                .map(|ns| ns.div_ceil(NS_PER_SECOND))
        };
        let mut pending_wait = st.pending_wait.clone();
        if let Some(wait) = pending_wait.as_mut()
            && wait["expires_ns"]
                .as_u64()
                .is_some_and(|expiry| expiry <= now_ns)
        {
            wait["cancellation_eligible"] = Value::Bool(false);
        }
        let can_wake = st.state_error.is_none()
            && matches!(
                st.lifecycle_state,
                LifecycleState::Asleep | LifecycleState::Failed
            );
        json!({
            "schema": LOCAL_STATUS_SCHEMA,
            "id": self.config.id,
            "state": st.lifecycle_state.as_str(),
            "reason": st.state_error.as_deref().unwrap_or(&st.reason),
            "lifecycle_reason": st.state_error.as_deref().unwrap_or(&st.reason),
            "decision_reason": st.last_decision_reasons.first().cloned().map(Value::String).unwrap_or(Value::Null),
            "remaining_min_awake_seconds": remaining,
            "min_awake_seconds": self.config.min_awake_seconds,
            "can_wake": can_wake,
            "daemon_instance": self.daemon_instance,
            "observed_ns": now_ns,
            "freshness": "live",
            "operator_binding": 1,
            "decision": st.last_decision.clone().map(Value::String).unwrap_or(Value::Null),
            "decision_expires_ns": Value::Null,
            "pending_wait": pending_wait,
        })
    }
}

struct OperatorBridge {
    runtime: Arc<ServiceRuntime>,
}

impl OperatorHandler for OperatorBridge {
    fn status(&self) -> Value {
        self.runtime.local_status_snapshot()
    }

    fn wake(&self, seconds: u64) -> Result<(), String> {
        let rt = &self.runtime;
        if rt.config.admission.is_some() {
            return rt.trigger_wake(seconds, None);
        }
        if rt.begin_start(&mut rt.state.lock().unwrap(), Some(seconds))? {
            rt.finish_start(Some(seconds))?;
        }
        Ok(())
    }

    fn wake_bound(&self, instance: &str, seconds: u64) -> Result<(), String> {
        let rt = &self.runtime;
        if rt.daemon_instance != instance {
            return Err("wake rejected: daemon instance changed".into());
        }
        let mut st = rt.state.lock().unwrap();
        if !matches!(
            st.lifecycle_state,
            LifecycleState::Asleep | LifecycleState::Failed
        ) {
            return Err("wake rejected: service is no longer eligible".into());
        }
        if rt.begin_start(&mut st, Some(seconds))? {
            if rt.config.admission.is_some() {
                let rt = Arc::clone(rt);
                thread::spawn(move || {
                    let _ = rt.finish_start(Some(seconds));
                });
            } else {
                drop(st);
                rt.finish_start(Some(seconds))?;
            }
        }
        Ok(())
    }

    fn cancel_bound(&self, instance: &str, identity: &str, generation: u64) -> Result<(), String> {
        if self.runtime.daemon_instance != instance {
            return Err("cancel rejected: daemon instance changed".into());
        }
        self.cancel(identity, generation)
    }

    fn cancel(&self, wait_identity: &str, wait_generation: u64) -> Result<(), String> {
        let rt = &self.runtime;
        let mut st = rt.state.lock().unwrap();
        validate_cancel_against_status(
            &json!({"pending_wait": st.pending_wait}),
            wait_identity,
            wait_generation,
            rt.clock.monotonic_ns(),
        )?;
        st.pending_wait = None;
        // Keep Starting until the worker has released any in-flight ticket.
        // A concurrent wake cannot replace this attempt before cleanup.
        st.wait_cancelled = true;
        st.reason = "Cancelling capacity wait.".into();
        st.last_observed_ns = rt.clock.monotonic_ns();
        Ok(())
    }
}

struct FrontDoorBridge {
    runtime: Arc<ServiceRuntime>,
}

impl FrontDoorController for FrontDoorBridge {
    fn snapshot(&self) -> FrontDoorState {
        let st = self.runtime.state.lock().unwrap();
        let can_wake = st.state_error.is_none()
            && matches!(
                st.lifecycle_state,
                LifecycleState::Asleep | LifecycleState::Failed
            );
        FrontDoorState {
            service_id: self.runtime.config.id.clone(),
            upstream: self.runtime.config.upstream.clone(),
            state: st.lifecycle_state,
            can_wake,
            min_awake_seconds: self.runtime.config.min_awake_seconds,
            generation: self.runtime.generation.load(Ordering::SeqCst),
            wake_admission: self.runtime.wake_admission.load(Ordering::SeqCst),
        }
    }

    fn begin_wake(&self, seconds: u64, admission_token: u64) -> Result<(), String> {
        self.runtime.trigger_wake(seconds, Some(admission_token))
    }

    fn connection_lost(&self, generation: u64) {
        if self.runtime.generation.load(Ordering::SeqCst) != generation {
            return;
        }
        let mut st = self.runtime.state.lock().unwrap();
        if st.lifecycle_state == LifecycleState::Ready {
            st.lifecycle_state = LifecycleState::Asleep;
            st.reason = "upstream connection lost".to_string();
            st.last_observed_ns = self.runtime.clock.monotonic_ns();
        }
    }

    fn record_http_activity(&self) {
        let mut st = self.runtime.state.lock().unwrap();
        st.last_observed_ns = self.runtime.clock.monotonic_ns();
    }
}

/// Run the foreground Sleepi daemon until `SIGINT` or `SIGTERM`.
pub fn run_daemon(
    services: Vec<ServiceConfig>,
    mesh_share: bool,
    state_dir: Option<PathBuf>,
    sock_dir: PathBuf,
) -> Result<(), String> {
    SIG_STOP.store(false, Ordering::SeqCst);
    unsafe {
        libc::signal(
            libc::SIGINT,
            handle_signal as *const () as libc::sighandler_t,
        );
        libc::signal(
            libc::SIGTERM,
            handle_signal as *const () as libc::sighandler_t,
        );
    }

    ensure_socket_dir(&sock_dir)?;

    let store = match state_dir {
        Some(dir) => {
            Some(Arc::new(StateStore::open(&dir).map_err(|e| {
                format!("open state dir {}: {e}", dir.display())
            })?))
        }
        None => None,
    };
    let boot_id = LinuxProcSource::default().read_boot_id().ok();
    let clock = Arc::new(SystemClock);
    let daemon_instance = std::fs::File::open("/dev/urandom")
        .and_then(new_daemon_instance)
        .map_err(|err| format!("generate daemon instance: {err}"))?;

    let mut runtimes: Vec<Arc<ServiceRuntime>> = Vec::new();
    let mut status_handles: Vec<SocketServerHandle> = Vec::new();
    let mut op_handles: Vec<SocketServerHandle> = Vec::new();
    let mut proxy_handles: Vec<FrontDoorHandle> = Vec::new();

    for svc in services {
        let rt = Arc::new(ServiceRuntime::new(
            svc.clone(),
            Arc::clone(&clock),
            daemon_instance.clone(),
            store.clone(),
            boot_id.clone(),
        ));

        let rt_status = Arc::clone(&rt);
        let sh = spawn_status_server(status_socket_path(&sock_dir, &svc.listen), move || {
            rt_status.status_frame()
        })?;
        status_handles.push(sh);

        let oh = spawn_operator_server(
            operator_socket_path(&sock_dir, &svc.listen),
            Arc::new(OperatorBridge {
                runtime: Arc::clone(&rt),
            }),
        )?;
        op_handles.push(oh);

        let bridge = Arc::new(FrontDoorBridge {
            runtime: Arc::clone(&rt),
        });
        let ph = spawn_front_door(&svc.listen, bridge, Arc::clone(&rt.inflight))?;
        proxy_handles.push(ph);

        runtimes.push(rt);
    }

    let _mesh_handle: Option<MeshServerHandle> = if mesh_share {
        let rts = runtimes.clone();
        let mh = spawn_mesh_server_handle(mesh_socket_path(&sock_dir), clock.clone(), move || {
            Some(rts.iter().map(|r| r.local_status_snapshot()).collect())
        })?;
        Some(mh)
    } else {
        None
    };

    // Probe each service independently after its front door is available.
    let recoveries: Vec<_> = runtimes
        .iter()
        .cloned()
        .map(|rt| thread::spawn(move || rt.boot_initialize()))
        .collect();

    // Periodic idle polling loop until signal
    let mut tick: u64 = 0;
    while !SIG_STOP.load(Ordering::SeqCst) {
        thread::sleep(Duration::from_millis(250));
        tick += 1;
        if tick.is_multiple_of(4) {
            let secs = tick / 4;
            for rt in &runtimes {
                if secs.is_multiple_of(rt.config.idle.poll_seconds.max(1)) {
                    rt.poll_idle_once();
                }
            }
        }
    }

    for recovery in recoveries {
        let _ = recovery.join();
    }
    drop(_mesh_handle);
    drop(proxy_handles);
    drop(op_handles);
    drop(status_handles);
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn daemon_identity_uses_per_launch_entropy_within_the_same_process() {
        let first = new_daemon_instance([1; 16].as_slice()).unwrap();
        let second = new_daemon_instance([2; 16].as_slice()).unwrap();
        assert_eq!(first.len(), 32);
        assert_ne!(first, second);
        assert!(new_daemon_instance([1; 15].as_slice()).is_err());
    }
}
