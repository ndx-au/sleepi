# Sleepi configuration

Sleepi reads a UTF-8 JSON file containing a nonempty `services` array. Set
`--config PATH` to use a specific file. With no flag, a user command reads
`~/.sleepi/config.json` from any working directory. The system launcher
`scripts/sleepi-system` and the reference systemd unit pass
`--config /etc/sleepi/config.json`, including when the process runs as a
dedicated account. If the selected file is missing, Sleepi prints that full
path and exits before probes or listeners. A legacy `./sleepi.json` is used
only when its path is explicit. Paths in command arguments are resolved by
the command from the process working directory.

```json
{
  "services": [
    {
      "id": "photos",
      "listen": "127.0.0.1:8080",
      "upstream": "http://127.0.0.1:2283",
      "idle": {
        "probe": {"type": "http", "url": "http://127.0.0.1:2283/idle"},
        "after_seconds": 1800,
        "poll_seconds": 60,
        "timeout_seconds": 5,
        "veto_inflight_requests": true
      },
      "wake": {"min_awake_seconds": 1800},
      "start": {"argv": ["./photos-up"]},
      "stop": {"argv": ["./photos-down"]},
      "ready": {
        "probe": {"type": "http", "url": "http://127.0.0.1:2283/health"},
        "absent_probe": {"argv": ["./photos-stopped"]},
        "deadline_seconds": 120
      },
      "on_boot": "restore"
    }
  ]
}
```

| Field | Accepted values |
| --- | --- |
| `id` | Unique nonblank string within the file |
| `listen` | `host:port` or `[IPv6]:port`, with a port from 1 to 65535 |
| `upstream` | Absolute HTTP or HTTPS URL without a fragment |
| `idle.probe`, `ready.probe` | `{"type":"http","url":"http://127.0.0.1:9000/idle"}` or `{"type":"command","argv":["./idle-check","photos"]}` |
| `idle.after_seconds` | Nonnegative integer, defaults to 1800 |
| `idle.poll_seconds` | Positive integer, defaults to 60 |
| `idle.timeout_seconds` | Positive integer, defaults to 5 |
| `idle.veto_inflight_requests` | Boolean, defaults to true |
| `wake.min_awake_seconds` | Nonnegative integer, defaults to the service's effective `idle.after_seconds`. The `wake` object is optional |
| `start`, `stop` | Object with an `argv` array of strings, beginning with the executable |
| `ready.absent_probe` | Optional read-only command with an `argv` array. Exit zero only for confirmed absence |
| `ready.deadline_seconds` | Required positive integer |
| `on_boot` | `awake`, `restore` or `asleep` |

The CLI validates the entire file before starting listeners or checking any
service. A readiness command succeeds on exit zero. An HTTP readiness
probe succeeds on a 2xx response.

The upstream URL's path is a prefix. For example,
`http://localhost:8081/base/?fixed=1` and a front-door request of
`/photos/%2F?size=large` produce `/base/photos/%2F?fixed=1&size=large`.
Sleepi preserves the encoded path and query values and passes the upstream
response status and Location through. If the upstream transfer fails
before sending headers, Sleepi returns a local 503. A transfer that fails
after headers were sent ends with a disconnected response.

## Manual wake

When an upstream is asleep, its URL serves a 503 page with an explicit
wake button. The page submits to the reserved `POST /.sleepi/wake` route.
The visitor returns to the original URL, which refreshes while startup is
pending. The first submission starts one action for that service. Other
submissions and passive requests leave the pending action in place.

The form offers the configured minimum and accepts a nonnegative whole
number of seconds. The chosen duration applies to that wake and starts
when readiness succeeds. The next wake offers the configured minimum again.
The daemon writes `sleepi wake ` followed by a JSON object to standard error
for admission and readiness. Both events include `service`, `attempt` and
`seconds`. The admission event includes `admitted_ns`. The ready event
includes `ready_ns` and `deadline_ns` (a decimal string). These timestamps
are monotonic nanoseconds, so their differences give elapsed durations.

The configured readiness deadline covers both the start command and the
readiness probes. A failed start or expired deadline leaves a failure page
at the original URL. The visitor can explicitly retry after the action
has ended. Make start actions safe to retry explicitly after failure. If
Sleepi loses the ability to connect to a previously ready upstream, it
reconciles live observations before offering another wake. An HTTP error
sent by the upstream continues through the proxy as an application response.

## Automatic sleep

An idle command runs its argument array directly in the working directory. An
HTTP idle probe sends one GET to the configured URL and requires a 2xx
response. Both have the configured deadline and expect a JSON object with a
nonnegative integer `idle_seconds` on standard output or in the HTTP body.
A result of zero means activity now. The command and endpoint should be
read-only.

While the service is ready, Sleepi polls for idle activity. A candidate for
shutdown triggers a second probe. With the default veto, HTTP activity during
confirmation defers shutdown even when the request finishes before the
probe returns. Fence background producers in the stop helper as described
in [setup](setup.md). Sleepi runs the stop
command when the current reading is positive and meets the idle threshold,
the wake interval has elapsed, and the request veto permits shutdown. A
failed idle probe keeps the service running. Each `sleepi idle ` log entry
includes the service ID, poll number, observations and decision reasons.

The original URL shows a refreshing 503 status page while the stop command
runs. After a confirmed stop, the sleeping page offers the configured wake
duration. When an absence probe is configured, Sleepi checks it before
accepting a successful stop. Without one, a zero exit from the stop command
certifies that teardown is complete. A wake submission received during
teardown leaves the transition in place even if its form body arrives
after stop finishes. After teardown, send a new wake submission to start
the service.

With the default request veto, an admitted upload, HTTP response or pending
WebSocket handshake defers stop while it is outstanding. A later poll can
stop once the transfer ends. Established WebSockets carry text, binary and
control messages in both directions and leave the HTTP veto clear. The 101
response carries upstream end-to-end headers, including repeated cookies.
Sleepi handles WebSocket negotiation separately on each connection. Use an
idle probe that measures meaningful socket activity when it should keep the
service awake. Setting `idle.veto_inflight_requests` to `false` allows stop
while HTTP transfers are in progress.

When a stop fails, Sleepi logs the reason and checks upstream readiness. A
ready upstream resumes serving at its original URL and can stop on a later
eligible poll. If the upstream is confirmed absent after a failed stop,
the original URL shows the stop error and offers a deliberate wake. An
unknown outcome keeps the intent and shows an unavailable page. The daemon waits a poll interval
between evaluations, including after a slow probe or stop attempt.


## Restart recovery

Use `sleepi --config PATH --state-dir DIRECTORY` to choose persistent
storage. By default Sleepi appends `.state` to the selected config path, so
`~/.sleepi/config.json` uses `~/.sleepi/config.json.state` and an explicit
`./sleepi.json` uses `./sleepi.json.state`. An explicit relative state path
is relative to the working directory. The parent must already exist.
Keep the same state directory and service IDs across runs and use a local
Linux filesystem with one daemon writer. Each service owns a JSON record
named by the SHA-256 of its UTF-8 ID. The record retains the last confirmed
stable state separately from a pending command. Check mode ignores state
storage.

Sleepi binds its front doors and reconciles services independently. It
tries read-only readiness and absence observations for up to
`ready.deadline_seconds`. Use an absence command that can affirm that the
application and any launcher or pending app start are down. An HTTP error,
connection refusal, timeout or failing readiness command leaves absence
unproven. Without a configured absence probe, startup can adopt a ready
upstream. A down or still-starting upstream can leave recovery unavailable
until an operator verifies the lifecycle state and restarts with a suitable
probe. Keep both probes bounded and safe to repeat.

The boot identity is one UUID for the current boot. Linux, including a
WSL 2 distribution, reads `/proc/sys/kernel/random/boot_id`. macOS reads
`kern.bootsessionuuid`. FreeBSD derives a UUID from `kern.boottime`.
[Platform boot identity](decisions/0008-read-a-platform-boot-identity.md).
A missing identity blocks lifecycle commands. The same UUID is the same
boot. `on_boot` runs only when the UUID changes.

| History | Startup behavior |
| --- | --- |
| Same boot identity | Adopt observed readiness or absence and keep the original deadline of a recovered ready wake. An interrupted manual wake starts its pending hold when readiness is first confirmed. |
| Changed boot identity | Apply `on_boot` from confirmed observations. `awake` starts a confirmed-absent app. `asleep` stops a confirmed-ready app. `restore` targets the prior confirmed stable state, or adopts live state when there is no confirmed history. The prior boot's wake hold expires with that boot. |
| Missing record | Log missing history. `restore` adopts the confirmed live state. Explicit `awake` and `asleep` can converge using the same observation rules as a changed boot. |
| Invalid or unreadable record, or missing boot identity | Log the problem for that service. Retain the record and proxy a confirmed-ready upstream. Lifecycle commands stay disabled until the operator corrects the issue and restarts. |
| Ambiguous observation after the recovery window | Show unavailable, retain the previous record and require operator diagnosis. |

Keep app lifecycle work in a separately managed service, with actions that
report successful completion only after their effects have settled. A
successful stop must leave the app fully down. If an action can return or
die while independently managed work continues, the probes must account
for that work. A ready observation after interruption must mean the app can
safely serve and accept later lifecycle actions. Use supervision that can
stop the previous daemon's action processes before starting a replacement.
The reference systemd unit uses systemd's default control-group cleanup.
An abrupt kill of a foreground daemon can leave its separate action process
group alive. Verify launcher and application state before restarting it.
Independent app autostart needs supervisor
ordering that makes the relevant ready boundary observable before Sleepi
evaluates boot policy. The service journal reports each recovery outcome as
`sleepi recovery` with the service, daemon invocation, boot identity and
decision. See the reference systemd operations guide for installation,
diagnosis and rollback.

## Check output

`sleepi --check` fetches live status as it reaches each service and prints
one JSON object per service, in file order. The
report includes the service ID, the measured `idle_seconds`, the resolved
`idle_after_seconds` and `min_awake_seconds`, the runtime
`remaining_min_awake_seconds`, the configured `veto_inflight_requests` and
the runtime `request_veto_active`. Unavailable runtime values appear as
`"unknown"`. With the veto disabled, its observation is
`"not_applicable"`.

When the daemon is running on the same host under the same user, check mode
can read its latest poll over a private Unix socket. Use the same service
configuration and `XDG_RUNTIME_DIR` (or the default under `/tmp`). A report
with `observation_source` set to `"live"` includes `daemon_instance`, `poll`,
`ready_generation` and `evaluated_ns`, which match the daemon's idle log. It
shows the values captured when the daemon evaluated that poll. A report with
`observation_source` set to `"offline"` uses a fresh probe and identifies
unavailable runtime values. Each service can fall back independently.

`decision` is `"defer"` when a known condition prevents shutdown. An idle
observation of zero always defers. For a positive observation at or above
the idle threshold, the offline answer is `"conditional"` pending the
runtime conditions in `decision_reasons`. A failed probe yields a
null `idle_seconds`, a `probe_error` with its kind and message, and a
defer decision. A successful probe yields a null `probe_error`.

A healthy busy service exits successfully. A configuration or required
probe error prints a diagnostic to standard error and exits with status 1.
Check mode reads the config, evaluates each service and prints results. It
leaves front-door listeners, lifecycle commands and saved state untouched.

## Optional startup capacity

Leave `admission` out for ordinary standalone operation. Only add it to a
service on Linux with a compatible [startup_lease v1 provider](decisions/0011-startup-capacity.md).
This service fragment requests
a 1 GiB startup estimate and allows up to 20 seconds in the queue.

```json
{
  "admission": {
    "socket": "/run/example/resource-cop/daemon.sock",
    "memory_bytes": 1073741824,
    "destination": "/scratch/example",
    "expected_bytes": 1048576,
    "wait_seconds": 20
  }
}
```

Use the absolute path to the trusted private socket, normally
`$XDG_RUNTIME_DIR/resource-cop/daemon.sock`. Expand variables yourself. Supply
positive estimates for peak memory and extra disk use, and an existing local
startup directory on the destination filesystem. Linux mount IDs must be
readable in `/proc/self/fdinfo`. Wait defaults to 30 seconds (1–3600).
A provider ticket expires after 120 seconds and can shorten this wait. Configure a truthful `ready.absent_probe` that confirms
both upstream and pending launcher are absent and set `ready.deadline_seconds`
to 1–55 to fit the 60-second lease with five seconds of margin. Include dependencies in both checks. Never use an HTTP error alone
to infer absence. Keep start scripts idempotent.

- `sleepi wake SERVICE` requests the configured duration. The front door, TUI
  and dashboard share this admission path. Repeated requests during startup
  join it without changing the duration. Boot-policy starts also reserve.
- `sleepi status` reads daemon snapshots as JSON without probing the upstream
  or provider. Check the reason for a retry and its delay. Use
  `sleepi cancel SERVICE` while waiting. Cancellation never interrupts a
  launched service. Exit zero for wake and cancel acknowledges the request.
- A busy provider defers startup. A missing, invalid or silent provider blocks
  it. Retry explicitly once repaired. Allow up to one extra second for release.
  Sleepi confirms absence again after waiting, adopts a ready service and
  declines an uncertain launch. No capacity decision authorizes a stop.
- Remove the block and restart the daemon to return to standalone operation.
  Preserve state and wait for in-flight starts to settle first.
