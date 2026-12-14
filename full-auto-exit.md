# Full-Auto Exit Report

- Repository `ndx-au/sleepi` on `main`
- Started UTC 2026-12-14T22:08:44Z · Finished UTC 2026-12-14T22:42:51Z
- Start revision `95f15515cc011da5e498a2ca667285f35e30fcbb` · End revision before this report `2c9bc5c05f5d1dbd70cfbf0dc831490b6087038c`
- Overall outcome `PARTIAL_WITH_BLOCKERS`
- Phases 9 clean · 0 partial · 3 blocked · 0 unplanned

## Phase outcome matrix

Counts reflect the complete issue and comment fetch at 2026-12-14T22:42:23Z. Fix counts cover this run. Prior closures retain their existing evidence.

| Phase | Milestone | Status | Fix passes used | Slices closed / total | Retained fix ledger | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| P00 | M0 | PHASE_CLEAN | 0 | 4 / 4 | — | Preview review #5 |
| P01 | M1 | PHASE_CLEAN | 0 | 4 / 4 | — | Proxy review #9 |
| P02 | M1 | PHASE_CLEAN | 0 | 5 / 5 | — | Idle policy review #14 |
| P03 | M1 | PHASE_CLEAN | 0 | 4 / 4 | — | Recovery review #18 |
| P04 | M2 | BLOCKED | 0 | 3 / 8 | — | B01 · household field gates |
| P05 | M3 | PHASE_CLEAN | 0 | 5 / 5 | — | Operator review #31 |
| P06 | M4 | PHASE_CLEAN | 0 | 7 / 7 | — | Setup review #38 |
| P07 | M4 | BLOCKED | 0 | 7 / 11 | phase-fix-P07.md | B02 · Debian evidence retained |
| P08 | M5 | PHASE_CLEAN | 1 | 4 / 4 | — | [Independent review](https://github.com/ndx-au/sleepi/issues/53) verified duplicate fields defer sleep |
| P09 | M5 | PHASE_CLEAN | 0 | 4 / 4 | — | [Group review](https://github.com/ndx-au/sleepi/issues/57) repeated after #53 cleared |
| P10 | M5 | BLOCKED | 1 | 1 / 3 | phase-fix-P10.md | B03 · [fixture review](https://github.com/ndx-au/sleepi/issues/58) rejected nine corrupted reports |
| P11 | M6 | PHASE_CLEAN | 1 | 5 / 5 | — | [Admission review](https://github.com/ndx-au/sleepi/issues/65) with isolated Resource Cop |

## Unresolvable blockers and deferred items

- **B01 · External qualification** covers P04-S04 through S08, [#22](https://github.com/ndx-au/sleepi/issues/22) through [#26](https://github.com/ndx-au/sleepi/issues/26). Prior household observation saw an upload with queue activity. It did not isolate queue-only behavior or establish a safe long-idle stop. Preserve the stop on the interrupted resource run. Any further load test needs a separate safety review and operator authorization. Schedule supervised service access, verify listeners, state and direct-route rollback, then witness unattended sync, background work, wake and approved physical reboot policies. Complete matched evidence and an independent keep, tune or revert decision. Developer fixtures cannot qualify Immich.
- **B02 · Environment** covers P07-S08 through S11, [#46](https://github.com/ndx-au/sleepi/issues/46) through [#49](https://github.com/ndx-au/sleepi/issues/49). The Linux checks and earlier disposable guest restart remain available. Run the installed gates and supervisor handoff on live macOS, FreeBSD and WSL 2 hosts, then repeat the independent exit review.
- **B03 · Operator approval and field evidence** covers P10-S02 and S03, [#59](https://github.com/ndx-au/sleepi/issues/59) and [#60](https://github.com/ndx-au/sleepi/issues/60). The [measurement harness](docs/trials/p10/README.md) checked four conversions and two cold starts. These short synthetic windows demonstrate the method only. No live route, service or resource target was approved. The operator must agree on the workload, minimum memory gain, maximum p95 wake time, cycles and rollback triggers before any live comparison. Require zero interrupted jobs and include proxy overhead, CPU, disk reads and sampled peak wake memory.

## Retained phase ledgers

- [P07](phase-fix-P07.md) retains F01–F03 for platform access.
- [P10](phase-fix-P10.md) retains F02–F03 for the approved trial and decision. F01 is verified fixed.

## Recommended resume order

1. For #59, choose a noncritical, manually accessed document converter with a durable observable queue, an atomic intake and drain guard, reproducible output and no shared dependency under Sleepi control. Start with a standalone service and admission disabled. Save routes, service state, restart policies and backups. Exclude direct writers and incompatible unattended callers. Run the [setup checks](docs/setup.md) during real work with teardown disabled. A failed, ambiguous or stale observation must defer shutdown.
2. Rehearse rollback privately. Obtain explicit approval before deployment or routing changes. Run the agreed matched windows and a wake during a build. On any lost job, uncertain activity, failed wake or breached safety limit, suspend teardown, recover accepted jobs, restore the original route, state and policies and check unrelated services. Rehearse restoration even on success. Publish sanitized results for #60.
3. Schedule B01 and B02 independently as access becomes available. Keep Resource Cop optional. The [v1 contract](docs/decisions/0011-startup-capacity.md) requires a compatible private local socket, valid workload and storage estimates and positive absence detection. The isolated pairing used synthetic telemetry with the governor disabled. Live resource-pressure policy and production deployment remain unqualified.

## Integrated checks

At `2c9bc5c`, Linux and Python 3.12.13, the installed package ran under an ordinary user on isolated loopback. The test environment supplied Debian venv support from disposable storage, a local Chromium executable, PTY transport and an isolated Resource Cop daemon built from `7178abc`. The provider ran with synthetic process data and its governor disabled.

- `python -m unittest discover -v` ran 158 tests in 382.561 seconds. There were 154 passes, three browser errors and one opt-in Compose skip. The temporary installer mount hid system fonts. Chromium logs included fatal font manager errors.
- With read-only font and fontconfig access restored, `python -m unittest -v tests.test_wake_cli tests.test_proxy_cli tests.test_duration_cli -k browser` passed 4/4 in 16.484 seconds. A separate ordinary-user run also passed 4/4.
- `SLEEPI_COMPOSE_TRIAL=1 python -m unittest -v tests.test_compose` passed 4/4 in 92.832 seconds on a unique, disposable five-container project. Boot identities and interrupted states were simulated. No live host reboot occurred.
- `python -m unittest tests.test_state` passed 8/8 as the ordinary user and 8/8 as namespace root after correcting a pre-existing mock call in [#15](https://github.com/ndx-au/sleepi/issues/15#issuecomment-7716197484). The installer correctly refused namespace root and passed as an ordinary user.

All discovered cases passed across these runs. No single all-green discovery run is claimed.
