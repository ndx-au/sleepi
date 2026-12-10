# Phase Fix Ledger — P00

- **Phase:** `P00` — Preview a shutdown decision
- **Pass:** 1
- **Reviewed UTC:** 2026-12-10T03:02:57Z
- **Reviewed revision:** `7def6e361f713fb87353113425cda6af073e2123` (`main`)
- **Verdict:** `NEEDS_FIXES`
- **Summary:** 2 open · 0 verified fixed · 0 regressed from a prior review pass

## Slice audit

| Slice | Issue | GitHub state | Tested rev | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `P00-S01` | [#2](https://github.com/ndx-au/sleepi/issues/2) | OPEN (reopened) | `7def6e3` | FAIL | Discovery, precedence and defaults passed. F02 remains open. |
| `P00-S02` | [#3](https://github.com/ndx-au/sleepi/issues/3) | CLOSED (completed) | `7def6e3` | PASS | Both probe transports preserved valid observations and diagnosed errors. [Independent probe evidence](https://github.com/ndx-au/sleepi/issues/3#issuecomment-7573454968) |
| `P00-S03` | [#4](https://github.com/ndx-au/sleepi/issues/4) | OPEN (reopened) | `7def6e3` | FAIL | Positive thresholds, reporting and read-only checks passed. F01 remains open. |
| `P00-S04` | [#5](https://github.com/ndx-au/sleepi/issues/5) | OPEN | `7def6e3` | FAIL | Both expanded acceptance checks failed. [Independent gate evidence](https://github.com/ndx-au/sleepi/issues/5#issuecomment-7573475711) |

## Open findings

- [ ] **F01** (`Blocker`) — **Slice:** `P00-S03` ([#4](https://github.com/ndx-au/sleepi/issues/4)) · **Ref:** `src/sleepi/policy.py:29`
  - **First seen:** Pass 1 (`7def6e3`) · **Last checked:** Pass 1 (`7def6e3`)
  - **Defect:** A successful active-now reading can satisfy the idle rule when the accepted threshold is zero.
  - **Reproduce:** Run the installed `sleepi --check` with command and loopback HTTP services that return `{"idle_seconds":0}` and each set `idle.after_seconds` to 0. Use that policy with `ShutdownObservations(0, 0, False)` to exercise the shared decision with the remaining conditions supplied.
  - **Expected vs observed:** Both healthy CLI reports retain the zero observation and should defer with exit 0. Both instead reported `conditional` with exit 0. The shared policy returned `eligible` instead of `defer`. A reading of 1 at threshold 0 produced the expected offline conditional decision.
  - **Required to close:** Verify an active zero defers through both installed transports and the shared policy, preserving the accepted zero threshold and exit 0. Rerun a positive observation at threshold 0 and equality at positive thresholds. [Exact reproduction and observed output](https://github.com/ndx-au/sleepi/issues/4#issuecomment-7573454969)
- [ ] **F02** (`Minor`) — **Slice:** `P00-S01` ([#2](https://github.com/ndx-au/sleepi/issues/2)) · **Ref:** `src/sleepi/config.py:103`
  - **First seen:** Pass 1 (`7def6e3`) · **Last checked:** Pass 1 (`7def6e3`)
  - **Defect:** The fragment-free upstream check accepts an upstream URL with an empty fragment because it uses the parsed fragment's truth value.
  - **Reproduce:** Set only the second service's `upstream` to `http://127.0.0.1:8081/#` in an otherwise valid, counted two-service fixture and run the installed `sleepi --check`.
  - **Expected vs observed:** Expected a service-specific config diagnostic, exit 1, no reports and no probe attempts. Observed exit 0, empty stderr, two reports and two probe attempts. A nonempty fragment correctly rejected and `/%23` correctly passed.
  - **Required to close:** Verify the installed CLI rejects the literal fragment delimiter before running any configured probe. Check that the encoded path character continues to pass. [Exact reproduction and observed output](https://github.com/ndx-au/sleepi/issues/2#issuecomment-7573454951)

## Verified fixed

None in Pass 1.

## Exit gate and known-bad control log (Pass 1)

| Gate | Passing check | Known-bad control | Expected vs observed failure | Result |
| --- | --- | --- | --- | --- |
| Config discovery, precedence and multi-service execution | Distinct default and explicit files each produced two expected IDs | Wrong working directory, ignored explicit path, dropped second service | CLI status 1 for wrong path, default IDs for ignored override, missing second ID for truncated config | PASS |
| Positive thresholds and report | Command 1799/1800 at threshold 1800 and HTTP 6/7 at threshold 7 produced defer/conditional. Offline runtime data remained unknown where applicable. | Strict threshold, omitted configured wake field, fabricated runtime values, disabled veto still required | Both equality decisions deferred, report lacked required field, zero or false replaced unknown and changed eligibility, disabled veto added a condition | PASS |
| Defaults and inheritance | Default 1800, inherited wake 1800 and 7, enabled default veto and independent overrides | Changed idle default, hard-coded inherited wake, flipped default veto | Each effective-settings assertion failed on the changed value | PASS |
| Busy status and errors | Busy exit 0. Standard invalid config and both probe transports' failure, timeout and malformed cases exited 1 with diagnostics. | Wrong busy or error status, suppressed diagnostics, coerced boolean, extended deadline, redirect, allowed failed probe | Exit or diagnostic assertions failed. Redirect caused extra requests. Failed probe decision became eligible. | PASS |
| Read-only with occupied front door | Verified listener before and after healthy and failed runs. Lifecycle counts, seeded bytes and absent state stayed intact. | Start or stop hook, seeded/absent state writes, actual bind to occupied address | Hook markers grew, saved-state bytes or presence changed, actual bind raised address already in use and healthy status became 1 | PASS |
| Active-zero semantics | Positive idle at threshold 0 still gave conditional offline | Same CLI and shared-policy assertions against current comparison and an isolated active-zero reference | Current wheel reported conditional/eligible instead of defer. The isolated reference passed the same assertions. | FAIL · F01 |
| Fragment-free upstream validation | Nonempty fragment rejected before probes. Encoded path character was valid. | Same CLI assertions against current validator and an isolated delimiter-rejection reference | Current wheel accepted an empty fragment and ran both probes. The isolated reference rejected it before either probe. | FAIL · F02 |

The archived source built as a source distribution and wheel. Ruff format and lint, dependency checks, the installed entry point and all 26 suite tests passed on CPython 3.13.5 and 3.11.15. All 35 implementation controls reproduced expected unittest failures in a separate wheel installation. Four of those fault types also failed against an independently authored end-to-end fixture. The restored wheel and unchanged 3.13 suite passed after the variants. [Exact commands, fixture observations and control specifications](https://github.com/ndx-au/sleepi/issues/5#issuecomment-7573475711)
