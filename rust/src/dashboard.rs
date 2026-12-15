//! Opt-in HTTP operator dashboard (`sleepi dashboard [--listen HOST:PORT]`)
//! matching `src/sleepi/dashboard.py` and `src/sleepi/dashboard_page.py` at `2bf28fc`.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use serde_json::{Value, json};

use crate::config::ServiceConfig;
use crate::sockets::{operator_snapshot, operator_wake};
use crate::traits::SystemClock;

pub const DEFAULT_DASHBOARD_LISTEN: &str = "127.0.0.1:8765";
pub const MAX_BODY_BYTES: usize = 4096;
pub const MAX_JS_SAFE_INT: u64 = 9_007_199_254_740_991;

const CSP: &str = "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

const PAGE_HTML: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sleepi Dashboard</title>
<style>body{font-family:system-ui,sans-serif;margin:2rem;}table{border-collapse:collapse;width:100%;}th,td{border:1px solid #ccc;padding:.5rem;text-align:left;}</style>
</head>
<body>
<h1>Sleepi services</h1>
<div id="status">Loading…</div>
<script src="/dashboard.js" defer></script>
</body>
</html>
"#;

const DASHBOARD_JS: &str = r#"async function poll() {
  const nonce = 'p' + Date.now();
  const res = await fetch('/api/status?poll=' + encodeURIComponent(nonce), { cache: 'no-store' });
  if (!res.ok) return;
  const data = await res.json();
  const el = document.getElementById('status');
  if (el) el.textContent = JSON.stringify(data.services, null, 2);
}
poll();
setInterval(poll, 2000);
"#;

/// Validate that a dashboard listener address is `localhost:port` or a loopback,
/// RFC1918, CGNAT, or ULA private IPv4/IPv6 `host:port`.
pub fn validate_dashboard_listener(listen: &str) -> Result<(String, u16, String), String> {
    let (host, port_str, authority) = if let Some(rest) = listen.strip_prefix('[') {
        let end = rest
            .find(']')
            .ok_or_else(|| format!("invalid dashboard listen address: {listen}"))?;
        let ip = &rest[..end];
        let port_s = rest[end + 1..]
            .strip_prefix(':')
            .ok_or_else(|| format!("missing port in dashboard listen address: {listen}"))?;
        (ip.to_string(), port_s, format!("[{ip}]:{port_s}"))
    } else if let Some((h, p)) = listen.rsplit_once(':') {
        (h.to_string(), p, format!("{h}:{p}"))
    } else {
        return Err(format!("invalid dashboard listen address: {listen}"));
    };

    let port: u16 = port_str
        .parse()
        .map_err(|_| format!("invalid port in {listen}"))?;
    if port == 0 {
        return Err("dashboard port must be 1..65535".to_string());
    }

    if host.eq_ignore_ascii_case("localhost") {
        return Ok(("127.0.0.1".to_string(), port, authority));
    }

    let ip: IpAddr = host
        .parse()
        .map_err(|_| format!("dashboard listen host must be localhost or private IP: {host}"))?;
    if !is_allowed_private_ip(ip) {
        return Err(format!(
            "dashboard listen address must be loopback or private IP, got {host}"
        ));
    }
    Ok((host, port, authority))
}

fn is_allowed_private_ip(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v4) => is_allowed_ipv4(v4),
        IpAddr::V6(v6) => is_allowed_ipv6(v6),
    }
}

fn is_allowed_ipv4(v4: Ipv4Addr) -> bool {
    let [a, b, _, _] = v4.octets();
    v4.is_loopback() || v4.is_private() || (a == 100 && (64..=127).contains(&b)) // CGNAT 100.64.0.0/10
}

fn is_allowed_ipv6(v6: Ipv6Addr) -> bool {
    let seg0 = v6.segments()[0];
    v6.is_loopback() || (seg0 & 0xfe00) == 0xfc00 // ULA fc00::/7
}

pub struct DashboardHandle {
    stop: Arc<AtomicBool>,
    bind_addr: String,
    join: Option<JoinHandle<()>>,
}

impl DashboardHandle {
    pub fn bind_addr(&self) -> &str {
        &self.bind_addr
    }

    pub fn stop(mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = TcpStream::connect(&self.bind_addr);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
    }
}

impl Drop for DashboardHandle {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = TcpStream::connect(&self.bind_addr);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
    }
}

/// Spawn the opt-in HTTP dashboard server.
pub fn spawn_dashboard(
    listen: &str,
    services: Vec<ServiceConfig>,
    sock_dir: PathBuf,
) -> Result<DashboardHandle, String> {
    let (bind_host, port, authority) = validate_dashboard_listener(listen)?;
    let bind_target = if bind_host.contains(':') {
        format!("[{bind_host}]:{port}")
    } else {
        format!("{bind_host}:{port}")
    };
    let listener = TcpListener::bind(&bind_target)
        .map_err(|e| format!("bind dashboard {bind_target}: {e}"))?;
    let actual_addr = listener
        .local_addr()
        .map(|a| a.to_string())
        .unwrap_or_else(|_| bind_target.clone());
    let _ = listener.set_nonblocking(true);

    let stop = Arc::new(AtomicBool::new(false));
    let stop_clone = Arc::clone(&stop);
    let services = Arc::new(services);
    let authority = Arc::new(authority);

    let join = thread::spawn(move || {
        while !stop_clone.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    let svcs = Arc::clone(&services);
                    let dir = sock_dir.clone();
                    let auth = Arc::clone(&authority);
                    thread::spawn(move || handle_dashboard_conn(stream, &svcs, &dir, &auth));
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(20));
                }
                Err(_) => break,
            }
        }
    });

    Ok(DashboardHandle {
        stop,
        bind_addr: actual_addr,
        join: Some(join),
    })
}

fn handle_dashboard_conn(
    stream: TcpStream,
    services: &[ServiceConfig],
    sock_dir: &Path,
    authority: &str,
) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));
    let Ok(mut writer) = stream.try_clone() else {
        return;
    };
    let mut reader = BufReader::new(stream);

    let mut req_line = String::new();
    if reader.read_line(&mut req_line).unwrap_or(0) == 0 {
        return;
    }
    let trimmed = req_line.trim_end_matches(['\r', '\n']);
    let mut parts = trimmed.splitn(3, ' ');
    let method = parts.next().unwrap_or("");
    let raw_target = parts.next().unwrap_or("");

    let mut headers = Vec::new();
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line).unwrap_or(0) == 0 {
            break;
        }
        let l = line.trim_end_matches(['\r', '\n']);
        if l.is_empty() {
            break;
        }
        if let Some((k, v)) = l.split_once(':') {
            headers.push((k.trim().to_string(), v.trim().to_string()));
        }
    }

    let get_hdr = |name: &str| -> Option<&str> {
        headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    };

    // Boundary middleware: Host == authority, Origin == http://<authority>, reject Sec-Fetch-Site: cross-site
    if get_hdr("host") != Some(authority) {
        send_response(
            &mut writer,
            403,
            "Forbidden",
            "text/plain; charset=utf-8",
            b"Forbidden\n",
        );
        return;
    }
    if let Some(sfs) = get_hdr("sec-fetch-site")
        && sfs.eq_ignore_ascii_case("cross-site")
    {
        send_response(
            &mut writer,
            403,
            "Forbidden",
            "text/plain; charset=utf-8",
            b"Forbidden\n",
        );
        return;
    }
    let expected_origin = format!("http://{authority}");
    match get_hdr("origin") {
        Some(orig) if orig != expected_origin => {
            send_response(
                &mut writer,
                403,
                "Forbidden",
                "text/plain; charset=utf-8",
                b"Forbidden\n",
            );
            return;
        }
        None if method.eq_ignore_ascii_case("POST") => {
            send_response(
                &mut writer,
                403,
                "Forbidden",
                "text/plain; charset=utf-8",
                b"Forbidden\n",
            );
            return;
        }
        _ => {}
    }

    let (path, query) = raw_target
        .split_once('?')
        .map(|(p, q)| (p, Some(q)))
        .unwrap_or((raw_target, None));

    match (method, path) {
        ("GET", "/") => {
            send_response(
                &mut writer,
                200,
                "OK",
                "text/html; charset=utf-8",
                PAGE_HTML.as_bytes(),
            );
        }
        ("GET", "/dashboard.js") => {
            send_response(
                &mut writer,
                200,
                "OK",
                "application/javascript; charset=utf-8",
                DASHBOARD_JS.as_bytes(),
            );
        }
        ("GET", "/api/status") => {
            let poll = query
                .and_then(|q| {
                    q.split('&').find_map(|pair| {
                        let (k, v) = pair.split_once('=')?;
                        if k == "poll" { Some(v) } else { None }
                    })
                })
                .unwrap_or("");
            if !is_valid_poll_nonce(poll) {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "invalid poll nonce"}),
                );
                return;
            }
            let clock = SystemClock;
            let rows = operator_snapshot(services, sock_dir, &clock);
            send_json(
                &mut writer,
                200,
                "OK",
                &json!({"poll": poll, "services": rows}),
            );
        }
        ("POST", "/api/wake") => {
            let ct = get_hdr("content-type").unwrap_or("");
            let media = ct.split(';').next().unwrap_or("").trim();
            if !media.eq_ignore_ascii_case("application/json") {
                send_json(
                    &mut writer,
                    415,
                    "Unsupported Media Type",
                    &json!({"error": "application/json required"}),
                );
                return;
            }
            let len = get_hdr("content-length")
                .and_then(|v| v.parse::<usize>().ok())
                .unwrap_or(0);
            if len > MAX_BODY_BYTES {
                send_json(
                    &mut writer,
                    413,
                    "Payload Too Large",
                    &json!({"error": "request body exceeds 4096 bytes"}),
                );
                return;
            }
            let mut body = vec![0u8; len];
            if len > 0 && reader.read_exact(&mut body).is_err() {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "incomplete body"}),
                );
                return;
            }
            let Ok(val) = serde_json::from_slice::<Value>(&body) else {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "invalid JSON"}),
                );
                return;
            };
            let Some(obj) = val.as_object() else {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "expected object"}),
                );
                return;
            };
            if obj.len() != 2 || !obj.contains_key("id") || !obj.contains_key("seconds") {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "exact keys id and seconds required"}),
                );
                return;
            }
            let Some(id) = obj.get("id").and_then(Value::as_str) else {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "id must be string"}),
                );
                return;
            };
            let Some(seconds) = obj.get("seconds").and_then(Value::as_u64) else {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "seconds must be nonnegative integer"}),
                );
                return;
            };
            if seconds > MAX_JS_SAFE_INT {
                send_json(
                    &mut writer,
                    400,
                    "Bad Request",
                    &json!({"error": "seconds out of range"}),
                );
                return;
            }
            let Some(svc) = services.iter().find(|s| s.id == id) else {
                send_json(
                    &mut writer,
                    404,
                    "Not Found",
                    &json!({"error": "unknown service"}),
                );
                return;
            };
            match operator_wake(svc, sock_dir, seconds) {
                Ok(_) => {
                    send_json(
                        &mut writer,
                        202,
                        "Accepted",
                        &json!({"status": "Wake accepted"}),
                    );
                }
                Err(e) if e.contains("connect") => {
                    send_json(
                        &mut writer,
                        503,
                        "Service Unavailable",
                        &json!({"error": e}),
                    );
                }
                Err(e) => {
                    send_json(&mut writer, 409, "Conflict", &json!({"error": e}));
                }
            }
        }
        _ => {
            send_response(
                &mut writer,
                404,
                "Not Found",
                "text/plain; charset=utf-8",
                b"Not Found\n",
            );
        }
    }
}

pub fn is_valid_poll_nonce(nonce: &str) -> bool {
    !nonce.is_empty()
        && nonce.len() <= 80
        && nonce
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

fn send_json(writer: &mut TcpStream, status: u16, reason: &str, body: &Value) {
    let bytes = serde_json::to_vec(body).unwrap_or_else(|_| b"{}".to_vec());
    send_response(writer, status, reason, "application/json", &bytes);
}

fn send_response(
    writer: &mut TcpStream,
    status: u16,
    reason: &str,
    content_type: &str,
    body: &[u8],
) {
    let head = format!(
        "HTTP/1.1 {status} {reason}\r\n\
         Content-Type: {content_type}\r\n\
         Cache-Control: no-store\r\n\
         Content-Security-Policy: {CSP}\r\n\
         X-Content-Type-Options: nosniff\r\n\
         Referrer-Policy: no-referrer\r\n\
         Content-Length: {}\r\n\
         Connection: close\r\n\r\n",
        body.len()
    );
    let _ = writer.write_all(head.as_bytes());
    let _ = writer.write_all(body);
    let _ = writer.flush();
}
