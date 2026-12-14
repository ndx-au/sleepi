# Reserve capacity only around startup

Resource Cop owns admission. Sleepi alone observes activity and changes service
state. A missing provider must never stop a service. Leave admission off unless
the operator selects a trusted local provider. When enabled, fail closed on
unavailable capacity so a provider outage cannot cause a startup storm.

## Provisional startup.v1 contract

Resource Cop [P12](https://github.com/ndx-au/resource-cop/issues/66) defines
the semantics. At provider revision `bfe602e` there was no shared wire example.
Treat this transport as provisional until paired qualification. No provider
library, discovery or network listener is required.

Use one newline-delimited UTF-8 JSON request and response per local Unix stream
connection in a private directory. Limit responses to 8192 bytes. See the
[replay vectors](../startup-v1.json), each a simulated second, request and
response. The 1 GiB estimate in these vectors allocates no memory.

- Echo `version` and `request_id`. Generate a unique ID per wake. The provider
  reserves atomically for `acquire` using `memory_bytes` as an estimate.
  A `granted` response carries the requested lifetime in milliseconds
  (startup deadline plus five seconds, at most one hour) and printable reason.
  A repeated grant for the same ID never extends expiry, returning remaining
  time. Sleepi retries only explicit deferrals, never an ambiguous grant.
- A `retry` response names a reason and positive `retry_ms`. Keep the same
  request while waiting. A provider can defer without granting a reservation.
  Never echo secrets or host details in a reason.
- Completion, cancellation and failure send idempotent `release` by request ID.
  Close even an unknown ID so a late acquire cannot resurrect it. A stale
  release cannot free a newer reservation. Expired requests return `expired`.
  Retain tombstones through the possible retry window. On provider restart,
  preserve unexpired grants or quarantine capacity until they must have expired.
  On consumer death, the provider reclaims capacity by expiry.
- No listener, EOF, timeout, malformed reply, unknown version or non-grant
  other than retry means unavailable. For example, closing the stream after
  reading an acquire prevents launch and triggers best-effort release. Bound
  each exchange to one second. If release fails rely on provider expiry.
  A confirmed reservation covers launch and readiness even if contact is lost.
