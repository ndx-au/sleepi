# Phase Fix Ledger — P02

- **Phase** `P02` — Sleep automatically and explain the live decision
- **Pass** 1
- **Reviewed UTC** 2026-12-10T04:42:21Z
- **Reviewed revision** `485d58e8a0feb00946692473f772a0d9ae5b178e` (`main`)
- **Verdict** `NEEDS_FIXES`
- **Summary** 3 open · 3 newly opened · 0 verified fixed · 0 regressed

## Slice audit

| Slice | Issue | GitHub state | Tested revision | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| P02-S01 | [#10](https://github.com/ndx-au/sleepi/issues/10) | Open, reopened | `485d58e` | FAIL | F01. The same-URL cycle, fresh polling, stop recovery and graceful child cleanup passed. |
| P02-S02 | [#11](https://github.com/ndx-au/sleepi/issues/11) | Open, reopened | `485d58e` | FAIL | F03. Upload and response byte delivery, veto, override, abort cleanup and upgraded-socket exclusion passed. |
| P02-S03 | [#12](https://github.com/ndx-au/sleepi/issues/12) | Open, reopened | `485d58e` | FAIL | F02. Stable live parity, required-probe diagnostics, direct fallback and read-only checks passed. |
| P02-S04 | [#13](https://github.com/ndx-au/sleepi/issues/13) | Closed, completed | `485d58e` | PASS | B served and polled inside A's holds, then independently stopped and woke during A's held teardown. [Implementation evidence](https://github.com/ndx-au/sleepi/issues/13#issuecomment-7575149130) |
| P02-S05 | [#14](https://github.com/ndx-au/sleepi/issues/14) | Open | `485d58e` | FAIL | Three independently reproduced defects block phase exit. [Independent verdict](https://github.com/ndx-au/sleepi/issues/14#issuecomment-7575303183) |

## Open findings

- [ ] **F01** (`Major`) — **Slice** P02-S01 (#10) · **Ref** [Wake admission](src/sleepi/daemon.py#L44)
  - **First seen** Pass 1 (`485d58e`) · **Last checked** Pass 1 (`485d58e`)
  - **Defect** A wake POST received during teardown can start the service if its body completes after the stop settles. The handler reads the form before checking lifecycle admission.
  - **Reproduce** Trigger an eligible stop and hold its real child. Send wake headers with `Expect: 100-continue`, await HTTP 100 and send a partial form body while the stopping page is visible. Release the stop, verify the asleep or unavailable page and finish the body on the same connection.
  - **Expected vs observed** Both stop outcomes should leave actions at zero starts and one stop until a new deliberate POST. Both produced a 303, one start, one stop and an HTTP 200 app response without a new submission.
  - **Required to close** Reject wake admission from the stopping window across body reads. Reproduce both stop outcomes and show a new eligible wake starts exactly once. [Reproduction and command](https://github.com/ndx-au/sleepi/issues/10#issuecomment-7575267771)

- [ ] **F02** (`Major`) — **Slice** P02-S03 (#12) · **Ref** [Live status consumption](src/sleepi/cli.py#L44)
  - **First seen** Pass 1 (`485d58e`) · **Last checked** Pass 1 (`485d58e`)
  - **Defect** The CLI holds B's live status while it awaits A's fallback. It reports B's old poll even after a veto edge retires it or the wire expiration passes.
  - **Reproduce** Hold A's daemon probe and publish a qualifying B poll during a real transfer. Start the installed check and wait for its A fallback to enter. Finish B's transfer, verify B's Unix socket now returns EOF and release A. Repeat with B's next scheduled poll due and held.
  - **Expected vs observed** B should use its available healthy fallback and report unknown runtime observations with conditional eligibility. In both cases B reported poll 1 as live, veto true and defer, with no B fallback probe. Action counts and seeded state were unchanged.
  - **Required to close** Use a valid B snapshot at the point of reporting, or a fresh fallback with unknown observations. Keep file order, live parity and read-only behavior. [Reproduction and command](https://github.com/ndx-au/sleepi/issues/12#issuecomment-7575267749)

- [ ] **F03** (`Major`) — **Slice** P02-S02 (#11) · **Ref** [Successful WebSocket handshake](src/sleepi/proxy.py#L250)
  - **First seen** Pass 1 (`485d58e`) · **Last checked** Pass 1 (`485d58e`)
  - **Defect** The front-door 101 response drops the upstream's end-to-end handshake fields, including repeated `Set-Cookie` headers.
  - **Reproduce** Connect directly and through Sleepi to a disposable WebSocket that sets two distinct cookies and a marker on the 101. Verify the proxied socket completes a text echo.
  - **Expected vs observed** The direct 101 returned both cookies and its marker. The front-door connection exchanged frames but returned zero cookies and no marker. Applications that set session or routing cookies on upgrade lose them.
  - **Required to close** Preserve repeated end-to-end headers through the successful handshake and verify frame relay, pending-upgrade accounting and idle socket exclusion. [Reproduction and command](https://github.com/ndx-au/sleepi/issues/11#issuecomment-7575267783)

## Verified fixed

None in Pass 1.

## Exit gate and known-bad controls

Ruff format and lint, archive build, dependency checks and all 73 installed tests passed on each of CPython 3.11.15 and 3.13.5. All 51 isolated controls failed on their expected checks. The unchanged wheel passed the 21-test P02 suite again on each interpreter after the controls. Four independent boundary tests produced five failing assertions on each interpreter, grouped into the three findings above.

| Gate | Passing assertion on the installed wheel | Isolated control and observed failure | Result |
| --- | --- | --- | --- |
| Same-URL lifecycle | One deliberate wake and one stop return A to its original sleeping URL. Passive calls leave counts unchanged. | Skipping teardown timed out at the counted stop. Enabling auto-wake on passive POST changed the count to `(2, 1)`. | PASS |
| Wake and idle timing | Readiness-relative deadline, minute-55 activity, positive equality, busy zero and initial readiness all respected. | Admission clock returned 211 instead of 301 seconds. Strict equality deferred. Either timer alone and active zero allowed early stop. Early stop from initial readiness blocked the expected first poll. | PASS |
| Fresh failure and recovery | HTTP failure, timeout and malformed results deferred after older success. A later fresh eligible result stopped A. | Reusing old success returned eligible instead of defer for all three failures. Blocking fresh retry after stop failure timed out. | PASS |
| Poll and lifecycle admission | Held poll and stop did not replay ticks. Complete-form wakes during stop did not queue. | Duplicated polling produced three calls instead of one. Replay violated the no-poll window. Queued wake removed the expected sleeping view. | FAIL · F01 |
| Cancellation | Late successful retired poll could not act on a fresh ready session. SIGTERM reaped held command-probe and stop children. | Retired result displaced the expected fresh poll. Skipping cleanup left a child alive after daemon exit. | PASS |
| Stop failure | Ready upstream resumed after exit 7. Unavailable upstream showed the failure and accepted a later deliberate wake. | False sleep and false readiness each prevented the expected view. Disabled retry missed the next stop. | PASS |
| Streaming | First bytes reached both receivers before release. Default veto persisted to transfer completion. | Buffering either direction timed out. Early veto release at headers or upload EOF cleared expected veto. | PASS |
| Override and transfer admission | Disabled veto allowed stop in both directions. New admission during a probe vetoed, one abort preserved other vetoes and terminal cleanup allowed a later stop. | Forced veto deferred an eligible stop. Old accounting and clearing all counts missed the veto. Leaked count blocked later eligibility. | PASS |
| WebSocket | Actual text, binary, ping/pong and close relayed. Pending upgrade vetoed and established idle upgrade permitted teardown. | Counting an open WebSocket kept veto active. Ignoring a pending upgrade cleared veto. Dropping text timed out. | FAIL · F03 |
| CLI parity and freshness | Stable same-poll values matched daemon. Invalid snapshots and individual retirement cases fell back. | Extra probe changed counts, configured duration replaced 80 with 41, and expired, incomplete, disconnected, mismatched or retired reports incorrectly stayed live. | FAIL · F02 |
| CLI uncertainty and errors | Offline runtime values stayed unknown. Required failures exited 1. Healthy busy exited 0. B remained in the report. | Fabricated zero, discarded peer, retried failure and altered exit status each failed their respective assertions. | PASS |
| CLI read-only | Bound front doors, action counts, seeded bytes and absent state were preserved. | Binding, invoking a hook and writing or creating state all failed their assertions. | PASS |
| Service isolation | B served during A's held command and HTTP probes and failed stop, then stopped and woke during an independent held stop. | Shared blocking, a shared stop lock, wrong routing and shared failure changed B's watchdog, response identity or availability. | PASS |

The shared-host artifacts are under `/var/tmp/sleepi-p02.ItZrXlWi/independent-pass-1`. The boundary script is `boundary_checks.py` and its final logs are `boundary-final-3.11.log` and `boundary-final-3.13.log`. Control logs, commands and mutations are under `controls/` and `extra-controls/`. Passing suite results are in `py3.11.log`, `py3.13.log` and `after-controls-*.log`.
