# Sleepi passive provider cost and status compatibility

Ops Man's independent ten-minute SSH replay called Sleepi status 105 times.
The Python client consumed 10.89% of one core averaged over 600.020 seconds,
equivalent to about 622 ms of CPU per invocation. The background Sleepi
daemon consumed 0.24 CPU-seconds over the separately measured 613.44-second
active interval. The repeated process cost is the immediate source of the
overhead. Those measurements used the installed Python pin `1ea38d47`.
[Ops Man replay](https://github.com/ndx-au/ops-man/blob/e2b64a1/docs/pinned-r7-evidence.md#independent-replay)

## Matched installed status calls

On Debian 13 x86_64, I ran 40 installed `sleepi status --config CONFIG`
calls per runtime with alternating order after one warm-up each. Each
supervisor had two asleep loopback services and its own private home,
config, runtime and state paths. Both rows had live observations on every
call and neither fixture recorded a service start. I timed each subprocess
with a monotonic clock and measured its CPU using the change in waited-child
user plus system time. These are local CLI timings without Ops Man or SSH.
They exclude resident supervisor CPU and measure total client work, including
startup, config loading and local status reads.

| Runtime | Source | Median CPU per call | Median wall per call |
|---|---|---:|---:|
| Python 3.12.13 | `2bf28fc`, same Python package source as the P23 candidate | 606.545 ms | 610.011 ms |
| Rust 1.97.1 release | Reviewed draft `4cf36c5` | 3.128 ms | 24.618 ms |

The Python cost is consistent with the Ops Man replay despite its different
pin and collection path. The native process used around 194 times less CPU
in this capture. Treat the figures as descriptive measurements on one shared
host. The native executable SHA-256 was
`bb234ae1e6f480a72849de5542b4fc27c641df6cef8eb89ec9f5a84a49657908`.
The Python install verified all 26 package source files against the frozen
reference.

## Status compatibility before changing the pin

An installed Ops Man `3cd0c4b` ran `status --json` against each actual
supervisor in turn. A local argument wrapper supplied only the private
config path. Resource Cop was absent from both captures. The Sleepi provider
contained two schema-1 rows with the same field set and current monotonic
timestamps. Ops Man classified the Python rows as fresh and the native rows
as stale.

| Wire field in the asleep fixture | Python | Rust |
|---|---|---|
| `freshness` | `"live"` | `"fresh"` |
| `remaining_min_awake_seconds` | `0` | `null` |
| `daemon_instance` | Random per start | PID-based string, `rust-<pid>` |

Ops Man accepts a row as fresh only when the age is at most 30 seconds and
`freshness` equals `"live"`. It conditions wake and cancel capability on
the same result. The nullable remaining timer is accepted by its parser.
Its action identity is tied to the daemon instance, so restart and PID-reuse
behavior also warrants an explicit contract test. The direct CLI cancellation
checks from P23 remain valid. They did not run through Ops Man's parser.

For the integration slice, keep the frozen local status v1 vocabulary
including `"live"` for current samples, reserve absence or uncertainty for
the documented unreachable/unsupported paths, and preserve the monotonic
timestamp, boot-safe daemon identity and wait generation. Run the installed
Ops Man validation and actions against both runtimes. Include a fresh
asleep row, real eligible wait, cancellation, daemon restart, stale rows and
future timestamps. Reject a regression that emits `"fresh"` in schema 1 and
reject controls that allow stale actions. Repeat the ten-minute pinned
provider profile before attributing its combined CPU improvement to the
native pin. [P22 packaging and platform gate](https://github.com/ndx-au/sleepi/issues/119)
