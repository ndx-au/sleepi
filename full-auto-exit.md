# Full-Auto Exit Report

- **Repository:** `ndx-au/sleepi` (`main`)
- **Started UTC:** 2026-12-11T10:17:00Z · **Finished UTC:** 2026-12-11T15:00:00Z
- **Start revision:** `2e40fafdfd29d26801afe5b48167b536fb9131a2` · **End revision:** `4fa19ea59f0bfb27a505c47df3ddf6bfdee4d08d`
- **Overall outcome:** `PARTIAL_WITH_BLOCKERS`
- **Phases:** `6` clean · `0` partial · `2` blocked · `0` unplanned

P00–P03 and P05 were already closed at the start revision. Live issues #2–#18 and #27–#31 were still `CLOSED` / `COMPLETED` at reconciliation. This run composed and delivered P06, then the Debian-verifiable part of P07. P04 and the non-Linux P07 slices have no remaining action on this host.

## Phase outcome matrix

| Phase | Milestone | Status | Fix passes used | Slices closed / total | Retained fix ledger | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `P00` | `M0` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Closed before this run. Exit review #5 remains `COMPLETED`. |
| `P01` | `M1` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Closed before this run. Exit review #9 remains `COMPLETED`. |
| `P02` | `M1` | `PHASE_CLEAN` | 0 | 5 / 5 | *(deleted)* | Closed before this run. Exit review #14 remains `COMPLETED`. |
| `P03` | `M1` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Closed before this run. Exit review #18 remains `COMPLETED`. |
| `P04` | `M2` | `BLOCKED` | 0 | 3 / 8 | *(none)* | Fixture slices #19–#21 are closed. #22–#26 stay open for the operator's Frodo deployment, reboot window, unattended phone, and keep/tune/revert decision. |
| `P05` | `M3` | `PHASE_CLEAN` | 0 | 5 / 5 | *(deleted)* | Closed before this run. Exit review #31 remains `COMPLETED`. |
| `P06` | `M4` | `PHASE_CLEAN` | 1 | 7 / 7 | *(deleted)* | Verify pass 1 found F01 (unreadable config traceback). Fix pass 1 closed #33. Verify pass 2 cleared the phase and closed #38. |
| `P07` | `M4` | `BLOCKED` | 0 | 7 / 11 | `phase-fix-P07.md` | Debian slices #39–#45 are closed, including a disposable guest reboot. Verify pass 1 found no code defect. F01–F03 are missing macOS, FreeBSD, and WSL 2 hosts, so #46–#49 stay open. No fix pass was run; those findings are not code changes. |

`ROADMAP.state.json` was reconciled at `2026-12-11T15:00:00Z` from a live fetch of issues #2–#49. Every mapped issue's state, state reason, and update time matched the previous snapshot. The roadmap content hash is unchanged: `5be44a7a37afb4f32dd049fe9cd1f9222f851222043ec726d3413eebe7ac31f0`.

## Unresolvable blockers & deferred items

- **B01** (`External qualification`)
  - **Scope:** `P04` · Slices/Issues: `P04-S04` (#22), `P04-S05` (#23), `P04-S06` (#24), `P04-S07` (#25), `P04-S08` (#26)
  - **Details:** The disposable Immich fixture on Frodo is recorded on #19–#21. What remains is the operator's own deployment and witnessed rollback (#22), a booked physical reboot of all three boot policies (#23), an unattended mobile-client request (#24), the keep/tune/revert decision (#25), and the independent exit review (#26). A later measurement run was stopped after the operator reported host freezes. This host cannot finish those gates.
  - **Work completed around it (initiative):** P06 and the Debian P07 slices do not depend on the Frodo decision. Both proceeded. P06 is `PHASE_CLEAN`. P07's installer, boot identity, sockets, same-boot restart, systemd handoff, support record, and disposable-guest reboot are closed.
  - **Action required to unblock:** Re-establish reliable supervision and a witnessed window before disruptive work. The prior handoff still applies:
    1. Household deployment and rollback on [#22](https://github.com/ndx-au/sleepi/issues/22#issuecomment-7580015353). The candidate wheel and rollback rehearsal cover both ingress routes. Verify the intended instance through the signed-in Android app and the usual browser route, and confirm test-album backup is enabled. With a witness, check production activity signals and rehearse restoring both original routes.
    2. Physical reboot on [#23](https://github.com/ndx-au/sleepi/issues/23#issuecomment-7580016004). Confirm a fresh off-host management connection, exercise the boot policies on Frodo, and restore the selected policy afterwards.
    3. Unattended Android backup on [#24](https://github.com/ndx-au/sleepi/issues/24#issuecomment-7580016623). While Immich is asleep, trigger a background backup from the signed-in app. Correlate the request with the sleeping response, backend state, and unchanged start count, then wake deliberately.
    4. Operator keep, tune, or revert decision on [#25](https://github.com/ndx-au/sleepi/issues/25#issuecomment-7581409073) after the operator sees the measured resources, the wake delay, and the household service.
    5. Independent M2 review on [#26](https://github.com/ndx-au/sleepi/issues/26). Disposable measurements from the earlier run remain at [the published samples](https://github.com/ndx-au/sleepi/tree/cd25275/docs/trials/p04/8709eaf). The repeat resource comparison was stopped after reported interruptions and is still incomplete.

- **B02** (`Environment/Hardware`)
  - **Scope:** `P07` · Slices/Issues: `P07-S08` (#46), `P07-S09` (#47), `P07-S10` (#48), `P07-S11` (#49)
  - **Details:** `phase-fix-P07.md` findings `F01`, `F02`, and `F03`. This machine is Debian (`uname -s` is `Linux`; `/proc/version` has no Microsoft marker). There is no live macOS, FreeBSD, or WSL 2 host. The independent exit review stays open until those three qualifications exist. Debian gates were reproduced by the reviewer, including a KVM guest reboot whose boot id changed. `frodo` was not rebooted.
  - **Work completed around it (initiative):** Boot identity is no longer hard-wired to the Linux proc file (#39). The installer refuses an unsupported platform before writing files (#40). Debian install, operator tools, sockets, locking, same-boot restart, systemd handoff, and the in-repo support record are closed (#41–#45). `docs/platform-support.md` does not claim the missing hosts.
  - **Action required to unblock:** On a live Mac, a live FreeBSD host, and a live WSL 2 distribution, run the installed gates in #46, #47, and #48. Then run `$ndx-verify-phase P07` and close #49 only if those slices pass. Do not reboot `frodo` for this work.

## Retained `phase-fix-Pxx.md` files

- `phase-fix-P07.md` — F01 macOS, F02 FreeBSD, F03 WSL 2. No code findings.

## Recommended resume order

1. Qualify P07 on a live macOS host (#46), a live FreeBSD host (#47), and a live WSL 2 distribution (#48). Re-run `$ndx-verify-phase P07` and close #49 only after those three pass.
2. Resume the Frodo field trial in the order already recorded: deployment and rollback (#22), physical reboot (#23), unattended Android backup (#24), the keep/tune/revert decision (#25), then the independent M2 review (#26). Do not treat the disposable fixture results as a substitute for those gates.
