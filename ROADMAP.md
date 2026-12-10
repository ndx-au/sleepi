# Sleepi roadmap

Plan revision 1 follows the [product requirements](PRD.md) at commit `17f31d6`. The first deliverable lets an operator check whether a probe recognizes real work before giving Sleepi control of a service.

| Milestone | Phases | Qualification |
| --- | --- | --- |
| M0 · Inspect an idle policy | P00 | An operator can evaluate a multi-service configuration from the Python CLI without changing service state. |
| M1 · Operate a supervised prototype | P01–P03, after M0 | Two local services complete independent sleep/wake cycles, explain their decisions and recover according to policy after reboot. |
| M2 · Qualify Immich on Frodo | P04, after M1 | A real upload and background job survive the idle policy, a visitor can wake Immich, and comparable host measurements show whether the resources recovered justify the wait. |
| M3 · Operate managed services from one overview | P05, after M1 | The SSH TUI and optional web dashboard show the same live state and wake only the service the operator selects. |

## P00 · Preview a shutdown decision

**Entry:** The PRD supplies the service fields and probe contract. Use disposable command and HTTP probes with adjustable responses.

- Run `sleepi --check` against a two-service `./sleepi.json`. Verify that an explicit `--config` takes precedence. Exercise both probes just below and exactly at the idle threshold. Show the service ID, threshold, observation, wake interval, veto and decision. Offline daemon observations appear as unknown, with a conditional decision.
- Verify the 1,800-second idle default, inherited minimum-awake interval and enabled request veto. A busy service exits successfully. Invalid config, probe failure, timeout and malformed output produce diagnostics and a nonzero exit.
- Compare lifecycle invocation counts and saved state before and after checking. Both must be identical, and the check must work with the configured front-door port already occupied.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P00-S01](https://github.com/ndx-au/sleepi/issues/2) | CLI config discovery, explicit config precedence, validation and policy defaults | None |
| [P00-S02](https://github.com/ndx-au/sleepi/issues/3) | Per-service command and HTTP probe observations, validation, failure and timeout diagnostics | P00-S01 |
| [P00-S03](https://github.com/ndx-au/sleepi/issues/4) | Offline threshold decisions and diagnostics, unknown runtime observations, read-only execution with an occupied front door | P00-S01, P00-S02 |
| [P00-S04](https://github.com/ndx-au/sleepi/issues/5) | Independent phase-exit verification of all integrated gates and known-bad controls | P00-S01, P00-S02, P00-S03 |

## P01 · Reach and wake a service at one URL

**Entry:** P00 passes. Provide two disposable HTTP upstreams, counted lifecycle commands and a readiness endpoint that can be delayed or failed.

- From a browser, reach a ready upstream through Sleepi. At the same URL with the upstream asleep, a page visit or phone-style request leaves the start count at zero.
- Submit two simultaneous wake requests and observe one start. Show startup status until readiness, then serve the original application. A startup timeout or failed command leaves the front door responsive and reports the failure.
- Exercise both the default and an edited wake duration. Start the interval at readiness and show that the next wake again offers the configured default. Keep the second upstream available throughout.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P01-S01](https://github.com/ndx-au/sleepi/issues/6) | Ready browser access, per-service proxy routing, streaming upload and response fidelity, upstream status, and offline CLI regression | [P00-S04](https://github.com/ndx-au/sleepi/issues/5) (P00 exit review must pass) |
| [P01-S02](https://github.com/ndx-au/sleepi/issues/7) | Passive visits, one manual start, startup status, readiness and failure recovery, and second-service isolation | P01-S01 |
| [P01-S03](https://github.com/ndx-au/sleepi/issues/8) | Default and edited per-wake durations measured from readiness and default restored on the next wake | P01-S02 |
| [P01-S04](https://github.com/ndx-au/sleepi/issues/9) | Independent phase-exit verification of all integrated gates and known-bad controls | P01-S01, P01-S02, P01-S03 |

## P02 · Sleep automatically and explain the live decision

**Entry:** Clearance of the [independent P01 exit review](https://github.com/ndx-au/sleepi/issues/9) gates P02 execution. Its upstream prerequisites apply transitively. Use a controllable clock, an upstream that streams data and an operator probe that can model a background job.

- Drive a full cycle through the front door. Stop exactly once on an eligible poll after both timers permit shutdown. Repeat with recent activity near the end of the wake interval, a busy background job and a failed fresh probe. Each must defer teardown.
- Hold an upload or streaming response open across an eligible poll. Verify the default veto protects the transfer and that disabling it permits teardown. An upgraded idle WebSocket alone permits teardown under the default rule.
- Run check mode beside the daemon with a transfer in flight. Compare its explanation with the daemon’s decision for the same observations. Disconnect the live observation source and verify the check reports uncertainty. A slow probe or stop failure for one service must leave the other responsive.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P02-S01](https://github.com/ndx-au/sleepi/issues/10) | Automatic stop on a fresh eligible poll, readiness-relative wake window, serialized lifecycle, cancellation, and failure recovery | [P01-S04](https://github.com/ndx-au/sleepi/issues/9) |
| [P02-S02](https://github.com/ndx-au/sleepi/issues/11) | Streaming upload and response veto, opt-out, request cleanup and admission, and real WebSocket upgrade exclusion | [P02-S01](https://github.com/ndx-au/sleepi/issues/10) |
| [P02-S03](https://github.com/ndx-au/sleepi/issues/12) | Read-only CLI explanation from the same daemon snapshot, unknown fallback, and required-probe diagnostics | [P02-S01](https://github.com/ndx-au/sleepi/issues/10), [P02-S02](https://github.com/ndx-au/sleepi/issues/11) |
| [P02-S04](https://github.com/ndx-au/sleepi/issues/13) | Second-service responsiveness and independent lifecycle progress during probe and stop failures | [P02-S01](https://github.com/ndx-au/sleepi/issues/10) |
| [P02-S05](https://github.com/ndx-au/sleepi/issues/14) | Independent verification of integrated P02 gates and known-bad controls | [P02-S01](https://github.com/ndx-au/sleepi/issues/10), [P02-S02](https://github.com/ndx-au/sleepi/issues/11), [P02-S03](https://github.com/ndx-au/sleepi/issues/12), [P02-S04](https://github.com/ndx-au/sleepi/issues/13) |

## P03 · Recover across daemon and host restarts

**Entry:** Clearance of the [independent P02 exit review](https://github.com/ndx-au/sleepi/issues/14) gates P03 execution. Its upstream prerequisites apply transitively. Use a rebootable Linux test guest with systemd, persistent storage and controllable upstream startup policies.

- Start the installed Sleepi release through the reference systemd unit and perform a real guest kernel reboot. Verify the front door and upstream for awake, asleep, and restore from each prior stable state. Include independent upstream autostart. Multiple scenarios can share one reboot when each has a separate service, verified prior state and per-service evidence.
- Interrupt a transition and restart the daemon. Verify that it reconciles the actual upstream state, serializes any recovery action and serves an accurate status. Document first-run and unreadable-state behavior and exercise each case.
- Repeat a manual wake and automatic sleep through the supervised entry point. Record the operator steps for configuration, startup, diagnosis and return to direct upstream access.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P03-S01](https://github.com/ndx-au/sleepi/issues/15) | Durable per-service state, boot identity, same-boot restart and interrupted transition reconciliation, first run and unreadable state | [P02-S05](https://github.com/ndx-au/sleepi/issues/14) |
| [P03-S02](https://github.com/ndx-au/sleepi/issues/16) | Reference systemd deployment, real guest reboot policy matrix and supervised manual wake followed by automatic sleep | [P03-S01](https://github.com/ndx-au/sleepi/issues/15) |
| [P03-S03](https://github.com/ndx-au/sleepi/issues/17) | Operator configuration, startup, diagnosis and verified return to the direct upstream route | [P03-S01](https://github.com/ndx-au/sleepi/issues/15), [P03-S02](https://github.com/ndx-au/sleepi/issues/16) |
| [P03-S04](https://github.com/ndx-au/sleepi/issues/18) | Independent verification of integrated P03 gates and known-bad controls | [P03-S01](https://github.com/ndx-au/sleepi/issues/15), [P03-S02](https://github.com/ndx-au/sleepi/issues/16), [P03-S03](https://github.com/ndx-au/sleepi/issues/17) |

## P04 · Measure the tradeoff on Frodo

**M1 is qualified.** The independent exit reviews cleared [P01](https://github.com/ndx-au/sleepi/issues/9), [P02](https://github.com/ndx-au/sleepi/issues/14) and [P03](https://github.com/ndx-au/sleepi/issues/18). For live qualification, arrange operator access, book an actual Frodo reboot window, test the route back to direct Immich access and provide a second service for the isolation check.

Authorized tests on disposable Immich v3.4.2 on Frodo can qualify the fixture outcomes in S01–S03. Record the tested revision, fixture scope and outstanding entry requirements. Keep live qualification open pending the operator's deployment, actual Frodo reboot, real unattended mobile-client test and keep/tune/revert decision. The P03 VM supplies generic supervised reboot evidence.

- Begin with read-only checks during an actual upload, background processing and a quiet interval. Record which activity signal distinguished each case. Enable teardown only after the observations agree with the workload.
- Confirm the 30-minute idle default and exercise the policy with a short configured interval. The operator selected shorter fixture cycles to verify timing efficiently. Verify upload completion, background-job completion, uninterrupted access to the second service, a sleeping placeholder on an unattended phone request and a successful manual wake. Exercise all three reboot policies on Frodo.
- Compare available host memory and idle CPU over matched observation windows with Immich awake and asleep. Include Sleepi overhead, record host load and measure click-to-ready latency. Add power readings if a meter is available. Record the measured savings and the operator’s keep, tune or revert decision on the qualification issue. Use this evidence when considering a Rust port.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P04-S01](https://github.com/ndx-au/sleepi/issues/19) | Read-only agreement during actual upload, queue activity and quiet on disposable Immich on Frodo | M1 entry gate above |
| [P04-S02](https://github.com/ndx-au/sleepi/issues/20) | Configured idle and minimum-awake timing, real upload and job completion, passive requests, manual wake and second-service continuity on the fixture | [P04-S01](https://github.com/ndx-au/sleepi/issues/19) |
| [P04-S03](https://github.com/ndx-au/sleepi/issues/21) | Matched Frodo memory and idle CPU samples, Sleepi overhead, click-to-ready latency and power when available | [P04-S02](https://github.com/ndx-au/sleepi/issues/20) |
| [P04-S04](https://github.com/ndx-au/sleepi/issues/22) | Read-only deployment preflight, supervised operator deployment and tested direct-access rollback | [P04-S02](https://github.com/ndx-au/sleepi/issues/20) |
| [P04-S05](https://github.com/ndx-au/sleepi/issues/23) | All three Immich boot policies on Frodo in a booked operator window, including restore from both stable states | [P04-S04](https://github.com/ndx-au/sleepi/issues/22) |
| [P04-S06](https://github.com/ndx-au/sleepi/issues/24) | An actual unattended mobile-client request on the deployed path leaves Immich asleep | [P04-S04](https://github.com/ndx-au/sleepi/issues/22) |
| [P04-S07](https://github.com/ndx-au/sleepi/issues/25) | Measured tradeoff and the operator’s recorded keep, tune or revert qualification decision | [P04-S03](https://github.com/ndx-au/sleepi/issues/21), [P04-S05](https://github.com/ndx-au/sleepi/issues/23), [P04-S06](https://github.com/ndx-au/sleepi/issues/24) |
| [P04-S08](https://github.com/ndx-au/sleepi/issues/26) | Independent phase-exit review of decisive checks, known-bad controls and M2 qualification | [P04-S01](https://github.com/ndx-au/sleepi/issues/19), [P04-S02](https://github.com/ndx-au/sleepi/issues/20), [P04-S03](https://github.com/ndx-au/sleepi/issues/21), [P04-S04](https://github.com/ndx-au/sleepi/issues/22), [P04-S05](https://github.com/ndx-au/sleepi/issues/23), [P04-S06](https://github.com/ndx-au/sleepi/issues/24), [P04-S07](https://github.com/ndx-au/sleepi/issues/25) |

## P05 · Operate managed services from SSH or a browser

**Entry.** M1 cleared its [independent supervised recovery gate](https://github.com/ndx-au/sleepi/issues/18). Use two disposable services on a supervised host. This phase can run alongside P04 because its acceptance depends on daemon behavior and operator interfaces; the household deployment decision remains with M2.

**Outcome.** An operator can use `sleepi tui` over SSH or opt into a central web dashboard. Both list every configured service, explain its current lifecycle state and sleep decision, show the remaining keep-awake time, and offer explicit wake with a per-wake duration. Visitors keep using the original per-service URLs.

**Integrated exit gates**

- With two services in different states, compare both views against daemon observations during sleep, startup, readiness, stopping and failure. Show unknown or stale values explicitly. During loss of daemon contact, a running client reports **daemon unreachable** and disables wake until contact returns.
- Open and refresh both overviews. Lifecycle counts, saved state and idle eligibility stay unchanged. Merely observing a service must not count as traffic that keeps it awake.
- Request the same wake concurrently from both views. Exactly one start occurs on the selected service, the effective hold begins at readiness, and the peer continues serving with zero lifecycle actions. Exercise invalid input and a failed start with recovery.
- With the dashboard disabled by default, existing configurations open no additional network listener. With the dashboard enabled on an operator-selected private access path, its status and controls remain separate from visitor routes. Exercise the installed SSH and browser entry points and document setup, access and diagnosis.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P05-S01](https://github.com/ndx-au/sleepi/issues/27) | Expose a shared live operator view of each configured service | [P03-S04](https://github.com/ndx-au/sleepi/issues/18) |
| [P05-S02](https://github.com/ndx-au/sleepi/issues/28) | Route explicit operator wakes through the existing lifecycle | [P05-S01](https://github.com/ndx-au/sleepi/issues/27) |
| [P05-S03](https://github.com/ndx-au/sleepi/issues/29) | Operate services in the installed SSH terminal menu | [P05-S01](https://github.com/ndx-au/sleepi/issues/27), [P05-S02](https://github.com/ndx-au/sleepi/issues/28) |
| [P05-S04](https://github.com/ndx-au/sleepi/issues/30) | Provide an opt-in operator web dashboard | [P05-S01](https://github.com/ndx-au/sleepi/issues/27), [P05-S02](https://github.com/ndx-au/sleepi/issues/28) |
| [P05-S05](https://github.com/ndx-au/sleepi/issues/31) | Independently verify the operator overview milestone | [P05-S01](https://github.com/ndx-au/sleepi/issues/27), [P05-S02](https://github.com/ndx-au/sleepi/issues/28), [P05-S03](https://github.com/ndx-au/sleepi/issues/29), [P05-S04](https://github.com/ndx-au/sleepi/issues/30) |

## Phase entry and evidence

At each phase entry, map its gates to live GitHub workslice issues using stable Pnn-Snn IDs and dependency links. Record the tested revision, environment, passing observations, known-bad controls and independent review on those issues. [Delivery workflow](AGENTS.md)
