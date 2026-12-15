# Sleepi mesh summary fixtures (v1)

Synthetic fixtures for the opt-in `providers.sleepi` aggregate. These are not
live meshd frames.

| Pin | Value |
| --- | --- |
| NDU protocol revision | `09d0941` (`protocol/README.md`, `protocol/examples/summary.json`) |
| Sleepi schema | version `1`, fields `age_ms`, `awake`, `asleep` only |

## Files

| File | Meaning |
| --- | --- |
| `pinned-ndu-summary.json` | Vendored copy of the NDU example at the pin |
| `live-mixed.json` | Fresh Sleepi-only document for two awake and one asleep |
| `absent-provider.json` | Versioned document with no Sleepi provider (unknown) |
| `stale-provider.json` | Sleepi provider aged past the stale threshold |
| `privacy-forbidden.json` | Known-bad payload embedding a service name (must fail redaction) |
