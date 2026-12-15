# 0015 · Port Sleepi to Rust before suite consolidation

Accepted on 15 December 2026 by the product owner. Implementation and cutover remain separate milestones.

## Decision

Build a native MIT-licensed Rust replacement in the Sleepi repository. Keep Python as the shipping runtime, executable reference and rollback target during the port. The suite needs one distribution toolchain, native installation without a Python environment, and reusable protocol and platform code. No reduction in idle cost is assumed.

This supersedes the P15 and P18 choice of whether to begin implementation. Keep #86, #87 and #102–#104 open for comparative evidence, independent review and release readiness. The operator decision does not satisfy live trials or change production defaults.

## Compatibility contract

Freeze the reference at 2bf28fc and record subsequent approved behavior changes explicitly. Run the same black-box traces against separate disposable Python and Rust instances. Compare CLI output, exit codes, JSON and HTTP contracts, proxy streams, status, cancellation, configuration, state, setup and service supervision. Normalize nondeterministic fields only. Preserve lifecycle behavior across restart, interrupted uploads, concurrent wake requests, capacity loss and network outages. Never run two supervisors against the same service or state directory.

## Promotion and rollback

Use the suite's pinned toolchain and a Debian build worker. Retain Python for development comparisons only after cutover. Verify a clean native install including the demo without Python. Require matched P15 and P18 measurements, independent platform review, an approved reversible alpha and a tested rollback to a readable state snapshot before retiring the old runtime. If parity fails, keep Python active and record a reproducer. Import into NDU only after qualification. No user data, host configuration or private evidence travels with the source.
