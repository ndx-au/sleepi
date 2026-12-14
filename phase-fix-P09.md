# Phase Fix Ledger — P09

- **Phase** P09 · Manage an application group as one service
- **Pass** 1
- **Reviewed UTC** 2026-12-14T22:20:25Z
- **Reviewed revision** `0af447e0972cafeeb90921f3e5f2a6b6a7237c53` (`auto/review09`)
- **Verdict** `NEEDS_FIXES`
- **Summary** 1 open · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| P09-S01 | #54 | CLOSED | 0af447e | PASS | Ownership validation and rollback |
| P09-S02 | #55 | CLOSED | 0af447e | PASS | Busy worker veto and ordered lifecycle |
| P09-S03 | #56 | CLOSED | 0af447e | PASS | Partial states and simulated boot identities |
| P09-S04 | #57 | OPEN | 0af447e | BLOCKED | P08 exit pending |

## Open findings

- [ ] **F01** (Blocker) · **Slice** P09-S04 (#57) · **Ref** P08-S04 (#53)
  - **First seen and last checked** Pass 1 at `0af447e`.
  - **Defect** The prerequisite P08 review found a duplicate queue key allowing an unsafe sleep.
  - **Reproduce** Follow [the held-worker reproduction](https://github.com/ndx-au/sleepi/issues/51#issuecomment-7715801484).
  - **Expected vs observed** P08 recorded a stop instead of rejecting the sample. The separate Compose parser rejected a duplicate worker with zero actions.
  - **Required to close** Fix #51, independently clear #53 and recheck #57.

## Verified fixed (awaiting full phase clearance)

None.

## Exit gate & known-bad control log (Pass 1)

[Reproduction commands and observed results](https://github.com/ndx-au/sleepi/issues/57#issuecomment-7715836577)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Ownership | No ambiguous commands | Ignore restart drift | Missing rejection caught | PASS |
| Idle and readiness | Healthy workers only | App-only idle and running-only readiness | Wrong idle and missed health failure caught | PASS |
| Ordering | One ordered cycle with preserved data | Duplicate start, forward stop or shared stop | All rejected | PASS |
| Recovery | No replay during partial state | Start on unknown | 11 assertions failed | PASS |
