# P22 Linux Python and Rust comparison

Measured the frozen Python release at
`2bf28fc48f71b5cfa0965cb054026de6e953d613` and the native candidate at
`c6d974ac0ddaf6a9238c3880810f8d0959276725`. Both ran in sequence on the same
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
| Daemon CPU, percentage of one core over 10 seconds | 0.10% | 1.20% |
| Daemon RSS, median of 5 samples | 38.08 MiB | 2.78 MiB |
| Daemon PSS, median of 5 samples | 29.28 MiB | 1.15 MiB |
| Offline `--check` process wall time, median of 5 | 596.85 ms | 10.19 ms |
| Launch to first TCP connection, median of 3 | 578.51 ms | 12.10 ms |
| Form submission to fixture readiness, median of 3 | 247.54 ms | 245.04 ms |
| Fixture readiness to correct proxied body, median of 3 | 16.25 ms | 12.80 ms |
| Form submission to correct proxied body, median of 3 | 265.64 ms | 261.65 ms |
| Small proxied request, median of 50 | 3.63 ms | 10.25 ms |
| Small proxied request, 95th percentile of 50 | 4.35 ms | 10.49 ms |
| Full 8 MiB proxied body, single sample | 139.97 MiB/s | 206.08 MiB/s |
| Offline user installer, single fresh home | 8,123.36 ms | 23.00 ms |
| Installed footprint | 27.12 MiB | 1.30 MiB |
| Added runtime package dependencies | 15 | 0 |

CPU measures the supervisor process only. The Python and Rust windows lasted
10.011 and 10.005 seconds and recorded one and twelve CPU ticks respectively.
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
| Serve the wrong 1 MiB body at the correct HTTP status and size | Both runs rejected the content and released both ports |
| Corrupt the rollback snapshot | Invalid snapshot detected before writing the active state or launcher |

The normal comparison also checks both listeners are gone after each runtime.
The quiet rollback trial verified offline and live `--check`, HTTP 503 → 200 →
503, and durable ready → asleep for each of Python, Rust and restored Python.
Each stage executed one start and one stop. It protected six config, notes and
helper files. It compared the saved state at upgrade and restored the exact
snapshot and Python launcher before the final cycle.

## Open contract regression

**Major — an active wake hold shortens after restarting the native supervisor.**
In a separate installed-launcher run, both runtimes used a 3-second default hold
and a 1-second idle poll. Each received one wake POST with
`seconds=14&return_to=/`. After the proxied body arrived, the saved Python
record contained a 14-second hold and the native record contained no hold. Each
supervisor was stopped and restarted while its own upstream remained ready.
Live `--check` reported 13 seconds remaining for Python and 2 seconds for Rust.
Both ran only one start. The loss of the selected hold can allow an early stop.
This keeps the Linux comparison issue open for remediation.

To reproduce with the loopback fixture, configure
`wake.min_awake_seconds = 3`, `idle.poll_seconds = 1`, and an idle probe
returning `{"idle_seconds":60}`. Start the installed launcher and wait for
the wake form. Submit the 14-second form, wait for the proxied body, then read
`wake_hold` in the service record under the selected config's state directory.
Stop only the supervisor and restart it with the same config and state. Read
`remaining_min_awake_seconds` from the first `--check` result with
`observation_source` equal to `live`. Keep the other runtime stopped while
performing each trial.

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
