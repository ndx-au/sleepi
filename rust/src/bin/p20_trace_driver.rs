//! Deterministic P20 differential trace driver for comparing Rust lifecycle
//! actions and stored state against the frozen Python `2bf28fc` reference.

use std::collections::VecDeque;
use std::io::{self, Read};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::Duration;

use serde_json::{Value, json};

use sleepi::admission::{AdmissionError, AdmissionReply, StorageEstimate};
use sleepi::commands::CommandError;
use sleepi::config::{
    AdmissionConfig, CommandSpec, HttpProbe, IdlePolicy, OnBoot, ProbeSpec, Readiness,
    ServiceConfig,
};
use sleepi::lifecycle::ServiceLifecycle;
use sleepi::local_status::classify_cancel;
use sleepi::policy::ShutdownObservations;
use sleepi::state::StateStore;
use sleepi::traits::{
    AdmissionClient, CommandRunner, FakeClock, HttpProbeClient, HttpProbeError, HttpProbeResponse,
    StorageObserver,
};

struct ScriptedEffects {
    actions: Mutex<Vec<String>>,
    ready: Mutex<bool>,
    absent: Mutex<bool>,
    idle_responses: Mutex<VecDeque<Result<Vec<u8>, CommandError>>>,
    admission_replies: Mutex<VecDeque<Result<AdmissionReply, AdmissionError>>>,
    start_fails: Mutex<bool>,
}

impl ScriptedEffects {
    fn new() -> Self {
        Self {
            actions: Mutex::new(Vec::new()),
            ready: Mutex::new(false),
            absent: Mutex::new(true),
            idle_responses: Mutex::new(VecDeque::new()),
            admission_replies: Mutex::new(VecDeque::new()),
            start_fails: Mutex::new(false),
        }
    }

    fn record(&self, action: impl Into<String>) {
        self.actions.lock().unwrap().push(action.into());
    }
}

impl CommandRunner for ScriptedEffects {
    fn run(
        &self,
        command: &CommandSpec,
        _capture: bool,
        _timeout: Option<Duration>,
    ) -> Result<Vec<u8>, CommandError> {
        let cmd = command.argv.first().map(String::as_str).unwrap_or("");
        match cmd {
            "start" => {
                self.record("start");
                if *self.start_fails.lock().unwrap() {
                    return Err(CommandError::ExitStatus(1));
                }
                *self.ready.lock().unwrap() = true;
                *self.absent.lock().unwrap() = false;
                Ok(Vec::new())
            }
            "stop" => {
                self.record("stop");
                *self.ready.lock().unwrap() = false;
                *self.absent.lock().unwrap() = true;
                Ok(Vec::new())
            }
            "absent" => {
                if *self.absent.lock().unwrap() {
                    Ok(Vec::new())
                } else {
                    Err(CommandError::ExitStatus(1))
                }
            }
            "idle" => {
                let mut q = self.idle_responses.lock().unwrap();
                let res = q
                    .pop_front()
                    .unwrap_or_else(|| Ok(br#"{"idle_seconds": 0}"#.to_vec()));
                match &res {
                    Ok(bytes) => {
                        let s = String::from_utf8_lossy(bytes);
                        self.record(format!("probe:{s}"));
                    }
                    Err(CommandError::Timeout) => self.record("probe:timeout"),
                    Err(_) => self.record("probe:failed"),
                }
                res
            }
            _ => Ok(Vec::new()),
        }
    }
}

impl HttpProbeClient for ScriptedEffects {
    fn get(&self, _url: &str, _timeout: Duration) -> Result<HttpProbeResponse, HttpProbeError> {
        if *self.ready.lock().unwrap() {
            Ok(HttpProbeResponse {
                status: 200,
                body: b"ok".to_vec(),
            })
        } else {
            Ok(HttpProbeResponse {
                status: 503,
                body: b"sleeping".to_vec(),
            })
        }
    }
}

impl AdmissionClient for ScriptedEffects {
    fn exchange(&self, _socket: &str, params: &Value) -> Result<AdmissionReply, AdmissionError> {
        let op = params
            .get("op")
            .and_then(Value::as_str)
            .unwrap_or("unknown");
        self.record(format!("admission:{op}"));
        if op == "release" {
            return Ok(AdmissionReply {
                version: 1,
                request_id: params
                    .get("request_id")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .into(),
                reason: "released".into(),
                status: "released".into(),
                remaining_ms: None,
                retry_ms: None,
            });
        }
        let mut q = self.admission_replies.lock().unwrap();
        q.pop_front().unwrap_or_else(|| {
            Err(AdmissionError(
                "Capacity provider unavailable or invalid.".into(),
            ))
        })
    }
}

impl StorageObserver for ScriptedEffects {
    fn observe_storage(
        &self,
        config: &AdmissionConfig,
    ) -> Result<(u64, StorageEstimate), AdmissionError> {
        Ok((
            1001,
            StorageEstimate {
                destination: config.destination.clone(),
                required_mount: None,
                filesystem: 1,
                mount_id: 2,
                expected_bytes: config.expected_bytes,
                available_bytes: config.expected_bytes * 4,
                root_filesystem: 1,
                root_available_bytes: 1024 * 1024 * 1024,
            },
        ))
    }
}

fn build_service_config(spec: &Value) -> ServiceConfig {
    let id = spec["id"].as_str().unwrap_or("svc").to_string();
    let on_boot = match spec["on_boot"].as_str().unwrap_or("asleep") {
        "awake" => OnBoot::Awake,
        "restore" => OnBoot::Restore,
        _ => OnBoot::Asleep,
    };
    let after_seconds = spec["idle_after_seconds"].as_u64().unwrap_or(60);
    let poll_seconds = spec["poll_seconds"].as_u64().unwrap_or(10);
    let min_awake_seconds = spec["min_awake_seconds"].as_u64().unwrap_or(60);
    let veto = spec["veto_inflight_requests"].as_bool().unwrap_or(true);
    let use_admission = spec["admission"].as_bool().unwrap_or(false);

    ServiceConfig {
        id,
        listen: "127.0.0.1:8080".into(),
        upstream: "http://127.0.0.1:9000".into(),
        idle: IdlePolicy {
            probe: ProbeSpec::Command(CommandSpec {
                argv: vec!["idle".into()],
            }),
            after_seconds,
            poll_seconds,
            timeout_seconds: 5,
            veto_inflight_requests: veto,
        },
        min_awake_seconds,
        start: CommandSpec {
            argv: vec!["start".into()],
        },
        stop: CommandSpec {
            argv: vec!["stop".into()],
        },
        ready: Readiness {
            probe: ProbeSpec::Http(HttpProbe {
                url: "http://127.0.0.1:9000/health".into(),
            }),
            deadline_seconds: 10,
            absent_probe: Some(CommandSpec {
                argv: vec!["absent".into()],
            }),
        },
        on_boot,
        admission: if use_admission {
            Some(AdmissionConfig {
                socket: "/run/resource-cop.sock".into(),
                memory_bytes: 1024 * 1024,
                wait_seconds: 30,
                destination: "/tmp".into(),
                expected_bytes: 1024,
            })
        } else {
            None
        },
    }
}

fn main() {
    let mut raw = String::new();
    io::stdin().read_to_string(&mut raw).expect("read stdin");
    let script: Value = serde_json::from_str(&raw).expect("parse script JSON");

    let state_dir = PathBuf::from(script["state_dir"].as_str().expect("state_dir"));
    let boot_id = script["boot_id"].as_str().map(String::from);
    let cfg = build_service_config(&script["service"]);

    let store = StateStore::open(&state_dir).expect("open StateStore");
    let clock = FakeClock::new(1_000_000_000, 1_700_000_000);
    let effects = ScriptedEffects::new();

    if let Some(r) = script["initial_ready"].as_bool() {
        *effects.ready.lock().unwrap() = r;
    }
    if let Some(a) = script["initial_absent"].as_bool() {
        *effects.absent.lock().unwrap() = a;
    }

    let mut lc = ServiceLifecycle::new(cfg.clone(), "rust-driver".into(), boot_id, &store, &clock);

    for step in script["steps"].as_array().expect("steps") {
        let op = step["op"].as_str().expect("step.op");
        match op {
            "recover" => {
                lc.recover(&effects, &effects, Some(&effects), Some(&effects));
                effects.record(format!("state:{}", lc.state.as_str()));
            }
            "wake_burst" => {
                let count = step["count"].as_u64().unwrap_or(2);
                let seconds = step["seconds"].as_u64().unwrap_or(cfg.min_awake_seconds);
                let mut admitted_attempt = None;
                for _ in 0..count {
                    if let Some(att) = lc.begin_wake(seconds) {
                        effects.record("wake:admitted");
                        admitted_attempt = Some(att);
                    } else {
                        effects.record("wake:coalesced");
                    }
                }
                if let Some(att) = admitted_attempt {
                    lc.execute_start(
                        Some(&att),
                        &effects,
                        &effects,
                        Some(&effects),
                        Some(&effects),
                    );
                }
                effects.record(format!("state:{}", lc.state.as_str()));
            }
            "queue_admission" => {
                let kind = step["kind"].as_str().unwrap_or("unavailable");
                let reply = match kind {
                    "begin_ready" => Ok(AdmissionReply {
                        version: 1,
                        request_id: step["request_id"].as_str().unwrap_or("req-1").into(),
                        reason: "request_created".into(),
                        status: "ready".into(),
                        remaining_ms: Some(60_000),
                        retry_ms: None,
                    }),
                    "granted" => Ok(AdmissionReply {
                        version: 1,
                        request_id: step["request_id"].as_str().unwrap_or("req-1").into(),
                        reason: "capacity_reserved".into(),
                        status: "granted".into(),
                        remaining_ms: Some(15_000),
                        retry_ms: None,
                    }),
                    "retry" => Ok(AdmissionReply {
                        version: 1,
                        request_id: step["request_id"].as_str().unwrap_or("req-1").into(),
                        reason: "busy".into(),
                        status: "retry".into(),
                        remaining_ms: None,
                        retry_ms: Some(500),
                    }),
                    _ => Err(AdmissionError(
                        "Capacity provider unavailable or invalid.".into(),
                    )),
                };
                effects.admission_replies.lock().unwrap().push_back(reply);
            }
            "begin_wait" => {
                let id = step["identity"].as_str().unwrap_or("w1").to_string();
                let secs = step["wait_seconds"].as_u64().unwrap_or(30);
                lc.begin_wait(id, secs);
            }
            "cancel" => {
                let id = step["identity"].as_str().unwrap_or("");
                let generation = step["generation"].as_u64().unwrap_or(0);
                let snap = lc.pending_wait_snapshot();
                let cls = classify_cancel(id, generation, snap.as_ref());
                let res = lc.cancel_wait(id, generation);
                match res {
                    Ok(()) => effects.record(format!("cancel:ok:{}", cls.as_str())),
                    Err(reason) => effects.record(format!("cancel:err:{}:{reason}", cls.as_str())),
                }
            }
            "advance_secs" => {
                let secs = step["seconds"].as_u64().unwrap_or(0);
                clock.advance_secs(secs);
            }
            "idle_poll" => {
                for resp in step["probes"].as_array().unwrap_or(&vec![]) {
                    let kind = resp["kind"].as_str().unwrap_or("ok");
                    let item = match kind {
                        "ok" => {
                            let secs = resp["idle_seconds"].as_u64().unwrap_or(0);
                            Ok(format!(r#"{{"idle_seconds": {secs}}}"#).into_bytes())
                        }
                        "malformed" => Ok(b"not-json".to_vec()),
                        "timeout" => Err(CommandError::Timeout),
                        _ => Err(CommandError::ExitStatus(1)),
                    };
                    effects.idle_responses.lock().unwrap().push_back(item);
                }
                let veto_active = step["veto_active"].as_bool().unwrap_or(false);
                let rev1 = step["veto_rev_1"].as_u64().unwrap_or(1);
                let rev2 = step["veto_rev_2"].as_u64().unwrap_or(rev1);
                let mut call_idx = 0u64;
                let rem = lc.remaining_min_awake_seconds().map(|v| v as f64);
                lc.evaluate_idle(&effects, &effects, |idle_secs| {
                    call_idx += 1;
                    let rev = if call_idx == 1 { rev1 } else { rev2 };
                    ShutdownObservations {
                        idle_seconds: idle_secs,
                        remaining_min_awake_seconds: rem,
                        request_veto_active: Some(veto_active),
                        request_veto_revision: Some(rev),
                        request_activity_changed: false,
                    }
                });
                effects.record(format!("state:{}", lc.state.as_str()));
            }
            "check_poll_fresh" => {
                let rev = step["veto_rev"].as_u64().unwrap_or(1);
                let fresh = lc.current_poll(rev).is_some();
                effects.record(format!("poll_fresh:{fresh}"));
            }
            _ => panic!("unknown step op: {op}"),
        }
    }

    let state_path = store.path_for(&cfg.id);
    let state_record: Value = if let Ok(bytes) = std::fs::read(&state_path) {
        serde_json::from_slice(&bytes).unwrap_or(Value::Null)
    } else {
        Value::Null
    };

    let out = json!({
        "actions": *effects.actions.lock().unwrap(),
        "final_state": lc.state.as_str(),
        "state_record": state_record,
    });
    println!("{}", serde_json::to_string(&out).unwrap());
}
