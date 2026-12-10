# Sleepi

Frodo is a mini PC that hosts Immich for three people who use it a few minutes a month. Sleepi is designed to give that memory and CPU time back to the host between visits. The tradeoff is a deliberate click and a few minutes of startup time when someone wants their photos.

**Project status:** Sleepi is at the specification stage. The first implementation will be a persistent Python CLI. The commands below describe its planned interface. [Product requirements](PRD.md)

## What visitors see

Visitors use the same URL whether the service is awake or asleep. While awake, Sleepi forwards requests to the application. While asleep, it serves a page with a wake button and an editable “Keep awake for at least” duration. The clock starts when the application is ready. Background clients can retry after someone wakes the service. The operator controls access to the front door, for example through Tailscale.

## How operators configure it

1. Give each service a block in `sleepi.json` with a listening address, upstream URL, start and stop actions, and readiness check.
2. Choose an idle probe that reflects real work. For a photo service, that might mean inspecting upload activity and background jobs through a command or querying an application endpoint. Either returns JSON such as `{"idle_seconds": 1200}`. An agent can help identify timestamps worth trusting.
3. Preview the decision with `sleepi --check --config ./sleepi.json`. Try it during a transfer and again when quiet. A failed probe keeps the service awake.
4. Run `sleepi --config ./sleepi.json` under a supervisor that starts at boot. The CLI also discovers `sleepi.json` in its working directory. Each service can start awake, start asleep, or restore its previous state.

By default, 30 minutes of observed inactivity makes a service eligible for shutdown. An unfinished HTTP transfer or an unexpired wake interval keeps it running. [Service block and shutdown rules](PRD.md#proposed-service-block)

## Development

Contributors follow the [agent guide](AGENTS.md), [roadmap](ROADMAP.md), and [progress log specification](.progress/README.md).

The bundled dotProgress specification and optional agent integration come from upstream revision `64c6d08`. Its MIT notice covers those materials. [Progress specification](.progress/README.md) · [Upstream](https://github.com/ndx-au/dotProgress) · [License](.progress/LICENSE)
