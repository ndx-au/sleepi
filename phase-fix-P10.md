# Phase Fix Ledger — P10

- **Phase:** P10 — Measure whether sleeping a developer application pays off
- **Pass:** 1
- **Reviewed UTC:** 2026-12-14T22:22:55Z
- **Reviewed revision:** `230cd95da2fdbf73d146c5d4762a8ae800fba296` (`auto/review10`)
- **Verdict:** NEEDS_FIXES
- **Summary:** 3 open · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| P10-S01 | [#58](https://github.com/ndx-au/sleepi/issues/58#issuecomment-7715887605) | OPEN | 230cd95 | FAIL | Reopened after malformed reports passed |
| P10-S02 | [#59](https://github.com/ndx-au/sleepi/issues/59#issuecomment-7715888142) | OPEN | 230cd95 | BLOCKED | Operator qualification pending |
| P10-S03 | [#60](https://github.com/ndx-au/sleepi/issues/60#issuecomment-7715888712) | OPEN | 230cd95 | BLOCKED | No field comparison or decision |

## Open findings

- [ ] **F01** (Major) — P10-S01 (#58), tests/developer_trial.py lines 106–150
  - First seen and last checked in pass 1 at 230cd95.
  - Run `python -m tests.developer_trial` with the installed CLI and feed each altered report to `python -m tests.developer_trial --review`. Apply each change independently to samples[0].
  - Set verified[0] to true, windows[0].samples[2].proxy.read_bytes to 1000000000000 between lower readings, or peak_combined_rss_bytes to 1. Expected rejection. Each returned success and four verified jobs.
  - Require integer receipts, consistent cumulative counters and simultaneous proxy and worker peak observations per pair. Add controls and reproduce the comparison. Resolve Ruff 0.17.7 ISC004 and C408 and run format and check on both developer trial modules.
- [ ] **F02** (Blocker) — P10-S02 (#59), approved field qualification
  - First seen and last checked in pass 1 at 230cd95.
  - Inspect #59 for approved service, routing and thresholds. No approved trial exists. After #53 and #58 clear, secure approval, check activity during work, measure build overlap and rehearse restoration of routing and service state. Require zero interrupted jobs.
- [ ] **F03** (Blocker) — P10-S03 (#60), field decision
  - First seen and last checked in pass 1 at 230cd95.
  - Review #59 against agreed thresholds. No field observations are available. Independently reproduce matched windows and verify rollback before publishing a sanitized keep, tune or revert recommendation.

## Verified fixed (awaiting full phase clearance)

None.

## Exit gate & known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Local measurement | Four verified outputs, two wakes, exact summary replay | Delete proxy, output or change input | Each rejected as expected | PASS |
| Integrity | Valid reports accepted | Boolean receipt, decreasing counter, one-byte peak | Expected rejection, all accepted | FAIL |
| Approval | Complete synthetic checklist | Missing routing approval | Rejected as expected | PASS |
| Live decision | No approved evidence | Field trial withheld | Remains open | BLOCKED |
