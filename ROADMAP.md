# Sleepi roadmap

**Next suite work.** Enter P19 for the approved [Rust migration](docs/decisions/0015-rust-runtime.md). Existing field gates remain open for cutover.

The [product requirements](PRD.md) define the service contract and operator workflows.

| Milestone | Phases | Qualification |
| --- | --- | --- |
| M0 · Inspect an idle policy | P00 | An operator can evaluate a multi-service configuration from the Python CLI without changing service state. |
| M1 · Operate a supervised prototype | P01–P03, after M0 | Two local services complete independent sleep/wake cycles, explain their decisions and recover according to policy after reboot. |
| M2 · Qualify Immich on Frodo | P04, after M1 | A real upload and background job survive the idle policy, a visitor can wake Immich, and comparable host measurements show whether the resources recovered justify the wait. |
| M3 · Operate managed services from one overview | P05, after M1 | The SSH TUI and optional web dashboard show the same live state and wake only the service the operator selects. |
| M4 · Set up services with a local agent | P06–P07, after M1 and M3 | Install for the current user and run the bundled test service on qualified Unix-like platforms. Set up services under two different managers and hand off from user to system scope using the installed notes. |
| M5 · Qualify developer applications | P08–P10, after P03, P05 and P06 | Operators can sleep an idle application group without interrupting background work and measure whether savings justify the delay. |
| M6 · Coordinate cold starts | P11, after P08 and P09 | Optional admission limits concurrent starts while preserving standalone operation. |
| M7 · Integrate NDU | P12–P16 | Verify installer, status, mesh and release gates. |
| M8 · Constrained links | P17–P18 | Isolate lifecycle decisions and measure portable behavior. |
| M9 · Native Sleepi | P19–P23 | Independent parity, measurements and reversible release precede import. |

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

## P06 · Set up services with a local agent

**Entry.** Use the qualified supervised daemon and operator clients from [P03](https://github.com/ndx-au/sleepi/issues/18) and [P05](https://github.com/ndx-au/sleepi/issues/31). Use a disposable Linux environment with two HTTP services under different managers, such as a user systemd unit and a Docker Compose project. P06 can run alongside the P04 Frodo field trial.

**Outcome.** The installation script installs for the current user and puts the launcher at `~/.local/bin/sleepi`. A fresh install can run the bundled `test` service from `~/.sleepi/config.json` and `~/.sleepi/svc/test/`. The installer leaves `~/.sleepi/AGENTS.md` with test instructions and the manual move to system scope. A local agent can use the project's setup guide to discover other services, write their shell helpers and leave an `AGENTS.md` in each service directory for the next session.

**Integrated exit gates**

- Run the release installer as an ordinary user with and without `~/.local/bin` on `PATH`. Verify the installed command, reported full launcher path and PATH instructions, `~/.sleepi/AGENTS.md`, and the files it describes. Rerun with a configured service, customized notes and edited helper scripts. Verify that the installer preserves them.
- On a fresh install, run the bundled loopback-only `test` service using the default config and the scripts in `~/.sleepi/svc/test/`. Visit the sleeping page, confirm a passive visit leaves it asleep, then wake it, reach readiness and observe an automatic stop after the short test interval. Follow the installed notes to run the check again.
- From an unrelated working directory, exercise the installed daemon, `--check`, TUI and dashboard with `~/.sleepi/config.json` in user scope and `/etc/sleepi/config.json` under the system launcher. Verify that an explicit `--config` wins and that a missing selected default reports its full path. Include a legacy working-directory file and both scoped configs in the fixture so that a wrong selection is observable.
- Give a local agent the guide, the service name and the requested scope. For each setup, verify that the agent identifies the correct manager and target and that the scripts run under the intended account. Confirm that the system account can read the system config and run its helpers, while write access to them stays with administrators. Verify that check mode identifies busy, idle and failed-probe observations without changing lifecycle counts or saved state.
- In disposable trials, hold a service awake during work and on a failed probe. With a fresh idle reading and both timers satisfied, verify exactly one stop. Then wake it deliberately and serve traffic at the same URL after readiness. Repeat for the other service. Verify that each run leaves its peer serving with zero peer lifecycle actions. Use short fixture thresholds.
- Follow `~/.sleepi/AGENTS.md` to move one service to `/etc/sleepi/config.json` and `/etc/sleepi/svc/<service>/`. Verify the paths, ownership and permissions, handoff to the system supervisor, and retained service ID and saved state. Rehearse the documented rollback. Verify that a legacy `sleepi.json` works with `--config` and retains command behavior and state when migrated. From a fresh context, a second agent can locate the config and script paths, repeat the read-only checks and restore direct access from the service notes.
- Have an independent reviewer rerun the decisive checks through the installed entry points. Include known-bad controls for overwritten user files on reinstall, the wrong config root, a wrong lifecycle target, and an idle probe that reports an active service as idle.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P06-S01](https://github.com/ndx-au/sleepi/issues/32) | User installer at `~/.local/bin/sleepi`, PATH reporting, and preservation of existing user files on rerun | [P03-S04](https://github.com/ndx-au/sleepi/issues/18), [P05-S05](https://github.com/ndx-au/sleepi/issues/31) |
| [P06-S02](https://github.com/ndx-au/sleepi/issues/33) | User default, explicit `--config`, system `/etc/sleepi/config.json`, and legacy `sleepi.json` selection | [P06-S01](https://github.com/ndx-au/sleepi/issues/32) |
| [P06-S03](https://github.com/ndx-au/sleepi/issues/34) | Bundled loopback `test` service under `~/.sleepi/` | [P06-S01](https://github.com/ndx-au/sleepi/issues/32), [P06-S02](https://github.com/ndx-au/sleepi/issues/33) |
| [P06-S04](https://github.com/ndx-au/sleepi/issues/35) | Local-agent setup for user systemd and Docker Compose, with per-service `AGENTS.md` and system-scope permissions | [P06-S01](https://github.com/ndx-au/sleepi/issues/32), [P06-S02](https://github.com/ndx-au/sleepi/issues/33) |
| [P06-S05](https://github.com/ndx-au/sleepi/issues/36) | Read-only check, sleep/wake, and peer isolation for both managers | [P06-S04](https://github.com/ndx-au/sleepi/issues/35) |
| [P06-S06](https://github.com/ndx-au/sleepi/issues/37) | User-to-system handoff, rollback, and legacy config migration | [P06-S01](https://github.com/ndx-au/sleepi/issues/32), [P06-S02](https://github.com/ndx-au/sleepi/issues/33), [P06-S04](https://github.com/ndx-au/sleepi/issues/35), [P06-S05](https://github.com/ndx-au/sleepi/issues/36) |
| [P06-S07](https://github.com/ndx-au/sleepi/issues/38) | Independent phase-exit review and known-bad controls | [P06-S01](https://github.com/ndx-au/sleepi/issues/32), [P06-S02](https://github.com/ndx-au/sleepi/issues/33), [P06-S03](https://github.com/ndx-au/sleepi/issues/34), [P06-S04](https://github.com/ndx-au/sleepi/issues/35), [P06-S05](https://github.com/ndx-au/sleepi/issues/36), [P06-S06](https://github.com/ndx-au/sleepi/issues/37) |

## P07 · Qualify Sleepi on Unix-like hosts

**Entry.** P06 passes its installed Linux setup and user-to-system migration gates. That entry is met: [P06-S07](https://github.com/ndx-au/sleepi/issues/38) is closed as completed. The open P04 Frodo trial does not block this phase.

**Outcome.** Qualify the installer and runtime on Linux, macOS, BSD and Linux under WSL. Begin with FreeBSD for BSD and WSL 2 for WSL. Publish the tested OS and Python versions, filesystem requirements and platform-specific supervisor instructions. The current daemon reads a Linux boot ID, so qualification includes the state and recovery work needed for the other platforms.

**Integrated exit gates**

- On each target, run the user installer on a clean account and exercise the documented bundled test service. Verify `--check`, a full sleep/wake cycle, the SSH TUI and the loopback dashboard against the installed daemon and default layout. Exercise the missing-PATH case. Check that an unsupported platform gets a clear installer diagnostic before files are written.
- On the target's local filesystem, verify that daemon and client processes can share status over private Unix sockets, concurrent state writers are excluded, and saved records survive a restart. Test daemon restart on the same boot and the `awake`, `asleep` and `restore` policies across a real host or WSL restart. Record the startup mode and restart boundary used for each platform.
- Verify the move to system scope for each documented supervisor using the absolute config path and runtime identity. Have an independent reviewer rerun decisive installed checks and include controls for a boot ID reused across reboots and an unreachable local status socket.

The Debian coordinator qualifies the Linux slices. Live macOS, FreeBSD, and WSL 2 stay in their own slices until those hosts exist.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P07-S01](https://github.com/ndx-au/sleepi/issues/39) | Portable boot identity, fixture tests, and the decision record for non-Linux recovery | [P06-S07](https://github.com/ndx-au/sleepi/issues/38) |
| [P07-S02](https://github.com/ndx-au/sleepi/issues/40) | Unsupported-platform installer diagnostic with no files written | [P06-S07](https://github.com/ndx-au/sleepi/issues/38) |
| [P07-S03](https://github.com/ndx-au/sleepi/issues/41) | Debian user installer, bundled test, `--check`, sleep/wake, SSH TUI, loopback dashboard, and missing PATH | [P07-S02](https://github.com/ndx-au/sleepi/issues/40) |
| [P07-S04](https://github.com/ndx-au/sleepi/issues/42) | Debian Unix sockets, state locking, saved records, and same-boot restart | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S03](https://github.com/ndx-au/sleepi/issues/41) |
| [P07-S05](https://github.com/ndx-au/sleepi/issues/45) | Debian `awake`, `asleep`, and `restore` across a real restart boundary | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S04](https://github.com/ndx-au/sleepi/issues/42), [P07-S07](https://github.com/ndx-au/sleepi/issues/44) |
| [P07-S06](https://github.com/ndx-au/sleepi/issues/43) | Debian systemd system-scope handoff with the absolute config path and runtime identity | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S03](https://github.com/ndx-au/sleepi/issues/41) |
| [P07-S07](https://github.com/ndx-au/sleepi/issues/44) | Publish tested OS, Python, filesystem, and supervisor facts from in-repo evidence | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S02](https://github.com/ndx-au/sleepi/issues/40), [P07-S03](https://github.com/ndx-au/sleepi/issues/41), [P07-S04](https://github.com/ndx-au/sleepi/issues/42), [P07-S06](https://github.com/ndx-au/sleepi/issues/43) |
| [P07-S08](https://github.com/ndx-au/sleepi/issues/46) | Live macOS qualification of the installed gates and system-scope handoff | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S02](https://github.com/ndx-au/sleepi/issues/40), [P07-S07](https://github.com/ndx-au/sleepi/issues/44) |
| [P07-S09](https://github.com/ndx-au/sleepi/issues/47) | Live FreeBSD qualification, the first BSD target | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S02](https://github.com/ndx-au/sleepi/issues/40), [P07-S07](https://github.com/ndx-au/sleepi/issues/44) |
| [P07-S10](https://github.com/ndx-au/sleepi/issues/48) | Live WSL 2 qualification, the first WSL target | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S02](https://github.com/ndx-au/sleepi/issues/40), [P07-S07](https://github.com/ndx-au/sleepi/issues/44) |
| [P07-S11](https://github.com/ndx-au/sleepi/issues/49) | Independent phase-exit review, including a reused boot ID and an unreachable status socket | [P07-S01](https://github.com/ndx-au/sleepi/issues/39), [P07-S02](https://github.com/ndx-au/sleepi/issues/40), [P07-S03](https://github.com/ndx-au/sleepi/issues/41), [P07-S04](https://github.com/ndx-au/sleepi/issues/42), [P07-S05](https://github.com/ndx-au/sleepi/issues/45), [P07-S06](https://github.com/ndx-au/sleepi/issues/43), [P07-S07](https://github.com/ndx-au/sleepi/issues/44), [P07-S08](https://github.com/ndx-au/sleepi/issues/46), [P07-S09](https://github.com/ndx-au/sleepi/issues/47), [P07-S10](https://github.com/ndx-au/sleepi/issues/48) |

## P08 · Prove a developer service can sleep safely

**Entry.** M5 starts from P03 recovery, P05 operator views and P06 setup on Linux. Start here even if P04 or P07 awaits external evidence. Use a disposable document conversion service with a queue and a worker. No live service changes are required.

**Compose in this order**

1. Build a repeatable fixture with upload, asynchronous conversion and download. Include a client that disconnects after enqueueing work and an unattended API caller that cannot click a wake page.
2. Exercise the existing command or HTTP probe and shared policy through `sleepi --check` and the running proxy. Include queued jobs, active workers, transfers and direct routes in the setup assessment. Missing, stale or failed activity data must keep the service awake. Flag unobservable work or incompatible clients as blockers to enabling automatic sleep.
3. Recheck activity and request vetoes immediately before stopping. Explain the decision in existing operator views without waking the service. Exercise a request arriving between the poll and the stop.
4. Independently demonstrate the failure of an HTTP-only idle check when the queue outlives the request. Verify that a failed probe, active job and transfer each prevent sleep, and that one stop occurs after all conditions clear.

**Exit.** Run through the installed CLI and proxy. Preserve every accepted job and verify its output. Record decision reasons, stop counts and a complete manual wake cycle including readiness failure and retry.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P08-S01](https://github.com/ndx-au/sleepi/issues/50) | Build a disposable queued document conversion service | [P03-S04](https://github.com/ndx-au/sleepi/issues/18), [P05-S05](https://github.com/ndx-au/sleepi/issues/31), [P06-S07](https://github.com/ndx-au/sleepi/issues/38) |
| [P08-S02](https://github.com/ndx-au/sleepi/issues/51) | Check background work and block unsafe onboarding | [P08-S01](https://github.com/ndx-au/sleepi/issues/50) |
| [P08-S03](https://github.com/ndx-au/sleepi/issues/52) | Recheck work and request vetoes at shutdown and explain decisions | [P08-S02](https://github.com/ndx-au/sleepi/issues/51) |
| [P08-S04](https://github.com/ndx-au/sleepi/issues/53) | Independently verify job survival and manual wake through the installed proxy | [P08-S01](https://github.com/ndx-au/sleepi/issues/50), [P08-S02](https://github.com/ndx-au/sleepi/issues/51), [P08-S03](https://github.com/ndx-au/sleepi/issues/52) |

## P09 · Manage an application group as one service

**Entry.** M5, after P08. Start with a disposable Compose application using the existing service scripts. Keep standalone service configurations working without Docker.

- Define ownership for the application, worker and dependencies. Exclude shared databases and unrelated services. Check restart policies, alternate routes and background schedules during setup. Refuse an ambiguous group before issuing commands.
- Start owned dependencies in readiness order and stop in reverse order after the group is idle. Preserve volumes. Coalesce simultaneous wake requests, expose partial failures and reconcile actual state after a daemon restart or host reboot.
- Document a reversible setup and return to the original upstream, service state and restart policies. Keep operator views passive and distinguish group readiness from a running container.

**Exit.** Independent tests cover a busy worker behind an idle frontend, one failed dependency, concurrent wake requests, interrupted shutdown and reboot. Assert exactly one start per required member, zero shared-service stops and intact persisted data. A frontend-only check must fail the busy-worker case.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P09-S01](https://github.com/ndx-au/sleepi/issues/54) | Define and validate reversible Compose group ownership | [P06-S07](https://github.com/ndx-au/sleepi/issues/38), [P08-S02](https://github.com/ndx-au/sleepi/issues/51) |
| [P09-S02](https://github.com/ndx-au/sleepi/issues/55) | Start and stop owned members in readiness order | [P09-S01](https://github.com/ndx-au/sleepi/issues/54), [P08-S03](https://github.com/ndx-au/sleepi/issues/52) |
| [P09-S03](https://github.com/ndx-au/sleepi/issues/56) | Recover interrupted group transitions against actual member state | [P09-S02](https://github.com/ndx-au/sleepi/issues/55), [P03-S04](https://github.com/ndx-au/sleepi/issues/18) |
| [P09-S04](https://github.com/ndx-au/sleepi/issues/57) | Independently verify the disposable Compose group lifecycle | [P08-S04](https://github.com/ndx-au/sleepi/issues/53), [P09-S01](https://github.com/ndx-au/sleepi/issues/54), [P09-S02](https://github.com/ndx-au/sleepi/issues/55), [P09-S03](https://github.com/ndx-au/sleepi/issues/56) |

## P10 · Measure whether sleeping a developer application pays off

**Entry.** M5, after P08 for a single service or P09 for a group. Reuse the P04 trial method in a separate developer-service report. Keep the Immich decision independent.

1. Automate matched awake and asleep windows and a repeatable cold-start workload. Include proxy overhead, available host memory, idle CPU, peak wake memory, disk reads, failed requests and click-to-ready p50/p95 with sample counts. Reject missing observations or unmatched workloads.
2. Before a live trial, agree on acceptable wake latency, minimum savings, workload, cycle count and rollback triggers. Require operator selection of a compatible service and approval for routing changes. Run checks during real work before enabling sleep. Exercise a wake during a build and restore the previous route and service state in a rollback rehearsal.
3. Independently review a keep, tune or revert decision. Require zero interrupted jobs and a reproducible comparison. Demonstrate that omitting proxy overhead or losing a job invalidates the report.

**Exit.** Publish only sanitized results. Leave live qualification open if service access or the operator decision is missing. A well-supported revert is a valid trial outcome.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P10-S01](https://github.com/ndx-au/sleepi/issues/58) | Automate matched developer workload windows and cold wake measurements | [P08-S01](https://github.com/ndx-au/sleepi/issues/50) |
| [P10-S02](https://github.com/ndx-au/sleepi/issues/59) | Qualify an approved developer service and rehearse rollback | [P08-S04](https://github.com/ndx-au/sleepi/issues/53), [P10-S01](https://github.com/ndx-au/sleepi/issues/58) |
| [P10-S03](https://github.com/ndx-au/sleepi/issues/60) | Independently review the developer keep, tune or revert decision | [P10-S01](https://github.com/ndx-au/sleepi/issues/58), [P10-S02](https://github.com/ndx-au/sleepi/issues/59) |

## P11 · Coordinate cold starts with an optional resource governor

**Entry.** M6, after P08 and P09. Start with a fake local provider while P10 is in the field. Align with the versioned lease examples from Resource Cop P12. No build-time dependency on that repository.

- Keep admission disabled by default. Route explicit wake requests from the proxy, CLI and operator views through one decision path. Coalesce requests for the same service before acquiring capacity. Never acquire a lease on a passive status refresh.
- For different services, honor retry delays within a bounded wait. Show the reason and allow cancellation. Release on readiness, failure or cancellation. Handle provider loss, expired leases and restarts without duplicate starts or indefinite waits. Document and test an explicit unavailable-provider policy. Resource pressure alone can never authorize shutdown.
- Verify standalone behavior and provider conformance separately. For the paired trial, record both revisions, start two distinct services against one slot, then interrupt a lease holder and demonstrate recovery.

**Exit.** Independent tests catch duplicate starts and leaked leases. Require one startup at a time in the paired trial, a visible wait and eventual recovery. Keep the real pairing as an external gate if the provider is unavailable. It must not block standalone delivery.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P11-S01](https://github.com/ndx-au/sleepi/issues/61) | Document versioned startup leases and simulate a local provider | [P05-S03](https://github.com/ndx-au/sleepi/issues/29), [P05-S04](https://github.com/ndx-au/sleepi/issues/30) |
| [P11-S02](https://github.com/ndx-au/sleepi/issues/62) | Serialize explicit wake requests through optional capacity admission | [P11-S01](https://github.com/ndx-au/sleepi/issues/61) |
| [P11-S03](https://github.com/ndx-au/sleepi/issues/63) | Recover startup capacity on failure, cancellation and restart | [P11-S02](https://github.com/ndx-au/sleepi/issues/62), [P03-S04](https://github.com/ndx-au/sleepi/issues/18) |
| [P11-S04](https://github.com/ndx-au/sleepi/issues/64) | Independently verify standalone and simulated admission behavior | [P11-S01](https://github.com/ndx-au/sleepi/issues/61), [P11-S02](https://github.com/ndx-au/sleepi/issues/62), [P11-S03](https://github.com/ndx-au/sleepi/issues/63) |
| [P11-S05](https://github.com/ndx-au/sleepi/issues/65) | Qualify paired Resource Cop admission and independently review P11 exit | [P08-S04](https://github.com/ndx-au/sleepi/issues/53), [P09-S04](https://github.com/ndx-au/sleepi/issues/57), [P11-S04](https://github.com/ndx-au/sleepi/issues/64) |

## Phase entry and evidence

At each phase entry, map its gates to live GitHub workslice issues using stable Pnn-Snn IDs and dependency links. Record the tested revision, environment, passing observations, known-bad controls and independent review on those issues. [Delivery workflow](AGENTS.md)


## M7 · NDU integration and public beta

P12–P16 · [Product requirements](PRD.md). Start at P12. At phase entry, search live issues and compose the phase’s Pnn-Snn mappings with dependencies, observable acceptance and independent verification. Keep earlier external gates open. Continue independent work when a trial or sibling blocks integration. Use pinned fixtures first, then record live versions, negative controls, platform limits and operator evidence separately. No visibility changes, production deployment, trial restarts or live workload actions during development.

NDU owns release assembly, shared assets and meshd. Start with ndx-au/ndu revision 09d0941, protocol/README.md and protocol/examples/summary.json, or equivalent local fixtures. Follow the versioned NDU P02 contract once published. Standalone builds and tests must work without private dependencies. Mesh summaries are untrusted and read-only. Support approved LAN and tailnet interfaces only, no app login, no wildcard exposure, no raw provider data and no remote control. Gate public beta on the PRD review and all applicable acceptance evidence.

## P12 · First run and configuration recovery

**M7 entry.** Independent of outstanding operator trials. Start from an empty disposable HOME.

**Outcome.** Implement sleepi init and sleepi init --guide. Generate a validated loopback example with explicit paths and no automatic workload execution. Distinguish missing, malformed, unreadable and ready configuration. Show the actual path, next command and wiki. Keep a configured bare invocation serving.

**Exit gates.** Prove no implicit listeners, probes or lifecycle actions during setup, safe permissions, atomic writes, cancellation and idempotence. Never overwrite user changes. Verify --check and NDU deferred activation with a disposable service.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P12-S01](https://github.com/ndx-au/sleepi/issues/67) | Generate a validated loopback example with `sleepi init`, explicit paths, safe permissions, atomic writes and no automatic workload, listeners, probes or lifecycle actions | None |
| [P12-S02](https://github.com/ndx-au/sleepi/issues/69) | `sleepi init --guide` and recovery diagnostics for missing, malformed, unreadable and ready configuration with path, next command and wiki | [P12-S01](https://github.com/ndx-au/sleepi/issues/67) |
| [P12-S03](https://github.com/ndx-au/sleepi/issues/70) | Cancellable, idempotent init that never overwrites user changes | [P12-S01](https://github.com/ndx-au/sleepi/issues/67) |
| [P12-S04](https://github.com/ndx-au/sleepi/issues/74) | Configured bare invocation serves; verify `--check` and NDU deferred activation with a disposable service | [P12-S01](https://github.com/ndx-au/sleepi/issues/67), [P12-S02](https://github.com/ndx-au/sleepi/issues/69) |
| [P12-S05](https://github.com/ndx-au/sleepi/issues/75) | Independent phase-exit verification of all integrated gates and known-bad controls | [P12-S01](https://github.com/ndx-au/sleepi/issues/67), [P12-S02](https://github.com/ndx-au/sleepi/issues/69), [P12-S03](https://github.com/ndx-au/sleepi/issues/70), [P12-S04](https://github.com/ndx-au/sleepi/issues/74) |

## P13 · Passive status and cancellation eligibility

**M7 entry.** Existing lifecycle fixtures suffice. Independent of P12.

**Outcome.** Expose versioned local status with explicit pending wait identity, generation, eligibility and reasons. Revalidate on confirmed cancellation. Provide documented supported, unsupported and stale examples for Ops Man.

**Exit gates.** Demonstrate zero wake or idle reset on reads, exactly one cancellation for a matching eligible wait, and rejection after expiry, identity change, race or duplicate. Preserve transfer veto and background work.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P13-S01](https://github.com/ndx-au/sleepi/issues/68) | Expose versioned local status with pending wait identity, generation, eligibility and reasons | [P05-S01](https://github.com/ndx-au/sleepi/issues/27), [P11-S04](https://github.com/ndx-au/sleepi/issues/64) |
| [P13-S02](https://github.com/ndx-au/sleepi/issues/71) | Revalidate confirmed cancellation against pending wait eligibility | [P13-S01](https://github.com/ndx-au/sleepi/issues/68) |
| [P13-S03](https://github.com/ndx-au/sleepi/issues/72) | Document Ops Man supported, unsupported and stale status examples | [P13-S01](https://github.com/ndx-au/sleepi/issues/68), [P13-S02](https://github.com/ndx-au/sleepi/issues/71) |
| [P13-S04](https://github.com/ndx-au/sleepi/issues/73) | Independently verify passive status and cancellation eligibility gates | [P13-S01](https://github.com/ndx-au/sleepi/issues/68), [P13-S02](https://github.com/ndx-au/sleepi/issues/71), [P13-S03](https://github.com/ndx-au/sleepi/issues/72), [P08-S04](https://github.com/ndx-au/sleepi/issues/53) |

## P14 · Service summary for mesh

**M7 entry.** P13 and NDU P02 fixtures.

**Outcome.** Expose opt-in aggregate counts via meshd without revealing service names, ports, URLs, queue contents or actions. Keep proxy and admission independent.

**Exit gates.** Verify absent and stale providers remain unknown. Inject a failed peer during a transfer and a cold start. No new listeners by default and no remote wake, cancel or sleep path.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P14-S01](https://github.com/ndx-au/sleepi/issues/76) | Versioned opt-in aggregate awake/asleep counts without names, ports, URLs, queue contents or actions | [P13-S04](https://github.com/ndx-au/sleepi/issues/73) (P13 exit review must pass); NDU `09d0941` fixtures |
| [P14-S02](https://github.com/ndx-au/sleepi/issues/77) | Explicit opt-in meshd publication; absent and stale remain unknown; no new listeners by default | [P14-S01](https://github.com/ndx-au/sleepi/issues/76) |
| [P14-S03](https://github.com/ndx-au/sleepi/issues/78) | Failed peer during transfer and cold start; proxy and admission independence; no remote wake, cancel or sleep | [P14-S01](https://github.com/ndx-au/sleepi/issues/76), [P14-S02](https://github.com/ndx-au/sleepi/issues/77) |
| [P14-S04](https://github.com/ndx-au/sleepi/issues/79) | Independent phase-exit verification of all integrated gates and known-bad controls | [P14-S01](https://github.com/ndx-au/sleepi/issues/76), [P14-S02](https://github.com/ndx-au/sleepi/issues/77), [P14-S03](https://github.com/ndx-au/sleepi/issues/78) |

## P15 · Python baseline and Rust decision

**M7 entry.** Prepare the harness now. Assess cutover after existing field trials and P12–P14.

**Outcome.** Measure idle CPU, RSS, request overhead, streaming correctness, concurrency, wake-to-readiness and install burden. Compare Python with the Rust candidate before promoting it.

**Exit gates.** Use matched traces, full regression coverage and failure cases including reboot recovery, admission and active uploads. Separate dependency startup time from application readiness. Require operator review and measured benefit before native cutover.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P15-S01](https://github.com/ndx-au/sleepi/issues/81) | Matched-trace harness for idle CPU, RSS and request overhead on disposable fixtures | None (harness prep; no field-trial wait) |
| [P15-S02](https://github.com/ndx-au/sleepi/issues/82) | Streaming correctness and concurrency measurements under the baseline harness | [P15-S01](https://github.com/ndx-au/sleepi/issues/81) |
| [P15-S03](https://github.com/ndx-au/sleepi/issues/83) | Wake-to-readiness timing that separates dependency startup from application readiness | [P15-S01](https://github.com/ndx-au/sleepi/issues/81) |
| [P15-S04](https://github.com/ndx-au/sleepi/issues/84) | Python install-burden measurement on a disposable user install | [P06-S07](https://github.com/ndx-au/sleepi/issues/38) |
| [P15-S05](https://github.com/ndx-au/sleepi/issues/85) | Matched-trace failure pack for reboot recovery, admission and active uploads | [P15-S01](https://github.com/ndx-au/sleepi/issues/81), [P15-S02](https://github.com/ndx-au/sleepi/issues/82), [P15-S03](https://github.com/ndx-au/sleepi/issues/83) |
| [P15-S06](https://github.com/ndx-au/sleepi/issues/86) | Record the approved Rust direction and evaluate cutover evidence under ADR 0015 | [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85); blocked on [P04-S07](https://github.com/ndx-au/sleepi/issues/25), [P10-S03](https://github.com/ndx-au/sleepi/issues/60), [P12-S05](https://github.com/ndx-au/sleepi/issues/75), [P13-S04](https://github.com/ndx-au/sleepi/issues/73), [P14-S04](https://github.com/ndx-au/sleepi/issues/79); requires the live evidence in [P18-S03](https://github.com/ndx-au/sleepi/issues/102) and its delivery through [P18-S04](https://github.com/ndx-au/sleepi/issues/103) |
| [P15-S07](https://github.com/ndx-au/sleepi/issues/87) | Independent phase-exit verification of all integrated gates and known-bad controls | [P15-S01](https://github.com/ndx-au/sleepi/issues/81), [P15-S02](https://github.com/ndx-au/sleepi/issues/82), [P15-S03](https://github.com/ndx-au/sleepi/issues/83), [P15-S04](https://github.com/ndx-au/sleepi/issues/84), [P15-S05](https://github.com/ndx-au/sleepi/issues/85), [P15-S06](https://github.com/ndx-au/sleepi/issues/86) |

## P16 · Public beta qualification

**M7 entry.** P12–P14 and relevant existing platform and service trials. Qualify the shipping runtime until P22 clears native cutover.

**Outcome.** Reconcile standalone, user and system setup, boot policy, service manager behavior and actual CLI and wiki examples.

**Exit gates.** Test upgrade and rollback with existing state, direct access recovery, platform matrix and independent review. Publish explicit gaps ([public-beta gap ledger](docs/public-beta-gap-ledger.md)). Never treat lab fixtures as completed operator trials.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P16-S01](https://github.com/ndx-au/sleepi/issues/89) | Reconcile standalone, user and system setup paths, boot policy (`awake`, `asleep`, `restore`) and service-manager behavior on disposable local fixtures | [P06-S07](https://github.com/ndx-au/sleepi/issues/38), [P07-S07](https://github.com/ndx-au/sleepi/issues/44), [P12-S04](https://github.com/ndx-au/sleepi/issues/74) (eligible now; beta readiness awaits [P12-S05](https://github.com/ndx-au/sleepi/issues/75), [P14-S04](https://github.com/ndx-au/sleepi/issues/79)) |
| [P16-S02](https://github.com/ndx-au/sleepi/issues/90) | Reconcile CLI usage and shipped examples against the installed binary; pin Neon wiki ownership and pointer-only verification | [P16-S01](https://github.com/ndx-au/sleepi/issues/89), [P12-S02](https://github.com/ndx-au/sleepi/issues/69) |
| [P16-S03](https://github.com/ndx-au/sleepi/issues/91) | Local upgrade and rollback fixtures preserving existing configuration and durable service state | [P16-S01](https://github.com/ndx-au/sleepi/issues/89) |
| [P16-S04](https://github.com/ndx-au/sleepi/issues/92) | Direct-access recovery rehearsal on disposable loopback fixtures without destroying durable state | [P16-S03](https://github.com/ndx-au/sleepi/issues/91), [P03-S03](https://github.com/ndx-au/sleepi/issues/17) |
| [P16-S05](https://github.com/ndx-au/sleepi/issues/93) | Publish explicit public-beta gap ledger separating lab/fixture passes from open operator/platform trials and in-repo readiness checks | [P16-S01](https://github.com/ndx-au/sleepi/issues/89)–[P16-S04](https://github.com/ndx-au/sleepi/issues/92) |
| [P16-S06](https://github.com/ndx-au/sleepi/issues/94) | Public-beta platform matrix (Debian baseline plus live macOS, FreeBSD and WSL 2 qualification) and unsupported-platform diagnostic | [P16-S05](https://github.com/ndx-au/sleepi/issues/93); blocked on [P07-S08](https://github.com/ndx-au/sleepi/issues/46)–[P07-S11](https://github.com/ndx-au/sleepi/issues/49) |
| [P16-S07](https://github.com/ndx-au/sleepi/issues/95) | Incorporate live Frodo Immich and approved developer-service operator trial evidence into public-beta readiness | [P16-S05](https://github.com/ndx-au/sleepi/issues/93); blocked on [P04-S04](https://github.com/ndx-au/sleepi/issues/22)–[P04-S08](https://github.com/ndx-au/sleepi/issues/26), [P10-S02](https://github.com/ndx-au/sleepi/issues/59)–[P10-S03](https://github.com/ndx-au/sleepi/issues/60) |
| [P16-S08](https://github.com/ndx-au/sleepi/issues/96) | Independent phase-exit verification of all integrated public-beta qualification gates and known-bad controls | [P16-S01](https://github.com/ndx-au/sleepi/issues/89)–[P16-S07](https://github.com/ndx-au/sleepi/issues/95); precursors [P12-S05](https://github.com/ndx-au/sleepi/issues/75), [P13-S04](https://github.com/ndx-au/sleepi/issues/73), [P14-S04](https://github.com/ndx-au/sleepi/issues/79) |

## M8 · Reliable telemetry on constrained links

Use the [NDU contract](https://github.com/ndx-au/ndu/tree/main/protocol) and [P07–P08 fleet tests](https://github.com/ndx-au/ndu/blob/main/ROADMAP.md). Pin a revision for reproducible checks. Keep mesh off by default. At phase entry, reconcile existing issues before mapping new slices. Run independent fixture checks while live dependencies are pending. Record sanitized evidence and exact revisions separately for simulations and real hosts. Preserve existing trial, release and human visibility gates.

## P17 · Lifecycle isolation during telemetry loss

**M8 entry.** Start with P13–P14 and pin NDU freshness vectors. Keep mesh publication optional and local policy authoritative.

**Outcome.** Carry sample age through aggregate export without resetting the timestamp on retry. Distinguish absent, stale, expired and empty service sets. Test peer churn while local activity, cancellation and idle timers change.

**Exit gates.** Replay identical local activity with mesh disabled, healthy, stalled, replaying and disconnected. Assert identical wake, sleep and cancellation decisions, no extra starts, no service identifiers on the wire and bounded exporter overhead. Verify recovery on the next valid sample.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P17-S01](https://github.com/ndx-au/sleepi/issues/97) | Pin NDU `1a5dc00` freshness vectors in-repo, preserve monotonic sample age across export retries, and distinguish `absent`, `stale`, `expired` and `empty` service sets | [P13-S04](https://github.com/ndx-au/sleepi/issues/73), [P14-S04](https://github.com/ndx-au/sleepi/issues/79) |
| [P17-S02](https://github.com/ndx-au/sleepi/issues/98) | Isolate peer churn while local activity, cancellation and idle timers change; 5-state replay (`disabled`, `healthy`, `stalled`, `replaying`, `disconnected`) with identical decisions, zero extra starts, zero wire identifiers, bounded overhead and recovery on next valid sample | [P17-S01](https://github.com/ndx-au/sleepi/issues/97) |
| [P17-S03](https://github.com/ndx-au/sleepi/issues/99) | Independent phase-exit verification of all integrated P17 gates and known-bad controls | [P17-S01](https://github.com/ndx-au/sleepi/issues/97), [P17-S02](https://github.com/ndx-au/sleepi/issues/98) |

## P18 · Portable field evidence and runtime decision

**M8 entry.** Use P17 and existing P04, P07 and P10 operator checklists. Keep real service activity opt-in.

**Outcome.** Provide a repeatable macOS lifecycle rehearsal with a disposable service, including system sleep, resume, lost network and interrupted shutdown. Capture sanitized CPU, memory, startup and wake latency alongside Linux results.

**Exit gates.** Repeat on approved hosts, record cleanup and preserve missing-platform gaps. If a trial host retires, document the replacement baseline and restart only with approval. Feed evidence into #86 and #87 before switching the shipping runtime. Retain #94–#96 for beta review.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P18-S01](https://github.com/ndx-au/sleepi/issues/100) | Repeatable portable / macOS lifecycle rehearsal harness & scripts with a disposable loopback service (system sleep, resume, lost network, interrupted shutdown, post-run cleanup verification; testable locally with simulated hooks on Linux) | [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85), [P07-S07](https://github.com/ndx-au/sleepi/issues/44); aligns with [P17-S03](https://github.com/ndx-au/sleepi/issues/99) |
| [P18-S02](https://github.com/ndx-au/sleepi/issues/101) | Sanitized cross-platform evidence capture & Linux baseline comparison report (CPU, memory, startup, wake latency alongside `P15` Linux results), host-retirement / replacement-baseline protocol, and missing-platform gap preservation | [P18-S01](https://github.com/ndx-au/sleepi/issues/100), [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85), [P07-S07](https://github.com/ndx-au/sleepi/issues/44) |
| [P18-S03](https://github.com/ndx-au/sleepi/issues/102) | Execute repeatable lifecycle rehearsal on live macOS and approved trial hosts, record cleanup, apply replacement-baseline protocol if needed, and preserve remaining platform gaps | [P18-S01](https://github.com/ndx-au/sleepi/issues/100), [P18-S02](https://github.com/ndx-au/sleepi/issues/101), [P17-S03](https://github.com/ndx-au/sleepi/issues/99); blocked on [P07-S08](https://github.com/ndx-au/sleepi/issues/46)–[P07-S10](https://github.com/ndx-au/sleepi/issues/48), [P04-S04](https://github.com/ndx-au/sleepi/issues/22)–[P04-S08](https://github.com/ndx-au/sleepi/issues/26), [P10-S02](https://github.com/ndx-au/sleepi/issues/59)–[P10-S03](https://github.com/ndx-au/sleepi/issues/60) |
| [P18-S04](https://github.com/ndx-au/sleepi/issues/103) | Feed sanitized portable and field evidence into [P15-S06](https://github.com/ndx-au/sleepi/issues/86) and [P15-S07](https://github.com/ndx-au/sleepi/issues/87) before switching the shipping runtime, while retaining [P16-S06](https://github.com/ndx-au/sleepi/issues/94)–[P16-S08](https://github.com/ndx-au/sleepi/issues/96) for public-beta review | [P18-S02](https://github.com/ndx-au/sleepi/issues/101), [P18-S03](https://github.com/ndx-au/sleepi/issues/102); blocked on live host trials |
| [P18-S05](https://github.com/ndx-au/sleepi/issues/104) | Independent phase-exit verification of all integrated P18 gates and known-bad controls | [P18-S01](https://github.com/ndx-au/sleepi/issues/100)–[P18-S04](https://github.com/ndx-au/sleepi/issues/103) |

## M9 · Native Sleepi

**Shipping decision.** Alpha.4 ships the Rust binary after the verified P23 and
P24 candidate. The Python implementation remains the migration and recovery
reference. Alpha publication leaves native fleet, operator, beta and workspace
qualification open. See the [migration guide](docs/native-alpha-migration.md).

Compose issues at phase entry. Use ADR 0015 for scope and retain the existing operator trials. Run Rust builds on the designated Debian proxy, serializing jobs per host. Defer expensive checks if it is unavailable. No live workload changes or release promotion without operator approval.

## P19 · Freeze the Python contract

**M9 entry.** Start from the verified M8 reference and P15 harness. Inventory all public commands, endpoints, configuration versions, hooks, service files, local state and upgrade behavior. Add the MIT Rust package alongside Python with the suite toolchain.

**Exit gates.** Replay deterministic traces against Python twice and compare normalized output. Prove the comparison rejects a changed exit code, dropped body byte, premature stop and duplicate wake. Record cold and warm baselines and fixture provenance.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P19-S01](https://github.com/ndx-au/sleepi/issues/105) | Inventory all public commands, endpoints, configuration versions, hooks, service files, local state, and upgrade behavior at `2bf28fc`, and add the MIT-licensed Rust crate alongside Python using `rustc 1.97.1` / `cargo 1.97.1` | Frozen `2bf28fc` reference; [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85) |
| [P19-S02](https://github.com/ndx-au/sleepi/issues/106) | Deterministic black-box differential trace harness with double Python replay, normalized comparison, fault-injection rejection proofs (changed exit code, dropped body byte, premature stop, duplicate wake), cold/warm baselines, and fixture provenance | [P19-S01](https://github.com/ndx-au/sleepi/issues/105), [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85) |
| [P19-S03](https://github.com/ndx-au/sleepi/issues/107) | Independent phase-exit verification of all integrated P19 gates and known-bad controls | [P19-S01](https://github.com/ndx-au/sleepi/issues/105), [P19-S02](https://github.com/ndx-au/sleepi/issues/106) |

## P20 · Native policy and lifecycle engine

**M9 entry.** P19. Port configuration, policy, activity signals, scheduling, command adapters, admission, eligibility, persistence and recovery. Isolate time and external effects behind testable interfaces.

**Exit gates.** Compare ordered actions and stored state with Python across concurrent requests, cancellation races, restart, failed probes, lost capacity, active transfers and telemetry expiry. Verify one wake per burst, no premature stop and safe recovery from partial writes.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P20-S01](https://github.com/ndx-au/sleepi/issues/108) | Port configuration discovery/validation/defaults, activity probes, shutdown policy, and testable time/effect interfaces to Rust | [P19-S03](https://github.com/ndx-au/sleepi/issues/107) (P19 exit review must pass) |
| [P20-S02](https://github.com/ndx-au/sleepi/issues/109) | Port durable state persistence, directory locking, boot identity, restart recovery, and partial-write safety to Rust | [P20-S01](https://github.com/ndx-au/sleepi/issues/108) |
| [P20-S03](https://github.com/ndx-au/sleepi/issues/110) | Port command adapters, startup capacity admission, cancellation eligibility, and lifecycle scheduling engine to Rust | [P20-S01](https://github.com/ndx-au/sleepi/issues/108), [P20-S02](https://github.com/ndx-au/sleepi/issues/109) |
| [P20-S04](https://github.com/ndx-au/sleepi/issues/111) | Differential comparison of ordered actions and stored state between Python (`2bf28fc`) and Rust across concurrent requests, cancellation races, restart, failed probes, lost capacity, active transfers, and telemetry expiry; verify one wake per burst, no premature stop, and partial-write recovery | [P20-S01](https://github.com/ndx-au/sleepi/issues/108), [P20-S02](https://github.com/ndx-au/sleepi/issues/109), [P20-S03](https://github.com/ndx-au/sleepi/issues/110), [P19-S02](https://github.com/ndx-au/sleepi/issues/106) |
| [P20-S05](https://github.com/ndx-au/sleepi/issues/112) | Independent phase-exit verification of all integrated P20 gates and known-bad controls | [P20-S01](https://github.com/ndx-au/sleepi/issues/108), [P20-S02](https://github.com/ndx-au/sleepi/issues/109), [P20-S03](https://github.com/ndx-au/sleepi/issues/110), [P20-S04](https://github.com/ndx-au/sleepi/issues/111) |

## P21 · Native interfaces and supervision

**M9 entry.** P20. Deliver operator commands, HTTP proxy, streaming, dashboard, TUI, setup, demo, passive snapshots, mesh summaries and service integration. Keep installation opt-in for comparisons.

**Exit gates.** Exercise all P19 contracts end to end, including backpressure, disconnects, malformed inputs and unavailable providers. Compare real response bytes and service effects. Demonstrate a clean install and demo on a host without Python and preserve existing configuration.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P21-S01](https://github.com/ndx-au/sleepi/issues/113) | Native CLI operator commands (`--check`, `init`, `init --guide`, `status`, `summary`, `wake`, `cancel`, `tui`, `dashboard`, bare daemon), passive Unix-socket snapshots (`.sock`, `.op`), and opt-in mesh summaries (`summary-v1` + sample-age preservation + privacy fail-closed) | [P20-S05](https://github.com/ndx-au/sleepi/issues/112) |
| [P21-S02](https://github.com/ndx-au/sleepi/issues/114) | Native HTTP front-door proxy, streaming upload/response fidelity, WebSocket upgrade relay & request-veto exclusion, wake page & admission deduplication, backpressure/disconnect handling, opt-in web dashboard, and SSH TUI | [P21-S01](https://github.com/ndx-au/sleepi/issues/113) |
| [P21-S03](https://github.com/ndx-au/sleepi/issues/115) | Native setup (`sleepi init`), Python-free bundled `test` demo service, opt-in native installation/service integration preserving existing config, and end-to-end differential parity against Python (`2bf28fc`) across response bytes, service effects, backpressure/disconnects, malformed inputs, unavailable providers, and clean Python-free install + demo | [P21-S01](https://github.com/ndx-au/sleepi/issues/113), [P21-S02](https://github.com/ndx-au/sleepi/issues/114), [P19-S02](https://github.com/ndx-au/sleepi/issues/106) |
| [P21-S04](https://github.com/ndx-au/sleepi/issues/116) | Independent phase-exit verification of all integrated P21 gates and known-bad controls | [P21-S01](https://github.com/ndx-au/sleepi/issues/113), [P21-S02](https://github.com/ndx-au/sleepi/issues/114), [P21-S03](https://github.com/ndx-au/sleepi/issues/115) |

## P22 · Differential qualification and reversible alpha

**M9 entry.** P21. Reuse P15–P18 evidence and retain operator-only gates. Measure matched CPU, RSS, startup, wake latency, throughput and installation cost on the same hardware. Publish sanitized platform results and document regressions. [P23](#p23--native-startup-cancellation-parity-and-linux-evidence) owns forward remediation for reviewed local defects F05 and F06. P22 retains its existing mappings and acceptance gates.

**Exit gates.** Require independent review of contract differences, real platform evidence, a successful upgrade and rollback rehearsal including state restoration, and explicit operator acceptance. Coordinate native alpha packaging with NDU. Preserve the reference tag and migration notes. Hand off the tested revision for workspace import only after these gates pass.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P22-S01](https://github.com/ndx-au/sleepi/issues/117) | Matched Linux Python-vs-Rust measurements on the same hardware (CPU, RSS, startup, wake latency, throughput, installation cost) reusing P15–P18 harnesses, sanitized Linux report, and contract-difference / regression log | [P21-S04](https://github.com/ndx-au/sleepi/issues/116) (P21 exit review passed), [P15-S01](https://github.com/ndx-au/sleepi/issues/81)–[P15-S05](https://github.com/ndx-au/sleepi/issues/85), [P18-S01](https://github.com/ndx-au/sleepi/issues/100)–[P18-S02](https://github.com/ndx-au/sleepi/issues/101) |
| [P22-S02](https://github.com/ndx-au/sleepi/issues/118) | Local upgrade and rollback rehearsal (Python -> opt-in native Rust -> rollback to Python) including durable state snapshot restoration, plus opt-in native alpha packaging and migration notes preserving the `2bf28fc` reference tag plan | [P21-S04](https://github.com/ndx-au/sleepi/issues/116), [P22-S01](https://github.com/ndx-au/sleepi/issues/117), [P16-S03](https://github.com/ndx-au/sleepi/issues/91) |
| [P22-S03](https://github.com/ndx-au/sleepi/issues/119) | Real non-Linux platform evidence (macOS, FreeBSD, WSL 2), NDU native alpha packaging coordination, explicit operator acceptance/cutover decision (retaining `#86`–`#87`, `#94`–`#96`, `#102`–`#104`), and workspace import handoff | [P22-S01](https://github.com/ndx-au/sleepi/issues/117), [P22-S02](https://github.com/ndx-au/sleepi/issues/118); externally gated on [P07-S08](https://github.com/ndx-au/sleepi/issues/46)–[P07-S10](https://github.com/ndx-au/sleepi/issues/48), [P15-S06](https://github.com/ndx-au/sleepi/issues/86)–[P15-S07](https://github.com/ndx-au/sleepi/issues/87), [P16-S06](https://github.com/ndx-au/sleepi/issues/94)–[P16-S08](https://github.com/ndx-au/sleepi/issues/96), [P18-S03](https://github.com/ndx-au/sleepi/issues/102)–[P18-S05](https://github.com/ndx-au/sleepi/issues/104) |
| [P22-S04](https://github.com/ndx-au/sleepi/issues/120) | Independent phase-exit verification of contract differences, all integrated P22 gates, and known-bad controls | [P22-S01](https://github.com/ndx-au/sleepi/issues/117), [P22-S02](https://github.com/ndx-au/sleepi/issues/118), [P22-S03](https://github.com/ndx-au/sleepi/issues/119) |

## P23 · Native startup cancellation parity and Linux evidence

**M9 entry.** P21 independent verification passed. P22 exhausted its two authorized fix passes with [F05 and F06 open](phase-fix-P22.md). Use the signed [PR #122 candidate](https://github.com/ndx-au/sleepi/pull/122) at `03736c1` as the implementation baseline, retaining its recovery/admission work and harnesses. Derive a separate candidate branch from that head and integrate current main before review. Check PR ownership and changes to the candidate before writing. This phase owns forward remediation and local independent evidence. P22 retains its historical findings, platform, packaging, operator and import gates.

**Exit gates.** In matched disposable installed Linux environments, frozen Python and native must expose and cancel the same eligible startup wait. Pressure relief after accepted cancellation must leave zero starts and HTTP 503 without leaking reservations. Without cancellation, a valid confirmation must still precede exactly one successful start and eventual release. Preserve refusal, recovery and rollback behavior. Reconcile published comparison data with raw observations. Review the precise integrated candidate independently with known-bad controls for lost cancellation and an edited CPU count. The historical P23 review retained the P22 cutover gates. See the M9 shipping decision for the alpha.4 scope.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P23-S01](https://github.com/ndx-au/sleepi/issues/124) | Installed native deferred wait visibility, cancellation, and reservation cleanup | [P21-S04](https://github.com/ndx-au/sleepi/issues/116), signed [P22 candidate](https://github.com/ndx-au/sleepi/pull/122) |
| [P23-S02](https://github.com/ndx-au/sleepi/issues/125) | Matched Linux comparison, corrected CPU narrative, and quiescent rollback | [P23-S01](https://github.com/ndx-au/sleepi/issues/124) |
| [P23-S03](https://github.com/ndx-au/sleepi/issues/126) | Independent integrated candidate verification and known-bad controls | [P23-S01](https://github.com/ndx-au/sleepi/issues/124), [P23-S02](https://github.com/ndx-au/sleepi/issues/125) |

## P24 · Installed native provider interoperability

**M9 entry.** Independent P23 review passed on draft [PR #127](https://github.com/ndx-au/sleepi/pull/127). The [installed provider audit](docs/p23-passive-provider-cost.md) found that Ops Man rejects the native schema-1 freshness spelling. Extend the same candidate after synchronizing with its current writer. Use frozen Python `2bf28fc`, [ADR 0012](docs/decisions/0012-local-status-and-cancel.md) and [ADR 0015](docs/decisions/0015-rust-runtime.md) for compatibility.

**Outcome.** Make installed native Sleepi status and its local wake and cancel controls interoperable with the pinned Ops Man reader and action adapter. Retain startup cancellation and rollback behavior from P23. Keep the staged native candidate separate from shipping Python.

**Exit gates.** Verify actual installed Python and Rust daemons with the same installed Ops Man build and disposable services. Match the schema-1 live vocabulary, timing, capabilities and action behavior. Reject stale, future, unavailable and mismatched observations before actions. Prove a prior daemon instance or wait generation cannot act on newer state, including same-PID restart coverage. Repeat matched installed status timings and the ten-minute pinned-provider profile. Report client, daemon and console costs separately. An independent reviewer repeats decisive checks and known-bad controls at the exact integrated candidate. Keep the P22 fix cap, ledger and original platform, packaging, operator and import gates in force.

### Workslice mappings

| Workslice | Outcome and gate coverage | Dependencies |
| --- | --- | --- |
| [P24-S01](https://github.com/ndx-au/sleepi/issues/128) | Local schema-1 parity, boot-safe daemon identity and passive/cancel safety | [P23-S03](https://github.com/ndx-au/sleepi/issues/126) |
| [P24-S02](https://github.com/ndx-au/sleepi/issues/129) | Installed Ops Man freshness and action parity with matched client and provider cost | [P24-S01](https://github.com/ndx-au/sleepi/issues/128) |
| [P24-S03](https://github.com/ndx-au/sleepi/issues/130) | Independent verification of compatibility, measurements, cancellation and controls | [P24-S01](https://github.com/ndx-au/sleepi/issues/128), [P24-S02](https://github.com/ndx-au/sleepi/issues/129) |
