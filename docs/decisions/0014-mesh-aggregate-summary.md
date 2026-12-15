# 0014 · Opt-in mesh aggregate summary

## Context

M7 P14 requires Sleepi to expose awake and asleep service counts for NDU mesh
publication without revealing names, ports, URLs, queues or actions. NDU owns
meshd and network discovery. Sleepi owns only the local aggregate provider
interface. Pin NDU protocol framing at revision `09d0941`.

## Decision

- `sleepi summary` reads the existing operator snapshots and emits a versioned
  document whose optional `providers.sleepi` object contains only `age_ms`,
  `awake` and `asleep`.
- Any unreachable or unclassifiable service makes the whole fleet sample
  unknown. Missing providers stay absent; consumers must never treat absence or
  stale freshness as zero counts.
- Privacy redaction fails closed when forbidden fields appear.
- Mesh publication is off by default. An explicit `mesh.share: true` in the
  config root lets the daemon expose a private Unix socket under
  `$XDG_RUNTIME_DIR`. That socket serves only the passive aggregate and rejects
  wake, cancel and sleep. Stopping the daemon or clearing share withdraws the
  socket. Sleepi never binds mesh TCP ports or announces peers.
- Proxy front doors and admission remain independently configurable whether
  share is on or off. Injected failed or malformed peer frames do not mutate
  lifecycle state.

## Consequences

Standalone tests vendor the pinned `summary.json` shape and do not require a
live NDU checkout. Live meshd LAN/tailnet qualification remains external and
does not block fixture clearance.
