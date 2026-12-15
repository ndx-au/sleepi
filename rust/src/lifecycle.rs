//! Per-service lifecycle scheduling and state machine matching
//! `src/sleepi/lifecycle.py` at `2bf28fc`.

use std::time::Duration;

use serde_json::{Value, json};

use crate::activity::{ProbeError, observe_idle};
use crate::admission::{AdmissionError, Reservation, validate_reply};
use crate::config::{ProbeSpec, ServiceConfig};
use crate::local_status::{PendingWait, PendingWaitSnapshot};
use crate::policy::{ShutdownDecision, ShutdownObservations, ShutdownOutcome, decide_shutdown};
use crate::recovery::{RestartAction, UpstreamObservation, decide_restart};
use crate::state::{SavedState, StableState, StateStore, Transition, WakeHold};
use crate::traits::{AdmissionClient, Clock, CommandRunner, HttpProbeClient, StorageObserver};

pub const NS_PER_SECOND: u64 = 1_000_000_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LifecycleState {
    Checking,
    Asleep,
    Starting,
    Ready,
    Failed,
    Stopping,
    Unavailable,
}

impl LifecycleState {
    pub fn as_str(&self) -> &'static str {
        match self {
            LifecycleState::Checking => "checking",
            LifecycleState::Asleep => "asleep",
            LifecycleState::Starting => "starting",
            LifecycleState::Ready => "ready",
            LifecycleState::Failed => "failed",
            LifecycleState::Stopping => "stopping",
            LifecycleState::Unavailable => "unavailable",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WakeAttempt {
    pub number: u64,
    pub seconds: u64,
    pub admitted_ns: u64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct IdlePoll {
    pub number: u64,
    pub ready_generation: u64,
    pub evaluated_ns: u64,
    pub observations: ShutdownObservations,
    pub probe_error: Option<(String, String)>,
    pub decision: ShutdownDecision,
}

pub struct ServiceLifecycle<'a> {
    pub config: ServiceConfig,
    pub daemon_instance: String,
    pub boot_id: Option<String>,
    pub store: &'a StateStore,
    pub clock: &'a dyn Clock,
    pub saved: Option<SavedState>,
    pub lifecycle_error: Option<String>,
    pub confirmed_absent: bool,
    pub state: LifecycleState,
    pub lifecycle_reason: String,
    pub startup_error: Option<String>,
    pub stop_error: Option<String>,
    pub ready_generation: u64,
    pub wake_hold: Option<WakeHold>,
    pub last_idle_poll: Option<IdlePoll>,
    pub attempt_number: u64,
    pub poll_number: u64,
    pub next_idle_poll_ns: u64,
    pub closing: bool,
    pub waiting_capacity: bool,
    pub wait_generation: u64,
    pub pending_wait: Option<PendingWait>,
    cleared_wait: Option<(PendingWait, String)>,
}

impl<'a> ServiceLifecycle<'a> {
    pub fn new(
        config: ServiceConfig,
        daemon_instance: String,
        boot_id: Option<String>,
        store: &'a StateStore,
        clock: &'a dyn Clock,
    ) -> Self {
        Self {
            config,
            daemon_instance,
            boot_id,
            store,
            clock,
            saved: None,
            lifecycle_error: None,
            confirmed_absent: false,
            state: LifecycleState::Checking,
            lifecycle_reason: "Checking upstream readiness and saved state.".into(),
            startup_error: None,
            stop_error: None,
            ready_generation: 0,
            wake_hold: None,
            last_idle_poll: None,
            attempt_number: 0,
            poll_number: 0,
            next_idle_poll_ns: 0,
            closing: false,
            waiting_capacity: false,
            wait_generation: 0,
            pending_wait: None,
            cleared_wait: None,
        }
    }

    pub fn can_wake(&self) -> bool {
        !self.closing
            && self.lifecycle_error.is_none()
            && ((self.confirmed_absent
                && matches!(
                    self.state,
                    LifecycleState::Asleep | LifecycleState::Unavailable
                ))
                || self.state == LifecycleState::Failed)
    }

    pub fn wake_admission(&self) -> Option<(u64, u64)> {
        if self.can_wake() {
            Some((self.ready_generation, self.attempt_number))
        } else {
            None
        }
    }

    /// Admit one explicit wake (coalesces concurrent bursts: only the first
    /// call transitions from wakeable -> `Starting` and returns `Some(attempt)`).
    pub fn begin_wake(&mut self, seconds: u64) -> Option<WakeAttempt> {
        if !self.can_wake() {
            return None;
        }
        self.lifecycle_reason = "Explicit wake admitted. Waiting for startup and readiness.".into();
        self.attempt_number += 1;
        let attempt = WakeAttempt {
            number: self.attempt_number,
            seconds,
            admitted_ns: self.clock.monotonic_ns(),
        };
        self.state = LifecycleState::Starting;
        self.startup_error = None;
        self.stop_error = None;
        Some(attempt)
    }

    pub fn begin_wait(&mut self, identity: String, wait_seconds: u64) {
        self.wait_generation += 1;
        let wait = PendingWait {
            identity,
            generation: self.wait_generation,
            reason: "Waiting for startup capacity.".into(),
            expires_ns: self
                .clock
                .monotonic_ns()
                .saturating_add(wait_seconds.saturating_mul(NS_PER_SECOND)),
        };
        self.lifecycle_reason = wait.reason.clone();
        self.pending_wait = Some(wait);
        self.cleared_wait = None;
        self.waiting_capacity = true;
    }

    pub fn clear_wait(&mut self, clearance: &str) {
        if let Some(wait) = self.pending_wait.take() {
            self.cleared_wait = Some((wait, clearance.to_string()));
        }
        self.waiting_capacity = false;
    }

    pub fn wait_cancellation_eligible(&self) -> Option<bool> {
        let wait = self.pending_wait.as_ref()?;
        if !self.waiting_capacity {
            return Some(false);
        }
        Some(wait.expires_ns > self.clock.monotonic_ns())
    }

    pub fn pending_wait_snapshot(&self) -> Option<PendingWaitSnapshot> {
        let wait = self.pending_wait.as_ref()?;
        Some(PendingWaitSnapshot {
            identity: wait.identity.clone(),
            generation: wait.generation,
            cancellation_eligible: self.wait_cancellation_eligible(),
            reason: wait.reason.clone(),
            expires_ns: wait.expires_ns,
        })
    }

    /// Withdraw a matching eligible pending wait. Returns `Ok(())` on accepted
    /// cancellation, or `Err(reason)` matching Python `cancel_wait`.
    pub fn cancel_wait(&mut self, identity: &str, generation: u64) -> Result<(), String> {
        let Some(wait) = self.pending_wait.clone() else {
            if let Some((cleared, clearance)) = &self.cleared_wait
                && cleared.identity == identity && cleared.generation == generation {
                    return Err(match clearance.as_str() {
                        "expired" => "Wait expired.".into(),
                        "cancelled" => "Wait already cancelled.".into(),
                        "completed" => "Wait already completed.".into(),
                        other => format!("Wait no longer pending ({other})."),
                    });
                }
            return Err("No pending capacity wait.".into());
        };
        if wait.identity != identity {
            return Err("Wait identity mismatch.".into());
        }
        if wait.generation != generation {
            return Err("Wait generation mismatch.".into());
        }
        if wait.expires_ns <= self.clock.monotonic_ns() {
            self.clear_wait("expired");
            return Err("Wait expired.".into());
        }
        if !self.waiting_capacity {
            return Err("Cancellation not eligible.".into());
        }
        self.clear_wait("cancelled");
        Ok(())
    }

    pub fn observe_upstream(
        &self,
        runner: &dyn CommandRunner,
        http: &dyn HttpProbeClient,
    ) -> UpstreamObservation {
        if is_ready(&self.config.ready.probe, runner, http) {
            return UpstreamObservation::Ready;
        }
        if let Some(absent) = &self.config.ready.absent_probe
            && is_ready(&ProbeSpec::Command(absent.clone()), runner, http) {
                return UpstreamObservation::Absent;
            }
        UpstreamObservation::Unknown
    }

    /// Run startup recovery synchronously using injected effects.
    pub fn recover(
        &mut self,
        runner: &dyn CommandRunner,
        http: &dyn HttpProbeClient,
        admission_client: Option<&dyn AdmissionClient>,
        storage_obs: Option<&dyn StorageObserver>,
    ) {
        self.state = LifecycleState::Checking;
        self.lifecycle_reason = "Checking upstream readiness and saved state.".into();
        self.startup_error = None;
        self.stop_error = None;
        self.last_idle_poll = None;

        let loaded = self.store.load(&self.config.id);
        match &loaded {
            Ok(saved) => {
                self.saved = Some(saved.clone());
                if self.boot_id.as_deref() == Some(saved.boot_id.as_str())
                    && saved.transition == Some(Transition::Starting)
                {
                    self.lifecycle_reason = "Reconciling an interrupted start.".into();
                    self.state = LifecycleState::Starting;
                }
            }
            Err(err) => {
                if err.kind != crate::state::StateReadErrorKind::Missing {
                    self.block_lifecycle(&format!(
                        "Saved state is {}: {}",
                        err.kind.as_str(),
                        err.detail
                    ));
                }
            }
        }
        if self.boot_id.is_none() {
            self.block_lifecycle("Boot identity is unavailable.");
        }

        let observed = self.observe_upstream(runner, http);
        let decision = decide_restart(
            loaded.as_ref(),
            self.boot_id.as_deref(),
            self.config.on_boot,
            observed,
            self.clock.monotonic_ns(),
        );

        match decision.action {
            RestartAction::Wait => {
                self.startup_error = Some("Recovery could not confirm readiness or absence.".into());
                self.state = LifecycleState::Unavailable;
                self.confirmed_absent = false;
            }
            RestartAction::AdoptReady => {
                self.lifecycle_reason = "Recovery confirmed upstream readiness.".into();
                self.confirm_ready(decision.wake_hold);
            }
            RestartAction::AdoptAsleep => {
                self.lifecycle_reason = "Recovery confirmed the upstream is absent.".into();
                self.confirm_asleep(false);
            }
            RestartAction::Start => {
                self.lifecycle_reason = "Boot policy requested an awake service.".into();
                self.state = LifecycleState::Starting;
                self.execute_start(None, runner, http, admission_client, storage_obs);
            }
            RestartAction::Stop => {
                self.lifecycle_reason = "Boot policy requested a sleeping service.".into();
                self.state = LifecycleState::Stopping;
                self.wake_hold = None;
                self.execute_stop(runner, http);
            }
        }
    }

    /// Execute a start transition (with optional startup capacity admission).
    pub fn execute_start(
        &mut self,
        attempt: Option<&WakeAttempt>,
        runner: &dyn CommandRunner,
        http: &dyn HttpProbeClient,
        admission_client: Option<&dyn AdmissionClient>,
        storage_obs: Option<&dyn StorageObserver>,
    ) {
        let Some(adm_cfg) = self.config.admission.clone() else {
            self.launch(attempt, None, runner, http, admission_client, storage_obs);
            return;
        };

        let (Some(client), Some(storage)) = (admission_client, storage_obs) else {
            self.fail("Capacity provider unavailable or invalid.", true);
            return;
        };

        let deadline_ns = self
            .clock
            .monotonic_ns()
            .saturating_add(adm_cfg.wait_seconds.saturating_mul(NS_PER_SECOND));
        let mut request_id: Option<String> = None;

        let reservation_res: Result<Reservation, AdmissionError> = (|| {
            loop {
                if self.clock.monotonic_ns() >= deadline_ns {
                    return Err(AdmissionError("Startup capacity wait timed out.".into()));
                }
                let Some(req_id) = request_id.clone() else {
                    let reply = client.exchange(
                        &adm_cfg.socket,
                        &json!({"version": 1, "op": "begin"}),
                    )?;
                    if reply.status == "ready" {
                        request_id = Some(reply.request_id.clone());
                        self.begin_wait(reply.request_id, adm_cfg.wait_seconds);
                        continue;
                    }
                    let delay =
                        validate_reply(&reply, (self.config.ready.deadline_seconds + 5) * 1000)?;
                    if delay > 0 {
                        return Err(AdmissionError("Startup capacity wait timed out.".into()));
                    }
                    continue;
                };
                let (inode, est) = storage.observe_storage(&adm_cfg)?;
                let ttl_s = self.config.ready.deadline_seconds + 5;
                let sent_ns = self.clock.monotonic_ns();
                let reply = client.exchange(
                    &adm_cfg.socket,
                    &json!({
                        "version": 1,
                        "op": "acquire",
                        "request_id": req_id,
                        "ram_bytes": adm_cfg.memory_bytes,
                        "ttl_s": ttl_s,
                        "storage": est,
                    }),
                )?;
                let delay = validate_reply(&reply, ttl_s * 1000)?;
                if delay == 0 {
                    let rem_ns = reply.remaining_ms.unwrap_or(0).saturating_mul(1_000_000);
                    return Ok(Reservation {
                        config: adm_cfg.clone(),
                        request_id: req_id,
                        ttl_s,
                        storage: est,
                        inode,
                        expires_ns: sent_ns.saturating_add(rem_ns),
                    });
                }
                return Err(AdmissionError("Startup capacity wait timed out.".into()));
            }
        })();

        match reservation_res {
            Ok(reservation) => {
                self.clear_wait("completed");
                self.lifecycle_reason = "Capacity reserved. Confirming upstream state.".into();
                self.launch(
                    attempt,
                    Some(&reservation),
                    runner,
                    http,
                    Some(client),
                    Some(storage),
                );
                let _ = reservation.release(client);
            }
            Err(err) => {
                let clearance = if err.0.contains("timed out") {
                    "expired"
                } else {
                    "failed"
                };
                self.clear_wait(clearance);
                if let Some(req_id) = request_id {
                    let _ = client.exchange(
                        &adm_cfg.socket,
                        &json!({"version": 1, "request_id": req_id, "op": "release"}),
                    );
                }
                self.fail(&err.0, true);
            }
        }
    }

    fn launch(
        &mut self,
        attempt: Option<&WakeAttempt>,
        reservation: Option<&Reservation>,
        runner: &dyn CommandRunner,
        http: &dyn HttpProbeClient,
        admission_client: Option<&dyn AdmissionClient>,
        storage_obs: Option<&dyn StorageObserver>,
    ) {
        self.confirmed_absent = false;
        if !self.publish_intent(Transition::Starting, attempt) {
            self.state = LifecycleState::Unavailable;
            return;
        }
        if let Some(res) = reservation {
            let observed = self.observe_upstream(runner, http);
            if observed == UpstreamObservation::Ready {
                let hold = attempt.map(|a| WakeHold::new(a.seconds, self.clock.monotonic_ns()));
                self.confirm_ready(hold);
                self.lifecycle_reason = "Upstream became ready while waiting for capacity.".into();
                return;
            }
            let now_plus_deadline = self
                .clock
                .monotonic_ns()
                .saturating_add(self.config.ready.deadline_seconds.saturating_mul(NS_PER_SECOND));
            if now_plus_deadline >= res.expires_ns {
                self.fail("Startup reservation expired before launch.", true);
                return;
            }
            if observed != UpstreamObservation::Absent {
                self.fail("Cannot confirm absence before launch.", true);
                return;
            }
            if let (Some(c), Some(s)) = (admission_client, storage_obs)
                && let Err(err) = res.confirm(self.config.ready.deadline_seconds, self.clock, c, s) {
                    self.fail(&err.0, true);
                    return;
                }
            self.lifecycle_reason = "Capacity reserved. Waiting for readiness.".into();
        }

        let timeout = Duration::from_secs(self.config.ready.deadline_seconds);
        if let Err(err) = runner.run(&self.config.start, false, Some(timeout)) {
            self.fail(
                &format!("Start command failed ({err})."),
                attempt.is_some(),
            );
            return;
        }
        if !is_ready(&self.config.ready.probe, runner, http) {
            self.fail("Startup timed out.", attempt.is_some());
            return;
        }
        let hold = attempt.map(|a| WakeHold::new(a.seconds, self.clock.monotonic_ns()));
        self.confirm_ready(hold);
        self.lifecycle_reason = if attempt.is_some() {
            "Explicit wake reached readiness.".into()
        } else {
            "Boot policy start reached readiness.".into()
        };
    }

    /// Evaluate one idle poll cycle (two-sample confirmation when eligible).
    pub fn evaluate_idle<F>(
        &mut self,
        runner: &dyn CommandRunner,
        http: &dyn HttpProbeClient,
        mut observations_fn: F,
    ) where
        F: FnMut(Option<u64>) -> ShutdownObservations,
    {
        if self.closing || self.lifecycle_error.is_some() || self.state != LifecycleState::Ready {
            return;
        }
        let generation = self.ready_generation;
        self.last_idle_poll = None;

        let mut revision: Option<u64> = None;
        let mut final_obs = ShutdownObservations::default();
        let mut final_err: Option<(String, String)> = None;
        let mut final_decision = ShutdownDecision {
            outcome: ShutdownOutcome::Defer,
            reasons: vec!["Idle probe failed."],
        };

        for is_final in [false, true] {
            let (idle_seconds, err) = match observe_idle(&self.config.idle, runner, http) {
                Ok(secs) => (Some(secs), None),
                Err(ProbeError { kind, message }) => {
                    (None, Some((kind.as_str().to_string(), message)))
                }
            };
            if self.closing
                || self.state != LifecycleState::Ready
                || generation != self.ready_generation
            {
                return;
            }
            let mut obs = observations_fn(idle_seconds);
            if is_final && obs.request_veto_revision != revision {
                obs.request_activity_changed = true;
            }
            let decision = decide_shutdown(&self.config.idle, &obs);
            final_obs = obs.clone();
            final_err = err;
            final_decision = decision.clone();
            if decision.outcome != ShutdownOutcome::Eligible {
                break;
            }
            revision = obs.request_veto_revision;
        }

        self.poll_number += 1;
        let now = self.clock.monotonic_ns();
        self.next_idle_poll_ns =
            now.saturating_add(self.config.idle.poll_seconds.saturating_mul(NS_PER_SECOND));
        let poll = IdlePoll {
            number: self.poll_number,
            ready_generation: generation,
            evaluated_ns: now,
            observations: final_obs.clone(),
            probe_error: final_err,
            decision: final_decision.clone(),
        };
        self.last_idle_poll = Some(poll);

        if final_decision.outcome == ShutdownOutcome::Eligible {
            let idle_val = final_obs.idle_seconds.unwrap_or(0);
            self.lifecycle_reason = format!(
                "Idle for {idle_val} seconds (threshold {}); all shutdown conditions were met.",
                self.config.idle.after_seconds
            );
            self.state = LifecycleState::Stopping;
            self.last_idle_poll = None;
            self.execute_stop(runner, http);
        }
    }

    /// Return fresh cached poll report and `decision_expires_ns`, or `None` if expired/invalidated.
    pub fn current_poll(&self, veto_revision: u64) -> Option<(Value, u64)> {
        let poll = self.last_idle_poll.as_ref()?;
        let now = self.clock.monotonic_ns();
        if self.state != LifecycleState::Ready
            || poll.ready_generation != self.ready_generation
            || now >= self.next_idle_poll_ns
            || (self.config.idle.veto_inflight_requests
                && poll.observations.request_veto_revision != Some(veto_revision))
        {
            return None;
        }
        let mut expires_ns = self.next_idle_poll_ns.min(i64::MAX as u64);
        if poll
            .observations
            .remaining_min_awake_seconds
            .map(|r| r > 0.0)
            .unwrap_or(false)
        {
            let wake_deadline = self.wake_hold.as_ref()?.deadline_ns();
            if wake_deadline <= now {
                return None;
            }
            let awake_ns = wake_deadline - now;
            expires_ns = expires_ns.min(now.saturating_add(awake_ns));
        }
        let report = json!({
            "service": self.config.id,
            "daemon_instance": self.daemon_instance,
            "poll": poll.number,
            "ready_generation": poll.ready_generation,
            "evaluated_ns": poll.evaluated_ns,
            "idle_seconds": poll.observations.idle_seconds,
            "idle_after_seconds": self.config.idle.after_seconds,
            "remaining_min_awake_seconds": poll.observations.remaining_min_awake_seconds,
            "veto_inflight_requests": self.config.idle.veto_inflight_requests,
            "request_veto_active": poll.observations.request_veto_active,
            "request_activity_changed": poll.observations.request_activity_changed,
            "probe_error": poll.probe_error.as_ref().map(|(k, m)| json!({"kind": k, "message": m})),
            "decision": poll.decision.outcome.as_str(),
            "decision_reasons": poll.decision.reasons,
        });
        Some((report, expires_ns))
    }

    pub fn execute_stop(&mut self, runner: &dyn CommandRunner, http: &dyn HttpProbeClient) {
        if !self.publish_intent(Transition::Stopping, None) {
            self.confirm_ready(self.wake_hold.clone());
            return;
        }
        self.stop_error = None;
        let stop_res = runner.run(&self.config.stop, false, None);
        match stop_res {
            Err(err) => {
                self.stop_error = Some(format!("Stop command failed ({err})."));
            }
            Ok(_) => {
                if self.config.ready.absent_probe.is_none() {
                    self.stop_error = None;
                    self.confirm_asleep(false);
                    return;
                }
            }
        }

        let observed = self.observe_upstream(runner, http);
        if observed == UpstreamObservation::Absent && self.stop_error.is_none() {
            self.confirm_asleep(false);
            return;
        }
        if self.stop_error.is_none() {
            self.stop_error =
                Some("Stop returned successfully without confirming absence.".into());
        }
        match observed {
            UpstreamObservation::Ready => self.confirm_ready(self.wake_hold.clone()),
            UpstreamObservation::Absent => self.confirm_asleep(true),
            UpstreamObservation::Unknown => {
                self.confirmed_absent = false;
                self.state = LifecycleState::Unavailable;
            }
        }
    }

    pub fn remaining_min_awake_seconds(&self) -> Option<u64> {
        if self.state != LifecycleState::Ready {
            return None;
        }
        let Some(hold) = &self.wake_hold else {
            return Some(0);
        };
        let now = self.clock.monotonic_ns();
        let rem_ns = hold.deadline_ns().saturating_sub(now);
        Some(rem_ns.div_ceil(NS_PER_SECOND))
    }

    fn block_lifecycle(&mut self, _message: &str) {
        self.lifecycle_error =
            Some("Lifecycle actions are disabled until state is repaired.".into());
    }

    fn publish(&mut self, record: SavedState) -> bool {
        if self.lifecycle_error.is_some() {
            return false;
        }
        if self.saved.as_ref() == Some(&record) {
            return true;
        }
        if let Err(err) = self.store.save(&self.config.id, &record) {
            self.block_lifecycle(&format!("Could not persist state: {err}"));
            return false;
        }
        self.saved = Some(record);
        true
    }

    fn publish_intent(&mut self, transition: Transition, attempt: Option<&WakeAttempt>) -> bool {
        let Some(boot_id) = self.boot_id.clone() else {
            return false;
        };
        let stable = self.saved.as_ref().and_then(|s| s.stable);
        let wake_hold = if transition == Transition::Stopping {
            self.wake_hold.clone()
        } else {
            None
        };
        let pending_wake_seconds = attempt.map(|a| a.seconds);
        let Ok(record) = SavedState::new(
            boot_id,
            stable,
            Some(transition),
            wake_hold,
            pending_wake_seconds,
        ) else {
            return false;
        };
        self.publish(record)
    }

    fn confirm_ready(&mut self, hold: Option<WakeHold>) {
        if let Some(boot_id) = self.boot_id.clone()
            && let Ok(rec) =
                SavedState::new(boot_id, Some(StableState::Ready), None, hold.clone(), None)
            {
                let _ = self.publish(rec);
            }
        self.wake_hold = hold;
        self.confirmed_absent = false;
        self.ready_generation += 1;
        self.last_idle_poll = None;
        self.state = LifecycleState::Ready;
    }

    fn confirm_asleep(&mut self, stop_failed: bool) {
        if let Some(boot_id) = self.boot_id.clone()
            && let Ok(rec) = SavedState::new(boot_id, Some(StableState::Asleep), None, None, None) {
                let _ = self.publish(rec);
            }
        self.wake_hold = None;
        self.confirmed_absent = true;
        self.state = if stop_failed {
            LifecycleState::Unavailable
        } else {
            LifecycleState::Asleep
        };
    }

    fn fail(&mut self, message: &str, retry: bool) {
        self.startup_error = Some(message.to_string());
        self.state = if retry {
            LifecycleState::Failed
        } else {
            LifecycleState::Unavailable
        };
    }
}

pub fn is_ready(
    probe: &ProbeSpec,
    runner: &dyn CommandRunner,
    http: &dyn HttpProbeClient,
) -> bool {
    match probe {
        ProbeSpec::Command(cmd) => runner.run(cmd, false, Some(Duration::from_secs(5))).is_ok(),
        ProbeSpec::Http(h) => http
            .get(&h.url, Duration::from_secs(5))
            .map(|r| (200..300).contains(&r.status))
            .unwrap_or(false),
    }
}
