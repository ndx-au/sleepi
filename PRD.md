# Sleepi product requirements

Sleepi lets developers and home-lab operators reclaim resources from occasionally used HTTP services until someone needs them again. An operator or local agent adapts each service's existing lifecycle and activity signals to Sleepi's command and HTTP interfaces.

## Operator and visitor experience

- A supervisor can start the persistent Python process across host reboots. One configuration file can describe several independently managed services. P06 defines the user and system configuration layout below. The [Rust migration](docs/decisions/0015-rust-runtime.md) is approved. Python-specific packaging and demo instructions describe the reference release until native cutover. The replacement must preserve those workflows without requiring Python on the target.
- Sleepi owns each service’s front door throughout the sleep/wake cycle and forwards traffic to a separately bound upstream while ready.
- During setup, the operator or local agent identifies what counts as meaningful activity and encodes it as a command or HTTP probe. An application can expose its last activity and account for background jobs.
- After the configured idle period, Sleepi may invoke the service’s teardown routine. While asleep, the front door serves a generic page. Visiting it or attempting a phone sync leaves the service asleep. A visitor explicitly clicks the wake control. While startup runs, the page reports progress until the upstream is ready.
- Each service has a host reboot policy. The operator can start the upstream, restore its previous state, or start with the placeholder.

## Supported platforms

The target is Unix-like hosts. P07 qualifies Linux, macOS, BSD and Linux under WSL. Use FreeBSD and WSL 2 as the first targets for their respective families and publish the specific tested versions. For Windows hosts, run the installer and Sleepi inside the WSL distribution. Document the supervisor and the conditions for automatic startup on each qualified platform.

## Agent-assisted service setup

### Configuration layout

| Install scope | Default config | Service directory |
| --- | --- | --- |
| User | `~/.sleepi/config.json` | `~/.sleepi/svc/<service>/` |
| System | `/etc/sleepi/config.json` | `/etc/sleepi/svc/<service>/` |

The top-level `config.json` contains the service definitions. Each service gets its own directory with the shell scripts it needs and an `AGENTS.md` for setup and maintenance notes. Use a stable directory name that is a single path component. Pass the chosen scripts as absolute paths in the existing command argument arrays. For example, a service might use `start.sh`, `stop.sh` and `idle.sh`. An HTTP endpoint can supply an idle or readiness observation where appropriate.

An explicit `--config PATH` takes precedence in every mode. With no flag, a user invocation uses `~/.sleepi/config.json`. The system launcher and its operator commands select `/etc/sleepi/config.json` with an absolute `--config` argument, including when the service runs under a dedicated unprivileged account. If the selected file is missing, Sleepi reports the full path and exits before running probes or opening listeners. Existing files such as `./sleepi.json` remain usable with an explicit path. Migration instructions preserve service IDs, working paths for legacy commands and the existing state directory.

### User installer and test service

The installation script installs the Python package in an isolated environment for the invoking user and exposes the launcher at `~/.local/bin/sleepi`. It needs no elevated privileges. Report the full launcher path and how to add `~/.local/bin` to `PATH` if the shell cannot find the installed command.

On first install, write `~/.sleepi/AGENTS.md` with the install locations, test instructions and the manual move to system scope. The move covers the system-owned executable, `/etc/sleepi/config.json` and `/etc/sleepi/svc/<service>/`. Update helper paths and permissions, preserve service IDs and durable state, and hand off control from the user daemon to the platform's system supervisor. Include verification and rollback steps. Preserve existing configuration, agent notes and locally edited scripts on rerun.

Bundle a small local HTTP test service in `~/.sleepi/svc/test/` with its lifecycle and probe `.sh` files and `AGENTS.md`. Seed a fresh `~/.sleepi/config.json` with the `test` service bound to loopback. Let the operator start Sleepi explicitly and try the sleeping page, manual wake, readiness, and a return to sleep after a short idle interval. The kit uses Sleepi's Python runtime and ordinary shell tools.

### Setup and handoff

1. Find the setup guide from the project's `AGENTS.md`. For an existing integration, read the service's notes first. Identify the actual service manager, specific unit or project, runtime user, front door, upstream and direct-access recovery path. Choose the narrowest start and stop commands for that service.
2. Find a signal that distinguishes recent use, in-flight or background work, and quiet. Identify how to observe readiness and confirm that the service and any pending startup have stopped. Document the signal's limits. A failed or inconclusive idle observation defers shutdown.
3. Write service-specific shell helpers for command-backed actions and probes. Register the helpers and any HTTP probes in `config.json`. As the intended Sleepi account, use `--check` during known work and quiet. Confirm readiness, shutdown and return to direct access in a controlled trial before enabling automatic sleep.
4. Record the selected manager and target, activity signals, permissions, verification steps and results, and rollback commands in the service's `AGENTS.md`. Keep credentials in the deployment's secret storage. A later agent can use the notes to repeat the checks or update the integration.

System configuration and helpers are administrator-managed and readable or executable as needed by the Sleepi account. Writable daemon state lives separately from those files. The same configuration works for a hand-written integration. After setup, Sleepi runs the configured probes and lifecycle commands on its own.

## Proposed service block

| Field | Meaning |
| --- | --- |
| `id` | Stable identifier for saved state and logs |
| `listen`, `upstream` | Front-door address and destination for proxied requests |
| `idle.probe` | Command with an argument array or HTTP request to an operator-selected endpoint |
| `idle.after_seconds` | Required idle duration, defaults to 1800 |
| `idle.poll_seconds`, `idle.timeout_seconds` | How frequently to check and how long a check may take |
| `wake.min_awake_seconds` | Default duration offered on the wake form. Inherits `idle.after_seconds` when omitted |
| `idle.veto_inflight_requests` | Defer shutdown while a proxied HTTP request is outstanding. Defaults to `true` |
| `start`, `stop` | Operator-supplied lifecycle actions, typically commands |
| `ready` | Probe and startup deadline that determine when traffic can resume |
| `on_boot` | One of `awake`, `restore`, or `asleep` |

A successful command writes the same JSON an HTTP endpoint returns, for example `{"idle_seconds": 1200}`. The value must be a nonnegative integer. Zero means active now. Sleepi compares the value with the configured threshold. A failed, timed-out or malformed probe leaves the service running and records the reason. Only one lifecycle action per service can run at once, including when two visitors click wake together.

## Wake and shutdown defaults

Operators control access to the front door, for example through Tailscale. A visitor can accept the prefilled “Keep awake for at least” duration or change it for this wake only. The interval starts when the upstream becomes ready. The configured idle threshold continues to apply. For example, with a 60-minute wake and activity at minute 55, a 30-minute idle threshold keeps the service awake until at least minute 85.

At each shutdown decision, Sleepi requires an expired minimum-awake interval and a fresh successful idle probe meeting the threshold. With the default veto, an unfinished upload or streaming response also defers shutdown until a later poll. An upgraded WebSocket is excluded from the request count because an idle browser tab can hold one open indefinitely. Operators can account for meaningful socket activity in the probe.

## Read-only operator check

`sleepi --check` uses the same config discovery, validation and shutdown rules as the daemon. It evaluates each service once and reports its ID, probe result, threshold, remaining minimum-awake time, request veto and resulting decision. It can run before installation or alongside the daemon. Use live daemon observations when available. Identify unavailable observations as unknown and report a conditional decision. A missing observation must never be presented as zero. Check mode may run the configured read-only probes. It must never bind the front door, invoke lifecycle actions or update saved state. Invalid configuration or a failed required probe yields a diagnostic and a nonzero exit status. A healthy service being busy is a successful check.

## Operator overviews

The SSH terminal menu and optional central web dashboard use a shared live view of the configured services. Operators can see the lifecycle state, reason for the current decision and remaining minimum-awake time. Missing or expired observations are unknown. A disconnected client identifies the daemon as unreachable and disables wake until fresh contact returns.

An overview must not contact the application, extend its awake period or start it while listing or refreshing services. An explicit wake acts on one selected service through the existing serialized lifecycle. Both clients offer the configured duration and accept a per-wake override. The default daemon configuration adds no operator TCP listener. Operator controls and visitor front doors have separate access paths.

## Frodo trial

Frodo is a resource-constrained mini PC serving Immich to three people for a few minutes per month. This household accepts a manual wake and several minutes of startup in exchange for resources for other workloads.

Before enabling teardown, run check mode during an upload and while idle. Verify that the explanation matches observed activity and that checking leaves service and saved state untouched.

Measure available host memory and idle CPU with Immich running and asleep, including Sleepi’s own overhead. Record time from click to readiness and power draw if measurable. Exercise an active upload, a background job, a quiet interval, an unattended phone request while asleep, a manual wake, and all three reboot policies. Confirm other configured services keep serving during an Immich transition. Resource-cop is a related project concerned with developer-host resource pressure. [Resource-cop project](https://github.com/ndx-au/resource-cop)

## NDU suite extension · approved scope

This extension applies to P12 onward. Preserve the original standalone behavior and constraints for all earlier phases. The optional mesh is an explicit extension to the original local and configured-target scope. No listener, announcement or network discovery by default. Only a user request can enable sharing. NDU owns the single user-scoped meshd, release installer, branding and versioned contracts. This product owns its local interface. Never add network control paths, disclose raw operational data or require a sibling checkout. Use versioned synthetic fixtures until live compatibility is verified.

Support agent-first CLI operation and stable JSON. Give concise usage, one valid example and https://github.com/ndx-au/sleepi/wiki on unusable human invocations. Preserve meaningful bare defaults and keep diagnostics out of machine output. Use NDU visual assets with ASCII and narrow-terminal fallbacks. Neon owns the wiki. Verify released documentation against the actual binary.

Target a public beta after independent qualification. Review licensing, history, private data, security, anonymous standalone installation, platform coverage, update and rollback before promotion. Preserve existing access settings until an explicit publication decision.
