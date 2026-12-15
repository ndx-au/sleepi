# P22 Linux Python and Rust comparison

Measured the frozen Python release at
`2bf28fc48f71b5cfa0965cb054026de6e953d613` and the native candidate at
`11eaeccc69812c3082c61c33e78064b675cb9468`. Both ran in sequence on the same
Debian 13 x86_64 host with eight logical CPUs, an Intel Xeon E5-2690 v4, kernel
`6.12.121+deb13-amd64`, Python 3.12.13 and Rust 1.97.1. Each installation and
daemon used separate scratch paths, state and loopback fixtures. Python remains
the shipping runtime.

The comparison verifies the installed Python CLI module lives inside its
disposable virtual environment and matches all 26 tracked package files at the
reference commit. `pip check` passed. The installed native executable matched
the locally built release binary by SHA-256. The measurements use both installed
launchers.

| Metric | Python | Rust |
| --- | ---: | ---: |
| Daemon CPU, percentage of one core over 10 seconds | 0.00% | 1.00% |
| Daemon RSS, median of 5 samples | 38.28 MiB | 2.84 MiB |
| Daemon PSS, median of 5 samples | 29.26 MiB | 1.17 MiB |
| Offline `--check` process wall time, median of 5 | 580.82 ms | 9.21 ms |
| Launch to first TCP connection, median of 3 | 526.07 ms | 12.74 ms |
| Form submission to fixture readiness, median of 3 | 256.77 ms | 239.15 ms |
| Fixture readiness to correct proxied body, median of 3 | 16.93 ms | 16.30 ms |
| Form submission to correct proxied body, median of 3 | 279.38 ms | 248.56 ms |
| Small proxied request, median of 50 | 4.06 ms | 10.28 ms |
| Small proxied request, 95th percentile of 50 | 5.48 ms | 10.84 ms |
| Full 8 MiB proxied body, single sample | 168.80 MiB/s | 169.43 MiB/s |
| Offline user installer, single fresh home | 8,392.99 ms | 19.01 ms |
| Installed footprint | 27.12 MiB | 1.33 MiB |
| Added runtime package dependencies | 15 | 0 |

CPU measures the supervisor process only. The Python and Rust windows lasted
10.012 and 10.005 seconds and recorded 0 and 10 CPU ticks respectively.
Wake timing begins just before the HTTP form request. The fixed fixture delays
readiness for 100 ms after binding and records its monotonic readiness time.
Application readiness ends when the proxied response includes the expected
bytes. Application polling uses 10 ms intervals. The two wake stage medians are
calculated independently, so they need not add to the total median.

The stream includes receipt of all bytes in the client. It excludes payload
verification time. The installations begin with local prepared artifacts and end
when their user installers exit. Footprint counts regular files in the launcher,
Sleepi config and kit, and the Python virtual environment where applicable. The
dependency count excludes bootstrap tooling and preinstalled system libraries.
Build time, download time, and base operating system or Python interpreter
installation are outside the measured boundary.

These are descriptive measurements from one host. Rust used less resident
memory and started sooner on this fixture. Its measured CPU use and small
request latency were higher. Repeated observations on approved field hosts are
needed before deciding how much these differences matter to operators.

## Contract and failure checks

The paired suite matched both offline check JSON results, including the failed
probe and exit code, passive HTTP 503, rejected malformed wakes, accepted HTTP
303 wake, one start per wake, and the reachable response and full stream body.
The earlier native build at `1b5b84f` accepted a missing `seconds` field with
HTTP 303 and started once. Frozen Python returned HTTP 400 and started zero
times. The candidate returns HTTP 400 and starts zero times for missing, empty,
duplicate and nonnumeric durations. An easy reproducer is a form POST to
`/.sleepi/wake` with only `return_to=/` while the wake form is available.

The older native launcher did not enable durable storage without an explicit
`--state-dir`. In the rollback fixture it served the awake application with
HTTP 200 while the default state directory still contained only Python's
previous asleep record. The candidate uses the selected config path plus
`.state` by default. The rollback test now reads durable ready and asleep
records through the frozen Python package for all three installed launchers.

| Control | Observed rejection |
| --- | --- |
| Remove both workload sample maps | Missing workload sample map |
| Give Rust a different idle window | Unmatched workloads |
| Remove Python's RSS metric | Missing metric |
| Remove Rust's readiness observation | Missing or invalid observations |
| Add an invalid Python request observation | Missing or invalid observations |
| Substitute HTTP 500 for Rust's accepted wake in the report | Unapproved contract difference |
| Clear both contract records | Missing contract observations |
| Replace both request p95 summaries with zero | Summary disagrees with valid request samples |
| Serve the wrong 1 MiB body at the correct HTTP status and size | Both runs rejected the content and released both ports |
| Corrupt the rollback snapshot | Invalid snapshot detected before writing the active state or launcher |

The normal comparison also checks both listeners are gone after each runtime.
The quiet rollback trial verified offline and live `--check`, HTTP 503 → 200 →
503, and durable ready → asleep for each of Python, Rust and restored Python.
Each stage executed one start and one stop. It protected six config, notes and
helper files. It compared the saved state at upgrade and restored the exact
snapshot and Python launcher before the final cycle.

## Installed recovery

Two restart regressions in the earlier native build `c6d974a` were reproduced
independently on [#117](https://github.com/ndx-au/sleepi/issues/117#issuecomment-7740241340).
A 14-second wake hold disappeared on disk and the native supervisor reported
2 seconds remaining after restart, while Python reported 13 seconds. On a
synthetic prior boot ID, the native supervisor also ignored a saved ready
target with `on_boot=restore` and an absent upstream.

The current candidate persisted the full 14-second hold in both runtimes.
After restarting only the supervisor on the same boot, Python reported
13 seconds remaining and Rust reported 14.
The harness compared each runtime's remaining time with its original
monotonic deadline and the saved hold after restart with the pre-restart
record. Each runtime started its upstream once.

A prior-boot ready record produced HTTP 200 and one start in both runtimes.
A prior-boot asleep record produced HTTP 503 and no starts. An unknown upstream
produced an unavailable state with the original record intact. Both runtimes
withheld lifecycle actions and preserved an invalid record. These tests use a
synthetic prior boot identity. They exercise installed recovery without
qualifying a real host reboot.

The hold check rejected clearing the saved hold before restarting, and the
ready restore check rejected the HTTP 503 and zero starts from a fixture with
an asleep record. Every run closed both loopback listeners. The matched Linux
suite found zero remaining contract differences in the checks described here.

## Reproduce in scratch

Use a private job directory under the mounted build volume. Keep the checkout
and Rust target in separate scratch paths. Prepare a reference wheelhouse using
`git archive 2bf28fc` into an isolated directory, then
`python -m pip wheel --wheel-dir "$job/wheels" "$job/reference"`. Use Python
3.12 from a virtual environment, and install the reference wheel and its
dependencies in that environment. These commands assume the tests run from the
candidate checkout and the Cargo and temporary output paths are already set.

```sh
cargo +1.97.1 fmt --all -- --check
cargo +1.97.1 clippy --locked --offline --all-targets -- -D warnings
cargo +1.97.1 test --locked --offline
cargo +1.97.1 build --locked --offline --release --bin sleepi
python -B -m tests.p22_comparison \
  --native-bin "$CARGO_TARGET_DIR/release/sleepi" --wheel-dir "$job/wheels" \
  --work-dir "$job/p22" --output "$job/p22.json"
python -B -m tests.p22_recovery \
  --native-bin "$CARGO_TARGET_DIR/release/sleepi" --wheel-dir "$job/wheels" \
  --work-dir "$job/recovery" --output "$job/recovery.json"
python -B -m tests.p22_rollback \
  --native-bin "$CARGO_TARGET_DIR/release/sleepi" --wheel-dir "$job/wheels" \
  --work-dir "$job/rollback" --output "$job/rollback.json"
```

The report values come from one passing comparison, with full response and
state observations retained privately. The report artifact hashes, wheel
dependency versions and exact process samples are in the private run data.
The migration notes describe the supported quiet rollback scope. The Linux
measurements and rehearsal do not qualify macOS, FreeBSD, WSL 2 or a live
cutover.

- [Quiet migration and rollback](native-alpha-migration.md)
- [Matched Linux measurements and differences](https://github.com/ndx-au/sleepi/issues/117)
- [External qualification](https://github.com/ndx-au/sleepi/issues/119)
