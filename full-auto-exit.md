# Full-Auto Exit Report

- **Repository:** `ndx-au/sleepi` (`main`)
- **Started UTC:** `2026-12-15T06:46:26Z` · **Finished UTC:** `2026-12-15T07:06:27Z`
- **Start revision:** `d0aa7e1c45a2315926b587abe1605bb5ca36f3c2` · **End revision (before this report):** `d4180ee6b355703b4849b6315b2261c393771dc8`
- **Overall outcome:** `PARTIAL_WITH_BLOCKERS`
- **Phases:** `13` clean · `3` partial · `3` blocked · `0` unplanned

## Phase outcome matrix

Counts reflect the complete live GitHub issue fetch at `2026-12-15T07:06:27Z`. Prior `P00`–`P16` closures retain their recorded evidence.

| Phase | Milestone | Status | Fix passes used | Slices closed / total | Retained fix ledger | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `P00` | `M0` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Preview review [#5](https://github.com/ndx-au/sleepi/issues/5) |
| `P01` | `M1` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Proxy review [#9](https://github.com/ndx-au/sleepi/issues/9) |
| `P02` | `M1` | `PHASE_CLEAN` | 0 | 5 / 5 | *(deleted)* | Idle policy review [#14](https://github.com/ndx-au/sleepi/issues/14) |
| `P03` | `M1` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Recovery review [#18](https://github.com/ndx-au/sleepi/issues/18) |
| `P04` | `M2` | `BLOCKED` | 0 | 3 / 8 | — | `B01` · Frodo Immich live deployment & reboot window |
| `P05` | `M3` | `PHASE_CLEAN` | 0 | 5 / 5 | *(deleted)* | Operator review [#31](https://github.com/ndx-au/sleepi/issues/31) |
| `P06` | `M4` | `PHASE_CLEAN` | 0 | 7 / 7 | *(deleted)* | Setup review [#38](https://github.com/ndx-au/sleepi/issues/38) |
| `P07` | `M4` | `BLOCKED` | 0 | 7 / 11 | [phase-fix-P07.md](phase-fix-P07.md) | `B02` · Live macOS, FreeBSD, WSL 2 hosts |
| `P08` | `M5` | `PHASE_CLEAN` | 1 | 4 / 4 | *(deleted)* | Queued converter review [#53](https://github.com/ndx-au/sleepi/issues/53) |
| `P09` | `M5` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Compose group review [#57](https://github.com/ndx-au/sleepi/issues/57) |
| `P10` | `M5` | `BLOCKED` | 1 | 1 / 3 | [phase-fix-P10.md](phase-fix-P10.md) | `B03` · Operator developer-service approval & trial |
| `P11` | `M6` | `PHASE_CLEAN` | 1 | 5 / 5 | *(deleted)* | Resource Cop admission review [#65](https://github.com/ndx-au/sleepi/issues/65) |
| `P12` | `M7` | `PHASE_CLEAN` | 1 | 5 / 5 | *(deleted)* | First-run & init Pass 2 review [#75](https://github.com/ndx-au/sleepi/issues/75) |
| `P13` | `M7` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Passive status & cancellation review [#73](https://github.com/ndx-au/sleepi/issues/73) |
| `P14` | `M7` | `PHASE_CLEAN` | 0 | 4 / 4 | *(deleted)* | Opt-in mesh aggregate summary review [#79](https://github.com/ndx-au/sleepi/issues/79) |
| `P15` | `M7` | `PARTIAL` | 0 | 5 / 7 | [phase-fix-P15.md](phase-fix-P15.md) | `B04` · Harness `S01`–`S05` verified (`#81`–`#85`); `S06`–`S07` (`#86`–`#87`) await field trials & operator decision |
| `P16` | `M7` | `PARTIAL` | 0 | 5 / 8 | [phase-fix-P16.md](phase-fix-P16.md) | `B05` · Setup, CLI, upgrade, recovery & gap ledger `S01`–`S05` verified (`#89`–`#93`); `S06`–`S08` (`#94`–`#96`) await platform & operator trials |
| `P17` | `M8` | `PHASE_CLEAN` | 0 | 3 / 3 | *(deleted)* | Constrained-link telemetry isolation Pass 1 review [#99](https://github.com/ndx-au/sleepi/issues/99); pinned `ndu` `1a5dc00` |
| `P18` | `M8` | `PARTIAL` | 0 | 2 / 5 | [phase-fix-P18.md](phase-fix-P18.md) | `B06` · Repeatable portable rehearsal & sanitized Linux baseline `S01`–`S02` verified (`#100`–`#101`); `S03`–`S05` (`#102`–`#104`) await live macOS/approved hosts & Rust decision |

## Unresolvable blockers & deferred items

- **B01 (`External qualification`):** `P04` · Slices/Issues: `P04-S04`–`P04-S08` ([#22](https://github.com/ndx-au/sleepi/issues/22)–[#26](https://github.com/ndx-au/sleepi/issues/26)).
  - **Details:** Live Frodo deployment, booked physical reboot window for all three Immich boot policies, unattended mobile-client check, and operator keep/tune/revert decision require operator host access.
  - **Work completed around it (initiative):** `P05`–`P06`, `P08`–`P09`, `P11`–`P14`, `P17`, and local slices of `P15`, `P16`, `P18` are complete and independently verified.
  - **Action required to unblock:** Schedule operator Frodo window, verify direct-access rollback, run `#22`–`#25`, and run independent `P04-S08` (`#26`) review.

- **B02 (`Environment/Hardware`):** `P07` · Slices/Issues: `P07-S08`–`P07-S11` ([#46](https://github.com/ndx-au/sleepi/issues/46)–[#49](https://github.com/ndx-au/sleepi/issues/49)).
  - **Details:** Live macOS, FreeBSD, and WSL 2 hosts are unavailable in this Linux build environment (`phase-fix-P07.md` `F01`–`F03`).
  - **Work completed around it (initiative):** Linux/Debian slices (`P07-S01`–`S07`), `P12`–`P14`, `P16-S01`–`S05`, `P17`, and `P18-S01`–`S02` are complete.
  - **Action required to unblock:** Run user installer, bundled test service, system-scope handoff, and restart boundaries on live macOS (`#46`), FreeBSD (`#47`), and WSL 2 (`#48`), then clear `#49`.

- **B03 (`External qualification`):** `P10` · Slices/Issues: `P10-S02`–`P10-S03` ([#59](https://github.com/ndx-au/sleepi/issues/59)–[#60](https://github.com/ndx-au/sleepi/issues/60), [#66](https://github.com/ndx-au/sleepi/issues/66)).
  - **Details:** Requires operator service selection, threshold/rollback agreement, and live matched trial (`phase-fix-P10.md` `F02`–`F03`).
  - **Work completed around it (initiative):** `P10-S01` (`#58`), `P15-S01`–`S05`, and `P18-S01`–`S02` are complete.
  - **Action required to unblock:** Complete `#66` checklist, run approved service trial (`#59`), and record independent `keep/tune/revert` review (`#60`).

- **B04 (`Upstream/Dependency` & `External qualification`):** `P15` · Slices/Issues: `P15-S06`–`P15-S07` ([#86](https://github.com/ndx-au/sleepi/issues/86)–[#87](https://github.com/ndx-au/sleepi/issues/87)).
  - **Details:** Zero local defects in `P15-S01`–`P15-S05` (`#81`–`#85`, all closed). `P15-S06` (`#86`) requires `#25` (`P04-S07`), `#60` (`P10-S03`), `P18` portable evidence (`#102`/`#103`), and operator review to decide Python continuation vs bounded Rust prototype.
  - **Work completed around it (initiative):** Built and verified `tests/p15_baseline.py` (`p15-baseline-v1`), `tests/p18_evidence.py`, and `tests/p18_rehearsal.py`.
  - **Action required to unblock:** Resolve `B01` (`#25`), `B03` (`#60`), and `B06` (`#102`–`#103`), record operator Python-vs-Rust decision (`#86`), and run final `ndx-verify-phase P15` (`#87`).

- **B05 (`External qualification` & `Environment/Hardware`):** `P16` · Slices/Issues: `P16-S06`–`P16-S08` ([#94](https://github.com/ndx-au/sleepi/issues/94)–[#96](https://github.com/ndx-au/sleepi/issues/96)).
  - **Details:** Zero local defects in `P16-S01`–`P16-S05` (`#89`–`#93`, all closed). `P16-S06` (`#94`) awaits `B02` (`#46`–`#48`), and `P16-S07` (`#95`) awaits `B01` (`#22`–`#26`) and `B03` (`#59`–`#60`). Neon owns the GitHub wiki body; `tests/test_init_cli.py:24` retains a pre-publication `/home/bilbo/code/ndu/...` fallback path noted in `docs/public-beta-gap-ledger.md`.
  - **Work completed around it (initiative):** Completed all local public-beta reconciliation, upgrade/rollback rehearsals, direct-access recovery, and gap publication.
  - **Action required to unblock:** Resolve `B01`–`B03`, coordinate Neon wiki verification, clean up the lab path in `tests/test_init_cli.py`, and run final `ndx-verify-phase P16` (`#96`).

- **B06 (`Environment/Hardware` & `External qualification`):** `P18` · Slices/Issues: `P18-S03`–`P18-S05` ([#102](https://github.com/ndx-au/sleepi/issues/102)–[#104](https://github.com/ndx-au/sleepi/issues/104)).
  - **Details:** Zero local defects in `P18-S01`–`P18-S02` (`#100`–`#101`, closed with `scripts/p18-rehearsal.sh`, `tests/p18_rehearsal.py`, `tests/p18_evidence.py`, and `docs/trials/host-retirement-protocol.md` passing 24/24 tests and all known-bad controls). `P18-S03` (`#102`) requires live macOS and approved-host execution; `P18-S04` (`#103`) requires live trials to feed into `#86`–`#87` while retaining `#94`–`#96`; `P18-S05` (`#104`) is the final exit review.
  - **Work completed around it (initiative):** Delivered the full repeatable rehearsal harness, simulated sleep/resume/network/interrupted-shutdown verification, sanitized evidence schema comparing against `P15` Linux baselines, and host-retirement protocol.
  - **Action required to unblock:** Execute `./scripts/p18-rehearsal.sh --mode live-macos` and approved-host runs (`#102`), feed sanitized results into `#86`–`#87` (`#103`), and run final `ndx-verify-phase P18` (`#104`).

## Retained `phase-fix-Pxx.md` files

- [phase-fix-P07.md](phase-fix-P07.md) (`F01`–`F03`: live macOS, FreeBSD, WSL 2 hosts)
- [phase-fix-P10.md](phase-fix-P10.md) (`F02`–`F03`: approved developer service trial & decision)
- [phase-fix-P15.md](phase-fix-P15.md) (`B01`–`B02`: `P15-S06` `#86` & `P15-S07` `#87` external field-trial/operator decision)
- [phase-fix-P16.md](phase-fix-P16.md) (`B01`–`B03`: `P16-S06` `#94`, `P16-S07` `#95`, `P16-S08` `#96` platform & operator trials)
- [phase-fix-P18.md](phase-fix-P18.md) (`B01`–`B03`: `P18-S03` `#102`, `P18-S04` `#103`, `P18-S05` `#104` live macOS/approved-host trials & Rust decision)

## Recommended resume order

1. **Operator Frodo & Developer-Service Trials (`B01`, `B03`):** Execute `#22`–`#26` (`P04`) and `#59`–`#60`/`#66` (`P10`) to collect live field-trial evidence.
2. **Platform Qualification & Portable Rehearsal (`B02`, `B06`):** Execute `#46`–`#49` (`P07`) and `./scripts/p18-rehearsal.sh --mode live-macos` (`#102`, `P18`) on live macOS, FreeBSD, and WSL 2 hosts.
3. **Python-vs-Rust Decision (`B04`, `B06`):** Feed `#102` + field evidence into `#103` (`P18-S04`) and `#86` (`P15-S06`), record the operator decision, and clear `#87` (`P15-S07`) and `#104` (`P18-S05`).
4. **Public Beta Gate (`B05`):** Fold `#46`–`#48`, `#22`–`#26`, `#59`–`#60`, and Neon's wiki check into `#94`–`#95`, remove the `/home/bilbo/code/ndu/...` fallback in `tests/test_init_cli.py`, and run `ndx-verify-phase P16` (`#96`).
