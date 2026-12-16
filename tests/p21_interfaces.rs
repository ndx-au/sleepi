//! Integration tests for P21-S01, P21-S02, and P21-S03 native interfaces.

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde_json::{Value, json};
use sleepi::cli::{Command, check_service, parse_args};
use sleepi::config::{CommandSpec, IdlePolicy, OnBoot, ProbeSpec, Readiness, ServiceConfig};
use sleepi::dashboard::{is_valid_poll_nonce, spawn_dashboard, validate_dashboard_listener};
use sleepi::init::run_init;
use sleepi::lifecycle::LifecycleState;
use sleepi::mesh::{
    MeshSampleTracker, mesh_socket_path, query_mesh_socket, spawn_mesh_server_handle,
    summary_document_from_rows, validate_mesh_request, validate_no_forbidden_keys,
    validate_summary_document,
};
use sleepi::proxy::{FrontDoorController, FrontDoorState, InflightTracker, spawn_front_door};
use sleepi::sockets::{
    OperatorHandler, STATUS_SCHEMA, ensure_socket_dir, operator_cancel, operator_rpc,
    operator_snapshot, operator_socket_path, operator_wake, service_config_digest,
    spawn_operator_server, spawn_status_server, status_socket_path, validate_cancel_against_status,
};
use sleepi::traits::{FakeClock, SystemClock};
use sleepi::tui::render_screen;
use sleepi::wake_page::{parse_wake_seconds, redirect_location, sanitize_return_path};

fn temp_dir(label: &str) -> std::path::PathBuf {
    let base = std::env::var_os("TMPDIR")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let dir = base.join(format!("sleepi-p21-{label}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
    dir
}

fn assert_http_drained(inflight: &InflightTracker) {
    // The connection can reach EOF before the handler drops its counter guard.
    let deadline = std::time::Instant::now() + Duration::from_secs(1);
    while inflight.active_http() != 0 && std::time::Instant::now() < deadline {
        thread::sleep(Duration::from_millis(1));
    }
    assert_eq!(inflight.active_http(), 0);
}

fn sample_service(id: &str, listen: &str, upstream: &str) -> ServiceConfig {
    ServiceConfig {
        id: id.to_string(),
        listen: listen.to_string(),
        upstream: upstream.to_string(),
        idle: IdlePolicy {
            probe: ProbeSpec::Command(CommandSpec {
                argv: vec![
                    "/bin/sh".into(),
                    "-c".into(),
                    "echo '{\"idle_seconds\": 42}'".into(),
                ],
            }),
            after_seconds: 30,
            poll_seconds: 5,
            timeout_seconds: 5,
            veto_inflight_requests: true,
        },
        min_awake_seconds: 10,
        start: CommandSpec {
            argv: vec!["/bin/sh".into(), "-c".into(), "true".into()],
        },
        stop: CommandSpec {
            argv: vec!["/bin/sh".into(), "-c".into(), "true".into()],
        },
        ready: Readiness {
            probe: ProbeSpec::Command(CommandSpec {
                argv: vec!["/bin/sh".into(), "-c".into(), "true".into()],
            }),
            deadline_seconds: 5,
            absent_probe: None,
        },
        on_boot: OnBoot::Asleep,
        admission: None,
    }
}

#[test]
fn p21_s01_cli_parsing_and_error_cases() {
    let s = |v: &[&str]| v.iter().map(|x| x.to_string()).collect::<Vec<_>>();
    assert_eq!(
        parse_args(&s(&["init"])).unwrap(),
        Command::Init {
            guide: false,
            help: false
        }
    );
    assert_eq!(
        parse_args(&s(&["init", "--guide"])).unwrap(),
        Command::Init {
            guide: true,
            help: false
        }
    );
    assert!(parse_args(&s(&["init", "--bogus"])).is_err());
    assert_eq!(
        parse_args(&s(&["--check"])).unwrap(),
        Command::Check { config: None }
    );
    assert_eq!(
        parse_args(&s(&["status"])).unwrap(),
        Command::Status { config: None }
    );
    assert_eq!(
        parse_args(&s(&["summary"])).unwrap(),
        Command::Summary { config: None }
    );
    assert_eq!(
        parse_args(&s(&["wake", "app"])).unwrap(),
        Command::Wake {
            service_id: "app".into(),
            instance: None,
            config: None
        }
    );
    assert_eq!(
        parse_args(&s(&["cancel", "app"])).unwrap(),
        Command::Cancel {
            service_id: "app".into(),
            target: None,
            config: None
        }
    );
    assert!(parse_args(&s(&["wake"])).is_err());
    assert!(parse_args(&s(&["--listen", "127.0.0.1:8765"])).is_err());
    assert!(parse_args(&s(&["status", "--check"])).is_err());
}

struct MockOpHandler {
    status: Mutex<Value>,
    wakes: AtomicUsize,
}

impl OperatorHandler for MockOpHandler {
    fn status(&self) -> Value {
        self.status.lock().unwrap().clone()
    }
    fn wake(&self, _seconds: u64) -> Result<(), String> {
        self.wakes.fetch_add(1, Ordering::SeqCst);
        Ok(())
    }
    fn cancel(&self, wait_identity: &str, wait_generation: u64) -> Result<(), String> {
        let cur = self.status();
        validate_cancel_against_status(&cur, wait_identity, wait_generation, 1_000)
    }
}

#[test]
fn p21_s01_sockets_check_and_mesh_summary() {
    let dir = temp_dir("sockets");
    ensure_socket_dir(&dir).unwrap();
    let mode = fs::metadata(&dir).unwrap().permissions().mode() & 0o777;
    assert_eq!(mode, 0o700);

    let svc = sample_service("demo", "127.0.0.1:19001", "http://127.0.0.1:19002");
    let clock = FakeClock::new(10_000_000_000, 1_700_000_000);

    // Offline fallback when no .sock exists
    let (offline_report, ok) = check_service(&svc, &dir, &clock);
    assert!(ok);
    assert_eq!(offline_report["observation_source"], "offline");
    assert_eq!(offline_report["remaining_min_awake_seconds"], "unknown");
    assert_eq!(offline_report["request_veto_active"], "unknown");
    assert_eq!(offline_report["decision"], "conditional");

    // Live .sock preference
    let digest = service_config_digest(&svc);
    let _sh = spawn_status_server(status_socket_path(&dir, &svc.listen), move || {
        json!({
            "schema": STATUS_SCHEMA,
            "config": digest,
            "expires_ns": 20_000_000_000u64,
            "report": {
                "id": "demo",
                "idle_seconds": 100,
                "probe_error": null,
                "observation_source": "live",
                "decision": "eligible"
            }
        })
    })
    .unwrap();
    let (live_report, live_ok) = check_service(&svc, &dir, &clock);
    assert!(live_ok);
    assert_eq!(live_report["observation_source"], "live");
    assert_eq!(live_report["decision"], "eligible");

    // Operator .op server: status, wake, cancel
    let op_handler = Arc::new(MockOpHandler {
        status: Mutex::new(json!({
            "schema": 1,
            "id": "demo",
            "state": "starting",
            "reason": "waiting",
            "can_wake": false,
            "observed_ns": 10_000_000_000u64,
            "freshness": "live",
            "daemon_instance": "test-instance",
            "remaining_min_awake_seconds": null,
            "min_awake_seconds": svc.min_awake_seconds,
            "pending_wait": {
                "identity": "w1",
                "generation": 2,
                "cancellation_eligible": true,
                "reason": "capacity",
                "expires_ns": 9_999_999
            }
        })),
        wakes: AtomicUsize::new(0),
    });
    let _oh = spawn_operator_server(
        operator_socket_path(&dir, &svc.listen),
        Arc::clone(&op_handler),
    )
    .unwrap();

    let snap = operator_snapshot(std::slice::from_ref(&svc), &dir, &clock);
    assert_eq!(snap.len(), 1);
    assert_eq!(snap[0]["state"], "starting");

    operator_wake(&svc, &dir, 30).unwrap();
    assert_eq!(op_handler.wakes.load(Ordering::SeqCst), 1);

    operator_cancel(&svc, &dir).unwrap();

    assert!(validate_cancel_against_status(&snap[0], "w1", 2, 1_000).is_ok());
    assert!(validate_cancel_against_status(&snap[0], "w1", 2, 9_999_999).is_err());

    let path = operator_socket_path(&dir, &svc.listen);
    let refused = operator_rpc(
        &path,
        &json!({"op": "wake-bound-v1", "daemon_instance": "test-instance", "seconds": 30}),
    )
    .unwrap();
    assert_eq!(refused["ok"], false);
    assert_eq!(op_handler.wakes.load(Ordering::SeqCst), 1);

    {
        let mut reply = op_handler.status.lock().unwrap();
        reply["schema"] = json!(2);
    }
    let unsupported = operator_snapshot(std::slice::from_ref(&svc), &dir, &clock);
    assert_eq!(unsupported[0]["state"], "unsupported");
    assert_eq!(unsupported[0]["freshness"], "unsupported");
    assert_eq!(unsupported[0]["schema"], 2);
    assert_eq!(unsupported[0]["can_wake"], false);

    {
        let mut reply = op_handler.status.lock().unwrap();
        reply["schema"] = json!(1);
        reply["pending_wait"]
            .as_object_mut()
            .unwrap()
            .remove("cancellation_eligible");
    }
    let malformed = operator_snapshot(std::slice::from_ref(&svc), &dir, &clock);
    assert_eq!(malformed[0]["state"], "unreachable");
    assert_eq!(malformed[0]["observed_ns"], Value::Null);

    // Mesh summary-v1: monotonic age_ms, privacy fail-closed, control op rejection
    let mut tracker = MeshSampleTracker::new();
    let d1 = tracker.update(Some(&snap), 10_500_000_000);
    assert_eq!(d1["providers"]["sleepi"]["age_ms"], 500);
    assert_eq!(d1["providers"]["sleepi"]["awake"], 1);
    assert_eq!(d1["providers"]["sleepi"]["asleep"], 0);

    // Retry with unknown/None preserves monotonic age_ms without resetting to 0
    let d2 = tracker.update(None, 12_500_000_000);
    assert_eq!(d2["providers"]["sleepi"]["age_ms"], 2500);

    assert!(validate_summary_document(&d2).is_ok());
    assert!(validate_no_forbidden_keys(&json!({"nested": {"id": "leak"}})).is_err());
    assert!(validate_mesh_request(&json!({"op": "summary"})).is_ok());
    assert!(validate_mesh_request(&json!({"op": "wake"})).is_err());

    let mesh_path = mesh_socket_path(&dir);
    let _mh = spawn_mesh_server_handle(mesh_path.clone(), Arc::new(SystemClock), move || {
        Some(vec![json!({"state": "asleep", "observed_ns": 1})])
    })
    .unwrap();
    let reply = query_mesh_socket(&mesh_path, &json!({"op": "summary"})).unwrap();
    assert_eq!(reply["ok"], true);
    assert_eq!(reply["document"]["version"], 1);
    let bad = query_mesh_socket(&mesh_path, &json!({"op": "wake"})).unwrap();
    assert_eq!(bad["ok"], false);

    let _ = summary_document_from_rows(None, 0, None, false);
    let _ = fs::remove_dir_all(&dir);
}

struct MockFrontDoor {
    state: Mutex<FrontDoorState>,
    wake_calls: AtomicUsize,
    lost_calls: AtomicUsize,
    activity_calls: AtomicU64,
}

impl FrontDoorController for MockFrontDoor {
    fn snapshot(&self) -> FrontDoorState {
        self.state.lock().unwrap().clone()
    }
    fn begin_wake(&self, _seconds: u64, admission_token: u64) -> Result<(), String> {
        let mut st = self.state.lock().unwrap();
        if admission_token != st.wake_admission {
            return Ok(());
        }
        st.wake_admission += 1;
        self.wake_calls.fetch_add(1, Ordering::SeqCst);
        Ok(())
    }
    fn connection_lost(&self, _generation: u64) {
        self.lost_calls.fetch_add(1, Ordering::SeqCst);
    }
    fn record_http_activity(&self) {
        self.activity_calls.fetch_add(1, Ordering::SeqCst);
    }
}

fn send_raw_http(addr: &str, raw: &[u8]) -> Vec<u8> {
    let mut s = TcpStream::connect(addr).unwrap();
    let _ = s.set_read_timeout(Some(Duration::from_secs(3)));
    s.write_all(raw).unwrap();
    s.flush().unwrap();
    let mut out = Vec::new();
    let _ = s.read_to_end(&mut out);
    out
}

#[test]
fn p21_s02_proxy_streaming_wake_page_and_websocket() {
    // Spawn a disposable upstream HTTP/WS server
    let up_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let up_addr = up_listener.local_addr().unwrap().to_string();
    thread::spawn(move || {
        for stream in up_listener.incoming().flatten() {
            thread::spawn(move || {
                let mut writer = stream.try_clone().unwrap();
                let mut reader = BufReader::new(stream);
                let mut line = String::new();
                if reader.read_line(&mut line).unwrap_or(0) == 0 {
                    return;
                }
                let path = line.split_whitespace().nth(1).unwrap_or("/").to_string();
                let mut cl = 0usize;
                loop {
                    let mut h = String::new();
                    if reader.read_line(&mut h).unwrap_or(0) == 0 || h == "\r\n" {
                        break;
                    }
                    if let Some((k, v)) = h.split_once(':')
                        && k.trim().eq_ignore_ascii_case("content-length")
                    {
                        cl = v.trim().parse().unwrap_or(0);
                    }
                }
                if path == "/echo" {
                    let mut body = vec![0u8; cl];
                    reader.read_exact(&mut body).unwrap();
                    let head = format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        body.len()
                    );
                    writer.write_all(head.as_bytes()).unwrap();
                    writer.write_all(&body).unwrap();
                } else if path == "/truncated" {
                    // Claim 1000 bytes but drop after 10 bytes
                    writer
                        .write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n0123456789")
                        .unwrap();
                    let _ = writer.flush();
                } else if path == "/ws" {
                    writer
                        .write_all(
                            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: dummy\r\n\r\n",
                        )
                        .unwrap();
                    writer.flush().unwrap();
                    let mut raw = reader.into_inner();
                    let mut buf = [0u8; 64];
                    if let Ok(n) = raw.read(&mut buf)
                        && n > 0
                    {
                        let _ = writer.write_all(&buf[..n]);
                    }
                }
            });
        }
    });

    let fd_probe = TcpListener::bind("127.0.0.1:0").unwrap();
    let fd_addr = fd_probe.local_addr().unwrap().to_string();
    drop(fd_probe);

    let ctrl = Arc::new(MockFrontDoor {
        state: Mutex::new(FrontDoorState {
            service_id: "demo".into(),
            upstream: format!("http://{up_addr}"),
            state: LifecycleState::Asleep,
            can_wake: true,
            min_awake_seconds: 15,
            generation: 1,
            wake_admission: 1,
        }),
        wake_calls: AtomicUsize::new(0),
        lost_calls: AtomicUsize::new(0),
        activity_calls: AtomicU64::new(0),
    });
    let inflight = Arc::new(InflightTracker::new());
    let _fd = spawn_front_door(&fd_addr, Arc::clone(&ctrl), Arc::clone(&inflight)).unwrap();

    // 1. Asleep -> 503 wake page
    let resp = send_raw_http(&fd_addr, b"GET /hello HTTP/1.1\r\nHost: localhost\r\n\r\n");
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(resp_str.starts_with("HTTP/1.1 503"));
    assert!(resp_str.contains("action=\"/.sleepi/wake\""));

    // 2. Non-POST /.sleepi/wake -> 405
    let resp405 = send_raw_http(
        &fd_addr,
        b"GET /.sleepi/wake HTTP/1.1\r\nHost: localhost\r\n\r\n",
    );
    assert!(String::from_utf8_lossy(&resp405).starts_with("HTTP/1.1 405"));

    // 3. Wrong content-type -> 415
    let resp415 = send_raw_http(
        &fd_addr,
        b"POST /.sleepi/wake HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
    );
    assert!(String::from_utf8_lossy(&resp415).starts_with("HTTP/1.1 415"));

    // 4. Invalid seconds -> 400 with role="alert"
    let resp400 = send_raw_http(
        &fd_addr,
        b"POST /.sleepi/wake HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: 11\r\n\r\nseconds=abc",
    );
    let r400 = String::from_utf8_lossy(&resp400);
    assert!(r400.starts_with("HTTP/1.1 400"));
    assert!(r400.contains("role=\"alert\""));

    // 5. Valid POST /.sleepi/wake -> 303
    let resp303 = send_raw_http(
        &fd_addr,
        b"POST /.sleepi/wake HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: 27\r\n\r\nseconds=20&return_to=/hello",
    );
    let r303 = String::from_utf8_lossy(&resp303);
    assert!(r303.starts_with("HTTP/1.1 303"));
    assert!(r303.contains("Location: /hello"));
    assert_eq!(ctrl.wake_calls.load(Ordering::SeqCst), 1);

    // Switch to Ready and test large streaming echo (> 64 KiB)
    ctrl.state.lock().unwrap().state = LifecycleState::Ready;
    let payload: Vec<u8> = (0..100_000).map(|i| (i % 251) as u8).collect();
    let mut req = format!(
        "POST /echo HTTP/1.1\r\nHost: localhost\r\nContent-Length: {}\r\n\r\n",
        payload.len()
    )
    .into_bytes();
    req.extend_from_slice(&payload);
    let echo_resp = send_raw_http(&fd_addr, &req);
    let sep = echo_resp.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
    assert_eq!(&echo_resp[sep + 4..], &payload[..]);
    assert_http_drained(&inflight);

    // Mid-body upstream drop -> client receives < 1000 bytes (truncated/aborted, not clean 1000)
    let trunc = send_raw_http(
        &fd_addr,
        b"GET /truncated HTTP/1.1\r\nHost: localhost\r\n\r\n",
    );
    let sep_t = trunc.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
    assert!(trunc[sep_t + 4..].len() < 1000);
    assert_http_drained(&inflight);

    // WebSocket upgrade relay + excluded from inflight HTTP counter
    let mut ws = TcpStream::connect(&fd_addr).unwrap();
    let _ = ws.set_read_timeout(Some(Duration::from_secs(2)));
    ws.write_all(
        b"GET /ws HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n",
    )
    .unwrap();
    let mut ws = BufReader::new(ws);
    let mut line = String::new();
    assert!(ws.read_line(&mut line).unwrap() > 0);
    assert!(line.starts_with("HTTP/1.1 101"));
    loop {
        line.clear();
        assert!(ws.read_line(&mut line).unwrap() > 0);
        if line == "\r\n" {
            break;
        }
    }
    // An idle upgraded socket must stay connected and stay outside the HTTP veto.
    thread::sleep(Duration::from_millis(50));
    assert_http_drained(&inflight);
    ws.get_mut().write_all(b"ping-frame").unwrap();
    let mut echo_buf = [0u8; 10];
    ws.read_exact(&mut echo_buf).unwrap();
    assert_eq!(&echo_buf, b"ping-frame");

    // Sanitize helpers
    assert_eq!(sanitize_return_path(Some("http://evil.com")), "/");
    assert_eq!(redirect_location("//evil"), "/.//evil");
    assert_eq!(parse_wake_seconds(Some("45")).unwrap(), 45);
    for invalid in [None, Some(""), Some("invalid")] {
        assert!(parse_wake_seconds(invalid).is_err());
    }
}

#[test]
fn p21_s02_dashboard_boundaries_and_tui_render() {
    assert!(validate_dashboard_listener("127.0.0.1:8765").is_ok());
    assert!(validate_dashboard_listener("8.8.8.8:8765").is_err());
    assert!(is_valid_poll_nonce("abc-123"));
    assert!(!is_valid_poll_nonce("bad nonce!"));

    let dir = temp_dir("dash");
    let svc = sample_service("demo", "127.0.0.1:19101", "http://127.0.0.1:19102");
    let probe = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = probe.local_addr().unwrap().port();
    drop(probe);
    let listen = format!("127.0.0.1:{port}");
    let _dh = spawn_dashboard(&listen, vec![svc], dir.clone()).unwrap();

    // Cross-site rejected with 403
    let r_csrf = send_raw_http(
        &listen,
        format!(
            "GET /api/status?poll=p1 HTTP/1.1\r\nHost: {listen}\r\nSec-Fetch-Site: cross-site\r\n\r\n"
        )
        .as_bytes(),
    );
    assert!(String::from_utf8_lossy(&r_csrf).starts_with("HTTP/1.1 403"));

    // Valid same-origin GET /api/status?poll=p1 -> 200 with security headers
    let r_ok = send_raw_http(
        &listen,
        format!("GET /api/status?poll=p1 HTTP/1.1\r\nHost: {listen}\r\n\r\n").as_bytes(),
    );
    let r_ok_str = String::from_utf8_lossy(&r_ok);
    assert!(r_ok_str.starts_with("HTTP/1.1 200"));
    assert!(r_ok_str.contains("Content-Security-Policy:"));
    assert!(r_ok_str.contains("X-Content-Type-Options: nosniff"));

    // TUI passive render
    let screen = render_screen(&[json!({
        "id": "demo",
        "state": "unreachable",
        "can_wake": false,
        "reason": "daemon is unreachable"
    })]);
    assert!(screen.contains("Sleepi services"));
    assert!(screen.contains("unreachable"));

    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn p21_s03_init_creates_python_free_demo_and_preserves_existing() {
    let home = temp_dir("init");
    let fake_bin = home.join("sleepi");
    let cfg = run_init(&home, &fake_bin).unwrap();
    assert!(cfg.exists());

    let mode = fs::metadata(home.join(".sleepi"))
        .unwrap()
        .permissions()
        .mode()
        & 0o777;
    assert_eq!(mode, 0o700);

    let start_sh = fs::read_to_string(home.join(".sleepi/svc/test/start.sh")).unwrap();
    assert!(!start_sh.contains("python"));
    assert!(start_sh.contains("demo-upstream"));

    // Customize config.json and rerun init -> must preserve existing file
    let custom = fs::read_to_string(&cfg)
        .unwrap()
        .replace("\"after_seconds\": 30", "\"after_seconds\": 99");
    fs::write(&cfg, &custom).unwrap();
    run_init(&home, &fake_bin).unwrap();
    let after = fs::read_to_string(&cfg).unwrap();
    assert!(after.contains("\"after_seconds\": 99"));

    let _ = fs::remove_dir_all(&home);
}
