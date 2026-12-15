//! Native CLI entry point matching `src/sleepi/cli.py` at `2bf28fc`.

use std::path::{Path, PathBuf};
use std::process::ExitCode;

use serde_json::{Value, json};

use crate::activity::observe_idle;
use crate::commands::ProcessCommandRunner;
use crate::config::{ServiceConfig, discover_config_path, load_config, load_mesh_share};
use crate::daemon::run_daemon;
use crate::dashboard::{DEFAULT_DASHBOARD_LISTEN, spawn_dashboard};
use crate::http_client::StdHttpProbeClient;
use crate::init::{WIKI_URL, print_init_guide, print_init_help, run_demo_upstream, run_init};
use crate::mesh::summary_document_from_rows;
use crate::policy::{ShutdownObservations, decide_shutdown};
use crate::sockets::{
    operator_bound_action, operator_cancel, operator_snapshot, operator_wake,
    read_live_status_frame, service_config_digest, socket_dir, status_socket_path,
    valid_operator_identity,
};
use crate::traits::{Clock, SystemClock};
use crate::tui::run_tui;

#[derive(Debug, PartialEq, Eq)]
pub enum Command {
    Daemon {
        config: Option<PathBuf>,
        state_dir: Option<PathBuf>,
    },
    Check {
        config: Option<PathBuf>,
    },
    Init {
        guide: bool,
        help: bool,
    },
    Status {
        config: Option<PathBuf>,
    },
    Summary {
        config: Option<PathBuf>,
    },
    Wake {
        service_id: String,
        config: Option<PathBuf>,
        instance: Option<String>,
    },
    Cancel {
        service_id: String,
        config: Option<PathBuf>,
        target: Option<(String, String, u64)>,
    },
    Tui {
        config: Option<PathBuf>,
    },
    Dashboard {
        listen: String,
        config: Option<PathBuf>,
    },
    DemoUpstream {
        listen: String,
        activity_file: Option<PathBuf>,
    },
}

/// Parse CLI arguments (excluding argv[0]) matching `docs/contracts/python-contract-2bf28fc.md` §1.
pub fn parse_args(args: &[String]) -> Result<Command, String> {
    // `init` is handled before general argument parsing
    if args.first().map(String::as_str) == Some("init") {
        let mut guide = false;
        let mut help = false;
        for arg in &args[1..] {
            match arg.as_str() {
                "--guide" | "-g" => guide = true,
                "--help" | "-h" => help = true,
                other => {
                    return Err(format!(
                        "sleepi: error: unrecognized init argument: {other}\n\
                         usage: sleepi init [--guide|-g|-h|--help]"
                    ));
                }
            }
        }
        return Ok(Command::Init { guide, help });
    }

    if args.first().map(String::as_str) == Some("demo-upstream") {
        let mut listen = "127.0.0.1:18080".to_string();
        let mut activity_file = None;
        let mut i = 1;
        while i < args.len() {
            match args[i].as_str() {
                "--listen" => {
                    i += 1;
                    listen = args
                        .get(i)
                        .ok_or_else(|| "sleepi: error: --listen requires a value".to_string())?
                        .clone();
                }
                "--activity-file" => {
                    i += 1;
                    activity_file = Some(PathBuf::from(args.get(i).ok_or_else(|| {
                        "sleepi: error: --activity-file requires a value".to_string()
                    })?));
                }
                other => {
                    return Err(format!(
                        "sleepi: error: unrecognized demo-upstream argument: {other}"
                    ));
                }
            }
            i += 1;
        }
        return Ok(Command::DemoUpstream {
            listen,
            activity_file,
        });
    }

    let mut configs: Vec<PathBuf> = Vec::new();
    let mut state_dir: Option<PathBuf> = None;
    let mut check = false;
    let mut listen: Option<String> = None;
    let mut positionals: Vec<String> = Vec::new();
    let (mut instance, mut wait_identity, mut wait_generation) = (None, None, None);

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--config" => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| "sleepi: error: --config requires a value".to_string())?;
                configs.push(PathBuf::from(val));
            }
            "--state-dir" => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| "sleepi: error: --state-dir requires a value".to_string())?;
                state_dir = Some(PathBuf::from(val));
            }
            "--check" => {
                check = true;
            }
            "--listen" => {
                i += 1;
                let val = args
                    .get(i)
                    .ok_or_else(|| "sleepi: error: --listen requires a value".to_string())?;
                listen = Some(val.clone());
            }
            flag @ ("--daemon-instance" | "--wait-identity" | "--wait-generation") => {
                i += 1;
                let value = args
                    .get(i)
                    .ok_or_else(|| format!("sleepi: error: {flag} requires a value"))?;
                let destination = match flag {
                    "--daemon-instance" => &mut instance,
                    "--wait-identity" => &mut wait_identity,
                    _ => &mut wait_generation,
                };
                if destination.replace(value.clone()).is_some() {
                    return Err(format!("sleepi: error: duplicate {flag}"));
                }
            }
            other if other.starts_with('-') => {
                return Err(format!("sleepi: error: unrecognized arguments: {other}"));
            }
            pos => {
                positionals.push(pos.to_string());
            }
        }
        i += 1;
    }

    let config = configs.pop();

    if instance
        .as_deref()
        .is_some_and(|id| !valid_operator_identity(id))
        || wait_identity
            .as_deref()
            .is_some_and(|id| !valid_operator_identity(id))
    {
        return Err("sleepi: error: invalid operator identity".into());
    }
    match positionals.first().map(String::as_str) {
        Some("cancel") => {}
        Some("wake") if wait_identity.is_none() && wait_generation.is_none() => {}
        _ if instance.is_none() && wait_identity.is_none() && wait_generation.is_none() => {}
        _ => return Err("sleepi: error: action binding flags require wake or cancel".into()),
    }

    if positionals.is_empty() {
        if listen.is_some() {
            return Err("sleepi: error: --listen is only valid with dashboard".to_string());
        }
        if check {
            if state_dir.is_some() {
                return Err("sleepi: error: --state-dir cannot be used with --check".to_string());
            }
            return Ok(Command::Check { config });
        }
        return Ok(Command::Daemon { config, state_dir });
    }

    let sub = positionals[0].as_str();
    if check {
        return Err(format!("sleepi: error: --check cannot be used with {sub}"));
    }
    if state_dir.is_some() {
        return Err(format!(
            "sleepi: error: --state-dir cannot be used with {sub}"
        ));
    }
    if listen.is_some() && sub != "dashboard" {
        return Err("sleepi: error: --listen is only valid with dashboard".to_string());
    }

    match sub {
        "status" => {
            if positionals.len() != 1 {
                return Err("sleepi: error: status takes no extra arguments".to_string());
            }
            Ok(Command::Status { config })
        }
        "summary" => {
            if positionals.len() != 1 {
                return Err("sleepi: error: summary takes no extra arguments".to_string());
            }
            Ok(Command::Summary { config })
        }
        "wake" => {
            if positionals.len() != 2 {
                return Err("sleepi: error: wake requires exactly one service id".to_string());
            }
            Ok(Command::Wake {
                service_id: positionals[1].clone(),
                config,
                instance,
            })
        }
        "cancel" => {
            if positionals.len() != 2 {
                return Err("sleepi: error: cancel requires exactly one service id".to_string());
            }
            let target = match (instance, wait_identity, wait_generation) {
                (None, None, None) => None,
                (Some(instance), Some(identity), Some(generation)) => {
                    let generation = generation
                        .parse::<u64>()
                        .ok()
                        .filter(|n| *n > 0)
                        .ok_or("sleepi: error: invalid wait generation")?;
                    Some((instance, identity, generation))
                }
                _ => {
                    return Err(
                        "sleepi: error: bound cancel requires all three identity flags".into(),
                    );
                }
            };
            Ok(Command::Cancel {
                service_id: positionals[1].clone(),
                config,
                target,
            })
        }
        "tui" => {
            if positionals.len() != 1 {
                return Err("sleepi: error: tui takes no extra arguments".to_string());
            }
            Ok(Command::Tui { config })
        }
        "dashboard" => {
            if positionals.len() != 1 {
                return Err("sleepi: error: dashboard takes no extra arguments".to_string());
            }
            Ok(Command::Dashboard {
                listen: listen.unwrap_or_else(|| DEFAULT_DASHBOARD_LISTEN.to_string()),
                config,
            })
        }
        other => Err(format!("sleepi: error: invalid choice: '{other}'")),
    }
}

fn home_dir() -> PathBuf {
    std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn load_or_diagnose(explicit: Option<&Path>) -> Result<(PathBuf, Vec<ServiceConfig>), ()> {
    let explicit_vec: Vec<PathBuf> = explicit.into_iter().map(PathBuf::from).collect();
    let cfg_path = discover_config_path(&explicit_vec, &home_dir());
    match load_config(&cfg_path) {
        Ok(svcs) => Ok((cfg_path, svcs)),
        Err(e) => {
            eprintln!("sleepi: config error ({}): {e}", cfg_path.display());
            eprintln!("Run `sleepi init` to create a starter configuration. Docs: {WIKI_URL}");
            Err(())
        }
    }
}

/// Evaluate `sleepi --check` for one service (prefers live `<hash>.sock`, falls back to offline probe).
pub fn check_service(service: &ServiceConfig, sock_dir: &Path, clock: &dyn Clock) -> (Value, bool) {
    let now_ns = clock.monotonic_ns();
    let sock_path = status_socket_path(sock_dir, &service.listen);
    let digest = service_config_digest(service);
    if let Some(live_report) = read_live_status_frame(&sock_path, &digest, now_ns) {
        let probe_ok = live_report
            .get("probe_error")
            .map(Value::is_null)
            .unwrap_or(true);
        return (live_report, probe_ok);
    }

    let runner = ProcessCommandRunner;
    let http = StdHttpProbeClient;
    let obs = observe_idle(&service.idle, &runner, &http);
    let (idle_seconds, probe_error, probe_ok) = match obs {
        Ok(secs) => (Some(secs), Value::Null, true),
        Err(ref err) => {
            eprintln!(
                "sleepi: probe error for {}: {} ({})",
                service.id,
                err.message,
                err.kind.as_str()
            );
            (
                None,
                json!({"kind": err.kind.as_str(), "message": err.message}),
                false,
            )
        }
    };

    let dec = decide_shutdown(
        &service.idle,
        &ShutdownObservations {
            idle_seconds,
            remaining_min_awake_seconds: None,
            request_veto_active: None,
            request_activity_changed: false,
            request_veto_revision: None,
        },
    );
    let request_veto_active = if service.idle.veto_inflight_requests {
        Value::String("unknown".to_string())
    } else {
        Value::String("not_applicable".to_string())
    };
    let report = json!({
        "id": service.id,
        "idle_seconds": idle_seconds,
        "probe_error": probe_error,
        "idle_after_seconds": service.idle.after_seconds,
        "min_awake_seconds": service.min_awake_seconds,
        "remaining_min_awake_seconds": "unknown",
        "veto_inflight_requests": service.idle.veto_inflight_requests,
        "request_veto_active": request_veto_active,
        "decision": dec.outcome.as_str(),
        "decision_reasons": dec.reasons,
        "observation_source": "offline",
    });
    (report, probe_ok)
}

/// Main CLI entry point returning exact exit codes (`0`, `1`, `2`).
pub fn run_cli(args: &[String]) -> ExitCode {
    let cmd = match parse_args(args) {
        Ok(c) => c,
        Err(msg) => {
            eprintln!("{msg}");
            return ExitCode::from(2);
        }
    };

    match cmd {
        Command::Init { guide, help } => {
            if help {
                print_init_help();
                return ExitCode::SUCCESS;
            }
            if guide {
                print_init_guide();
                return ExitCode::SUCCESS;
            }
            let exe = std::env::current_exe().unwrap_or_else(|_| PathBuf::from("sleepi"));
            match run_init(&home_dir(), &exe) {
                Ok(_) => ExitCode::SUCCESS,
                Err(e) => {
                    eprintln!("sleepi: init error: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::DemoUpstream {
            listen,
            activity_file,
        } => match run_demo_upstream(&listen, activity_file) {
            Ok(()) => ExitCode::SUCCESS,
            Err(e) => {
                eprintln!("sleepi: demo-upstream error: {e}");
                ExitCode::from(1)
            }
        },
        Command::Check { config } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            let dir = socket_dir();
            let clock = SystemClock;
            let mut all_ok = true;
            for svc in &services {
                let (report, ok) = check_service(svc, &dir, &clock);
                if !ok {
                    all_ok = false;
                }
                if let Ok(line) = serde_json::to_string(&report) {
                    println!("{line}");
                }
            }
            if all_ok {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        Command::Status { config } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            let clock = SystemClock;
            let rows = operator_snapshot(&services, &socket_dir(), &clock);
            match serde_json::to_string(&rows) {
                Ok(out) => {
                    println!("{out}");
                    ExitCode::SUCCESS
                }
                Err(e) => {
                    eprintln!("sleepi: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::Summary { config } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            let clock = SystemClock;
            let rows = operator_snapshot(&services, &socket_dir(), &clock);
            let doc = summary_document_from_rows(Some(&rows), clock.monotonic_ns(), None, false);
            match serde_json::to_string(&doc) {
                Ok(out) => {
                    println!("{out}");
                    ExitCode::SUCCESS
                }
                Err(e) => {
                    eprintln!("sleepi: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::Wake {
            service_id,
            config,
            instance,
        } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            let Some(svc) = services.iter().find(|s| s.id == service_id) else {
                eprintln!("sleepi: unknown service: {service_id}");
                return ExitCode::from(1);
            };
            let result = if let Some(instance) = instance {
                operator_bound_action(
                    svc,
                    &socket_dir(),
                    &json!({"op": "wake-bound-v1",
                    "daemon_instance": instance, "seconds": svc.min_awake_seconds}),
                )
            } else {
                operator_wake(svc, &socket_dir(), svc.min_awake_seconds)
            };
            match result {
                Ok(_) => ExitCode::SUCCESS,
                Err(e) => {
                    eprintln!("sleepi: wake failed: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::Cancel {
            service_id,
            config,
            target,
        } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            let Some(svc) = services.iter().find(|s| s.id == service_id) else {
                eprintln!("sleepi: unknown service: {service_id}");
                return ExitCode::from(1);
            };
            let result = if let Some((instance, identity, generation)) = target {
                operator_bound_action(
                    svc,
                    &socket_dir(),
                    &json!({"op": "cancel-bound-v1",
                    "daemon_instance": instance, "wait_identity": identity, "wait_generation": generation}),
                )
            } else {
                operator_cancel(svc, &socket_dir())
            };
            match result {
                Ok(_) => ExitCode::SUCCESS,
                Err(e) => {
                    eprintln!("sleepi: cancel failed: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::Tui { config } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            match run_tui(&services, &socket_dir()) {
                Ok(()) => ExitCode::SUCCESS,
                Err(e) => {
                    eprintln!("sleepi: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::Dashboard { listen, config } => {
            let Ok((_, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            match spawn_dashboard(&listen, services, socket_dir()) {
                Ok(handle) => {
                    println!(
                        "Sleepi dashboard listening on http://{}",
                        handle.bind_addr()
                    );
                    // Block until SIGINT/SIGTERM
                    loop {
                        std::thread::sleep(std::time::Duration::from_secs(1));
                    }
                }
                Err(e) => {
                    eprintln!("sleepi: dashboard error: {e}");
                    ExitCode::from(1)
                }
            }
        }
        Command::Daemon { config, state_dir } => {
            let Ok((cfg_path, services)) = load_or_diagnose(config.as_deref()) else {
                return ExitCode::from(1);
            };
            let mesh_share = load_mesh_share(&cfg_path);
            let state_dir = state_dir.unwrap_or_else(|| {
                let mut path = cfg_path.into_os_string();
                path.push(".state");
                PathBuf::from(path)
            });
            match run_daemon(services, mesh_share, Some(state_dir), socket_dir()) {
                Ok(()) => ExitCode::SUCCESS,
                Err(e) => {
                    eprintln!("sleepi: daemon error: {e}");
                    ExitCode::from(1)
                }
            }
        }
    }
}
