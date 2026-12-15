//! Native `sleepi init [--guide|-g|-h|--help]` and Python-free bundled `test`
//! demo service (`sleepi demo-upstream`) matching `src/sleepi/init.py` at `2bf28fc`.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use crate::config::load_config;

pub const WIKI_URL: &str = "https://github.com/ndx-au/sleepi/wiki";

const AGENTS_MD: &str = include_str!("../../share/user-kit/AGENTS.md");
const COMPOSE_MD: &str = include_str!("../../share/user-kit/COMPOSE.md");
const TEST_AGENTS_MD: &str = include_str!("../../share/user-kit/svc/test/AGENTS.md");

/// Print `sleepi init --help`.
pub fn print_init_help() {
    println!(
        "usage: sleepi init [--guide|-g|-h|--help]\n\n\
         Create ~/.sleepi/ with a bundled Python-free test service and starter config.\n\
         Documentation: {WIKI_URL}"
    );
}

/// Print `sleepi init --guide` without modifying any files.
pub fn print_init_guide() {
    println!(
        "Sleepi setup & recovery guide\n\
         - Run `sleepi init` to create ~/.sleepi/config.json and ~/.sleepi/svc/test/.\n\
         - Run `sleepi --check` to verify configuration and idle probes.\n\
         - Run `sleepi` to start the foreground daemon.\n\
         - Full documentation: {WIKI_URL}"
    );
}

/// Run `sleepi init` against `home_dir` (usually `$HOME`).
/// Creates `<home>/.sleepi/` (`0o700`), writes `AGENTS.md`, `COMPOSE.md`,
/// `svc/test/*`, and `config.json` only if missing (preserving existing files),
/// and validates the resulting config via `load_config`.
pub fn run_init(home_dir: &Path, sleepi_bin: &Path) -> Result<PathBuf, String> {
    let sleepi_dir = home_dir.join(".sleepi");
    let test_dir = sleepi_dir.join("svc").join("test");

    fs::create_dir_all(&test_dir)
        .map_err(|e| format!("create {}: {e}", test_dir.display()))?;
    fs::set_permissions(&sleepi_dir, fs::Permissions::from_mode(0o700))
        .map_err(|e| format!("chmod {}: {e}", sleepi_dir.display()))?;

    write_if_missing(&sleepi_dir.join("AGENTS.md"), AGENTS_MD, false)?;
    write_if_missing(&sleepi_dir.join("COMPOSE.md"), COMPOSE_MD, false)?;
    write_if_missing(&test_dir.join("AGENTS.md"), TEST_AGENTS_MD, false)?;

    let bin_str = sleepi_bin.display().to_string();
    let start_sh = format!(
        "#!/bin/sh\n\
         set -eu\n\
         DIR=\"$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\"\n\
         PIDFILE=\"$DIR/server.pid\"\n\
         STATEFILE=\"$DIR/last_activity\"\n\
         if [ -f \"$PIDFILE\" ] && kill -0 \"$(cat \"$PIDFILE\")\" 2>/dev/null; then\n\
           exit 0\n\
         fi\n\
         date +%s > \"$STATEFILE\"\n\
         \"{bin_str}\" demo-upstream --listen 127.0.0.1:18080 --activity-file \"$STATEFILE\" >/dev/null 2>&1 &\n\
         echo $! > \"$PIDFILE\"\n"
    );
    let stop_sh = "#!/bin/sh\n\
         set -eu\n\
         DIR=\"$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\"\n\
         PIDFILE=\"$DIR/server.pid\"\n\
         if [ -f \"$PIDFILE\" ]; then\n\
           PID=\"$(cat \"$PIDFILE\")\"\n\
           kill \"$PID\" 2>/dev/null || true\n\
           rm -f \"$PIDFILE\"\n\
         fi\n";
    let absent_sh = "#!/bin/sh\n\
         set -eu\n\
         DIR=\"$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\"\n\
         PIDFILE=\"$DIR/server.pid\"\n\
         if [ -f \"$PIDFILE\" ] && kill -0 \"$(cat \"$PIDFILE\")\" 2>/dev/null; then\n\
           exit 1\n\
         fi\n\
         exit 0\n";
    let idle_sh = "#!/bin/sh\n\
         set -eu\n\
         DIR=\"$(CDPATH= cd -- \"$(dirname -- \"$0\")\" && pwd)\"\n\
         STATEFILE=\"$DIR/last_activity\"\n\
         NOW=\"$(date +%s)\"\n\
         LAST=\"$NOW\"\n\
         if [ -f \"$STATEFILE\" ]; then\n\
           LAST=\"$(cat \"$STATEFILE\" 2>/dev/null || echo \"$NOW\")\"\n\
         fi\n\
         IDLE=$((NOW - LAST))\n\
         if [ \"$IDLE\" -lt 0 ]; then IDLE=0; fi\n\
         printf '{\"idle_seconds\": %s}\\n' \"$IDLE\"\n";

    write_if_missing(&test_dir.join("start.sh"), &start_sh, true)?;
    write_if_missing(&test_dir.join("stop.sh"), stop_sh, true)?;
    write_if_missing(&test_dir.join("absent.sh"), absent_sh, true)?;
    write_if_missing(&test_dir.join("idle.sh"), idle_sh, true)?;

    let config_path = sleepi_dir.join("config.json");
    let config_json = serde_json::json!({
        "services": [
            {
                "id": "test",
                "listen": "127.0.0.1:8080",
                "upstream": "http://127.0.0.1:18080",
                "on_boot": "asleep",
                "idle": {
                    "probe": {
                        "type": "command",
                        "argv": [test_dir.join("idle.sh").display().to_string()]
                    },
                    "after_seconds": 30,
                    "poll_seconds": 5,
                    "timeout_seconds": 5
                },
                "wake": {
                    "min_awake_seconds": 10
                },
                "start": {
                    "argv": [test_dir.join("start.sh").display().to_string()]
                },
                "stop": {
                    "argv": [test_dir.join("stop.sh").display().to_string()]
                },
                "ready": {
                    "probe": {
                        "type": "http",
                        "url": "http://127.0.0.1:18080/health"
                    },
                    "deadline_seconds": 10,
                    "absent_probe": {
                        "argv": [test_dir.join("absent.sh").display().to_string()]
                    }
                }
            }
        ]
    });
    let pretty = serde_json::to_string_pretty(&config_json)
        .map_err(|e| format!("serialize starter config: {e}"))?
        + "\n";
    write_if_missing(&config_path, &pretty, false)?;

    // Validate generated or existing config
    load_config(&config_path).map_err(|e| format!("config validation failed: {e}"))?;

    println!("Initialized Sleepi in {}", sleepi_dir.display());
    println!("Config: {}", config_path.display());
    println!("Demo service: {}", test_dir.display());
    println!("Docs: {WIKI_URL}");
    Ok(config_path)
}

fn write_if_missing(path: &Path, content: &str, executable: bool) -> Result<(), String> {
    if path.exists() {
        return Ok(());
    }
    fs::write(path, content).map_err(|e| format!("write {}: {e}", path.display()))?;
    if executable {
        fs::set_permissions(path, fs::Permissions::from_mode(0o755))
            .map_err(|e| format!("chmod {}: {e}", path.display()))?;
    }
    Ok(())
}

/// Built-in Python-free HTTP demo upstream (`sleepi demo-upstream --listen HOST:PORT [--activity-file PATH]`).
pub fn run_demo_upstream(listen: &str, activity_file: Option<PathBuf>) -> Result<(), String> {
    let listener =
        TcpListener::bind(listen).map_err(|e| format!("bind demo-upstream {listen}: {e}"))?;
    let last_activity = Arc::new(AtomicU64::new(unix_now()));

    for incoming in listener.incoming() {
        let Ok(stream) = incoming else {
            continue;
        };
        let act = Arc::clone(&last_activity);
        let af = activity_file.clone();
        std::thread::spawn(move || handle_demo_conn(stream, act, af));
    }
    Ok(())
}

fn handle_demo_conn(
    mut stream: TcpStream,
    last_activity: Arc<AtomicU64>,
    activity_file: Option<PathBuf>,
) {
    let Ok(read_s) = stream.try_clone() else {
        return;
    };
    let mut reader = BufReader::new(read_s);
    let mut req_line = String::new();
    if reader.read_line(&mut req_line).unwrap_or(0) == 0 {
        return;
    }
    let path = req_line.split_whitespace().nth(1).unwrap_or("/");
    if path != "/health" {
        let now = unix_now();
        last_activity.store(now, Ordering::SeqCst);
        if let Some(ref af) = activity_file {
            let _ = fs::write(af, format!("{now}\n"));
        }
    }

    let (status, body) = if path == "/health" {
        ("200 OK", "ok\n")
    } else {
        ("200 OK", "Sleepi native demo service is awake!\n")
    };
    let resp = format!(
        "HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    let _ = stream.write_all(resp.as_bytes());
    let _ = stream.flush();
}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
