# Full-Auto Exit Report

## Shipping update

The owner approved the Rust cutover for alpha.4. Sleepi integrated the
independently verified candidate from PR #127 and published four native
executables from signed source revision `ba0c558`. The release workflow
passed strict Rust checks, all 20 tests and installed daemon startup
on Linux and macOS for both architectures. It also verified that a
failed upgrade restores the original launcher.

Python remains the frozen reference and rollback runtime. The native
alpha decision leaves physical field, public-beta and migration
qualification open. The phase counts below reflect the earlier
independent review.

[Native alpha release](https://github.com/ndx-au/sleepi/releases/tag/v0.1.0-alpha.4) ·
[Release checks](https://github.com/ndx-au/sleepi/actions/runs/49696446624) ·
[Migration guide](docs/native-alpha-migration.md)

- **Repository** · `ndx-au/sleepi` ([draft PR #127](https://github.com/ndx-au/sleepi/pull/127))
- **Evidence reviewed UTC** · `2026-12-16T00:40:23Z`
- **Candidate at start of review** · `bfc585afb75cadb81a5172a2ce582c66a7116b52`
- **Overall outcome** · `PARTIAL_WITH_BLOCKERS`
- **Phases** · 18 clean · 4 partial · 3 blocked · 0 unplanned

## Phase outcome matrix

Counts reflect the complete live fetch for the P24 independent review. Fix passes for earlier phases retain the counts from the previous run.

| Phase | Milestone | Status | Fix passes used | Verified closed / total | Retained fix ledger | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `P00` | `M0` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Preview review [#5](https://github.com/ndx-au/sleepi/issues/5) |
| `P01` | `M1` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Proxy review [#9](https://github.com/ndx-au/sleepi/issues/9) |
| `P02` | `M1` | `PHASE_CLEAN` | 0 | 5 / 5 | — | Idle policy review [#14](https://github.com/ndx-au/sleepi/issues/14) |
| `P03` | `M1` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Recovery review [#18](https://github.com/ndx-au/sleepi/issues/18) |
| `P04` | `M2` | `BLOCKED` | 0 | 3 / 8 | — | B01 |
| `P05` | `M3` | `PHASE_CLEAN` | 0 | 5 / 5 | — | Operator review [#31](https://github.com/ndx-au/sleepi/issues/31) |
| `P06` | `M4` | `PHASE_CLEAN` | 0 | 7 / 7 | — | Setup review [#38](https://github.com/ndx-au/sleepi/issues/38) |
| `P07` | `M4` | `BLOCKED` | 0 | 7 / 11 | [phase-fix-P07.md](phase-fix-P07.md) | B02 |
| `P08` | `M5` | `PHASE_CLEAN` | 1 | 4 / 4 | — | Queued converter review [#53](https://github.com/ndx-au/sleepi/issues/53) |
| `P09` | `M5` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Compose group review [#57](https://github.com/ndx-au/sleepi/issues/57) |
| `P10` | `M5` | `BLOCKED` | 1 | 1 / 3 | [phase-fix-P10.md](phase-fix-P10.md) | B03 |
| `P11` | `M6` | `PHASE_CLEAN` | 1 | 5 / 5 | — | Resource Cop admission review [#65](https://github.com/ndx-au/sleepi/issues/65) |
| `P12` | `M7` | `PHASE_CLEAN` | 1 | 5 / 5 | — | First-run & init Pass 2 review [#75](https://github.com/ndx-au/sleepi/issues/75) |
| `P13` | `M7` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Passive status & cancellation review [#73](https://github.com/ndx-au/sleepi/issues/73) |
| `P14` | `M7` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Opt-in mesh aggregate summary review [#79](https://github.com/ndx-au/sleepi/issues/79) |
| `P15` | `M7` | `PARTIAL` | 0 | 5 / 7 | [phase-fix-P15.md](phase-fix-P15.md) | B04 |
| `P16` | `M7` | `PARTIAL` | 0 | 5 / 8 | [phase-fix-P16.md](phase-fix-P16.md) | B05 |
| `P17` | `M8` | `PHASE_CLEAN` | 0 | 3 / 3 | — | Constrained-link telemetry isolation Pass 1 review [#99](https://github.com/ndx-au/sleepi/issues/99); pinned `ndu` `1a5dc00` |
| `P18` | `M8` | `PARTIAL` | 1 | 2 / 5 | [phase-fix-P18.md](phase-fix-P18.md) | B06 |
| `P19` | `M9` | `PHASE_CLEAN` | 0 | 3 / 3 | — | Independent review [#107](https://github.com/ndx-au/sleepi/issues/107) |
| `P20` | `M9` | `PHASE_CLEAN` | 0 | 5 / 5 | — | Independent review [#112](https://github.com/ndx-au/sleepi/issues/112) |
| `P21` | `M9` | `PHASE_CLEAN` | 0 | 4 / 4 | — | Independent review [#116](https://github.com/ndx-au/sleepi/issues/116) |
| `P22` | `M9` | `PARTIAL` | 2 (cap) | 0 / 4 | [phase-fix-P22.md](phase-fix-P22.md) | B07–B08 · Three review passes. F01–F04 verified fixed, F05–F06 open. All four installed Linux harnesses passed at [`03736c1`](https://github.com/ndx-au/sleepi/pull/122). |
| `P23` | `M9` | `PHASE_CLEAN` | 0 | 3 / 3 | — | Native cancellation, matched comparison and rollback independently passed at `f15243b` ([#126](https://github.com/ndx-au/sleepi/issues/126#issuecomment-7751873691)). |
| `P24` | `M9` | `PHASE_CLEAN` | 0 | 3 / 3 | — | Installed native provider parity, passive cost, cancellation and rollback passed independent review ([#130](https://github.com/ndx-au/sleepi/issues/130#issuecomment-7754842012)). |

## Unresolvable blockers and deferred items

- **B01 · P04 operator trial.** Reserve an authorized Frodo window, verify direct Immich access and rollback, exercise boot policies across a real reboot and capture an unattended Android-client request before the operator records a keep, tune or revert decision. The previous independent resource rerun stopped after reported host freezes. Obtain separate operator approval before retrying it. [Deployment and recovery #22](https://github.com/ndx-au/sleepi/issues/22) · [Reboot #23](https://github.com/ndx-au/sleepi/issues/23) · [Mobile #24](https://github.com/ndx-au/sleepi/issues/24) · [Decision #25](https://github.com/ndx-au/sleepi/issues/25) · [Independent review #26](https://github.com/ndx-au/sleepi/issues/26)
- **B02 · P07 platform access.** Run clean-account installs, system supervisors, and real restart checks on approved macOS, FreeBSD and WSL 2 machines. Debian evidence covers its own platform. Submit those results for independent P07 review. [macOS #46](https://github.com/ndx-au/sleepi/issues/46) · [FreeBSD #47](https://github.com/ndx-au/sleepi/issues/47) · [WSL 2 #48](https://github.com/ndx-au/sleepi/issues/48) · [Independent review #49](https://github.com/ndx-au/sleepi/issues/49)
- **B03 · P10 developer-service trial.** The operator needs to nominate a noncritical service and agree on limits, routing and rollback. Run the approved trial during real build overlap, rehearse rollback and obtain independent review. [Checklist #66](https://github.com/ndx-au/sleepi/issues/66) · [Trial #59](https://github.com/ndx-au/sleepi/issues/59) · [Independent review #60](https://github.com/ndx-au/sleepi/issues/60)
- **B04 · P15 cutover evidence.** ADR 0015 authorized Rust implementation. P15 qualification remains open for the P04 and P10 trials, P18 evidence, measured comparison and independent verification. The issue bodies and roadmap now agree that P18 files its evidence before P15 closes. [Decision #86](https://github.com/ndx-au/sleepi/issues/86) · [Independent review #87](https://github.com/ndx-au/sleepi/issues/87)
- **B05 · P16 beta qualification.** Add the P07 platform results and P04/P10 operator evidence, verify the Neon-owned wiki as applicable, then rerun the independent beta review. The portable init fixture cleanup passed independent review and is on main. [Cleanup #121](https://github.com/ndx-au/sleepi/pull/121) · [Platform #94](https://github.com/ndx-au/sleepi/issues/94) · [Trials #95](https://github.com/ndx-au/sleepi/issues/95) · [Independent review #96](https://github.com/ndx-au/sleepi/issues/96)
- **B06 · P18 live lifecycle evidence.** Complete the macOS and approved-host lifecycle and cleanup measurements. File sanitized results on #86 and #87, then run the P18 independent review. The Linux fixtures retain their simulation classification. [Live rehearsal #102](https://github.com/ndx-au/sleepi/issues/102) · [Evidence handoff #103](https://github.com/ndx-au/sleepi/issues/103) · [Independent review #104](https://github.com/ndx-au/sleepi/issues/104)
- **B07 · P22 candidate supersession, two fix passes used.** The reviewed PR #122 revision still has F05 and F06. The newer P23 candidate independently passed cancellation during retries and an in-flight grant, published CPU counts, all five Linux suites and exact launcher/state restoration. Link that evidence to #117 and #118 after candidate integration and compare the merged revision against the P22 criteria before closing either gate. Retain the P22 ledger and its historical review limit. [Comparison #117](https://github.com/ndx-au/sleepi/issues/117) · [Rollback #118](https://github.com/ndx-au/sleepi/issues/118) · [P23 evidence](docs/p23-linux-evidence.md)
- **B08 · P22 release prerequisites.** Obtain approved macOS, FreeBSD and WSL 2 results, complete the earlier trial gates, coordinate the native alpha and frozen reference with NDU. The owner approved the native alpha cutover. Workspace import follows qualification and clean-source handoff. [Release prerequisites #119](https://github.com/ndx-au/sleepi/issues/119) · [Independent review #120](https://github.com/ndx-au/sleepi/issues/120)
- **B09 · Provider pin and package qualification.** P24 passed installed Linux and matched cost verification. Ops Man [#84](https://github.com/ndx-au/ops-man/issues/84) remains separately open for exact packaged replacement acceptance, and rotating the production provider pin requires the owning release decision. [Independent P24 evidence](https://github.com/ndx-au/sleepi/issues/130#issuecomment-7754842012) · [Release gate #119](https://github.com/ndx-au/sleepi/issues/119)

## Retained phase fix ledgers

- [P07](phase-fix-P07.md) · Approved non-Linux hosts and restart evidence
- [P10](phase-fix-P10.md) · Developer-service field trial
- [P15](phase-fix-P15.md) · Cutover evidence and review
- [P16](phase-fix-P16.md) · Platform and operator beta qualification
- [P18](phase-fix-P18.md) · Live lifecycle evidence and review
- [P22](phase-fix-P22.md) · Native admission cancellation and external qualification

## Recommended resume order

1. Reconcile the installed Linux evidence from integrated PR #127 against #117 and #118. Keep PR #122 and its ledger as historical evidence.
2. Complete Ops Man's separately scoped packaged replacement acceptance and review. Rotate the shipping provider pin after the release gates clear.
3. Arrange the Frodo and developer-service windows and approved macOS, FreeBSD and WSL 2 hosts. File the field and portability results on the owning issues before independent verification.
4. Coordinate Rust packaging with NDU. Complete independent P22 qualification before beta promotion or workspace import.
