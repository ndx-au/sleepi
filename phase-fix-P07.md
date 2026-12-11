# Phase Fix Ledger — P07

- **Phase:** `P07` — Qualify Sleepi on Unix-like hosts
- **Pass:** 1
- **Reviewed UTC:** 2026-12-11T14:54:05Z
- **Reviewed revision:** `c876236dedb541ce75aaecc3bf4a640ff82206b1` (`main`, matches `origin/main`)
- **Verdict:** `NEEDS_FIXES`
- **Summary:** 3 open · 0 verified fixed · 0 regressed

No code defect was reproduced on Debian. The three open findings are missing hosts. An implementer on this machine cannot close them. P07 stays `complete: false`. [P07-S11](https://github.com/ndx-au/sleepi/issues/49) stays open.

Working tree at review start was clean. `HEAD` and `origin/main` were `c876236dedb541ce75aaecc3bf4a640ff82206b1`. `git verify-commit HEAD` was a good SSH signature for `NDX Agent <agents@ndx.au>`. `gh api user` was `ndx-agent`. Runtime files after `c71e96f425097e5bc1befbbf1ead0334ebc452b9` are unchanged; later commits only add the support record, the guest-reboot section, progress, and `ROADMAP.state.json`. `sleepi.service` was left `disabled` and `inactive`. `frodo` was not rebooted. Household containers stayed up.

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P07-S01` | `#39` | CLOSED | `31fd2ad` | PASS | Production reader matches `/proc/sys/kernel/random/boot_id`. Fixture and known-bad tests passed at `c876236`. |
| `P07-S02` | `#40` | CLOSED | `c71e96f` | PASS | `NetBSD` and `windows` refused with no files written. Supported tokens stopped before writes. |
| `P07-S03` | `#41` | CLOSED | `c71e96f` | PASS | Clean-home installer, installed check, sleep/wake, SSH TUI, and loopback dashboard reproduced. |
| `P07-S04` | `#42` | CLOSED | `c71e96f` | PASS | Private socket, lock refusal, same-boot restart, interrupted start, unreachable operator clients. |
| `P07-S05` | `#45` | CLOSED | `df66f4e` | PASS | Disposable KVM reboot changed the guest boot id. `awake`, `asleep`, and both `restore` priors followed the new-boot rules. |
| `P07-S06` | `#43` | CLOSED | `c71e96f` | PASS | systemd handoff as uid 999 with the absolute config path, then rollback to disabled. |
| `P07-S07` | `#44` | CLOSED | `68409214` | PASS | `docs/platform-support.md` cites closed-issue evidence and does not claim macOS, FreeBSD, or WSL. |
| `P07-S08` | `#46` | OPEN | — | FAIL | Environment. This host is Debian, not macOS. |
| `P07-S09` | `#47` | OPEN | — | FAIL | Environment. This host is Debian, not FreeBSD. |
| `P07-S10` | `#48` | OPEN | — | FAIL | Environment. `/proc/version` has no Microsoft marker. |
| `P07-S11` | `#49` | OPEN | — | FAIL | Exit review stays open until S08–S10 are verified on those hosts. |

## Open findings

- [ ] **F01** (`Environment`) — **Slice:** `P07-S08` (`#46`) · **Ref:** live macOS host
  - **First seen:** Pass `1` (`c876236dedb541ce75aaecc3bf4a640ff82206b1`) · **Last checked:** Pass `1` (`c876236dedb541ce75aaecc3bf4a640ff82206b1`)
  - **Defect:** No live macOS host is available. `uname -s` is `Linux`. `kern.bootsessionuuid` was not read. This is not a product defect in the Debian tree.
  - **Reproduce:** `uname -s` on this coordinator. There is no Darwin host to install onto.
  - **Expected vs observed:** Expected a live macOS install, socket, lock, same-boot, and launchd handoff. Observed Debian only.
  - **Required to close:** On a live Mac, run the installed gates in [#46](https://github.com/ndx-au/sleepi/issues/46) and record `uname`, Python, and `sysctl kern.bootsessionuuid`.

- [ ] **F02** (`Environment`) — **Slice:** `P07-S09` (`#47`) · **Ref:** live FreeBSD host
  - **First seen:** Pass `1` (`c876236dedb541ce75aaecc3bf4a640ff82206b1`) · **Last checked:** Pass `1` (`c876236dedb541ce75aaecc3bf4a640ff82206b1`)
  - **Defect:** No live FreeBSD host is available. `kern.boottime` was not read on a FreeBSD kernel. This is not a product defect in the Debian tree.
  - **Reproduce:** `uname -s` on this coordinator. There is no FreeBSD host to install onto.
  - **Expected vs observed:** Expected a live FreeBSD install and service-manager handoff. Observed Debian only.
  - **Required to close:** On a live FreeBSD host, run the gates in [#47](https://github.com/ndx-au/sleepi/issues/47).

- [ ] **F03** (`Environment`) — **Slice:** `P07-S10` (`#48`) · **Ref:** live WSL 2 distro
  - **First seen:** Pass `1` (`c876236dedb541ce75aaecc3bf4a640ff82206b1`) · **Last checked:** Pass `1` (`c876236dedb541ce75aaecc3bf4a640ff82206b1`)
  - **Defect:** This is not WSL 2. `/proc/version` does not contain `microsoft`. A Debian kernel boot id is not a WSL restart boundary. This is not a product defect in the Debian tree.
  - **Reproduce:** `grep -i microsoft /proc/version` prints nothing on `frodo`.
  - **Expected vs observed:** Expected a Windows host plus a WSL 2 distro whose `/proc/version` contains the Microsoft marker, and a restart that changes that distro's boot id. Observed Debian on hardware.
  - **Required to close:** Inside a live WSL 2 distro, run the gates in [#48](https://github.com/ndx-au/sleepi/issues/48).

## Verified fixed (awaiting full phase clearance)

None. This is pass 1.

## Exit gate & known-bad control log (Pass `1`)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Boot identity | `tests.test_boot_id` passed. `read_boot_id()` equals `9e17f730-da35-4db8-951a-e25ab47d40ca` from `/proc/sys/kernel/random/boot_id`. | `test_known_bad_policy_on_unchanged_identity_is_rejected` and `test_known_bad_minted_uuid_is_rejected` | Expected `AssertionError` containing `unchanged` or `minted a UUID`. Observed those failures. | PASS |
| Installer refusal | `SLEEPI_PLATFORM=NetBSD` and `windows` exited 1 with `sleepi: platform '<token>' is not supported; the install did not proceed`. Home listing stayed empty. Linux, macOS, FreeBSD, and WSL stopped before writes. | A refusal listing that gains `.local/bin` | Expected `AssertionError` `new installer path after refusal`. Observed that error. The real refusal listing stayed empty. | PASS |
| Debian install and operators | Clean `HOME=/tmp/sleepi-clean-home` install exited 0. Missing `PATH` printed the absolute launcher and the export hint; `command -v sleepi` exited 1; absolute `--help` printed `usage: sleepi`. With `PATH`, rerun preserved files and printed `command -v`. Installed daemon on `sleepi-p07`: passive GET 503 left `start.count` unchanged; wake reached `sleepi-test-upstream` and later slept (`stop.count` increased). `--check` from `/tmp/sleepi-p07-work` reported `"id": "test"`. SSH `sleepi tui` with `XDG_RUNTIME_DIR=/home/sleepi-p07/runtime` showed `test` asleep; refresh left the state sha256 `e30f151d…` and the counts unchanged. Dashboard on `127.0.0.1:18765` showed `test` asleep; `18765` was not listening before the dashboard was started. Python `3.13.5`. `uname` is `Linux frodo 6.12.121+deb13-amd64`. | Transcript line `command -v sleepi: /tmp/sleepi-clean-home/.local/bin/sleepi` while `command -v` failed | Expected rejection of a transcript that reports the command as found. Observed `rejected: transcript reports the command as found when command -v sleepi fails`. | PASS |
| Sockets, lock, same-boot | Socket directory `/home/sleepi-p07/runtime/sleepi-1003` mode `700`. Steady ready `--check` was `observation_source` `live`, poll 2, id `test`. Second `StateStore.open` raised `state directory already in use` and the record digest did not change. Process restart kept boot id `9e17f730-da35-4db8-951a-e25ab47d40ca`, logged `same_boot` / `adopt_ready`, and did not change `start.count`. Interrupted `starting` record recovered as `interrupted_start` / `adopt_asleep` with `start.count` still 6. Filesystem of `/` is ext4 on `/dev/mapper/frodo--vg-root`. | Operator row `state=unreachable`, `can_wake=true`, `idle_seconds=0` | Expected `numeric idle or enabled wake while the socket is absent`. Observed that `AssertionError`. Live dashboard and TUI with no daemon reported `daemon unreachable`, `can_wake` false, and remaining null. | PASS |
| Guest reboot | KVM guest `p07-s05` boot id changed from `5599b912-517f-4473-b84d-54a4058c7b6c` to `62908bbc-6933-42a7-9998-c62490997cb6`. Production reader matched the new id. `awake` and `restore-ready` logged `new_boot` / `start` (HTTP 200 `up-18811` and `up-18813`, `start.count` 3→4). `asleep` and `restore-asleep` logged `new_boot` / `adopt_asleep` (HTTP 503, `start.count` stayed 0). `frodo` stayed on `9e17f730-da35-4db8-951a-e25ab47d40ca`. Guest qemu was powered off. | `decide_restart` with the pre-reboot UUID and `observed=absent` | Expected `same_boot` and no `start` or `stop`, including for `awake`. Observed `same_boot` / `adopt_asleep` for all four services and `KNOWN_BAD_REJECTED`. A write-up that calls a unit-test UUID swap a host restart was rejected. | PASS |
| systemd handoff | `systemctl enable --now` ran `User=sleepi` uid 999, `--config /etc/sleepi/config.json`, `--state-dir /home/sleepi-p07/.sleepi/config.json.state`. Journal: `same_boot` / `adopt_asleep` for `test`. `sleepi` could read the config and execute `start.sh`, and could not write them. `sleepi-system --check` reported id `test`. Counts stayed 6 and 7. Record sha256 stayed `e30f151d…`. `disable --now` left the unit inactive and disabled, the wants symlink gone, and the previous `userhttp` unit restored. Direct `start.sh` returned `sleepi-test-upstream` while the unit stayed inactive. | Unit text with the user config path, a relative config path, or `User=sleepi-p07` | Expected the checker to reject those commands and accept the live unit. Observed `KNOWN_BAD_UNIT_REJECTED` and `SYSTEM_CHECK_OK`. | PASS |
| Support record | `docs/platform-support.md` Debian row cites issues 41 and 42, ext4, the boot id, the systemd trial, and the guest reboot section. macOS, FreeBSD, and WSL 2 are named not live-qualified. | Draft row `\| macOS 15 \| CPython 3.13.5 \| qualified on Apple hardware \|` | Expected rejection of a support claim with no issue URL. Observed `support claim has no tested revision on a cited issue`. The Debian evidence line was accepted. | PASS |
| Lint and unit tests | `uvx ruff check src tests` passed. `tests.test_boot_id` and `tests.test_platform_install` passed. Full `unittest discover`: 131 tests, 5 skipped. Five short-watch failures (`minute_55` poll count, peer timeout, veto timeout, live-check poll count, probe request count) passed when rerun alone. | `ruff format --check` wants to wrap `status.py`, `tui.py`, `test_config_root.py`, and `test_tui.py` | Those four files are unchanged since before P07 (`1309afc`). Not a P07 defect. | PASS |
| Foreign hosts | Not run. | Not run. | F01, F02, F03. | FAIL |
