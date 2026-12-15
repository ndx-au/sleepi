# Phase Fix Ledger — P22

- **Phase** P22 · Differential qualification and reversible alpha
- **Pass** 3
- **Reviewed UTC** 2026-12-15T16:01:30Z
- **Reviewed revision** `03736c1d05dacc025067776ad539508e7f33b104` on [PR #122](https://github.com/ndx-au/sleepi/pull/122)
- **Implementation revision** `f6af1f99d45ae65f4b603288c98cd963f4278b3c`
- **Verdict** `NEEDS_FIXES`
- **Summary** 2 open local findings, both new · 4 verified fixed · 0 regressed · external platform, operator, packaging, and import gates remain open
- **Fix cap** Both authorized passes used. Retain open findings for the next authorized run.

The [P23 candidate](https://github.com/ndx-au/sleepi/pull/127) subsequently
passed independent cancellation, comparison and rollback verification on its
own draft revision. This ledger records the findings against PR #122 and
retains the two-pass cap. The local P22 gates require reconciliation against
the integrated P23 candidate. [Independent P23 evidence](https://github.com/ndx-au/sleepi/issues/126#issuecomment-7751873691)

## Slice audit

| Slice | Issue | Observed state | Outcome |
| --- | --- | --- | --- |
| P22-S01 | [#117](https://github.com/ndx-au/sleepi/issues/117) | Open | Linux pair and installed recovery/admission gates pass. Operator cancellation and report prose remain incomplete. |
| P22-S02 | [#118](https://github.com/ndx-au/sleepi/issues/118) | Open | Independent local quiescent rehearsal passed. Depends on #117. |
| P22-S03 | [#119](https://github.com/ndx-au/sleepi/issues/119) | Open | Real macOS, FreeBSD, and WSL 2 evidence, NDU packaging, operator cutover decision, and workspace import handoff remain external. |
| P22-S04 | [#120](https://github.com/ndx-au/sleepi/issues/120) | Open | Local findings and external qualifications prevent phase exit. |

## Open findings

- [ ] **F05** (Major) · **Slice** P22-S01 (#117) · **Source** `rust/src/daemon.rs` (`admit_start`, runtime status and cancellation)
  - **First seen and last checked** Pass 3 at `03736c1d05dacc025067776ad539508e7f33b104`.
  - **Defect** Configured native capacity waits do not expose a pending wait identity or cancel the request. A launch can proceed after a failed operator cancellation.
  - **Reproduce** In two serial disposable installed environments, use an asleep loopback service, an explicit absence probe and a private Unix-socket capacity provider. Configure the fixture's absolute service directory as destination, positive memory/storage (1024 bytes each), and `wait_seconds=4`. Make the provider answer acquire with retry under pressure. Run `sleepi wake bench --config CONFIG`. After the provider receives the first acquire, run `sleepi status --config CONFIG` and `sleepi cancel bench --config CONFIG`. On accepted cancellation, wait for release, then make the private provider grant. On failed cancellation, immediately make the same provider grant within the wait window. Compare start count and HTTP status. Stop the daemon and fixture service and verify both ports closed.
  - **Expected vs observed** Frozen Python exposed the wait, returned cancel exit 0, released the ticket, and remained HTTP 503 with zero starts after pressure relief. Native exposed no pending wait, returned exit 1 with `service 'bench' has no pending wait`, later got a grant, started, served HTTP 200 and released its ticket. Both fixture environments cleaned up successfully.
  - **Required to close** Expose a stable pending wait identity and generation while eligible, propagate accepted cancellation to the acquisition loop and release the ticket before any launch. Re-run with pressure relief after accepted cancellation and with a deliberately lost cancellation as a known-bad control.

- [ ] **F06** (Minor) · **Slice** P22-S01 (#117) · **Source** `docs/p22-linux-comparison.md:34`
  - **First seen and last checked** Pass 3 at `03736c1d05dacc025067776ad539508e7f33b104`.
  - **Defect** The explanation beneath the published Linux table misstates the source CPU tick counts.
  - **Reproduce** Read `runtimes.python.observations.idle_cpu_ticks` and `runtimes.rust.observations.idle_cpu_ticks` for the publication's source run (`f6af1f99`) and compare with the CPU paragraph beneath the published table.
  - **Expected vs observed** Matching source observations are 1 Python tick and 12 Rust ticks, over 10.012 s and 10.005 s. Prose says 0 and 10. All fourteen table rows match source JSON, including 0.10% and 1.20% CPU. The mismatch is in the prose.
  - **Required to close** Correct the raw counts in the published paragraph and check source JSON, percentages and prose together.

## Verified fixed (awaiting full phase clearance)

- [x] **F01** — Verified in pass 3 at `03736c1`. Both installed runtimes preserved the original monotonic deadline of a 14-second hold across supervisor restart and recorded one start. Dropping the hold failed the same check.
- [x] **F02** — Verified in pass 3 at `03736c1`. Synthetic prior-boot ready started exactly once and served HTTP 200; prior asleep stayed HTTP 503 with zero starts. Unknown and corrupt durable records remained unchanged. Substituting an asleep result for a ready target failed the restore check.
- [x] **F03** — Verified in pass 3 at `03736c1`. The same comparison validator rejected both empty contract maps and a false p95 computed from unchanged observations, as well as the original unmatched or invalid controls.
- [x] **F04** — Verified in pass 3 at `03736c1`. Missing or refusing capacity produced HTTP 503, durable asleep and zero starts on both installed entry points. A bad confirmation blocked start. A valid confirmation preceded one start and the reservation was released after successful or failed startup. Omitting admission produced the seeded bypass, which failed the denial check. F05 tracks separate cancellation behavior.

## Exit gates and known-bad controls (pass 3)

| Gate | Passing check | Known-bad control and observed outcome | Result |
| --- | --- | --- | --- |
| Comparison and cleanup | Installed pair exited 0 with matching inputs and sample counts. | Missing or unequal workload, missing or invalid observations, empty contracts, false p95 and changed wake HTTP response rejected. Correct-size stream with wrong bytes rejected on both runtimes and both ports closed. | Pass within measured scope |
| Installed restart | Both kept the original hold deadline, restored prior ready/asleep on synthetic boot and preserved unknown/corrupt records. | Missing hold and bypassed ready restore rejected. | Pass on Linux fixtures |
| Startup capacity | Both denied without provider approval, reserved and confirmed before start, then released. | Invalid confirmation rejected. The standalone bypass produced HTTP 200 and one start and failed the denial assertion. | Pass on Linux fixtures (F04) |
| Installed cancellation | Python exposed the pending wait and accepted the cancel command. | Native lacked pending state and refused the cancellation against the same private pressure fixture. | Fail (F05) |
| Quiescent rollback | Three installed stages preserved six files and restored exact state and launcher bytes. | Invalid snapshot rejected before writes. | Local pass |
| Published CPU prose | All fourteen table rows agree with source JSON. | Comparison of the prose tick counts against raw observations failed. | Fail (F06) |
| External release and platform | Local Linux evidence is available. | Live platform trials, NDU coordination and operator acceptance require separate evidence. | Blocked |

The signed exact checkout independently passed pinned formatter, locked offline Clippy, all 19 native tests, release build and the four installed harnesses. Fixture outputs remain private. The coordinator owns repository publication and final full-roadmap reconciliation.

[Comparison and local defects](https://github.com/ndx-au/sleepi/issues/117#issuecomment-7741189918) · [Rollback evidence](https://github.com/ndx-au/sleepi/issues/118#issuecomment-7741145324) · [Independent phase review](https://github.com/ndx-au/sleepi/issues/120#issuecomment-7741190818)
