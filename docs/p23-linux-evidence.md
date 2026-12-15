# P23 native cancellation and Linux evidence

Tested native candidate `1bb27dab46a8816387af74fecaea8f212f6b5a8b` against the frozen Python
source `2bf28fc48f71b5cfa0965cb054026de6e953d613` on one Debian 13 x86_64 host with
kernel `6.12.121+deb13-amd64`, Python 3.12.13
and Rust 1.97.1. Measurements ran serially through isolated installed launchers with
private configurations, state directories, loopback fixtures and a local wheelhouse.
The shared host was in normal use. Treat the timings as a matched descriptive
capture.

| Metric | Python | Rust |
| --- | ---: | ---: |
| Daemon CPU, percentage of one core over 10 seconds | 0.00% | 1.10% |
| Daemon RSS, median of 5 samples | 38.09 MiB | 2.91 MiB |
| Daemon PSS, median of 5 samples | 29.15 MiB | 1.21 MiB |
| Offline `--check` process wall time, median of 5 | 624.92 ms | 10.18 ms |
| Launch to first TCP connection, median of 3 | 587.99 ms | 95.22 ms |
| Form submission to fixture readiness, median of 3 | 242.08 ms | 252.22 ms |
| Fixture readiness to correct proxied body, median of 3 | 53.02 ms | 57.81 ms |
| Form submission to correct proxied body, median of 3 | 275.51 ms | 316.52 ms |
| Small proxied request, median of 50 | 3.27 ms | 10.32 ms |
| Small proxied request, 95th percentile of 50 | 4.48 ms | 13.01 ms |
| Full 8 MiB proxied body, single sample | 172.53 MiB/s | 156.64 MiB/s |
| Offline user installer, single fresh home | 10,494.45 ms | 20.43 ms |
| Installed footprint | 27.12 MiB | 1.38 MiB |
| Added runtime package dependencies | 15 | 0 |

The idle windows lasted 10.012 and 10.005 seconds and recorded 0 and 11 CPU ticks respectively.
See the [P22 comparison methodology](p22-linux-comparison.md) for the sample
boundaries. The archived report includes raw observations and artifact identities.
The earlier capture at `f6af1f9` has its own [source JSON](../tests/fixtures/p23/p22-f6af1f9-comparison.json).
Its prose now reflects the original counts of 1 and 12 ticks.

## Cancellation and durable state

The installed Python and Rust operator paths both exposed a stable wait and
accepted cancellation during provider retries and while a grant reply was held
in the fixture. Both stayed at HTTP 503 with zero service starts and durable
state asleep. Native explicitly rejected the previous wait and the current wait
with a stale generation. The later independent wake produced exactly one
service start and HTTP 200 in both runtimes. Each of the three attempts released
its own provider ticket. The no-cancel control served a start and failed the same
zero-start gate.

The installed admission suite covers the missing provider, refusal, malformed
confirmation, success and failed launch paths. The recovery and rollback suites
use isolated listeners and observed saved state. They include negative controls
for lost state restoration. Full results are archived below.

## Reproduction

Use `/mnt/build` scratch and prepare the frozen wheelhouse as described in the
[P22 reproduction guide](p22-linux-comparison.md#reproduce-in-scratch).
Run from the candidate worktree with a scratch Cargo target and Python 3.12.

```sh
cargo +1.97.1 fmt --all -- --check
cargo +1.97.1 clippy --locked --offline -j1 --all-targets -- -D warnings
cargo +1.97.1 test --locked --offline -j1
cargo +1.97.1 build --locked --offline -j1 --release --bin sleepi
for suite in p23_cancellation p22_comparison p22_recovery p22_admission p22_rollback
do
  python -B -m "tests.$suite" \
    --native-bin "$CARGO_TARGET_DIR/release/sleepi" --wheel-dir "$job/wheels" \
    --work-dir "$job/$suite" --output "$job/$suite.json"
done
python -B -m tests.p23_comparison_report docs/p23-linux-evidence.md tests/fixtures/p23/comparison.json
python -B -m tests.p23_comparison_report docs/p22-linux-comparison.md tests/fixtures/p23/p22-f6af1f9-comparison.json
```

Use short scratch directory names to keep Unix socket paths within the kernel
limit. The comparison publication check rejects both altered CPU prose and
altered raw tick counts. The rollback rehearsal rejects a corrupted restoration
snapshot before changing active state.

## Evidence

- [Matched comparison](../tests/fixtures/p23/comparison.json)
- [Cancellation and failed control](../tests/fixtures/p23/cancellation.json)
- [Provider admission](../tests/fixtures/p23/admission.json)
- [Recovery](../tests/fixtures/p23/recovery.json)
- [Rollback](../tests/fixtures/p23/rollback.json)

Python continues to ship. Platform, operator, packaging and workspace import
qualification remain open under P22.
