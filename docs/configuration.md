# Sleepi configuration

Sleepi reads a UTF-8 JSON file containing a nonempty `services` array. Set
`--config PATH` to use a specific file. The default is `sleepi.json` in the
process's working directory. Paths in command arguments are resolved by the
command from that working directory.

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
| `ready.deadline_seconds` | Required positive integer |
| `on_boot` | `awake`, `restore` or `asleep` |

The CLI validates the entire file before starting listeners or checking any
service. On daemon startup, each service gets one read-only readiness
attempt within its configured deadline. A readiness command succeeds on
exit zero. An HTTP readiness probe succeeds on a 2xx response.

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
has ended. If Sleepi loses the ability to connect to a previously ready
upstream, it returns to the wake page. An HTTP error sent by the upstream
continues through the proxy as an application response.

## Automatic sleep

An idle command runs its argument array directly in the working directory. An
HTTP idle probe sends one GET to the configured URL and requires a 2xx
response. Both have the configured deadline and expect a JSON object with a
nonnegative integer `idle_seconds` on standard output or in the HTTP body.
A result of zero means activity now. The command and endpoint should be
read-only.

While the service is ready, Sleepi polls for idle activity. It runs the stop
command when the current reading is positive and meets the idle threshold,
the wake interval has elapsed, and the request veto permits shutdown. A
failed idle probe keeps the service running. Each `sleepi idle ` log entry
includes the service ID, poll number, observations and decision reasons.

The original URL shows a refreshing 503 status page while the stop command
runs. After a successful stop, the sleeping page offers the configured wake
duration. A wake submission received during teardown leaves the transition
in place even if its form body arrives after stop finishes. After teardown,
send a new wake submission to start the service.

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
eligible poll. If the upstream is unavailable, the original URL shows the
stop error and offers a deliberate wake. The daemon waits a poll interval
between evaluations, including after a slow probe or stop attempt.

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
