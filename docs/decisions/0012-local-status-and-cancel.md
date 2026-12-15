# Versioned local status and confirmed cancellation

Ops Man and other local consumers need a side-effect-free view of whether a
capacity wait is pending, which wait it is, and whether cancellation is still
eligible. Mesh aggregates stay in P14. Pin NDU protocol framing at revision
`09d0941` for suite vocabulary only.

## Local status schema

`sleepi status` and the operator snapshot share schema version 1. Each live row
names `schema`, service identity, lifecycle state, decision reasons and an
explicit `pending_wait` field. When no wait is pending, `pending_wait` is JSON
`null`. A wait object carries opaque `identity`, monotonic `generation`,
`cancellation_eligible`, `reason` and `expires_ns`.

Missing observations stay unknown. Consumers must never treat a missing or null
`cancellation_eligible` as true. Unsupported schema versions surface as
`state=unsupported` / `freshness=unsupported` and are treated as unknown.
Unreachable daemons remain distinct from unsupported schema and from a
non-waiting live service.

Reading status performs no wake, idle-timer reset, provider probe or lifecycle
mutation.

## Confirmed cancellation

Cancel is a local operator action. The request carries the wait identity and
generation from the consumer's snapshot. The daemon revalidates immediately
before acknowledging. A matching eligible wait cancels exactly once and only
withdraws the capacity wait. A service that has already begun startup is left
running.

Reject after expiry, identity change, generation mismatch, race with
completion or a duplicate cancel. Each rejection states why and mutates
nothing. The CLI binds to a fresh eligible wait when the caller omits identity
fields; Ops Man and tests pass them explicitly.

## Qualification

Replay disposable admission fixtures with `tests.test_local_status` and the
existing admission suite. Known-bad controls: a status read that wakes or
resets idle eligibility, a cancel that stops a launched service, and a stale
cancel that clears a newer wait.
