# Reserve capacity only around startup

Resource Cop owns admission. Sleepi alone observes activity and changes service
state. Leave admission off unless the operator selects a trusted local
provider. When enabled, defer unavailable capacity to avoid a startup storm.
Pressure or a lost reservation can never authorize shutdown.

## Resource Cop startup_lease v1

Use the [P12 contract](https://github.com/ndx-au/resource-cop/blob/7178abc6a3a9dfb2ea29e89e64d2c619e9843c5b/docs/decisions/0002-startup-capacity.md).
The [request and result examples](../startup-v1.json) match the provider's
`docs/contracts/startup-v1.json` at that revision. This replaces the
provisional startup.v1 transport. No provider library is required.

1. Send one newline-terminated UTF-8 JSON-RPC 2.0 request per private Unix
   connection from the same Sleepi process. The provider checks the peer PID.
   Match schema version 1, numeric RPC ID and result version 1. Reject duplicate
   fields anywhere, error envelopes, malformed grants and mismatched IDs.
2. Call `begin` once per coalesced wake for a 120-second ticket. A retry
   before ticket issuance uses an empty ID. After issuance, reuse the
   opaque ID for acquisition and release. Wait at least `retry_ms` after
   each deferral. Display its reason and allow cancellation while queued.
3. Send `acquire` with `memory_bytes` as `ram_bytes`, the startup deadline
   plus five seconds as `ttl_s` (protocol range 1–60), and a fresh storage
   observation on each deferred attempt. Report destination and root free
   space, device IDs, destination mount ID and expected bytes. This adapter
   supports existing local directories and sends null for `required_mount`.
4. After a grant, reconcile upstream readiness and absence. Just before
   launching, confirm the same grant by repeating the identical acquire
   parameters. A provider restart invalidates old IDs. Never extend the
   original grant. Subtract RPC elapsed time from each `remaining_ms` and
   require enough time for the full startup deadline. Recheck the directory,
   inode, mount, filesystems and available space. An expired ticket, ambiguous
   response, short grant or changed destination blocks launch.
5. Release by ID after readiness, cancellation or failure, including a lost
   acquire reply. Limit each RPC and storage observation to one second.
   Missing provider, malformed response or timeout means unavailable, with
   explicit retry after recovery. The provider reaps reservations on peer
   death or expiry if release fails. After a start command is issued, never
   replay it or interrupt a service just because a lease disappears.

## Qualification

Run `python -m unittest -v tests.test_startup_contract tests.test_admission`
from a checkout with Sleepi installed in a disposable environment. To include
the Linux pairing tests, set `SLEEPI_RESOURCE_COPD` to the absolute path of
a compatible test executable. Use private scratch and runtime directories.
The tests start a private daemon with synthetic telemetry and its governor
disabled. Two installed Sleepi instances launch disposable marker commands.
The tests inspect slot ownership through the provider's budget response,
wait for readiness or interrupt only the disposable holder, and verify that
the waiter proceeds and the slot clears. This does not qualify a live deployment.
