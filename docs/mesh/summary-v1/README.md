# Sleepi mesh summary fixtures (v1)

Synthetic fixtures for the opt-in `providers.sleepi` aggregate. These are not
live meshd frames.

| Pin | Value |
| --- | --- |
| NDU protocol revision | `1a5dc004c8489c1bc5ef3d9abee3db11901bd6a9` (`1a5dc00`, `protocol/README.md`, `protocol/examples/summary.json`) |
| Sleepi schema | version `1`, fields `age_ms`, `awake`, `asleep` only, max frame `16384` bytes |
| Freshness thresholds | `<= 15000 ms` live, `> 15000 ms` and `<= 60000 ms` stale (3 missed 5 s intervals), `> 60000 ms` expired (12 missed 5 s intervals) |

## Files

| File | Meaning |
| --- | --- |
| `pinned-ndu-summary.json` | Vendored copy of the NDU example at the pin |
| `live-mixed.json` | Fresh Sleepi-only document for two awake and one asleep |
| `empty-services.json` | Fresh Sleepi-only document for a configured empty service set (`awake: 0`, `asleep: 0`) |
| `absent-provider.json` | Versioned document with no Sleepi provider (absent/unknown, never zero) |
| `stale-provider.json` | Sleepi provider aged past the 15000 ms stale threshold (`<= 60000 ms`) |
| `expired-provider.json` | Sleepi provider aged past the 60000 ms expiry threshold |
| `privacy-forbidden.json` | Known-bad payload embedding a service name (must fail redaction) |
