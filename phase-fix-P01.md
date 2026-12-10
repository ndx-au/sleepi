# Phase Fix Ledger — P01

- **Phase:** `P01` · Reach and wake a service at one URL
- **Pass:** 1
- **Reviewed UTC:** 2026-12-10T04:03:37Z
- **Reviewed revision:** `a33607844f3d553c0a3f578ef58b0fe7df5408a8` (`main`)
- **Verdict:** `NEEDS_FIXES`
- **Summary:** 2 open · 2 newly opened · 0 verified fixed · 0 regressed from a previous review

## Slice audit

| Slice | Issue | GitHub state | Tested revision | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| P01-S01 | [#6](https://github.com/ndx-au/sleepi/issues/6) | OPEN | `a336078` | FAIL | F01 · Mixed Unicode and already-encoded upstream target |
| P01-S02 | [#7](https://github.com/ndx-au/sleepi/issues/7) | OPEN | `a336078` | FAIL | F02 · Browser wake changes the original application path |
| P01-S03 | [#8](https://github.com/ndx-au/sleepi/issues/8) | CLOSED, completed | `a336078` | PASS | Browser default, edit and reset, readiness-relative interval and isolation |
| P01-S04 | [#9](https://github.com/ndx-au/sleepi/issues/9) | OPEN | `a336078` | FAIL | Independent Pass 1 completed. F01 and F02 block phase exit. |

## Open findings

- [ ] **F01** (Major) · **Slice** P01-S01, #6 · **Ref** `src/sleepi/proxy.py:57`
  - **First seen and last checked** Pass 1 at `a33607844f3d553c0a3f578ef58b0fe7df5408a8`.
  - **Defect** The daemon requotes the entire configured upstream URL once it contains Unicode. Previously escaped bytes in the configured path and fixed query can change before routing.
  - **Reproduce** Configure the loopback upstream prefix `/base/é/%2f/%41?fixed=%2b%2f&label=été` against a raw-target echo. Invoke the installed daemon and request `/echo/%2f?q=%23` through the front door.
  - **Expected** `/base/%C3%A9/%2f/%41/echo/%2f?fixed=%2b%2f&label=%C3%A9t%C3%A9&q=%23`. The fully percent-encoded reference produced this string.
  - **Observed** HTTP 200 with `/base/%C3%A9/%2F/A/echo/%2f?fixed=%2B/&label=%C3%A9t%C3%A9&q=%23`, on both installed interpreters.
  - **Required to close** Preserve existing configured path and query escapes while encoding literal Unicode. Verify the mixed case through the installed daemon alongside the fully encoded and Unicode-only cases. [Exact fixture and output](https://github.com/ndx-au/sleepi/issues/6#issuecomment-7574582589)

- [ ] **F02** (Major) · **Slice** P01-S02, #7 · **Ref** `src/sleepi/wake_page.py:12`
  - **First seen and last checked** Pass 1 at `a33607844f3d553c0a3f578ef58b0fe7df5408a8`.
  - **Defect** The wake round trip loses a valid application path beginning with two slashes even though the ready proxy forwards it unchanged.
  - **Reproduce** With A asleep, navigate Chromium to its front-door origin plus `//photos/album?filter=recent`. Submit the visible form and release the separately held start and readiness fixture. Record the first app navigation and the first upstream route.
  - **Expected** Chromium stays on the original front-door URL and A receives `//photos/album?filter=recent`.
  - **Observed** The form value and first upstream request were `/`. Chromium landed at the front-door root. Revisiting the original ready URL returned 200 and forwarded the original path and query. A started exactly once. B served during the held windows. Reproduced on both installed interpreters.
  - **Required to close** Preserve the exact original path and query through starting and ready while keeping the redirect confined to the originating front door. Verify the original and first upstream URL in Chromium. [Exact fixture and output](https://github.com/ndx-au/sleepi/issues/7#issuecomment-7574583765)

## Verified fixed

None in Pass 1.

## Exit gate and known-bad control log

| Gate | Baseline observation | Known-bad observation | Result |
| --- | --- | --- | --- |
| Browser routing and ordinary HTTP fidelity | Browser origins/assets, encoded requests, 201/206, 307, genuine upstream 503, repeated headers, gzip and transport recovery passed. Mixed Unicode prefix rewrote configured escapes. | Misroute changed browser identity. Altered method, path, body, status, redirects, repeated headers and gzip failed their targeted checks. | FAIL F01 |
| Streaming and peer isolation | A and client received first segments while EOF was withheld in each direction. Same SHA-256 matched 871,936 bytes both ways. B served within 1s inside both hold windows. | The upload and response buffers expired each first-part check. Delaying, misrouting or triggering a B action failed the corresponding watchdog, identity or count. | PASS |
| Passive traffic, single wake and original URL | Standard app path completed sleeping, starting and ready at the same URL with one start. The double-slash path lost its return target. | Passive wake changed state. Concurrent admission produced two starts. Hidden starting status timed out. Premature readiness returned app 200. | FAIL F02 |
| Failed start, deadline, retry and peer availability | Exit 17, hung command, and bounded readiness failures stayed responsive and latched. Explicit retries succeeded. B remained available during failed and held recovery windows. | Ignored exit, prolonged deadline and lost failure expired the terminal-state gate. Late readiness produced app 200 and skipped retry left the second-start observation unsatisfied. Serializing initial readiness exceeded B's watchdog. | PASS |
| Selected duration | Browser 41/7/41 seconds, inherited 73 and default 1800. The effective deadline was exactly the selected interval from readiness. Config bytes and B action counts held. | Hard-coded inheritance, ignored edit, invalid admission, competing duration overwrite, early anchor and previous-choice reuse all failed. | PASS |
| Offline CLI | Both ports were held. Default and explicit configs, unknown runtime observations, success/error exits and read-only state and lifecycle checks passed. | Ignored explicit config, occupied bind, fabricated zero, suppressed error exit, hook and state writes all failed. | PASS |

The archive built a source distribution and wheel. Ruff formatting and lint, dependency checks, installed help and all 49 tests passed with real Chromium on CPython 3.11.15 and 3.13.5. All 39 copy-mode controls failed their targeted check. After restoration all 49 tests and the two passing independent gates passed again. Both findings reproduced on both interpreters. [Independent verdict and exact commands](https://github.com/ndx-au/sleepi/issues/9#issuecomment-7574611873)

Local evidence is under `/var/tmp/sleepi-p01.mztDrOkJ`. The fixture source is `tests-only/independent.py`, with observations in `independent-3.11.log` and `independent-3.13.log`. From `tests-only`, run the installed environment's `python -m unittest independent -v` with `TMPDIR` and `SLEEPI_CHROMIUM` set as recorded on #9.

Resolve F01 and F02 before requesting an independent Pass 2. P02 execution depends on P01 clearance.
