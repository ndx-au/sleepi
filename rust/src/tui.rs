//! Interactive line-oriented SSH terminal UI (`sleepi tui`)
//! matching `src/sleepi/tui.py` at `2bf28fc`.

use std::io::{self, BufRead, Write};
use std::path::Path;

use serde_json::Value;

use crate::config::ServiceConfig;
use crate::sockets::{operator_snapshot, operator_wake};
use crate::traits::SystemClock;

/// Return true if both stdin (fd 0) and stdout (fd 1) are TTYs.
pub fn is_interactive_tty() -> bool {
    #[cfg(unix)]
    unsafe {
        libc::isatty(libc::STDIN_FILENO) == 1 && libc::isatty(libc::STDOUT_FILENO) == 1
    }
    #[cfg(not(unix))]
    {
        false
    }
}

/// Render a passive `Sleepi services` screen from `local-status-v1` rows.
pub fn render_screen(rows: &[Value]) -> String {
    let mut out = String::from("Sleepi services\n");
    out.push_str("ID\tSTATE\tREMAINING\tCAN_WAKE\tREASON\n");
    for row in rows {
        let id = row.get("id").and_then(Value::as_str).unwrap_or("?");
        let state = row
            .get("state")
            .and_then(Value::as_str)
            .unwrap_or("unknown");
        let rem = match row.get("remaining_min_awake_seconds") {
            Some(Value::Number(n)) => format!("{n}s"),
            _ => "-".to_string(),
        };
        let can_wake = row
            .get("can_wake")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let reason = row.get("reason").and_then(Value::as_str).unwrap_or("");
        out.push_str(&format!("{id}\t{state}\t{rem}\t{can_wake}\t{reason}\n"));
    }
    out.push_str("Commands: [r]efresh, w <id> [seconds], [q]uit\n");
    out
}

/// Run the interactive TUI loop (requires TTY on stdin/stdout).
pub fn run_tui(services: &[ServiceConfig], sock_dir: &Path) -> Result<(), String> {
    if !is_interactive_tty() {
        return Err("sleepi tui requires interactive TTY stdin and stdout".to_string());
    }
    let clock = SystemClock;
    let stdin = io::stdin();
    let mut stdout = io::stdout();

    loop {
        let rows = operator_snapshot(services, sock_dir, &clock);
        let screen = render_screen(&rows);
        write!(stdout, "{screen}> ").map_err(|e| e.to_string())?;
        stdout.flush().map_err(|e| e.to_string())?;

        let mut line = String::new();
        let n = stdin
            .lock()
            .read_line(&mut line)
            .map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        let trimmed = line.trim();
        if trimmed == "q" || trimmed == "quit" {
            break;
        }
        if trimmed.is_empty() || trimmed == "r" || trimmed == "refresh" {
            continue;
        }
        let mut parts = trimmed.split_whitespace();
        if parts.next() == Some("w")
            && let Some(id) = parts.next()
        {
            let Some(svc) = services.iter().find(|s| s.id == id) else {
                writeln!(stdout, "Unknown service: {id}").ok();
                continue;
            };
            let row = rows
                .iter()
                .find(|r| r.get("id").and_then(Value::as_str) == Some(id));
            let can_wake = row
                .and_then(|r| r.get("can_wake"))
                .and_then(Value::as_bool)
                .unwrap_or(false);
            if !can_wake {
                writeln!(
                    stdout,
                    "Wake disabled for {id} (daemon unreachable or not wakeable)."
                )
                .ok();
                continue;
            }
            let secs = match parts.next() {
                Some(s) => match s.parse::<u64>() {
                    Ok(v) => v,
                    Err(_) => {
                        writeln!(stdout, "Invalid seconds: {s}").ok();
                        continue;
                    }
                },
                None => svc.min_awake_seconds,
            };
            match operator_wake(svc, sock_dir, secs) {
                Ok(_) => writeln!(stdout, "Wake requested for {id} ({secs}s).").ok(),
                Err(e) => writeln!(stdout, "Wake failed for {id}: {e}").ok(),
            };
        }
    }
    Ok(())
}
