# Phase Fix Ledger — P15

- **Phase:** `P15` — Python baseline and Rust decision
- **Pass:** 1
- **Reviewed UTC:** 2026-12-15T04:31:20Z
- **Reviewed revision:** `d57ef9b5e9fed16f32e2d8fbbab74e9d2c15332b` (`verify/p15-pass1`, branched from `main`)
- **Verdict:** `NEEDS_FIXES` (`PARTIAL` — zero local actionable defects; blocked on external dependencies and operator review)
- **Summary:** 2 external blockers (`B01`, `B02`) · 0 local code/evidence defects · 0 fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P15-S01` | `#81` | CLOSED (`completed`) | `d57ef9b` | PASS | Matched-order awake/asleep pairs, RSS/PSS/idle CPU, and `concurrency=1` overhead reproduced |
| `P15-S02` | `#82` | CLOSED (`completed`) | `d57ef9b` | PASS | Byte-exact streaming upload/response with veto, 4->1 wake coalescing, `concurrency=8` 0/40 failures |
| `P15-S03` | `#83` | CLOSED (`completed`) | `d57ef9b` | PASS | `dependency_startup_ms` separated from `application_readiness_ms` via `sleepi_front_door` |
| `P15-S04` | `#84` | CLOSED (`completed`) | `d57ef9b` | PASS | Cold `PIP_NO_CACHE_DIR=1` installs (`p50=13.19 s`), rerun preserved user files |
| `P15-S05` | `#85` | CLOSED (`completed`) | `d57ef9b` | PASS | Reboot recovery, admission wait/cancel, and active-upload veto vs opt-out reproduced |
| `P15-S06` | `#86` | OPEN | `d57ef9b` | BLOCKED | External blockers `#25` (`P04-S07`), `#60` (`P10-S03`), and operator review remain open (`#73`, `#75`, `#79` are closed) |
| `P15-S07` | `#87` | OPEN | `d57ef9b` | BLOCKED | Blocked on `#86` (`P15-S06`) completion; S01–S05 gates independently verified |

## Open findings

- [ ] **B01** (`Blocker` — external) — **Slice:** `P15-S06` (`#86`) · **Ref:** `docs/decisions/` / `#25`, `#60`
  - **First seen:** Pass `1` (`d57ef9b`) · **Last checked:** Pass `1` (`d57ef9b`)
  - **Blocker:** `P15-S06` cannot record the final Python-vs-Rust decision until external field-trial dependencies [P04-S07](https://github.com/ndx-au/sleepi/issues/25) (`OPEN`) and [P10-S03](https://github.com/ndx-au/sleepi/issues/60) (`OPEN`) are closed with evidence (or explicitly deferred with operator review) and an operator-reviewed decision record is committed under `docs/decisions/`. (M7 precursors `#73`, `#75`, `#79` are now `CLOSED`/`completed`.)
  - **Required to close:** Close or explicitly defer `#25` and `#60`, conduct operator review, commit the `docs/decisions/` record citing S01–S05 metrics without scheduling a Rust port unless measured benefit and operator approval are recorded, and close `#86`.

- [ ] **B02** (`Blocker` — external) — **Slice:** `P15-S07` (`#87`) · **Ref:** Phase exit gate (`#86`)
  - **First seen:** Pass `1` (`d57ef9b`) · **Last checked:** Pass `1` (`d57ef9b`)
  - **Blocker:** `P15-S07` cannot close until `P15-S06` (`#86`) is resolved and its `docs/decisions/` record is independently verified against the S06 gate and known-bad control.
  - **Required to close:** Resolve `B01` (`#86`), then re-run `$ndx-verify-phase P15` to verify `P15-S06` and close `#87`.

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| S01 Resource & overhead | `test_p15_baseline.py` + `tests.p15_baseline` (`pair-1`, `pair-2`, `overhead_median_ms=1.194 ms`) | Truncated window, omitted PID/overhead, mismatched `co_load`/`boot_id`, dropped `direct_upstream` | All 6 rejected by `validate_s01` | PASS |
| S02 Streaming & concurrency | Byte-exact 131,072 B upload/response with veto, `start_count=1`, `0/40` errors at `concurrency=8` | Truncated stream (`sha256` mismatch), double-counted wake (`start_count=2`) | Both rejected by `validate_s02` | PASS |
| S03 Wake-to-readiness | `N=3` via `sleepi_front_door`: `dependency_startup_ms` `p50=120.87 ms`, `application_readiness_ms` `p50=80.15 ms` | Missing `dependency_ready_ns`, swapped stage order, `via_proxy=False` | All 3 rejected by `validate_s03` | PASS |
| S04 Install burden | Cold `PIP_NO_CACHE_DIR=1` (`p50=13.19 s`, `28.43 MB`), rerun preserved user files | Warm cache as cold, rerun overwrote files, omitted `launcher_path` | All 3 rejected by `validate_s04` | PASS |
| S05 Failure pack | Reboot `boot_id` change + identity re-established; admission wait/cancel + `start_count=1`; upload veto vs opt-out | Skipped reboot recovery, same `boot_id`, `start_count=2`, veto ignored | All 4 rejected by `validate_s05` | PASS |
| S06 Operator decision | N/A (external blockers `#25`, `#60`, and operator review open) | No `docs/decisions/` P15 record; Rust port unscheduled | Remains `OPEN` / `BLOCKED` | BLOCKED |

## Reconciliation under ADR 0015

ADR 0015 superseded the decision about starting Rust implementation. B01 now tracks the cutover decision in [#86](https://github.com/ndx-au/sleepi/issues/86), including the P04 and P10 trials and live evidence delivered through [#102](https://github.com/ndx-au/sleepi/issues/102) and [#103](https://github.com/ndx-au/sleepi/issues/103). B02 remains open for independent verification in [#87](https://github.com/ndx-au/sleepi/issues/87).
