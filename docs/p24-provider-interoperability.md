# Installed Sleepi provider interoperability

The native candidate `fde3fef` restores schema-1 local status. A live row has
an observation time taken when the daemon reads its managed state. Asleep
rows report a zero minimum-awake remainder. Ready rows report zero without a
hold and a rounded-up remaining duration with a hold. Other lifecycle states
leave the value unknown. Unsupported schema and unreachable daemons expose
separate non-actionable rows.

Native instance identity comes from 128 bits of per-launch OS entropy. All
services and readers of the same launch share that identity. Startup fails
before serving operators if the system entropy source cannot be read.
Cancelled, expired, missing and malformed wait values cannot authorize a
bound cancellation.

## Native action contract

Schema-1 live rows may carry the optional integer `operator_binding: 1`.
Native consumers can propagate preview identities through confirmation.

```text
sleepi wake ID --daemon-instance INSTANCE
sleepi cancel ID --daemon-instance INSTANCE --wait-identity WAIT --wait-generation N
```

Identities use 1–64 ASCII letters, digits, underscores, periods and hyphens
and cannot start with a hyphen. Generation is a positive decimal integer in
the unsigned 64-bit range. A bound command sends one versioned local request.
An older daemon rejects the operation. Native wake revalidates daemon instance
and eligibility before startup. Native cancellation requires the same daemon
and exact unexpired wait under the lifecycle lock. A consumer should reject an
unsupported capability value and must never retry a failed bound request using
the unbound command. The frozen Python CLI has no binding capability.

The tested Ops Man pin `3cd0c4b` supports the restored status vocabulary and
re-reads before dispatch. It still invokes the unbound CLI after that read.
This leaves a race when a daemon or wait changes after revalidation. The new
native command closes that race when the consumer supplies the tokens. The
integrated review must include an adapter that forwards them.

Ops Man `f857bdf` implements the native binding. The installed positive
suite passed for both runtimes at that pin. Its live race harness replaced
the daemon or the wait after final preview validation, inside the provider
wrapper before dispatch. Sleepi refused both operations and left the
replacements intact. Deliberately omitting the binding woke the replacement
daemon's service and cancelled the replacement wait. The published harness
is tracked on the [Ops Man candidate](https://github.com/ndx-au/ops-man/pull/79).

## Installed Linux evidence

On Debian 13 x86_64, Python 3.12.13 loaded all 26 package files verified
against frozen `2bf28fc`. Native used Rust 1.97.1 with the locked release
profile. The tested native executable SHA-256 was
`b04d9ddfd037b7237e3c7939487c59cf9dc55c33636c77b613bf7376d0bb7d06`.
The frozen Python wheel SHA-256 was
`e510960ce824f6b0620ce82cf41b84db6c790dfc1789183b33cf3208c5cb98ac`.
Ops Man `3cd0c4b` SHA-256 was
`e89218874c5029b6bc95cdde35b97610f6042ccc3e97ca46567b97ae61ce5cef`.

Both installed providers exposed an eligible startup wait, accepted Ops Man
cancellation and remained asleep with zero starts. Both allowed one later
confirmed wake after the provider granted capacity. It became ready with a
positive remaining hold, and a subsequent Ops Man wake was refused. Direct
cancellation tests also covered a grant held in flight and duplicate wakes.
Both cancelled attempts left HTTP 503 and zero launches. Cleared capacity
allowed a single startup and release. The old identity and wrong-generation
controls left the current wait unchanged. Skipping cancellation produced a
verified start and failed the zero-launch gate. Python rollback restored
state bytes and the previous launcher and rejected an invalid snapshot. The
old freshness spelling, stale or future times, and unavailable status caused
Ops Man to refuse before any provider action.

The matched status test ran 40 warmed installed calls per runtime, alternating
order, with two asleep disposable services and no starts. Wall time includes
process creation and the local status exchange. CPU is waited child user plus
system time. Measurements are milliseconds per call.

| Runtime | Median CPU | p95 CPU | Median wall | p95 wall |
| --- | ---: | ---: | ---: | ---: |
| Frozen Python | 583.97 | 691.69 | 586.49 | 708.82 |
| Native | 3.17 | 4.00 | 25.12 | 40.40 |

These are one host's installed CLI measurements, with separate state and
configuration for each provider. They exclude background daemon and console
costs. The native wall measurement includes the daemon's local response. The separate
console profile covers a fixed five-second refresh delay and measures its own
cost, provider calls, daemon cost and observation age.

## Matched ten-minute console profiles

The selected Ops Man `3cd0c4b` Linux debug binary ran under an actual 120×40
PTY. It used a configured five-second refresh delay and 100 navigation inputs
per window. Each sequence used two disposable asleep services and the same
live passive Resource Cop pin `0358205` with containment disabled. The two
windows ran sequentially on one shared eight-logical-CPU Linux host. Separate
private state and runtime directories ensured that actions, holds and
reservations could not contaminate the passive comparison.

| Metric | Frozen Python | Native |
| --- | ---: | ---: |
| Window (s) | 600.048 | 600.048 |
| Completed Sleepi polls | 105 | 117 |
| Effective seconds per poll | 5.715 | 5.129 |
| Console CPU (%) | 1.067 | 1.012 |
| Console peak RSS (KiB) | 6,976 | 6,872 |
| Console key p95 (ms) | 24.86 | 23.47 |
| Sleepi client CPU (%) | 10.605 | 0.073 |
| Sleepi client CPU per call (ms) | 606.058 | 3.748 |
| Sleepi client peak RSS (KiB) | 38,936 | 13,936 |
| Sleepi daemon CPU (s) | 0.190 | 14.770 |
| Sleepi daemon peak RSS (KiB) | 39,388 | 3,160 |
| Resource Cop client CPU (%) | 0.149 | 0.174 |
| Median / max provider sample age (ms) | 77.51 / 120.63 | 11.71 / 23.39 |
| Console idle descriptors / children | 6 / 0 | 6 / 0 |
| Combined console and waited child CPU (%) | 15.109 | 4.995 |

The wrapper recorded waited client CPU and peak RSS on successful calls.
Combined console CPU includes those clients and wrapper descendants. The
resident Sleepi daemon is shown separately. Service starts, saved state and
lease counters remained unchanged during both windows. Injecting a start
counter increment failed the same passivity assertion. Each console met the
CPU, RSS, key latency and steady descriptor and child thresholds on this
two-service workload. These timings do not replace the full optimized R7
fixture, SSH transport or platform trials. Observation age is measured on
the provider host at the wrapper after child exit and therefore includes
local reply time. Effective cadence is derived from completed calls across
the entire window.

Resource Cop was pinned by SHA-256 using
`448b4cb78551b0e1a23b85625eb69acae59b59268119c7cc653f2872bcd99744` for the
client and `292cb29709dde4072eb5bb66730822ddb6e99fe16cd62f39b1c617849c8281a5`
for the daemon. These profiles use the first pin to maintain workload
comparability. The separate installed action trial uses `f857bdf` with
forwarded identities to verify post-check races.

## Reproduce in scratch

Prepare the wheels and locked executable as in
[the P23 guide](p23-linux-evidence.md#reproduction). Install `pyte` in the
scratch benchmark interpreter. Use `scripts/` from Ops Man `e2b64a1` for the
pinned profile helper. Point all executable variables at verified fixtures.

```sh
python -B -m tests.p23_cancellation --native-bin "$NATIVE" --wheel-dir "$WHEELS" \
  --work-dir "$TMPDIR/direct" --output "$TMPDIR/direct.json"
python -B -m tests.p23_cancellation --native-bin "$NATIVE" --wheel-dir "$WHEELS" \
  --ops-man "$OPS_MAN" --work-dir "$TMPDIR/actions" --output "$TMPDIR/actions.json"
python -B -m tests.p22_rollback --native-bin "$NATIVE" --wheel-dir "$WHEELS" \
  --work-dir "$TMPDIR/rollback" --output "$TMPDIR/rollback.json"
python -B -m tests.p24_provider_profile --native-bin "$NATIVE" --wheel-dir "$WHEELS" \
  --ops-man "$OPS_MAN" --ops-man-scripts "$OPS_MAN_SCRIPTS" \
  --rcop "$RCOP" --resource-copd "$RESOURCE_COPD" --seconds 600 \
  --work-dir "$TMPDIR/profile" --output "$TMPDIR/status-cost.json"
```

For the prior-version control, install a build from `62f7ce5` as the
native input to the profile. The same `fresh_rows` assertion rejects
its `fresh` spelling. For the same-PID control, in a detached throwaway
copy replace the return from `new_daemon_instance` with a fixed-width
hex representation of `std::process::id()`. Run
`cargo test daemon_identity_uses_per_launch_entropy_within_the_same_process`.
The two fixture entropy values then produce identical identities and the
inequality assertion fails.
