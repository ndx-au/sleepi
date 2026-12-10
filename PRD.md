# Sleepi product requirements

Sleepi lets developers and home-lab operators keep occasionally useful HTTP services installed on a resource-constrained host. Frodo, a mini PC serving Immich to three people for a few minutes per month, is the first field trial. Recovering resources for other workloads matters more to this household than immediate availability. A manual wake and a wait of several minutes are acceptable.

## Operator and visitor experience

- A persistent Python process starts across host reboots. It loads the file named by `--config`, or `./sleepi.json` in the working directory when the flag is omitted. One file can describe several independently managed services. A Rust port can be considered after field experience.
- Sleepi owns each service’s front door throughout the sleep/wake cycle and forwards traffic to a separately bound upstream while ready.
- The operator, often working with an AI agent during setup, identifies evidence of meaningful activity and encodes it as a command or HTTP probe. A command might inspect timestamps through Docker. An application might expose its last activity and account for background jobs. Each operator decides what counts as use.
- After the configured idle period, Sleepi may invoke the service’s teardown routine. While asleep, the front door serves a generic page. Visiting it or attempting a phone sync leaves the service asleep. A visitor explicitly clicks the wake control. While startup runs, the page reports progress until the upstream is ready.
- Each service has a host reboot policy. The operator can start the upstream, restore its previous state, or start with the placeholder.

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

Before enabling teardown, run check mode during an upload and while idle. Verify that the explanation matches observed activity and that checking leaves service and saved state untouched.

Measure available host memory and idle CPU with Immich running and asleep, including Sleepi’s own overhead. Record time from click to readiness and power draw if measurable. Exercise an active upload, a background job, a quiet interval, an unattended phone request while asleep, a manual wake, and all three reboot policies. Confirm other configured services keep serving during an Immich transition. Resource-cop is a related project concerned with developer-host resource pressure. [Resource-cop project](https://github.com/ndx-au/resource-cop)
