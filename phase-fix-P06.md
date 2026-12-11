# Phase Fix Ledger — P06

- **Phase:** `P06` — Set up services with a local agent
- **Pass:** 1
- **Reviewed UTC:** 2026-12-11T12:54:34Z
- **Reviewed revision:** `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` (`main`)
- **Verdict:** `NEEDS_FIXES`
- **Summary:** 1 open · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P06-S01` | `#32` | CLOSED / COMPLETED | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | PASS | Closure comment cites ancestor `ac87b9c`. Installer PATH reporting and preservation were re-run from the installed launcher at the reviewed revision. |
| `P06-S02` | `#33` | OPEN / REOPENED | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | FAIL | F01. Selection is correct when the caller can stat the file. An unreadable selected path tracebacks. |
| `P06-S03` | `#34` | CLOSED / COMPLETED | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | PASS | Bundled loopback `test` re-run from a fresh install at the reviewed revision. |
| `P06-S04` | `#35` | CLOSED / COMPLETED | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | PASS | Disposable user-systemd and Compose helpers, account, and system-file permissions re-checked. Household containers stayed up. |
| `P06-S05` | `#36` | CLOSED / COMPLETED | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | PASS | Busy, idle, and failed-probe checks left counts unchanged. Each stop left its peer serving. |
| `P06-S06` | `#37` | CLOSED / COMPLETED | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | PASS | Disposable `revhttp` handoff kept the saved record, rollback restored direct access, and legacy `sleepi.json` kept its state directory. |
| `P06-S07` | `#38` | OPEN | `e01d0ecb1d73b877cf54abc8d2a86d43019e6402` | FAIL | Independent exit review. Left open because F01 remains. |

## Open findings

- [ ] **F01** (`Major`) — **Slice:** `P06-S02` (`#33`) · **Ref:** `src/sleepi/cli.py:53`
  - **First seen:** Pass `1` (`e01d0ecb1d73b877cf54abc8d2a86d43019e6402`) · **Last checked:** Pass `1` (`e01d0ecb1d73b877cf54abc8d2a86d43019e6402`)
  - **Defect:** On the installed CPython 3.13.5, `Path.is_file()` raises `PermissionError` when the selected config cannot be stat'd. `main` does not catch it, so the process prints a traceback and never prints `sleepi: config error:`.
  - **Reproduce:** As an account that is not in group `sleepi`, run `/usr/local/bin/sleepi-system --check`. `/etc/sleepi/config.json` is mode 0640 root:sleepi. The same traceback occurs for `sudo -u sleepi-s03 /usr/local/bin/sleepi-system --check`.
  - **Expected vs observed:** Expected a `sleepi: config error:` line naming `/etc/sleepi/config.json`, a non-zero exit, and no traceback. Do not describe the file as missing. Observed exit 1 and a traceback ending `PermissionError: [Errno 13] Permission denied: '/etc/sleepi/config.json'`. `sudo -u sleepi /usr/local/bin/sleepi-system --check` exits 0 and reports id `userhttp`. A missing file the caller can search still prints `configuration file not found:` with the full path.
  - **Required to close:** Handle `OSError` on that existence check, print a config diagnostic with the full path, and exit non-zero without a traceback. Re-run the unreadable path as an account outside group `sleepi`, the readable path as `sleepi`, and the existing missing-file diagnostic through the installed command.

## Verified fixed (awaiting full phase clearance)

None.

## Exit gate & known-bad control log (Pass `1`)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Installer PATH and preservation | Fresh install without `PATH` printed the absolute launcher, `command -v sleepi` was not found, and the notes named the user layout. With `PATH` set, `command -v` found the launcher. A rerun preserved the sha256 of edited `AGENTS.md`, `config.json`, and `start.sh`. | Scratch installer with the preserve branches removed, pointed at this repo. | Expected the edited files to be overwritten so the hash check fails. Observed the notes, config, and `start.sh` replaced and the user-edit marker gone. | PASS |
| Bundled loopback `test` | Daemon from an unrelated directory. Passive GETs left `start.count` absent. Wake reached `sleepi-test-upstream` with one start and one stop, then the sleeping page returned. `--check` did not change counts or the state digest. | Covered by the idle-probe control below. | — | PASS |
| Config root | Unmarked user launch, explicit `--config`, `sleepi-system` as `sleepi`, and a later `--config` each selected the intended file. A missing user default and a missing system default named the full path and exited 1 before a probe. Legacy relative `./idle.sh` still resolves from the working directory; an absolute argv kept the same state directory. | Check that expected the user scope while the invocation loaded `./sleepi.json`. | Expected the assertion to see the legacy id and fail. Observed id `legacy-cwd`. | PASS |
| Unreadable selected config | `sudo -u sleepi sleepi-system --check` reports `userhttp`. | `sleepi-system --check` as `terence` and as `sleepi-s03`. | Expected a config diagnostic. Observed an uncaught `PermissionError` traceback at `src/sleepi/cli.py:53`. | FAIL |
| Check, sleep, and wake isolation | Disposable user-systemd and Compose services. Busy check deferred with idle 0 ("Service is active now."). Quiet check was idle. Failed probe exited non-zero with `idle_seconds` null and was not treated as idle. Checks did not change lifecycle counts. Each subject stopped once while the peer stayed up with unchanged counts. | Helper whose `start.sh` started `sleepi-revwrong.service`. Idle probe that printed `{"idle_seconds": 999}` immediately after a request. | Expected the intended-target check to fail, and the lying probe not to be reported as active-now. Observed the wrong unit fail the target check. The lying probe returned idle 999 and decision `conditional`, not "Service is active now." | PASS |
| User-to-system handoff | Disposable `revhttp` moved to `/etc/sleepi`. System unit logged `adopt_ready`, saved-record sha256 unchanged, `sleepi` could read the config and execute helpers, and could not append to the config. Rollback left `sleepi.service` inactive and disabled and closed port 18930. Direct `start.sh` as `sleepi` returned `sleepi-review-systemd` while the unit stayed inactive. `sleepi` can read and execute the pre-existing system helpers and cannot write them. State directory is outside `/etc/sleepi`. | Copied user `start.sh` (`systemctl --user`) executed as `sleepi`. | Expected a non-zero exit that does not replace the operator unit. Observed exit 1, `Failed to connect to user scope bus via local transport`, and the operator unit still active. | PASS |
| Formatter and unit tests | `uvx ruff check src tests` passed. | Full `uv run python -m unittest discover -s tests -t .` under host load. | 115 tests, 218.190s: 1 failure (`test_same_url_wake_and_sleep_after_activity_at_minute_55` saw 6 polls instead of 5) and 3 `TimeoutError`s. The same four tests passed together in 26.295s on a quiet rerun. Treated as host-load flake, not a product defect. | PASS |
