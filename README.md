# Sleepi

Frodo is a mini PC that hosts Immich for three people who use it a few minutes a month. Sleepi is designed to give that memory and CPU time back to the host between visits. The tradeoff is a deliberate click and a few minutes of startup time when someone wants their photos.

**Project status:** The Python CLI serves ready applications through a foreground proxy, supports manual wake and automatic sleep, and recovers service state across restarts. [Product requirements](PRD.md)

## What visitors see

Visitors use the same URL whether the service is awake or asleep. While awake, Sleepi forwards requests to the application. While asleep, it serves a page with a wake button and an editable “Keep awake for at least” duration. The clock starts when the application is ready. Background clients can retry after someone wakes the service. The operator controls access to the front door, for example through Tailscale.

## How operators configure it

1. Install Sleepi in a Python 3.11+ virtual environment with `python -m pip install .`. Add each service to `sleepi.json` with a listening address, upstream URL, lifecycle actions and readiness check. [Configuration format](docs/configuration.md)
2. Choose an idle probe that reflects real work. For a photo service, that might mean inspecting upload activity and background jobs through a command or querying an application endpoint. Either returns JSON such as `{"idle_seconds": 1200}`. An agent can help identify timestamps worth trusting.
3. Preview the decision with `sleepi --check --config ./sleepi.json`. Try it during a transfer and again when quiet. A failed probe keeps the service awake.
4. Omit `--config` to use `sleepi.json` in the working directory. The offline report shows unknown runtime observations and any conditions that must be met before shutdown.
5. Run `sleepi --config ./sleepi.json` to serve the configured front doors in the foreground. Sleepi reconciles each service with its saved state and live probes. Set `--state-dir` to use a dedicated persistent directory. [Reference systemd deployment](docs/systemd/operations.md)

By default, 30 minutes of observed inactivity makes a service eligible for shutdown. An unfinished HTTP transfer or an unexpired wake interval keeps it running. [Service block and shutdown rules](PRD.md#proposed-service-block)

## Operate services over SSH or in a browser

Run `sleepi tui --config ./sleepi.json` over SSH to see every managed service, its current state, the reason for its sleep decision, and the remaining keep-awake time. Select a sleeping service to wake it. Opening or refreshing the overview leaves the services alone.

For a browser overview, run `sleepi dashboard --config ./sleepi.json` as the daemon user and open `http://127.0.0.1:8765/`. The dashboard is optional. The [operator guide](docs/systemd/operations.md#open-the-operator-overview) explains how to reach it through SSH and diagnose a disconnected daemon.

## Development

Contributors follow the [agent guide](AGENTS.md), [roadmap](ROADMAP.md), and [progress log specification](.progress/README.md).

The bundled dotProgress specification and optional agent integration come from upstream revision `64c6d08`. Its MIT notice covers those materials. [Progress specification](.progress/README.md) · [Upstream](https://github.com/ndx-au/dotProgress) · [License](.progress/LICENSE)
