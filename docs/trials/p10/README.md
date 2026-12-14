# Developer service trial

Use a Linux checkout and a disposable virtual environment with this revision
installed. From the repository root, with temporary storage and the runtime
directory set to private scratch, run the following.

```sh
python -m unittest -v tests.test_developer_trial
python -m tests.developer_trial > "$TMPDIR/report.json"
python -m tests.developer_trial --review < "$TMPDIR/report.json"
```

The runner has no live deployment mode. It binds only loopback ports, uses
one disposable proxy at a time and starts a separate Python converter. It
never allocates a large model or deliberately stresses the host. The reviewer
recomputes the summary from the samples and ignores the saved summary.
A missing observation, failed request, unmatched input or lost result
invalidates the comparison. The test mutates each of these in isolation.

## Measurement boundaries

- Run two pairs in opposite order, awake then asleep and asleep then awake.
  Each pair uses one daemon and two identical 4,352-byte uploads, one before
  the automatic stop and one after a manual wake. Disconnect after acceptance
  and verify each downloaded uppercase result byte for byte. Each new worker
  starts its receipt counter at one. The first pair measures awake after the
  first job, the second after the second job. Both measure asleep after the
  worker exits. No application traffic runs inside either idle window.
- Each one-second window contains five samples at 250 ms intervals. Reject
  samples over 62.5 ms off schedule. Use Linux procfs MemAvailable in bytes
  and compute idle CPU from changes in idle ticks over changes in aggregate
  ticks excluding duplicate guest time. The host counters include other work.
  Record daemon and live worker RSS in bytes, one-core CPU from process user
  and system tick deltas and disk read bytes from process I/O counter deltas.
  A stopped worker has no process samples. Cached reads can cost zero disk
  bytes. The proxy remains present in every window.
- Time each wake from sending the wake form POST to the first valid application
  response through the proxy. Poll at 25 ms plus request time. Expected 503
  starting pages are progress. Any failed workload request aborts the run.
  The result includes the start script, fixture launch, interpreter, application
  readiness and forwarding. It excludes browser rendering. Report nearest-rank
  p50 and p95 with n=2. Record elapsed time and sample worker and proxy RSS
  back to back after each response, including the first ready response. Recompute
  each pair’s peak from the sums at those instants and verify the final worker
  disk read count. Reject missing samples, noninteger receipts, decreasing
  cumulative counters or contradictory timing. Older reports without the
  component samples require a fresh run. Short peaks between
  samples and helper processes are excluded. Shared pages can count twice.

These short observations demonstrate the method only. They cannot predict
production savings or tail latency. Keep the household trial separate.

## Before attempting a live trial

Choose a noncritical, manually accessed service with reproducible input, a
drain guard, observable jobs and no incompatible unattended callers. Record
the original route, restart policies, service state and rollback commands.
Agree workload, cycle count, minimum available-memory gain, p95 ceiling and
rollback triggers with the operator before sampling. Run `sleepi --check`
during uploads, active jobs, downloads and quiet intervals with teardown
disabled. Rehearse route and state restoration in isolation. Obtain explicit
approval for the selected service and route change.

Copy the example below to a private checklist and substitute agreed values.
All flags must be true before enabling sleep. The numeric examples are test
inputs only. Run `python -m tests.developer_trial --preflight < checklist.json`
to check completeness. A checklist cannot grant approval.

```json
{
  "service_selected": false, "routing_approved": false,
  "rollback_rehearsed": false, "checks_during_work": false,
  "workload_agreed": false, "triggers_agreed": false,
  "max_p95_ms": 2000, "min_savings_bytes": 1048576, "cycles": 20
}
```

For approved field work, use matched forward and reverse pairs with the
same build and service workload, fixed settling intervals and a consistent
proxy. Start with 60 seconds settling and five-minute windows sampled every
five seconds. Include every worker and dependency in the service accounting.
Exercise a wake during a normal build. Keep raw evidence private. Reject
incomplete pairs. If a job is lost, work becomes unobservable, startup
fails or safety limits are crossed, suspend automatic stops, drain or recover
accepted jobs, restore the prior route, state and policies and verify results
and unrelated service access. Rehearse the same rollback even on success.
Report only sanitized samples, thresholds, request failures, verified job
counts, rollback and an independently reviewed keep, tune or revert decision
on [#59](https://github.com/ndx-au/sleepi/issues/59) and
[#60](https://github.com/ndx-au/sleepi/issues/60).
