# Sleepi

Sleepi lets occasionally used HTTP services sleep between visits. A small Python proxy keeps the same URL available and starts the application on explicit request. Applications can run as standalone processes or as an owned group of Docker Compose services.

**Project status:** The Python CLI serves ready applications through a foreground proxy, supports manual wake and automatic sleep, and recovers service state across restarts. [Product requirements](PRD.md) Qualified hosts, filesystem properties, and supervisor steps are recorded in [Platform support](docs/platform-support.md).

## Choose a first service

Start with a noncritical tool used interactively, such as a document converter with a visible queue. Follow the [setup assessment](docs/setup.md#verify-before-automatic-sleep) with teardown disabled. Check during an upload, after the client disconnects, while the worker runs and during a download. A quiet HTTP connection tells you nothing about queued work. Keep automatic sleep off if accepted jobs can arrive during teardown or an unattended caller cannot wait for a manual wake.

- For a [Compose group](share/user-kit/COMPOSE.md), use the installed `~/.sleepi/COMPOSE.md` with the local interpreter path. Leave shared dependencies running.
- For several heavy applications, [optional startup admission](docs/configuration.md#optional-startup-capacity) can coordinate wakes with a compatible Resource Cop daemon. Standalone use requires neither Docker nor Resource Cop.
- Use the [developer trial](docs/trials/p10/README.md) to compare resource use and wake latency. The [Frodo household trial](PRD.md#frodo-trial) evaluates Immich separately.

## Install for the current user

From a checkout of this repository, as the account that will run Sleepi:

```sh
./scripts/install-user.sh
```

The installer needs Python 3.11 or newer with virtualenv support (`python3 -m venv`; on Debian that is the `python3-venv` package). It creates an isolated environment and the launcher at `~/.local/bin/sleepi`. It does not need root. It prints that absolute launcher path. When `~/.local/bin` is not on `PATH`, it prints the `export` that adds it. The first run writes `~/.sleepi/AGENTS.md`, `~/.sleepi/config.json`, and the bundled test service in `~/.sleepi/svc/test/`. Follow those notes to run the test service and, later, to move a service to system scope. Running the installer again upgrades the program and leaves an existing configuration, customized notes, and edited helper scripts in place.

To install a built wheel instead of this checkout, pass the wheel path. The script and `share/user-kit/` still come from this checkout:

```sh
./scripts/install-user.sh dist/sleepi-0.1.0-py3-none-any.whl
```

## What visitors see

Visitors use the same URL whether the service is awake or asleep. While awake, Sleepi forwards requests to the application. While asleep, it serves a page with a wake button and an editable “Keep awake for at least” duration. The clock starts when the application is ready. Background clients can retry after someone wakes the service. The operator controls access to the front door, for example through Tailscale.

## How operators configure it

1. Install with `./scripts/install-user.sh`, or in a Python 3.11+ virtual environment with `python -m pip install .`. Add each service to `~/.sleepi/config.json` with a listening address, upstream URL, lifecycle actions and readiness check. [Configuration format](docs/configuration.md)
2. Choose an idle probe that reflects real work. For a photo service, that might mean inspecting upload activity and background jobs through a command or querying an application endpoint. Either returns JSON such as `{"idle_seconds": 1200}`. An agent can help identify timestamps worth trusting.
3. Preview the decision with `sleepi --check`. Try it during a transfer and again when quiet. A failed probe keeps the service awake.
4. An unmarked command reads `~/.sleepi/config.json` from any working directory. Pass `--config PATH` for another file, including a legacy `./sleepi.json`. If the selected file is missing, Sleepi prints that full path and exits before probes or listeners. The offline report shows unknown runtime observations and any conditions that must be met before shutdown.
5. Run `sleepi` to serve the configured front doors in the foreground. Sleepi reconciles each service with its saved state and live probes. Set `--state-dir` to use a dedicated persistent directory. The system unit and `scripts/sleepi-system` pass `--config /etc/sleepi/config.json`. [Reference systemd deployment](docs/systemd/operations.md)

By default, 30 minutes of observed inactivity makes a service eligible for shutdown. An unfinished HTTP transfer or an unexpired wake interval keeps it running. [Service block and shutdown rules](PRD.md#proposed-service-block)

## Operate services over SSH or in a browser

Run `sleepi tui` over SSH to see every managed service, its current state, the reason for its sleep decision, and the remaining keep-awake time. Select a sleeping service to wake it. Opening or refreshing the overview leaves the services alone. A system install uses `sleepi-system tui`, which passes the absolute system config path.

For a browser overview, run `sleepi dashboard` as the daemon user and open `http://127.0.0.1:8765/`. The dashboard is optional. The [operator guide](docs/systemd/operations.md#open-the-operator-overview) explains how to reach it through SSH and diagnose a disconnected daemon.

## Development

Contributors follow the [agent guide](AGENTS.md), [roadmap](ROADMAP.md), and [progress log specification](.progress/README.md).

The bundled dotProgress specification and optional agent integration come from upstream revision `64c6d08`. Its MIT notice covers those materials. [Progress specification](.progress/README.md) · [Upstream](https://github.com/ndx-au/dotProgress) · [License](.progress/LICENSE)
