# Phase Fix Ledger — P18

- **Phase:** `P18` — Portable field evidence and runtime decision
- **Pass:** 1
- **Reviewed UTC:** 2026-12-15T07:06:00Z
- **Reviewed revision:** `053c81e152f95b5c745863b2cab6cffca713e8fc` (`main`)
- **Verdict:** `PARTIAL` (zero local actionable defects in `P18-S01`–`P18-S02`; external blockers remain on `P18-S03`–`P18-S05`)
- **Summary:** 3 external blockers (`B01`–`B03`) · 0 local actionable defects · 0 regressions

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P18-S01` | `#100` | CLOSED (`completed`) | `053c81e152f95b5c745863b2cab6cffca713e8fc` | PASS (lab/fixture) | Simulated sleep/resume, lost network, interrupted shutdown, post-run cleanup, and fail-closed controls verified independently in `/mnt/build/job.SSYX0RBl`. |
| `P18-S02` | `#101` | CLOSED (`completed`) | `053c81e152f95b5c745863b2cab6cffca713e8fc` | PASS (lab/fixture) | Sanitized comparison report, Linux baseline extraction, host-retirement protocol, and missing-platform gap preservation verified independently. |
| `P18-S03` | `#102` | OPEN | — | BLOCKED (external) | External live macOS / non-Linux host availability and operator trial windows required. |
| `P18-S04` | `#103` | OPEN | — | BLOCKED (external) | Blocked on `P18-S03` live host evidence and operator Python-vs-Rust decision (`#86`/`#87`); `#94`–`#96` retained. |
| `P18-S05` | `#104` | OPEN | `053c81e152f95b5c745863b2cab6cffca713e8fc` | BLOCKED (external) | Local `P18-S01`/`P18-S02` gates and known-bad controls verified; kept OPEN pending `P18-S03`/`P18-S04` completion. |

## External blockers (no local actionable defects)

- [ ] **B01** (`External Blocker`) — **Slice:** `P18-S03` (`#102`) · **Ref:** `docs/public-beta-gap-ledger.md`
  - **First seen:** Pass 1 (`053c81e152f95b5c745863b2cab6cffca713e8fc`) · **Last checked:** Pass 1 (`053c81e152f95b5c745863b2cab6cffca713e8fc`)
  - **Blocker:** Live macOS (`P07-S08` `#46`), FreeBSD (`P07-S09` `#47`), WSL 2 (`P07-S10` `#48`), Frodo Immich (`P04-S04`–`P04-S08` `#22`–`#26`), and developer-service (`P10-S02`–`P10-S03` `#59`–`#60`) host trials have not been executed externally.
  - **Required to close:** Execute `./scripts/p18-rehearsal.sh --mode live-macos` and approved-host rehearsals with operator approval, capture sanitized `live_host` evidence via `tests/p18_evidence.py`, and apply `docs/trials/host-retirement-protocol.md` if any trial host retired.

- [ ] **B02** (`External Blocker`) — **Slice:** `P18-S04` (`#103`) · **Ref:** `tests/p18_evidence.py:validate_runtime_decision_gates`
  - **First seen:** Pass 1 (`053c81e152f95b5c745863b2cab6cffca713e8fc`) · **Last checked:** Pass 1 (`053c81e152f95b5c745863b2cab6cffca713e8fc`)
  - **Blocker:** Python-vs-Rust runtime decision (`#86`/`#87`) is blocked on `P18-S03` live-host evidence and explicit operator decision; `#94`–`#96` remain retained for public-beta review.
  - **Required to close:** Feed `P18-S03` live-host evidence into `#86` and `#87`, record the operator runtime decision, and retain `#94`–`#96` in `docs/public-beta-gap-ledger.md`.

- [ ] **B03** (`External Blocker`) — **Slice:** `P18-S05` (`#104`) · **Ref:** `ROADMAP.md` (`P18` exit gate)
  - **First seen:** Pass 1 (`053c81e152f95b5c745863b2cab6cffca713e8fc`) · **Last checked:** Pass 1 (`053c81e152f95b5c745863b2cab6cffca713e8fc`)
  - **Blocker:** Final phase-exit sign-off awaits completion of `P18-S03` (`#102`) and `P18-S04` (`#103`).
  - **Required to close:** Re-run `ndx-verify-phase P18` after `P18-S03` and `P18-S04` are resolved and close `#104` as `completed`.

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| `P18-S01` Portable rehearsal & cleanup | `python -m unittest tests/test_p18_rehearsal.py` (4/4 ok) & `./scripts/p18-rehearsal.sh --mode simulated` (exit 0, `cleanup_verification.passed=true`) | `test_known_bad_cleanup_leak_control`, `--mode live-macos` on Linux, `--opt-in-live-service`, `loopback_only=False`, `cleanup_verification.passed=False` | Expected `verify_cleanup_state` fail & `RehearsalError` (exit 1); observed `passed=False` (`>=3` failures) & `RehearsalError` (exit 1) | PASS |
| `P18-S02` Sanitization | `validate_sanitized_payload({"endpoint": "http://127.0.0.1:8080"})` | `test_known_bad_unsanitized_evidence_controls` (`192.168.1.50`, `frodo.lan`, `hostname`, `gho_...`, `operator@example.com`) | Expected `EvidenceError`; observed `EvidenceError` on all 5 payloads | PASS |
| `P18-S02` Platform-gap preservation | `test_comparison_report_and_gap_preservation` (`macos/freebsd/wsl2 == "unverified"`) | `test_known_bad_platform_gap_overclaim_controls` (marking `macos="verified"`, `simulation_fixture_runs` as `live_host`, `linux` claiming `live_non_linux_claim=True`) | Expected `EvidenceError`; observed `EvidenceError` on all 3 controls | PASS |
| `P18-S02` Host-retirement protocol | `validate_host_retirement(approved)` with baseline & operator approval | `test_known_bad_host_retirement_controls` (restart without documented baseline or without operator approval) | Expected `EvidenceError`; observed `EvidenceError` on both controls | PASS |
| `P18-S04` Decision & `#94`–`#96` gate retention | `runtime_decision_gate` targets `[86, 87]`, retains `[94, 95, 96]`, `decision_ready=False` | `test_known_bad_premature_decision_and_beta_gate_controls` (`decision_ready=True` without live refs; dropping `96`) | Expected `EvidenceError`; observed `EvidenceError` on both controls | PASS |

## Reconciliation under ADR 0015

ADR 0015 superseded the decision about starting Rust implementation. For B02, [#103](https://github.com/ndx-au/sleepi/issues/103) files the sanitized findings from [#102](https://github.com/ndx-au/sleepi/issues/102) on [#86](https://github.com/ndx-au/sleepi/issues/86) and [#87](https://github.com/ndx-au/sleepi/issues/87) before those issues close, while retaining the P16 beta gaps. The subsequent cutover decision remains with #86.

## Local producer integration regression (verified fixed)

- [x] **F01** · [P18-S02 #101](https://github.com/ndx-au/sleepi/issues/101). The P18 command failed to read the flat resource summary produced by the normal P15 program. The first adapter repair accepted malformed numbers in that summary. The verified repair reads a genuine P15 report, preserves separate timing boundaries and rejects malformed metrics without publishing output. Independent rerun at signed revision `de34084fcaae189c9b468c1576cd2bb88514ea94` passed the normal command, the invalid-data controls and all 12 focused tests. [Independent evidence](https://github.com/ndx-au/sleepi/issues/101#issuecomment-7740923829)
