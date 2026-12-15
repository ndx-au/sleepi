//! Subprocess command runner with POSIX process-group isolation and timeout
//! cancellation (`SIGKILL` to process group) matching `src/sleepi/commands.py`.

use std::fmt;
use std::io::Read;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use crate::config::CommandSpec;
use crate::traits::CommandRunner;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CommandError {
    SpawnFailed(String),
    Timeout,
    Signaled(i32),
    ExitStatus(i32),
}

impl fmt::Display for CommandError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            CommandError::SpawnFailed(msg) => write!(f, "could not run command ({msg})"),
            CommandError::Timeout => write!(f, "command timed out"),
            CommandError::Signaled(sig) => write!(f, "command terminated by signal {sig}"),
            CommandError::ExitStatus(code) => write!(f, "command exited with status {code}"),
        }
    }
}

impl std::error::Error for CommandError {}

#[derive(Debug, Default)]
pub struct ProcessCommandRunner;

impl CommandRunner for ProcessCommandRunner {
    fn run(
        &self,
        command: &CommandSpec,
        capture: bool,
        timeout: Option<Duration>,
    ) -> Result<Vec<u8>, CommandError> {
        let Some((program, args)) = command.argv.split_first() else {
            return Err(CommandError::SpawnFailed("empty argv".into()));
        };

        let mut cmd = Command::new(program);
        cmd.args(args)
            .stdin(Stdio::null())
            .stdout(if capture {
                Stdio::piped()
            } else {
                Stdio::null()
            })
            .stderr(Stdio::null());

        // Start a new session / process group so cancellation kills the whole group.
        unsafe {
            cmd.pre_exec(|| {
                if libc::setsid() == -1 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }

        let mut child = cmd
            .spawn()
            .map_err(|e| CommandError::SpawnFailed(e.to_string()))?;

        let pid = child.id() as libc::pid_t;
        let stdout_handle = if capture {
            child.stdout.take().map(|mut pipe| {
                std::thread::spawn(move || {
                    let mut buf = Vec::new();
                    let _ = pipe.read_to_end(&mut buf);
                    buf
                })
            })
        } else {
            None
        };

        let status = if let Some(limit) = timeout {
            let deadline = Instant::now() + limit;
            loop {
                match child.try_wait() {
                    Ok(Some(st)) => break st,
                    Ok(None) => {
                        if Instant::now() >= deadline {
                            unsafe {
                                libc::killpg(pid, libc::SIGKILL);
                            }
                            let _ = child.wait();
                            if let Some(h) = stdout_handle {
                                let _ = h.join();
                            }
                            return Err(CommandError::Timeout);
                        }
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    Err(e) => {
                        unsafe {
                            libc::killpg(pid, libc::SIGKILL);
                        }
                        let _ = child.wait();
                        if let Some(h) = stdout_handle {
                            let _ = h.join();
                        }
                        return Err(CommandError::SpawnFailed(e.to_string()));
                    }
                }
            }
        } else {
            child
                .wait()
                .map_err(|e| CommandError::SpawnFailed(e.to_string()))?
        };

        let output = match stdout_handle {
            Some(h) => h.join().unwrap_or_default(),
            None => Vec::new(),
        };

        if let Some(sig) = status.signal() {
            return Err(CommandError::Signaled(sig));
        }
        if let Some(code) = status.code()
            && code != 0
        {
            return Err(CommandError::ExitStatus(code));
        }
        Ok(output)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn captures_stdout_and_enforces_timeout_with_pgkill() {
        let runner = ProcessCommandRunner;
        let out = runner
            .run(
                &CommandSpec {
                    argv: vec!["/bin/sh".into(), "-c".into(), "printf 'hello'".into()],
                },
                true,
                Some(Duration::from_secs(2)),
            )
            .unwrap();
        assert_eq!(out, b"hello");

        let err = runner
            .run(
                &CommandSpec {
                    argv: vec!["/bin/sh".into(), "-c".into(), "exit 7".into()],
                },
                false,
                Some(Duration::from_secs(2)),
            )
            .unwrap_err();
        assert_eq!(err, CommandError::ExitStatus(7));

        let timeout_err = runner
            .run(
                &CommandSpec {
                    argv: vec!["/bin/sh".into(), "-c".into(), "sleep 5".into()],
                },
                false,
                Some(Duration::from_millis(50)),
            )
            .unwrap_err();
        assert_eq!(timeout_err, CommandError::Timeout);
    }
}
