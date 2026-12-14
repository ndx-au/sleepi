# Phase Fix Ledger — P08

- **Phase** P08 · Prove a developer service can sleep safely
- **Pass** 1
- **Reviewed UTC** 2026-12-14T22:19:28Z
- **Reviewed revision** `0af447e0972cafeeb90921f3e5f2a6b6a7237c53` on `auto/review08`
- **Verdict** NEEDS_FIXES
- **Summary** 1 open · 0 fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| P08-S01 | #50 | CLOSED | 0af447e | PASS | Both outputs verified |
| P08-S02 | #51 | OPEN | 0af447e | FAIL | Ambiguous snapshot accepted |
| P08-S03 | #52 | CLOSED | 0af447e | PASS | Confirmation and passive reasons reproduced |
| P08-S04 | #53 | OPEN | 0af447e | BLOCKED | F01 prevents qualification |

## Open findings

- [ ] **F01** (Blocker) · **Slice** P08-S02 (#51) · **Ref** `src/sleepi/activity.py` JSON load
  - **First seen and last checked** Pass 1 at `0af447e`.
  - **Defect** Conflicting queue counts silently select the last value.
  - **Reproduce** Follow [#51 evidence](https://github.com/ndx-au/sleepi/issues/51#issuecomment-7715801484). Hold a queued document, provide a fresh snapshot with queued 1 followed by queued 0 and idle 300.
  - **Expected vs observed** Expected invalid observation and zero stops. Measured eligible and one stop with one job queued.
  - **Required to close** Reject duplicate keys in snapshots, onboarding assessments and idle probe results. Demonstrate a failed check, zero stops and recovery with valid input.

## Verified fixed (awaiting full phase clearance)

None.

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Queue survival | Installed conversion and transfer tests preserved all outputs | HTTP-only activity | One premature stop with a queued job as expected | PASS |
| Commit barrier | Request, job, failed probe deferred. One quiet stop and readiness failure then retry | Removed second sample in installed scratch copy | Race test failed with stopped without confirmation as expected | PASS |
| Unknown activity | Missing and stale probes defer | Duplicate queued values | Expected deferral, observed stop | FAIL |
