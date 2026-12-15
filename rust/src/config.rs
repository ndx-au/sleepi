//! Configuration discovery, strict JSON schema validation, and defaults
//! matching `src/sleepi/config.py` at frozen reference `2bf28fc`.

use std::collections::HashSet;
use std::fmt;
use std::fs;
use std::path::{Component, Path, PathBuf};

use serde_json::{Map, Value};

/// Configuration could not be read or did not match the service schema.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfigError(pub String);

impl fmt::Display for ConfigError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ConfigError {}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandSpec {
    pub argv: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HttpProbe {
    pub url: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ProbeSpec {
    Command(CommandSpec),
    Http(HttpProbe),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IdlePolicy {
    pub probe: ProbeSpec,
    pub after_seconds: u64,
    pub poll_seconds: u64,
    pub timeout_seconds: u64,
    pub veto_inflight_requests: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Readiness {
    pub probe: ProbeSpec,
    pub deadline_seconds: u64,
    pub absent_probe: Option<CommandSpec>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AdmissionConfig {
    pub socket: String,
    pub memory_bytes: u64,
    pub wait_seconds: u64,
    pub destination: String,
    pub expected_bytes: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OnBoot {
    Awake,
    Restore,
    Asleep,
}

impl OnBoot {
    pub fn as_str(&self) -> &'static str {
        match self {
            OnBoot::Awake => "awake",
            OnBoot::Restore => "restore",
            OnBoot::Asleep => "asleep",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ServiceConfig {
    pub id: String,
    pub listen: String,
    pub upstream: String,
    pub idle: IdlePolicy,
    pub min_awake_seconds: u64,
    pub start: CommandSpec,
    pub stop: CommandSpec,
    pub ready: Readiness,
    pub on_boot: OnBoot,
    pub admission: Option<AdmissionConfig>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RootConfig {
    pub services: Vec<ServiceConfig>,
    pub mesh_share: bool,
}

/// Resolve configuration path using `2bf28fc` precedence:
/// 1. Last explicit `--config PATH` argument wins.
/// 2. Default: `<home>/.sleepi/config.json`.
pub fn discover_config_path(explicit_configs: &[PathBuf], home_dir: &Path) -> PathBuf {
    if let Some(last) = explicit_configs.last() {
        last.clone()
    } else {
        home_dir.join(".sleepi").join("config.json")
    }
}

/// Load and validate `config.json` from `path`.
pub fn load_config(path: &Path) -> Result<Vec<ServiceConfig>, ConfigError> {
    let raw = fs::read_to_string(path)
        .map_err(|e| ConfigError(format!("'{}': {}", path.display(), e)))?;
    parse_config_str(&raw)
        .map(|root| root.services)
        .map_err(|e| ConfigError(format!("'{}': {}", path.display(), e.0)))
}

/// Return `true` only when `path` is valid JSON and explicitly sets `mesh.share` to `true`.
pub fn load_mesh_share(path: &Path) -> bool {
    let Ok(raw) = fs::read_to_string(path) else {
        return false;
    };
    let Ok(document) = serde_json::from_str::<Value>(&raw) else {
        return false;
    };
    let Some(obj) = document.as_object() else {
        return false;
    };
    let Some(mesh) = obj.get("mesh") else {
        return false;
    };
    if mesh.is_null() {
        return false;
    }
    if validate_mesh(Some(mesh)).is_err() {
        return false;
    }
    mesh.as_object()
        .and_then(|m| m.get("share"))
        .and_then(Value::as_bool)
        == Some(true)
}

/// Parse and validate a configuration JSON string.
pub fn parse_config_str(raw: &str) -> Result<RootConfig, ConfigError> {
    let document: Value =
        serde_json::from_str(raw).map_err(|e| ConfigError(e.to_string()))?;
    let root = require_object(&document, "config", &["services", "mesh"])?;
    let mesh_share = validate_mesh(root.get("mesh"))?;
    let entries = root
        .get("services")
        .and_then(Value::as_array)
        .filter(|arr| !arr.is_empty())
        .ok_or_else(|| ConfigError("services must be a nonempty array".to_string()))?;

    let mut services = Vec::with_capacity(entries.len());
    let mut ids = HashSet::new();
    for (index, entry) in entries.iter().enumerate() {
        let svc = parse_service(entry, &format!("services[{index}]"))?;
        if !ids.insert(svc.id.clone()) {
            return Err(ConfigError(format!("duplicate service id '{}'", svc.id)));
        }
        services.push(svc);
    }
    Ok(RootConfig {
        services,
        mesh_share,
    })
}

fn validate_mesh(mesh: Option<&Value>) -> Result<bool, ConfigError> {
    let Some(mesh) = mesh else {
        return Ok(false);
    };
    if mesh.is_null() {
        return Ok(false);
    }
    let settings = require_object(mesh, "mesh", &["share"])?;
    match settings.get("share") {
        None => Ok(false),
        Some(Value::Bool(b)) => Ok(*b),
        Some(_) => Err(ConfigError("mesh.share must be a boolean".to_string())),
    }
}

fn require_object<'a>(
    value: &'a Value,
    label: &str,
    allowed: &[&str],
) -> Result<&'a Map<String, Value>, ConfigError> {
    let Some(map) = value.as_object() else {
        return Err(ConfigError(format!("{label} must be an object")));
    };
    let mut unknown: Vec<&str> = map
        .keys()
        .map(String::as_str)
        .filter(|k| !allowed.contains(k))
        .collect();
    if !unknown.is_empty() {
        unknown.sort_unstable();
        return Err(ConfigError(format!(
            "{label} has unknown fields: {}",
            unknown.join(", ")
        )));
    }
    Ok(map)
}

fn require_seconds(value: Option<&Value>, label: &str, minimum: u64) -> Result<u64, ConfigError> {
    if let Some(Value::Number(n)) = value
        && let Some(v) = n.as_u64()
            && v >= minimum {
                return Ok(v);
            }
    Err(ConfigError(format!(
        "{label} must be an integer of at least {minimum} seconds"
    )))
}

fn require_url(value: Option<&Value>, label: &str) -> Result<String, ConfigError> {
    if let Some(Value::String(s)) = value
        && !s.is_empty()
            && !s.contains('#')
            && !s
                .chars()
                .any(|c| c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127)
            && let Some(rest) = s
                .strip_prefix("http://")
                .or_else(|| s.strip_prefix("https://"))
            {
                let authority = rest.split(['/', '?']).next().unwrap_or("");
                let hostport = authority
                    .rsplit_once('@')
                    .map(|(_, hp)| hp)
                    .unwrap_or(authority);
                if valid_url_hostport(hostport) {
                    return Ok(s.clone());
                }
            }
    Err(ConfigError(format!(
        "{label} must be an absolute HTTP or HTTPS URL without a fragment"
    )))
}

fn valid_url_hostport(hostport: &str) -> bool {
    if hostport.is_empty() {
        return false;
    }
    if let Some(rest) = hostport.strip_prefix('[') {
        let Some((ipv6, after)) = rest.split_once(']') else {
            return false;
        };
        if ipv6.parse::<std::net::Ipv6Addr>().is_err() {
            return false;
        }
        if after.is_empty() {
            return true;
        }
        if let Some(port_str) = after.strip_prefix(':') {
            return port_str
                .parse::<u16>()
                .map(|p| p > 0)
                .unwrap_or(false);
        }
        return false;
    }
    if let Some((host, port_str)) = hostport.rsplit_once(':') {
        if host.is_empty() || host.contains(':') {
            return false;
        }
        port_str
            .parse::<u16>()
            .map(|p| p > 0)
            .unwrap_or(false)
    } else {
        true
    }
}

fn require_listen(value: Option<&Value>, label: &str) -> Result<String, ConfigError> {
    if let Some(Value::String(s)) = value
        && !s
            .chars()
            .any(|c| c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127)
            && let Some((host, port_str)) = s.rsplit_once(':')
                && !port_str.is_empty()
                    && port_str.len() <= 5
                    && port_str.bytes().all(|b| b.is_ascii_digit())
                    && let Ok(port) = port_str.parse::<u16>()
                        && port >= 1 {
                            if let Some(inner) =
                                host.strip_prefix('[').and_then(|h| h.strip_suffix(']'))
                            {
                                if inner.parse::<std::net::Ipv6Addr>().is_ok() {
                                    return Ok(s.clone());
                                }
                            } else if !host.is_empty()
                                && !host
                                    .chars()
                                    .any(|c| matches!(c, ':' | '/' | '?' | '#' | '@' | '[' | ']'))
                            {
                                return Ok(s.clone());
                            }
                        }
    Err(ConfigError(format!(
        "{label} must be host:port (use [host]:port for IPv6)"
    )))
}

fn require_argv(value: Option<&Value>, label: &str) -> Result<CommandSpec, ConfigError> {
    if let Some(Value::Array(items)) = value
        && !items.is_empty() {
            let mut argv = Vec::with_capacity(items.len());
            let mut valid = true;
            for (idx, item) in items.iter().enumerate() {
                if let Some(s) = item.as_str() {
                    if s.contains('\0') || (idx == 0 && s.is_empty()) {
                        valid = false;
                        break;
                    }
                    argv.push(s.to_string());
                } else {
                    valid = false;
                    break;
                }
            }
            if valid {
                return Ok(CommandSpec { argv });
            }
        }
    Err(ConfigError(format!(
        "{label} must be an array of strings with an executable first"
    )))
}

fn require_action(value: Option<&Value>, label: &str) -> Result<CommandSpec, ConfigError> {
    let val = value.ok_or_else(|| ConfigError(format!("{label} must be an object")))?;
    let action = require_object(val, label, &["argv"])?;
    require_argv(action.get("argv"), &format!("{label}.argv"))
}

fn require_probe(value: Option<&Value>, label: &str) -> Result<ProbeSpec, ConfigError> {
    let val = value.ok_or_else(|| ConfigError(format!("{label} must be an object")))?;
    let probe = require_object(val, label, &["type", "argv", "url"])?;
    match probe.get("type").and_then(Value::as_str) {
        Some("command") => {
            require_object(val, label, &["type", "argv"])?;
            Ok(ProbeSpec::Command(require_argv(
                probe.get("argv"),
                &format!("{label}.argv"),
            )?))
        }
        Some("http") => {
            require_object(val, label, &["type", "url"])?;
            Ok(ProbeSpec::Http(HttpProbe {
                url: require_url(probe.get("url"), &format!("{label}.url"))?,
            }))
        }
        _ => Err(ConfigError(format!(
            "{label}.type must be 'command' or 'http'"
        ))),
    }
}

fn parse_admission(
    value: &Value,
    label: &str,
    ready: &Map<String, Value>,
) -> Result<AdmissionConfig, ConfigError> {
    let settings = require_object(
        value,
        label,
        &[
            "socket",
            "memory_bytes",
            "wait_seconds",
            "destination",
            "expected_bytes",
        ],
    )?;
    let socket = settings
        .get("socket")
        .and_then(Value::as_str)
        .filter(|p| Path::new(p).is_absolute() && !p.contains('\0'))
        .ok_or_else(|| {
            ConfigError(format!("{label}.socket must be an absolute Unix socket path"))
        })?
        .to_string();

    let memory_bytes = settings
        .get("memory_bytes")
        .and_then(Value::as_u64)
        .filter(|&v| (1..(1u64 << 63)).contains(&v))
        .ok_or_else(|| {
            ConfigError(format!(
                "{label}.memory_bytes must be a positive 63-bit integer"
            ))
        })?;

    let wait_seconds = match settings.get("wait_seconds") {
        None => 30,
        Some(v) => require_seconds(Some(v), &format!("{label}.wait_seconds"), 1)?,
    };

    let destination = settings
        .get("destination")
        .and_then(Value::as_str)
        .filter(|d| {
            let p = Path::new(d);
            p.is_absolute()
                && !p.components().any(|c| matches!(c, Component::ParentDir))
                && !d.contains('\0')
                && d.len() <= 4096
        })
        .ok_or_else(|| {
            ConfigError(format!(
                "{label}.destination must be an absolute startup directory"
            ))
        })?
        .to_string();

    let expected_bytes = settings
        .get("expected_bytes")
        .and_then(Value::as_u64)
        .filter(|&v| (1..(1u64 << 63)).contains(&v))
        .ok_or_else(|| {
            ConfigError(format!(
                "{label}.expected_bytes must be a positive 63-bit integer"
            ))
        })?;

    if wait_seconds > 3600 {
        return Err(ConfigError(format!(
            "{label}.wait_seconds cannot exceed 3600"
        )));
    }
    if !ready.contains_key("absent_probe") {
        return Err(ConfigError(format!("{label} requires ready.absent_probe")));
    }
    let deadline = require_seconds(ready.get("deadline_seconds"), "ready.deadline_seconds", 1)?;
    if deadline > 55 {
        return Err(ConfigError(format!(
            "{label} requires ready.deadline_seconds at most 55"
        )));
    }

    Ok(AdmissionConfig {
        socket,
        memory_bytes,
        wait_seconds,
        destination,
        expected_bytes,
    })
}

fn parse_service(value: &Value, label: &str) -> Result<ServiceConfig, ConfigError> {
    let service = require_object(
        value,
        label,
        &[
            "id",
            "listen",
            "upstream",
            "idle",
            "wake",
            "start",
            "stop",
            "ready",
            "on_boot",
            "admission",
        ],
    )?;
    let id = service
        .get("id")
        .and_then(Value::as_str)
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| ConfigError(format!("{label}.id must be a nonempty string")))?
        .to_string();
    let label = format!("service '{id}'");

    let idle_label = format!("{label}.idle");
    let idle_val = service
        .get("idle")
        .ok_or_else(|| ConfigError(format!("{idle_label} must be an object")))?;
    let idle = require_object(
        idle_val,
        &idle_label,
        &[
            "probe",
            "after_seconds",
            "poll_seconds",
            "timeout_seconds",
            "veto_inflight_requests",
        ],
    )?;
    let threshold = match idle.get("after_seconds") {
        None => 1800,
        Some(v) => require_seconds(Some(v), &format!("{idle_label}.after_seconds"), 0)?,
    };
    let veto = match idle.get("veto_inflight_requests") {
        None => true,
        Some(Value::Bool(b)) => *b,
        Some(_) => {
            return Err(ConfigError(format!(
                "{idle_label}.veto_inflight_requests must be a boolean"
            )));
        }
    };
    let poll_seconds = match idle.get("poll_seconds") {
        None => 60,
        Some(v) => require_seconds(Some(v), &format!("{idle_label}.poll_seconds"), 1)?,
    };
    let timeout_seconds = match idle.get("timeout_seconds") {
        None => 5,
        Some(v) => require_seconds(Some(v), &format!("{idle_label}.timeout_seconds"), 1)?,
    };

    let default_wake = Value::Object(Map::new());
    let wake_val = service.get("wake").unwrap_or(&default_wake);
    let wake = require_object(wake_val, &format!("{label}.wake"), &["min_awake_seconds"])?;
    let min_awake_seconds = match wake.get("min_awake_seconds") {
        None => threshold,
        Some(v) => require_seconds(Some(v), &format!("{label}.wake.min_awake_seconds"), 0)?,
    };

    let ready_label = format!("{label}.ready");
    let ready_val = service
        .get("ready")
        .ok_or_else(|| ConfigError(format!("{ready_label} must be an object")))?;
    let ready = require_object(
        ready_val,
        &ready_label,
        &["probe", "deadline_seconds", "absent_probe"],
    )?;

    let on_boot = match service.get("on_boot").and_then(Value::as_str) {
        Some("awake") => OnBoot::Awake,
        Some("restore") => OnBoot::Restore,
        Some("asleep") => OnBoot::Asleep,
        _ => {
            return Err(ConfigError(format!(
                "{label}.on_boot must be 'awake', 'restore' or 'asleep'"
            )));
        }
    };

    let absent_probe = match ready.get("absent_probe") {
        Some(v) => Some(require_action(Some(v), &format!("{ready_label}.absent_probe"))?),
        None => None,
    };
    let admission = match service.get("admission") {
        Some(v) => Some(parse_admission(v, &format!("{label}.admission"), ready)?),
        None => None,
    };

    Ok(ServiceConfig {
        id,
        listen: require_listen(service.get("listen"), &format!("{label}.listen"))?,
        upstream: require_url(service.get("upstream"), &format!("{label}.upstream"))?,
        idle: IdlePolicy {
            probe: require_probe(idle.get("probe"), &format!("{idle_label}.probe"))?,
            after_seconds: threshold,
            poll_seconds,
            timeout_seconds,
            veto_inflight_requests: veto,
        },
        min_awake_seconds,
        start: require_action(service.get("start"), &format!("{label}.start"))?,
        stop: require_action(service.get("stop"), &format!("{label}.stop"))?,
        ready: Readiness {
            probe: require_probe(ready.get("probe"), &format!("{ready_label}.probe"))?,
            deadline_seconds: require_seconds(
                ready.get("deadline_seconds"),
                &format!("{ready_label}.deadline_seconds"),
                1,
            )?,
            absent_probe,
        },
        on_boot,
        admission,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn minimal_service_json() -> &'static str {
        r#"{
            "services": [{
                "id": "demo",
                "listen": "127.0.0.1:8080",
                "upstream": "http://127.0.0.1:9000",
                "idle": {
                    "probe": {"type": "command", "argv": ["/bin/true"]}
                },
                "start": {"argv": ["/bin/true"]},
                "stop": {"argv": ["/bin/true"]},
                "ready": {
                    "probe": {"type": "http", "url": "http://127.0.0.1:9000/health"},
                    "deadline_seconds": 10
                },
                "on_boot": "asleep"
            }]
        }"#
    }

    #[test]
    fn defaults_and_discovery_match_python() {
        let root = parse_config_str(minimal_service_json()).unwrap();
        assert!(!root.mesh_share);
        let svc = &root.services[0];
        assert_eq!(svc.idle.after_seconds, 1800);
        assert_eq!(svc.idle.poll_seconds, 60);
        assert_eq!(svc.idle.timeout_seconds, 5);
        assert!(svc.idle.veto_inflight_requests);
        assert_eq!(svc.min_awake_seconds, 1800);

        let home = Path::new("/home/tester");
        assert_eq!(
            discover_config_path(&[], home),
            PathBuf::from("/home/tester/.sleepi/config.json")
        );
        assert_eq!(
            discover_config_path(
                &[
                    PathBuf::from("/etc/sleepi/config.json"),
                    PathBuf::from("/tmp/override.json")
                ],
                home
            ),
            PathBuf::from("/tmp/override.json")
        );
    }

    #[test]
    fn rejects_unknown_fields_and_invalid_values() {
        assert!(parse_config_str(r#"{"services": [], "extra": 1}"#).is_err());
        assert!(parse_config_str(r#"{"services": []}"#).is_err());
        let bad_listen = minimal_service_json().replace("127.0.0.1:8080", "127.0.0.1:0");
        assert!(parse_config_str(&bad_listen).is_err());
        let bad_upstream = minimal_service_json().replace("http://127.0.0.1:9000", "ftp://host");
        assert!(parse_config_str(&bad_upstream).is_err());
        let bad_fragment =
            minimal_service_json().replace("http://127.0.0.1:9000", "http://127.0.0.1:9000#frag");
        assert!(parse_config_str(&bad_fragment).is_err());
    }

    #[test]
    fn admission_validation_requires_absent_probe_and_deadline_cap() {
        let with_admission_no_absent = r#"{
            "services": [{
                "id": "demo",
                "listen": "[::1]:8080",
                "upstream": "https://127.0.0.1:9000",
                "idle": {"probe": {"type": "command", "argv": ["/bin/true"]}},
                "start": {"argv": ["/bin/true"]},
                "stop": {"argv": ["/bin/true"]},
                "ready": {
                    "probe": {"type": "http", "url": "http://127.0.0.1:9000/health"},
                    "deadline_seconds": 30
                },
                "on_boot": "restore",
                "admission": {
                    "socket": "/run/rc.sock",
                    "memory_bytes": 1024,
                    "destination": "/var/lib/demo",
                    "expected_bytes": 2048
                }
            }]
        }"#;
        assert!(parse_config_str(with_admission_no_absent).is_err());

        let valid_admission = with_admission_no_absent.replace(
            "\"deadline_seconds\": 30",
            "\"deadline_seconds\": 55, \"absent_probe\": {\"argv\": [\"/bin/true\"]}",
        );
        let root = parse_config_str(&valid_admission).unwrap();
        let adm = root.services[0].admission.as_ref().unwrap();
        assert_eq!(adm.wait_seconds, 30);

        let too_long = valid_admission.replace("\"deadline_seconds\": 55", "\"deadline_seconds\": 56");
        assert!(parse_config_str(&too_long).is_err());
    }
}
