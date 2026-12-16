//! Native HTTP/1.1 front-door proxy with streaming request/response relay,
//! WebSocket upgrade relay (excluded from `veto_inflight_requests`), wake page
//! & admission-token deduplication, and backpressure/disconnect handling
//! matching `src/sleepi/proxy.py` and `src/sleepi/daemon.py` at `2bf28fc`.

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Shutdown, TcpListener, TcpStream, ToSocketAddrs};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use crate::http_client::parse_http_url;
use crate::lifecycle::LifecycleState;
use crate::wake_page::{
    parse_wake_seconds, redirect_location, render_wake_page, sanitize_return_path,
};

pub const CHUNK_SIZE: usize = 65_536;
pub const WS_CLOSE_TIMEOUT: Duration = Duration::from_secs(2);

const HOP_HEADERS: &[&str] = &[
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "expect",
    "host",
];

const WS_NEGOTIATION_HEADERS: &[&str] = &[
    "connection",
    "upgrade",
    "sec-websocket-key",
    "sec-websocket-version",
    "sec-websocket-extensions",
    "expect",
    "host",
    "content-length",
];

/// Snapshot of service lifecycle state used by the front-door proxy.
#[derive(Debug, Clone)]
pub struct FrontDoorState {
    pub service_id: String,
    pub upstream: String,
    pub state: LifecycleState,
    pub can_wake: bool,
    pub min_awake_seconds: u64,
    pub generation: u64,
    pub wake_admission: u64,
}

/// Callback interface from the front-door proxy into the lifecycle controller.
pub trait FrontDoorController: Send + Sync + 'static {
    fn snapshot(&self) -> FrontDoorState;
    fn begin_wake(&self, seconds: u64, admission_token: u64) -> Result<(), String>;
    fn connection_lost(&self, generation: u64);
    fn record_http_activity(&self);
}

/// Shared inflight HTTP request counter (upgraded WebSockets are excluded!).
#[derive(Debug, Default)]
pub struct InflightTracker {
    active_http: AtomicUsize,
    total_http: AtomicU64,
}

impl InflightTracker {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn enter_http(self: &Arc<Self>) -> InflightGuard {
        self.active_http.fetch_add(1, Ordering::SeqCst);
        self.total_http.fetch_add(1, Ordering::SeqCst);
        InflightGuard {
            tracker: Arc::clone(self),
            released: false,
        }
    }

    pub fn active_http(&self) -> usize {
        self.active_http.load(Ordering::SeqCst)
    }

    pub fn total_http(&self) -> u64 {
        self.total_http.load(Ordering::SeqCst)
    }
}

pub struct InflightGuard {
    tracker: Arc<InflightTracker>,
    released: bool,
}

impl InflightGuard {
    /// Release early (used when a connection upgrades to WebSocket so it is
    /// excluded from `veto_inflight_requests`).
    pub fn release_for_websocket(&mut self) {
        if !self.released {
            self.released = true;
            self.tracker.active_http.fetch_sub(1, Ordering::SeqCst);
        }
    }
}

impl Drop for InflightGuard {
    fn drop(&mut self) {
        if !self.released {
            self.released = true;
            self.tracker.active_http.fetch_sub(1, Ordering::SeqCst);
        }
    }
}

/// Handle to a running front-door TCP server.
pub struct FrontDoorHandle {
    stop: Arc<AtomicBool>,
    listen_addr: String,
    join: Option<JoinHandle<()>>,
}

impl FrontDoorHandle {
    pub fn stop(mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = TcpStream::connect(&self.listen_addr);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
    }
}

impl Drop for FrontDoorHandle {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = TcpStream::connect(&self.listen_addr);
        if let Some(j) = self.join.take() {
            let _ = j.join();
        }
    }
}

/// Spawn a front-door HTTP proxy listener on `listen`.
pub fn spawn_front_door<C: FrontDoorController>(
    listen: &str,
    controller: Arc<C>,
    inflight: Arc<InflightTracker>,
) -> Result<FrontDoorHandle, String> {
    let listener =
        TcpListener::bind(listen).map_err(|e| format!("bind front door {listen}: {e}"))?;
    let local_addr = listener
        .local_addr()
        .map(|a| a.to_string())
        .unwrap_or_else(|_| listen.to_string());
    let _ = listener.set_nonblocking(true);

    let stop = Arc::new(AtomicBool::new(false));
    let stop_clone = Arc::clone(&stop);

    let join = thread::spawn(move || {
        while !stop_clone.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((stream, _)) => {
                    // Darwin can inherit the listener's nonblocking flag.
                    // The per-connection HTTP and WebSocket relays use blocking I/O.
                    if stream.set_nonblocking(false).is_err() {
                        continue;
                    }
                    let c = Arc::clone(&controller);
                    let inf = Arc::clone(&inflight);
                    thread::spawn(move || handle_client(stream, c, inf));
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(10));
                }
                Err(_) => break,
            }
        }
    });

    Ok(FrontDoorHandle {
        stop,
        listen_addr: local_addr,
        join: Some(join),
    })
}

#[derive(Debug)]
struct ParsedRequestHead {
    method: String,
    raw_path: String,
    version: String,
    headers: Vec<(String, String)>,
}

fn read_request_head(reader: &mut BufReader<TcpStream>) -> io::Result<Option<ParsedRequestHead>> {
    let mut request_line = String::new();
    let n = reader.read_line(&mut request_line)?;
    if n == 0 {
        return Ok(None);
    }
    let trimmed = request_line.trim_end_matches(['\r', '\n']);
    let mut parts = trimmed.splitn(3, ' ');
    let method = parts
        .next()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "missing method"))?
        .to_string();
    let raw_path = parts
        .next()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "missing path"))?
        .to_string();
    let version = parts.next().unwrap_or("HTTP/1.1").to_string();

    let mut headers = Vec::new();
    loop {
        let mut line = String::new();
        let m = reader.read_line(&mut line)?;
        if m == 0 {
            break;
        }
        let l = line.trim_end_matches(['\r', '\n']);
        if l.is_empty() {
            break;
        }
        if let Some((k, v)) = l.split_once(':') {
            headers.push((k.trim().to_string(), v.trim().to_string()));
        }
        if headers.len() > 256 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "too many headers",
            ));
        }
    }

    Ok(Some(ParsedRequestHead {
        method,
        raw_path,
        version,
        headers,
    }))
}

fn header_value<'a>(headers: &'a [(String, String)], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case(name))
        .map(|(_, v)| v.as_str())
}

fn handle_client<C: FrontDoorController>(
    stream: TcpStream,
    controller: Arc<C>,
    inflight: Arc<InflightTracker>,
) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(30)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(30)));
    let Ok(mut writer) = stream.try_clone() else {
        return;
    };
    let mut reader = BufReader::new(stream);

    let Ok(Some(req)) = read_request_head(&mut reader) else {
        return;
    };

    // Capture wake_admission before any 100 Continue yield.
    let snap = controller.snapshot();
    let wake_admission = snap.wake_admission;

    if let Some(expect) = header_value(&req.headers, "expect")
        && expect.eq_ignore_ascii_case("100-continue")
    {
        let _ = writer.write_all(b"HTTP/1.1 100 Continue\r\n\r\n");
        let _ = writer.flush();
    }

    // 1. Handle /.sleepi/wake endpoint
    let path_only = req.raw_path.split('?').next().unwrap_or(&req.raw_path);
    if path_only == "/.sleepi/wake" {
        handle_wake_endpoint(
            &req,
            &mut reader,
            &mut writer,
            &controller,
            &snap,
            wake_admission,
        );
        return;
    }

    // 2. Non-ready -> 503 HTML wake page
    if snap.state != LifecycleState::Ready {
        send_wake_page(
            &mut writer,
            503,
            "Service Unavailable",
            &snap,
            &req.raw_path,
            None,
        );
        return;
    }

    // 3. Ready state validations
    if req.method.eq_ignore_ascii_case("CONNECT") {
        send_plain(
            &mut writer,
            501,
            "Not Implemented",
            "HTTP protocol upgrades are unavailable.\n",
        );
        return;
    }
    if !req.raw_path.starts_with('/') {
        send_plain(
            &mut writer,
            400,
            "Bad Request",
            "An HTTP path is required.\n",
        );
        return;
    }

    let upgrade = header_value(&req.headers, "upgrade").map(|s| s.to_ascii_lowercase());
    if let Some(ref upg) = upgrade {
        if upg != "websocket" {
            send_plain(
                &mut writer,
                501,
                "Not Implemented",
                "HTTP protocol upgrades are unavailable.\n",
            );
            return;
        }
        // WebSocket upgrade path — excluded from vetoes!
        if !req.method.eq_ignore_ascii_case("GET")
            || header_value(&req.headers, "sec-websocket-key").is_none()
        {
            send_plain(
                &mut writer,
                400,
                "Bad Request",
                "Invalid WebSocket upgrade request.\n",
            );
            return;
        }
        forward_websocket(&req, reader, writer, &controller, &snap);
        return;
    }

    // 4. Normal HTTP streaming relay (tracked in inflight counter)
    let _guard = inflight.enter_http();
    controller.record_http_activity();
    forward_http(&req, &mut reader, &mut writer, &controller, &snap);
}

fn handle_wake_endpoint<C: FrontDoorController>(
    req: &ParsedRequestHead,
    reader: &mut BufReader<TcpStream>,
    writer: &mut TcpStream,
    controller: &Arc<C>,
    snap: &FrontDoorState,
    wake_admission: u64,
) {
    if !req.method.eq_ignore_ascii_case("POST") {
        let resp = "HTTP/1.1 405 Method Not Allowed\r\nAllow: POST\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        let _ = writer.write_all(resp.as_bytes());
        let _ = writer.flush();
        return;
    }

    let ct = header_value(&req.headers, "content-type").unwrap_or("");
    let media_type = ct.split(';').next().unwrap_or("").trim();
    if !media_type.eq_ignore_ascii_case("application/x-www-form-urlencoded") {
        send_plain(
            writer,
            415,
            "Unsupported Media Type",
            "Expected application/x-www-form-urlencoded.\n",
        );
        return;
    }

    let content_len = header_value(&req.headers, "content-length")
        .and_then(|v| v.parse::<usize>().ok())
        .unwrap_or(0)
        .min(16 * 1024);
    let mut body = vec![0u8; content_len];
    if content_len > 0 && reader.read_exact(&mut body).is_err() {
        send_plain(writer, 400, "Bad Request", "Incomplete request body.\n");
        return;
    }
    let body_str = String::from_utf8_lossy(&body);
    let mut seconds_raw: Option<String> = None;
    let mut duplicate_seconds = false;
    let mut return_raw: Option<String> = None;
    for pair in body_str.split('&') {
        if pair.is_empty() {
            continue;
        }
        let (k, v) = pair.split_once('=').unwrap_or((pair, ""));
        let k = url_decode(k);
        let v = url_decode(v);
        if k == "seconds" {
            duplicate_seconds |= seconds_raw.replace(v).is_some();
        } else if k == "return_to" {
            return_raw = Some(v);
        }
    }

    let return_to = sanitize_return_path(return_raw.as_deref());
    if snap.can_wake && controller.snapshot().wake_admission == wake_admission {
        let duration = if duplicate_seconds {
            None
        } else {
            seconds_raw.as_deref()
        };
        let seconds = match parse_wake_seconds(duration) {
            Ok(s) => s,
            Err(msg) => {
                send_wake_page(writer, 400, "Bad Request", snap, &return_to, Some(&msg));
                return;
            }
        };
        let _ = controller.begin_wake(seconds, wake_admission);
    }
    let location = redirect_location(&return_to);
    let resp = format!(
        "HTTP/1.1 303 See Other\r\nLocation: {location}\r\nCache-Control: no-store\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    let _ = writer.write_all(resp.as_bytes());
    let _ = writer.flush();
}

fn send_wake_page(
    writer: &mut TcpStream,
    status: u16,
    reason: &str,
    snap: &FrontDoorState,
    raw_path: &str,
    error_message: Option<&str>,
) {
    let return_to = sanitize_return_path(Some(raw_path));
    let html = render_wake_page(
        &snap.service_id,
        snap.state,
        snap.can_wake,
        snap.min_awake_seconds,
        &return_to,
        error_message,
    );
    let retry = if matches!(
        snap.state,
        LifecycleState::Checking | LifecycleState::Starting | LifecycleState::Stopping
    ) {
        "Retry-After: 1\r\n"
    } else {
        ""
    };
    let head = format!(
        "HTTP/1.1 {status} {reason}\r\n\
         Content-Type: text/html; charset=utf-8\r\n\
         Cache-Control: no-store\r\n\
         {retry}\
         Content-Length: {}\r\n\
         Connection: close\r\n\r\n",
        html.len()
    );
    let _ = writer.write_all(head.as_bytes());
    let _ = writer.write_all(html.as_bytes());
    let _ = writer.flush();
}

fn send_plain(writer: &mut TcpStream, status: u16, reason: &str, body: &str) {
    let resp = format!(
        "HTTP/1.1 {status} {reason}\r\n\
         Content-Type: text/plain; charset=utf-8\r\n\
         Content-Length: {}\r\n\
         Connection: close\r\n\r\n\
         {body}",
        body.len()
    );
    let _ = writer.write_all(resp.as_bytes());
    let _ = writer.flush();
}

fn connect_upstream(upstream_url: &str) -> Result<(TcpStream, String, Option<String>), String> {
    let parsed = parse_http_url(upstream_url)?;
    let addr_str = format!("{}:{}", parsed.host, parsed.port);
    let addrs: Vec<_> = addr_str
        .to_socket_addrs()
        .map_err(|e| e.to_string())?
        .collect();
    for addr in addrs {
        if let Ok(s) = TcpStream::connect_timeout(&addr, Duration::from_secs(5)) {
            let host_header = if parsed.port == 80 {
                parsed.host_header
            } else {
                format!("{}:{}", parsed.host_header, parsed.port)
            };
            return Ok((s, host_header, parsed.userinfo));
        }
    }
    Err(format!("cannot connect to upstream {addr_str}"))
}

fn connection_tokens(headers: &[(String, String)]) -> Vec<String> {
    let mut tokens = Vec::new();
    for (k, v) in headers {
        if k.eq_ignore_ascii_case("connection") {
            for tok in v.split(',') {
                let t = tok.trim().to_ascii_lowercase();
                if !t.is_empty() {
                    tokens.push(t);
                }
            }
        }
    }
    tokens
}

fn forward_http<C: FrontDoorController>(
    req: &ParsedRequestHead,
    client_reader: &mut BufReader<TcpStream>,
    client_writer: &mut TcpStream,
    controller: &Arc<C>,
    snap: &FrontDoorState,
) {
    let (mut up_writer, host_header, userinfo) = match connect_upstream(&snap.upstream) {
        Ok(v) => v,
        Err(_) => {
            controller.connection_lost(snap.generation);
            let after = controller.snapshot();
            if after.state == LifecycleState::Ready {
                send_plain(
                    client_writer,
                    503,
                    "Service Unavailable",
                    "Upstream unavailable.\n",
                );
            } else {
                send_wake_page(
                    client_writer,
                    503,
                    "Service Unavailable",
                    &after,
                    &req.raw_path,
                    None,
                );
            }
            return;
        }
    };
    let _ = up_writer.set_read_timeout(Some(Duration::from_secs(30)));
    let _ = up_writer.set_write_timeout(Some(Duration::from_secs(30)));
    let Ok(up_read_stream) = up_writer.try_clone() else {
        send_plain(
            client_writer,
            503,
            "Service Unavailable",
            "Upstream unavailable.\n",
        );
        return;
    };

    let conn_tokens = connection_tokens(&req.headers);
    let has_auth = header_value(&req.headers, "authorization").is_some();
    let is_chunked_req = header_value(&req.headers, "transfer-encoding")
        .map(|v| v.to_ascii_lowercase().contains("chunked"))
        .unwrap_or(false);
    let content_length =
        header_value(&req.headers, "content-length").and_then(|v| v.parse::<u64>().ok());

    let mut out_head = format!(
        "{} {} {}\r\nHost: {}\r\nConnection: close\r\n",
        req.method, req.raw_path, req.version, host_header
    );
    if !has_auth && let Some(ui) = userinfo {
        out_head.push_str(&format!(
            "Authorization: Basic {}\r\n",
            base64_encode(ui.as_bytes())
        ));
    }
    if is_chunked_req {
        out_head.push_str("Transfer-Encoding: chunked\r\n");
    }
    for (k, v) in &req.headers {
        let lower = k.to_ascii_lowercase();
        if HOP_HEADERS.contains(&lower.as_str()) || conn_tokens.contains(&lower) {
            continue;
        }
        out_head.push_str(&format!("{k}: {v}\r\n"));
    }
    out_head.push_str("\r\n");

    if up_writer.write_all(out_head.as_bytes()).is_err() {
        send_plain(
            client_writer,
            503,
            "Service Unavailable",
            "Upstream unavailable.\n",
        );
        return;
    }

    // Stream request body incrementally in 64 KiB chunks
    if is_chunked_req {
        if relay_chunked_body(client_reader, &mut up_writer).is_err() {
            let _ = up_writer.shutdown(Shutdown::Both);
            return;
        }
    } else if let Some(mut rem) = content_length {
        let mut buf = vec![0u8; CHUNK_SIZE];
        while rem > 0 {
            let to_read = (rem as usize).min(CHUNK_SIZE);
            match client_reader.read(&mut buf[..to_read]) {
                Ok(0) => {
                    let _ = up_writer.shutdown(Shutdown::Both);
                    return;
                }
                Ok(n) => {
                    if up_writer.write_all(&buf[..n]).is_err() {
                        send_plain(
                            client_writer,
                            503,
                            "Service Unavailable",
                            "Upstream unavailable.\n",
                        );
                        return;
                    }
                    rem -= n as u64;
                }
                Err(_) => {
                    let _ = up_writer.shutdown(Shutdown::Both);
                    return;
                }
            }
        }
    }
    let _ = up_writer.flush();

    // Read upstream response head
    let mut up_reader = BufReader::new(up_read_stream);
    let mut status_line = String::new();
    if up_reader.read_line(&mut status_line).unwrap_or(0) == 0 {
        send_plain(
            client_writer,
            503,
            "Service Unavailable",
            "Upstream unavailable.\n",
        );
        return;
    }
    let mut resp_headers = Vec::new();
    loop {
        let mut line = String::new();
        let m = up_reader.read_line(&mut line).unwrap_or(0);
        if m == 0 {
            break;
        }
        let l = line.trim_end_matches(['\r', '\n']);
        if l.is_empty() {
            break;
        }
        if let Some((k, v)) = l.split_once(':') {
            resp_headers.push((k.trim().to_string(), v.trim().to_string()));
        }
    }

    let resp_conn_tokens = connection_tokens(&resp_headers);
    let resp_chunked = header_value(&resp_headers, "transfer-encoding")
        .map(|v| v.to_ascii_lowercase().contains("chunked"))
        .unwrap_or(false);
    let resp_len =
        header_value(&resp_headers, "content-length").and_then(|v| v.parse::<u64>().ok());

    let mut client_head = format!("{}\r\n", status_line.trim_end_matches(['\r', '\n']));
    if resp_chunked {
        client_head.push_str("Transfer-Encoding: chunked\r\n");
    }
    for (k, v) in &resp_headers {
        let lower = k.to_ascii_lowercase();
        if HOP_HEADERS.contains(&lower.as_str()) || resp_conn_tokens.contains(&lower) {
            continue;
        }
        client_head.push_str(&format!("{k}: {v}\r\n"));
    }
    client_head.push_str("Connection: close\r\n\r\n");

    if client_writer.write_all(client_head.as_bytes()).is_err() {
        return;
    }
    let _ = client_writer.flush();

    // Stream upstream response body in 64 KiB chunks.
    // On mid-body upstream drop, abort transport without clean EOF.
    if resp_chunked {
        if relay_chunked_body(&mut up_reader, client_writer).is_err() {
            abort_transport(client_writer);
            return;
        }
    } else if let Some(mut rem) = resp_len {
        let mut buf = vec![0u8; CHUNK_SIZE];
        while rem > 0 {
            let to_read = (rem as usize).min(CHUNK_SIZE);
            match up_reader.read(&mut buf[..to_read]) {
                Ok(0) => {
                    // Upstream dropped mid-body before Content-Length bytes!
                    abort_transport(client_writer);
                    return;
                }
                Ok(n) => {
                    if client_writer.write_all(&buf[..n]).is_err() {
                        return;
                    }
                    rem -= n as u64;
                }
                Err(_) => {
                    abort_transport(client_writer);
                    return;
                }
            }
        }
    } else {
        let mut buf = vec![0u8; CHUNK_SIZE];
        loop {
            match up_reader.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    if client_writer.write_all(&buf[..n]).is_err() {
                        return;
                    }
                }
                Err(_) => {
                    abort_transport(client_writer);
                    return;
                }
            }
        }
    }
    let _ = client_writer.flush();
}

fn relay_chunked_body<R: BufRead, W: Write>(reader: &mut R, writer: &mut W) -> io::Result<()> {
    let mut buf = vec![0u8; CHUNK_SIZE];
    loop {
        let mut size_line = String::new();
        let n = reader.read_line(&mut size_line)?;
        if n == 0 {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "truncated chunked stream",
            ));
        }
        let hex = size_line.trim().split(';').next().unwrap_or("").trim();
        let size = usize::from_str_radix(hex, 16)
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid chunk size"))?;
        writer.write_all(size_line.as_bytes())?;
        if size == 0 {
            // Read trailing CRLF
            let mut crlf = String::new();
            let _ = reader.read_line(&mut crlf)?;
            writer.write_all(crlf.as_bytes())?;
            writer.flush()?;
            return Ok(());
        }
        let mut rem = size;
        while rem > 0 {
            let to_read = rem.min(CHUNK_SIZE);
            let m = reader.read(&mut buf[..to_read])?;
            if m == 0 {
                return Err(io::Error::new(
                    io::ErrorKind::UnexpectedEof,
                    "truncated chunk payload",
                ));
            }
            writer.write_all(&buf[..m])?;
            rem -= m;
        }
        let mut crlf = [0u8; 2];
        reader.read_exact(&mut crlf)?;
        writer.write_all(&crlf)?;
        writer.flush()?;
    }
}

fn abort_transport(stream: &TcpStream) {
    #[cfg(unix)]
    {
        use std::os::unix::io::AsRawFd;
        let linger = libc::linger {
            l_onoff: 1,
            l_linger: 0,
        };
        unsafe {
            libc::setsockopt(
                stream.as_raw_fd(),
                libc::SOL_SOCKET,
                libc::SO_LINGER,
                (&linger as *const libc::linger).cast(),
                std::mem::size_of::<libc::linger>() as libc::socklen_t,
            );
        }
    }
    let _ = stream.shutdown(Shutdown::Both);
}

fn forward_websocket<C: FrontDoorController>(
    req: &ParsedRequestHead,
    client_reader: BufReader<TcpStream>,
    mut client_writer: TcpStream,
    controller: &Arc<C>,
    snap: &FrontDoorState,
) {
    let (mut up_writer, host_header, _userinfo) = match connect_upstream(&snap.upstream) {
        Ok(v) => v,
        Err(_) => {
            controller.connection_lost(snap.generation);
            send_plain(
                &mut client_writer,
                502,
                "Bad Gateway",
                "WebSocket upstream unavailable.\n",
            );
            return;
        }
    };
    let _ = up_writer.set_read_timeout(Some(Duration::from_secs(30)));
    let _ = up_writer.set_write_timeout(Some(Duration::from_secs(30)));
    let Ok(up_read_stream) = up_writer.try_clone() else {
        send_plain(
            &mut client_writer,
            502,
            "Bad Gateway",
            "WebSocket upstream unavailable.\n",
        );
        return;
    };

    let ws_key = header_value(&req.headers, "sec-websocket-key").unwrap_or("");
    let ws_ver = header_value(&req.headers, "sec-websocket-version").unwrap_or("13");
    let mut out_head = format!(
        "GET {} HTTP/1.1\r\nHost: {}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {}\r\nSec-WebSocket-Version: {}\r\n",
        req.raw_path, host_header, ws_key, ws_ver
    );
    for (k, v) in &req.headers {
        let lower = k.to_ascii_lowercase();
        if WS_NEGOTIATION_HEADERS.contains(&lower.as_str()) {
            continue;
        }
        out_head.push_str(&format!("{k}: {v}\r\n"));
    }
    out_head.push_str("\r\n");

    if up_writer.write_all(out_head.as_bytes()).is_err() || up_writer.flush().is_err() {
        send_plain(
            &mut client_writer,
            502,
            "Bad Gateway",
            "WebSocket handshake failed.\n",
        );
        return;
    }

    // Read upstream handshake response
    let mut up_reader = BufReader::new(up_read_stream);
    let mut status_line = String::new();
    if up_reader.read_line(&mut status_line).unwrap_or(0) == 0 {
        send_plain(
            &mut client_writer,
            502,
            "Bad Gateway",
            "WebSocket handshake failed.\n",
        );
        return;
    }
    let mut resp_head = status_line.clone();
    loop {
        let mut line = String::new();
        let m = up_reader.read_line(&mut line).unwrap_or(0);
        if m == 0 {
            break;
        }
        resp_head.push_str(&line);
        if line == "\r\n" || line == "\n" {
            break;
        }
    }

    // Relay handshake response verbatim (101 or non-101 rejection)
    if client_writer.write_all(resp_head.as_bytes()).is_err() || client_writer.flush().is_err() {
        return;
    }
    if !status_line.contains(" 101 ") {
        // Non-101 rejection: relay any remaining body and close
        let mut buf = [0u8; 4096];
        while let Ok(n) = up_reader.read(&mut buf) {
            if n == 0 {
                break;
            }
            if client_writer.write_all(&buf[..n]).is_err() {
                break;
            }
        }
        return;
    }

    // Flush any buffered bytes from BufReaders, then bidirectional raw relay
    let client_leftover = client_reader.buffer().to_vec();
    let up_leftover = up_reader.buffer().to_vec();
    let mut c_read = client_reader.into_inner();
    let mut u_read = up_reader.into_inner();
    let _ = c_read.set_read_timeout(None);
    let _ = u_read.set_read_timeout(None);

    if !client_leftover.is_empty() && up_writer.write_all(&client_leftover).is_err() {
        return;
    }
    if !up_leftover.is_empty() && client_writer.write_all(&up_leftover).is_err() {
        return;
    }

    let up_w = Arc::new(Mutex::new(up_writer));
    let cl_w = Arc::new(Mutex::new(client_writer));

    let up_w_clone = Arc::clone(&up_w);
    let t1 = thread::spawn(move || {
        let mut buf = [0u8; 16_384];
        loop {
            match c_read.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    let mut w = up_w_clone.lock().unwrap();
                    if w.write_all(&buf[..n]).is_err() {
                        break;
                    }
                }
            }
        }
        if let Ok(w) = up_w_clone.lock() {
            let _ = w.shutdown(Shutdown::Write);
        }
    });

    let cl_w_clone = Arc::clone(&cl_w);
    let t2 = thread::spawn(move || {
        let mut buf = [0u8; 16_384];
        loop {
            match u_read.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    let mut w = cl_w_clone.lock().unwrap();
                    if w.write_all(&buf[..n]).is_err() {
                        break;
                    }
                }
            }
        }
        if let Ok(w) = cl_w_clone.lock() {
            let _ = w.shutdown(Shutdown::Write);
        }
    });

    let _ = t1.join();
    let _ = t2.join();
}

fn url_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' if i + 2 < bytes.len() => {
                if let Ok(hex) = std::str::from_utf8(&bytes[i + 1..i + 3])
                    && let Ok(val) = u8::from_str_radix(hex, 16)
                {
                    out.push(val);
                    i += 3;
                    continue;
                }
                out.push(b'%');
                i += 1;
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn base64_encode(input: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = chunk.get(1).copied().unwrap_or(0) as u32;
        let b2 = chunk.get(2).copied().unwrap_or(0) as u32;
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((n >> 18) & 63) as usize] as char);
        out.push(TABLE[((n >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            out.push(TABLE[((n >> 6) & 63) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(TABLE[(n & 63) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}
