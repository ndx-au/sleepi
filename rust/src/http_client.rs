//! Pure-std HTTP/1.1 probe client for `HttpProbeClient`.

use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::{Duration, Instant};

use crate::traits::{HttpProbeClient, HttpProbeError, HttpProbeResponse};

/// Production HTTP GET probe client using std `TcpStream`.
#[derive(Debug, Default, Clone, Copy)]
pub struct StdHttpProbeClient;

impl HttpProbeClient for StdHttpProbeClient {
    fn get(&self, url: &str, timeout: Duration) -> Result<HttpProbeResponse, HttpProbeError> {
        let parsed = parse_http_url(url).map_err(HttpProbeError::Failed)?;
        if parsed.scheme != "http" {
            return Err(HttpProbeError::Failed(format!(
                "unsupported probe scheme: {}",
                parsed.scheme
            )));
        }

        let deadline = Instant::now() + timeout;
        let addr_str = format!("{}:{}", parsed.host, parsed.port);
        let addrs: Vec<_> = addr_str
            .to_socket_addrs()
            .map_err(|e| HttpProbeError::Failed(format!("resolve {addr_str}: {e}")))?
            .collect();
        if addrs.is_empty() {
            return Err(HttpProbeError::Failed(format!(
                "no addresses resolved for {addr_str}"
            )));
        }

        let mut last_err = None;
        let mut stream = None;
        for addr in addrs {
            let rem = remaining(deadline)?;
            match TcpStream::connect_timeout(&addr, rem) {
                Ok(s) => {
                    stream = Some(s);
                    break;
                }
                Err(e) => {
                    if e.kind() == std::io::ErrorKind::TimedOut {
                        return Err(HttpProbeError::Timeout);
                    }
                    last_err = Some(e);
                }
            }
        }
        let mut stream = match stream {
            Some(s) => s,
            None => {
                return Err(HttpProbeError::Failed(format!(
                    "connect {addr_str}: {}",
                    last_err
                        .map(|e| e.to_string())
                        .unwrap_or_else(|| "connection failed".to_string())
                )));
            }
        };

        let _ = stream.set_read_timeout(Some(remaining(deadline)?));
        let _ = stream.set_write_timeout(Some(remaining(deadline)?));

        let host_header = if parsed.port == 80 {
            parsed.host_header.clone()
        } else {
            format!("{}:{}", parsed.host_header, parsed.port)
        };
        let req = format!(
            "GET {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nUser-Agent: sleepi\r\n\r\n",
            parsed.path_and_query, host_header
        );
        stream.write_all(req.as_bytes()).map_err(map_io_err)?;
        stream.flush().map_err(map_io_err)?;

        let mut raw = Vec::new();
        let mut buf = [0u8; 4096];
        loop {
            let rem = remaining(deadline)?;
            let _ = stream.set_read_timeout(Some(rem));
            match stream.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => {
                    raw.extend_from_slice(&buf[..n]);
                    if raw.len() > 1024 * 1024 {
                        return Err(HttpProbeError::Failed("probe response too large".into()));
                    }
                }
                Err(e) => return Err(map_io_err(e)),
            }
        }

        parse_http_response(&raw)
    }
}

fn remaining(deadline: Instant) -> Result<Duration, HttpProbeError> {
    let now = Instant::now();
    if now >= deadline {
        Err(HttpProbeError::Timeout)
    } else {
        Ok(deadline - now)
    }
}

fn map_io_err(e: std::io::Error) -> HttpProbeError {
    if e.kind() == std::io::ErrorKind::TimedOut || e.kind() == std::io::ErrorKind::WouldBlock {
        HttpProbeError::Timeout
    } else {
        HttpProbeError::Failed(e.to_string())
    }
}

#[derive(Debug, Clone)]
pub struct ParsedUrl {
    pub scheme: String,
    pub userinfo: Option<String>,
    pub host: String,
    pub host_header: String,
    pub port: u16,
    pub path_and_query: String,
}

pub fn parse_http_url(url: &str) -> Result<ParsedUrl, String> {
    let (scheme, rest) = if let Some(r) = url.strip_prefix("http://") {
        ("http".to_string(), r)
    } else if let Some(r) = url.strip_prefix("https://") {
        ("https".to_string(), r)
    } else {
        return Err(format!("invalid URL scheme: {url}"));
    };

    let (authority, path_and_query) = match rest.find('/') {
        Some(idx) => (&rest[..idx], rest[idx..].to_string()),
        None => match rest.find('?') {
            Some(idx) => (&rest[..idx], format!("/{}", &rest[idx..])),
            None => (rest, "/".to_string()),
        },
    };

    let (userinfo, hostport) = match authority.rfind('@') {
        Some(idx) => (Some(authority[..idx].to_string()), &authority[idx + 1..]),
        None => (None, authority),
    };

    let default_port = if scheme == "https" { 443 } else { 80 };
    let (host, host_header, port) = if hostport.starts_with('[') {
        let end = hostport
            .find(']')
            .ok_or_else(|| format!("invalid IPv6 host: {hostport}"))?;
        let inner = &hostport[1..end];
        let after = &hostport[end + 1..];
        let port = if let Some(p) = after.strip_prefix(':') {
            p.parse::<u16>()
                .map_err(|_| format!("invalid port in {hostport}"))?
        } else if after.is_empty() {
            default_port
        } else {
            return Err(format!("invalid host:port {hostport}"));
        };
        (inner.to_string(), format!("[{inner}]"), port)
    } else if let Some((h, p)) = hostport.rsplit_once(':') {
        let port = p
            .parse::<u16>()
            .map_err(|_| format!("invalid port in {hostport}"))?;
        (h.to_string(), h.to_string(), port)
    } else {
        (hostport.to_string(), hostport.to_string(), default_port)
    };

    if host.is_empty() {
        return Err(format!("missing host in {url}"));
    }

    Ok(ParsedUrl {
        scheme,
        userinfo,
        host,
        host_header,
        port,
        path_and_query,
    })
}

fn parse_http_response(raw: &[u8]) -> Result<HttpProbeResponse, HttpProbeError> {
    let sep = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .ok_or_else(|| HttpProbeError::Failed("malformed HTTP response".into()))?;
    let head = std::str::from_utf8(&raw[..sep])
        .map_err(|_| HttpProbeError::Failed("non-UTF-8 HTTP header".into()))?;
    let mut lines = head.split("\r\n");
    let status_line = lines
        .next()
        .ok_or_else(|| HttpProbeError::Failed("empty HTTP status line".into()))?;
    let mut parts = status_line.split_whitespace();
    let _version = parts
        .next()
        .ok_or_else(|| HttpProbeError::Failed("missing HTTP version".into()))?;
    let status_str = parts
        .next()
        .ok_or_else(|| HttpProbeError::Failed("missing HTTP status code".into()))?;
    let status = status_str
        .parse::<u16>()
        .map_err(|_| HttpProbeError::Failed(format!("invalid status code: {status_str}")))?;

    let mut is_chunked = false;
    for line in lines {
        if let Some((k, v)) = line.split_once(':')
            && k.trim().eq_ignore_ascii_case("transfer-encoding")
            && v.to_ascii_lowercase().contains("chunked")
        {
            is_chunked = true;
        }
    }

    let body_raw = &raw[sep + 4..];
    let body = if is_chunked {
        decode_chunked(body_raw)?
    } else {
        body_raw.to_vec()
    };

    Ok(HttpProbeResponse { status, body })
}

pub fn decode_chunked(mut data: &[u8]) -> Result<Vec<u8>, HttpProbeError> {
    let mut out = Vec::new();
    loop {
        let Some(pos) = data.windows(2).position(|w| w == b"\r\n") else {
            return Err(HttpProbeError::Failed("truncated chunked body".into()));
        };
        let size_line = std::str::from_utf8(&data[..pos])
            .map_err(|_| HttpProbeError::Failed("invalid chunk size".into()))?;
        let size_hex = size_line.split(';').next().unwrap_or("").trim();
        let size = usize::from_str_radix(size_hex, 16)
            .map_err(|_| HttpProbeError::Failed(format!("invalid chunk size {size_hex}")))?;
        data = &data[pos + 2..];
        if size == 0 {
            break;
        }
        if data.len() < size + 2 {
            return Err(HttpProbeError::Failed("truncated chunk payload".into()));
        }
        out.extend_from_slice(&data[..size]);
        data = &data[size + 2..];
    }
    Ok(out)
}
