//! Foreground daemon wiring the P20 lifecycle engine, passive Unix sockets
//! (`<hash>.sock`, `<hash>.op`), opt-in `mesh-summary.sock`, and per-service
//! HTTP front-door proxies.

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde_json::{Value, json};

use crate::activity::{ProbeError, observe_idle};
use crate::admission::UnixAdmissionClient;
use crate::boot::LinuxProcSource;
use crate::commands::ProcessCommandRunner;
use crate::config::ServiceConfig;
use crate::http_client::StdHttpProbeClient;
use crate::lifecycle::{LifecycleState, NS_PER_SECOND, ServiceLifecycle};
use crate::local_status::LOCAL_STATUS_SCHEMA;
use crate::mesh::{MeshServerHandle, mesh_socket_path, spawn_mesh_server_handle};
use crate::policy::{ShutdownObservations, ShutdownOutcome, decide_shutdown};
use crate::proxy::{
    FrontDoorController, FrontDoorHandle, FrontDoorState, InflightTracker, spawn_front_door,
};
use crate::sockets::{
    OperatorHandler, STATUS_SCHEMA, SocketServerHandle, ensure_socket_dir, operator_socket_path,
    service_config_digest, spawn_operator_server, spawn_status_server, status_socket_path,
    validate_cancel_against_status,
};
use crate::state::StateStore;
use crate::traits::{BootIdentityProvider, Clock, SystemClock};

static SIG_STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn handle_signal(_sig: libc::c_int) {
    SIG_STOP.store(true, Ordering::SeqCst);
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
    wake_until_ns: Option<u64>,
    last_idle: Option<Result<u64, ProbeError>>,
    last_decision: Option<String>,
    last_decision_reasons: Vec<String>,
    last_observed_ns: u64,
    http_activity_seen: u64,
    pending_wait: Option<Value>,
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
        let initial_state = match config.on_boot {
            crate::config::OnBoot::Asleep => LifecycleState::Asleep,
            crate::config::OnBoot::Awake => LifecycleState::Checking,
            crate::config::OnBoot::Restore => LifecycleState::Checking,
        };
        Self {
            config,
            state: Mutex::new(LiveState {
                lifecycle_state: initial_state,
                reason: "initialized".to_string(),
                wake_until_ns: None,
                last_idle: None,
                last_decision: None,
                last_decision_reasons: Vec::new(),
                last_observed_ns: now_ns,
                http_activity_seen: 0,
                pending_wait: None,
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

    fn boot_initialize(self: &Arc<Self>) {
        let runner = ProcessCommandRunner;
        let http = StdHttpProbeClient;
        let ready = crate::lifecycle::is_ready(&self.config.ready.probe, &runner, &http);
        let now_ns = self.clock.monotonic_ns();
        let mut st = self.state.lock().unwrap();
        if ready {
            st.lifecycle_state = LifecycleState::Ready;
            st.reason = "upstream ready on boot".to_string();
            st.wake_until_ns =
                Some(now_ns.saturating_add(self.config.min_awake_seconds * NS_PER_SECOND));
        } else if self.config.on_boot == crate::config::OnBoot::Awake {
            drop(st);
            let _ = self.trigger_wake(self.config.min_awake_seconds);
            return;
        } else {
            st.lifecycle_state = LifecycleState::Asleep;
            st.reason = "asleep".to_string();
        }
        st.last_observed_ns = now_ns;
        self.persist_state(&st);
    }

    fn persist_state(&self, st: &LiveState) {
        let (Some(store), Some(boot_id)) = (&self.store, &self.boot_id) else {
            return;
        };
        let stable = match st.lifecycle_state {
            LifecycleState::Ready => Some(crate::state::StableState::Ready),
            LifecycleState::Asleep => Some(crate::state::StableState::Asleep),
            _ => None,
        };
        let transition = match st.lifecycle_state {
            LifecycleState::Starting => Some(crate::state::Transition::Starting),
            LifecycleState::Stopping => Some(crate::state::Transition::Stopping),
            _ => None,
        };
        let rec = crate::state::SavedState {
            boot_id: boot_id.clone(),
            stable,
            transition,
            wake_hold: None,
            pending_wake_seconds: None,
        };
        let _ = store.save(&self.config.id, &rec);
    }

    fn trigger_wake(self: &Arc<Self>, seconds: u64) -> Result<(), String> {
        {
            let mut st = self.state.lock().unwrap();
            match st.lifecycle_state {
                LifecycleState::Asleep | LifecycleState::Failed => {
                    st.lifecycle_state = LifecycleState::Starting;
                    st.reason = "waking".to_string();
                    st.last_observed_ns = self.clock.monotonic_ns();
                    self.wake_admission.fetch_add(1, Ordering::SeqCst);
                    self.persist_state(&st);
                }
                LifecycleState::Ready => {
                    let now_ns = self.clock.monotonic_ns();
                    let new_until = now_ns.saturating_add(seconds.saturating_mul(NS_PER_SECOND));
                    st.wake_until_ns =
                        Some(st.wake_until_ns.map_or(new_until, |u| u.max(new_until)));
                    st.last_observed_ns = now_ns;
                    return Ok(());
                }
                LifecycleState::Starting => {
                    return Ok(());
                }
                other => {
                    return Err(format!("cannot wake from state {}", other.as_str()));
                }
            }
        }

        let me = Arc::clone(self);
        thread::spawn(move || {
            let runner = ProcessCommandRunner;
            let http = StdHttpProbeClient;
            let admission = UnixAdmissionClient;
            let _ = (&admission, ServiceLifecycle::new);
            let start_res = crate::traits::CommandRunner::run(
                &runner,
                &me.config.start,
                false,
                Some(Duration::from_secs(me.config.ready.deadline_seconds.max(5))),
            );
            if let Err(e) = start_res {
                let mut st = me.state.lock().unwrap();
                st.lifecycle_state = LifecycleState::Failed;
                st.reason = format!("start failed: {e}");
                st.last_observed_ns = me.clock.monotonic_ns();
                me.persist_state(&st);
                return;
            }

            let deadline =
                me.clock.monotonic_ns() + me.config.ready.deadline_seconds * NS_PER_SECOND;
            while me.clock.monotonic_ns() <= deadline {
                if crate::lifecycle::is_ready(&me.config.ready.probe, &runner, &http) {
                    let now_ns = me.clock.monotonic_ns();
                    let mut st = me.state.lock().unwrap();
                    st.lifecycle_state = LifecycleState::Ready;
                    st.reason = "ready".to_string();
                    st.wake_until_ns =
                        Some(now_ns.saturating_add(seconds.saturating_mul(NS_PER_SECOND)));
                    st.last_observed_ns = now_ns;
                    me.generation.fetch_add(1, Ordering::SeqCst);
                    me.persist_state(&st);
                    return;
                }
                thread::sleep(Duration::from_millis(100));
            }

            let mut st = me.state.lock().unwrap();
            st.lifecycle_state = LifecycleState::Failed;
            st.reason = "readiness deadline exceeded".to_string();
            st.last_observed_ns = me.clock.monotonic_ns();
            me.persist_state(&st);
        });

        Ok(())
    }

    fn poll_idle_once(self: &Arc<Self>) {
        let is_ready_state = {
            let st = self.state.lock().unwrap();
            st.lifecycle_state == LifecycleState::Ready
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
            let remaining = st
                .wake_until_ns
                .map(|u| u.saturating_sub(now_ns) / NS_PER_SECOND);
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
                    remaining_min_awake_seconds: remaining.map(|r| r as f64),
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
            if dec.outcome == ShutdownOutcome::Eligible {
                st.lifecycle_state = LifecycleState::Stopping;
                st.reason = "idle shutdown".to_string();
                self.persist_state(&st);
                true
            } else {
                false
            }
        };

        if should_stop {
            let _ = crate::traits::CommandRunner::run(
                &runner,
                &self.config.stop,
                false,
                Some(Duration::from_secs(30)),
            );
            let mut st = self.state.lock().unwrap();
            st.lifecycle_state = LifecycleState::Asleep;
            st.reason = "asleep".to_string();
            st.wake_until_ns = None;
            st.last_observed_ns = self.clock.monotonic_ns();
            self.persist_state(&st);
        }
    }

    fn status_frame(&self) -> Value {
        let now_ns = self.clock.monotonic_ns();
        let st = self.state.lock().unwrap();
        let remaining = st
            .wake_until_ns
            .map(|u| Value::Number((u.saturating_sub(now_ns) / NS_PER_SECOND).into()))
            .unwrap_or_else(|| Value::Number(0.into()));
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
        let now_ns = self.clock.monotonic_ns();
        let st = self.state.lock().unwrap();
        let remaining = st
            .wake_until_ns
            .map(|u| Value::Number((u.saturating_sub(now_ns) / NS_PER_SECOND).into()))
            .unwrap_or(Value::Null);
        let can_wake = matches!(
            st.lifecycle_state,
            LifecycleState::Asleep | LifecycleState::Failed
        );
        json!({
            "schema": LOCAL_STATUS_SCHEMA,
            "id": self.config.id,
            "state": st.lifecycle_state.as_str(),
            "reason": st.reason,
            "lifecycle_reason": st.reason,
            "decision_reason": st.last_decision_reasons.first().cloned().map(Value::String).unwrap_or(Value::Null),
            "remaining_min_awake_seconds": remaining,
            "min_awake_seconds": self.config.min_awake_seconds,
            "can_wake": can_wake,
            "daemon_instance": self.daemon_instance,
            "observed_ns": st.last_observed_ns,
            "freshness": "fresh",
            "decision": st.last_decision.clone().map(Value::String).unwrap_or(Value::Null),
            "decision_expires_ns": Value::Null,
            "pending_wait": st.pending_wait.clone().unwrap_or(Value::Null),
        })
    }
}

impl OperatorHandler for ServiceRuntime {
    fn status(&self) -> Value {
        self.local_status_snapshot()
    }

    fn wake(&self, seconds: u64) -> Result<(), String> {
        let mut st = self.state.lock().unwrap();
        match st.lifecycle_state {
            LifecycleState::Asleep | LifecycleState::Failed => {
                st.lifecycle_state = LifecycleState::Starting;
                st.reason = "waking".to_string();
                st.last_observed_ns = self.clock.monotonic_ns();
                self.wake_admission.fetch_add(1, Ordering::SeqCst);
                self.persist_state(&st);
            }
            LifecycleState::Ready => {
                let now_ns = self.clock.monotonic_ns();
                let new_until = now_ns.saturating_add(seconds.saturating_mul(NS_PER_SECOND));
                st.wake_until_ns = Some(st.wake_until_ns.map_or(new_until, |u| u.max(new_until)));
                st.last_observed_ns = now_ns;
                return Ok(());
            }
            LifecycleState::Starting => return Ok(()),
            other => return Err(format!("cannot wake from state {}", other.as_str())),
        }
        drop(st);

        let runner = ProcessCommandRunner;
        let http = StdHttpProbeClient;
        let cfg = self.config.clone();
        let res = crate::traits::CommandRunner::run(
            &runner,
            &cfg.start,
            false,
            Some(Duration::from_secs(cfg.ready.deadline_seconds.max(5))),
        );
        if let Err(e) = res {
            let mut st = self.state.lock().unwrap();
            st.lifecycle_state = LifecycleState::Failed;
            st.reason = format!("start failed: {e}");
            st.last_observed_ns = self.clock.monotonic_ns();
            self.persist_state(&st);
            return Err(format!("start failed: {e}"));
        }
        let deadline = self.clock.monotonic_ns() + cfg.ready.deadline_seconds * NS_PER_SECOND;
        while self.clock.monotonic_ns() <= deadline {
            if crate::lifecycle::is_ready(&cfg.ready.probe, &runner, &http) {
                let now_ns = self.clock.monotonic_ns();
                let mut st = self.state.lock().unwrap();
                st.lifecycle_state = LifecycleState::Ready;
                st.reason = "ready".to_string();
                st.wake_until_ns =
                    Some(now_ns.saturating_add(seconds.saturating_mul(NS_PER_SECOND)));
                st.last_observed_ns = now_ns;
                self.generation.fetch_add(1, Ordering::SeqCst);
                self.persist_state(&st);
                return Ok(());
            }
            thread::sleep(Duration::from_millis(100));
        }
        let mut st = self.state.lock().unwrap();
        st.lifecycle_state = LifecycleState::Failed;
        st.reason = "readiness deadline exceeded".to_string();
        st.last_observed_ns = self.clock.monotonic_ns();
        self.persist_state(&st);
        Err("readiness deadline exceeded".to_string())
    }

    fn cancel(&self, wait_identity: &str, wait_generation: u64) -> Result<(), String> {
        let snap = self.local_status_snapshot();
        validate_cancel_against_status(
            &snap,
            wait_identity,
            wait_generation,
            self.clock.monotonic_ns(),
        )?;
        let mut st = self.state.lock().unwrap();
        st.pending_wait = None;
        st.lifecycle_state = LifecycleState::Asleep;
        st.reason = "wait cancelled".to_string();
        st.last_observed_ns = self.clock.monotonic_ns();
        Ok(())
    }
}

struct FrontDoorBridge {
    runtime: Arc<ServiceRuntime>,
}

impl FrontDoorController for FrontDoorBridge {
    fn snapshot(&self) -> FrontDoorState {
        let st = self.runtime.state.lock().unwrap();
        let can_wake = matches!(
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
        let current = self.runtime.wake_admission.load(Ordering::SeqCst);
        if admission_token != current {
            // Stale/duplicate wake form submission: ignore without double-waking.
            return Ok(());
        }
        self.runtime.trigger_wake(seconds)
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
    let daemon_instance = format!("rust-{}", std::process::id());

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
        rt.boot_initialize();

        let rt_status = Arc::clone(&rt);
        let sh = spawn_status_server(status_socket_path(&sock_dir, &svc.listen), move || {
            rt_status.status_frame()
        })?;
        status_handles.push(sh);

        let oh = spawn_operator_server(
            operator_socket_path(&sock_dir, &svc.listen),
            Arc::clone(&rt),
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

    drop(_mesh_handle);
    drop(proxy_handles);
    drop(op_handles);
    drop(status_handles);
    Ok(())
}
