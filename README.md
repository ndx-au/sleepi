# Sleepi

> Standalone development has ended. This repository remains available for reference and existing releases. Development continues privately in NDU pending public beta.

Sleepi lets occasionally used HTTP services sleep between visits. A small Rust proxy keeps the same URL available and starts the application on explicit request. Applications can run as standalone processes or as an owned group of Docker Compose services.

Sleepi runs in the foreground and reads declarative JSON. It works without Docker, Resource Cop or an external reverse proxy. See [platform support](docs/platform-support.md) for tested environments. Debian has been verified. Live macOS, FreeBSD and WSL 2 qualification remains open.

## Install for the current user

Download the executable for your operating system and architecture from the
[alpha releases](https://github.com/ndx-au/sleepi/releases). Linux uses
`sleepi-linux-x86_64` or `sleepi-linux-aarch64`. macOS uses
`sleepi-darwin-x86_64` or `sleepi-darwin-aarch64`. Verify the executable
against the release's `SHA256SUMS` before running it.

```sh
install -d "$HOME/.local/bin"
install -m 0755 ./sleepi-linux-x86_64 "$HOME/.local/bin/sleepi"
"$HOME/.local/bin/sleepi" init
```

Use the example filename that matches your machine. Add `$HOME/.local/bin`
to your `PATH` for bare `sleepi` commands. The executable ships with a
Python-free demo. The external lifecycle commands defined by an existing
configuration may have their own runtime dependencies.

When upgrading a Python alpha, follow the
[migration and rollback guide](docs/native-alpha-migration.md) before
replacing the launcher. The Python source, historic wheel and legacy
installer support reference and rollback work. The old suite installer at
`ndx.au` resolves its previously pinned artifacts. Consult the
[NDU development channel](https://github.com/ndx-au/ndu#development) for suite
integration status.

## Try the bundled service

On a fresh user install, start the foreground daemon in one terminal. If you already have a configuration, review it first. Starting Sleepi applies the boot policy of every configured service.

```sh
~/.local/bin/sleepi
```

Open [the test front door](http://127.0.0.1:8080/). It should stay asleep until you click **Wake service** or request a wake from a second terminal as the same user.

```sh
export PATH="$HOME/.local/bin:$PATH"
sleepi status
sleepi wake test
sleepi status
```

Refresh the page when ready to see `Sleepi native demo service is awake!`. Leave it quiet and check `sleepi status` again. The demo uses a 30-second idle threshold and a ten-second minimum awake time. See `~/.sleepi/svc/test/AGENTS.md` for the expected start and stop counts.

## What visitors see

Visitors use the same URL whether the service is awake or asleep. While awake, Sleepi forwards requests to the application. While asleep, it serves a page with a wake button and an editable “Keep awake for at least” duration. The clock starts when the application is ready. Background clients can retry after someone wakes the service. The operator controls access to the front door, for example through Tailscale.

## Choose a first service

Start with a noncritical tool used interactively, such as a document converter with a visible queue. Follow the [setup assessment](docs/setup.md#check-eligibility-before-enabling-sleep) with teardown disabled. Check during an upload, after the client disconnects, while the worker runs and during a download. A quiet HTTP connection tells you nothing about queued work. Keep automatic sleep off if accepted jobs can arrive during teardown or an unattended caller cannot wait for a manual wake.

- For Docker Compose, use lifecycle commands and activity probes that cover the whole group. Existing configurations that call the [reference Python helper](share/user-kit/COMPOSE.md) need its original interpreter until those commands are migrated. Leave shared dependencies running.
- For several heavy applications, [optional startup admission](docs/configuration.md#optional-startup-capacity) on Linux can coordinate wakes with a compatible [Resource Cop v1 provider](docs/decisions/0011-startup-capacity.md). Admission is off by default. When enabled, an unavailable provider blocks startup. Resource pressure never authorizes shutdown.
- Use the [developer trial](docs/trials/p10/README.md) to compare resource use and wake latency. The [Frodo household trial](PRD.md#frodo-trial) evaluates Immich separately.

## Configure a service

1. Follow the [setup guide](docs/setup.md) or the installed instructions in `~/.sleepi/AGENTS.md`. Add each service to `~/.sleepi/config.json` with a listening address, upstream URL, lifecycle actions and readiness check. [Configuration format](docs/configuration.md)
2. Choose an idle probe that reflects real work. For a photo service, that might mean inspecting upload activity and background jobs through a command or querying an application endpoint. Either returns JSON such as `{"idle_seconds": 1200}`. An agent can help identify timestamps worth trusting.
3. Preview the decision with `sleepi --check`. Try it during a transfer and again when quiet. A failed probe keeps the service awake.
4. By default, Sleepi reads `~/.sleepi/config.json` from any working directory. Pass `--config PATH` for another file, including a legacy `./sleepi.json`. If the selected file is missing, Sleepi prints that full path and exits before probes or listeners. The offline report shows unknown runtime observations and any conditions that must be met before shutdown.
5. Run `sleepi` to serve the configured front doors in the foreground. Sleepi reconciles each service with its saved state and live probes. Set `--state-dir` to use a dedicated persistent directory. The system unit and `scripts/sleepi-system` pass `--config /etc/sleepi/config.json`. [Reference systemd deployment](docs/systemd/operations.md)

By default, 30 minutes of observed inactivity makes a service eligible for shutdown. Sleepi samples activity again before committing to a stop. By default, an unfinished HTTP transfer or an unexpired wake interval keeps the service running. The stop helper must also prevent new work from entering while it checks the queue and begins shutdown. If it cannot guarantee that, keep the service awake. [Service block and shutdown rules](PRD.md#proposed-service-block)

## Operate services

Run operator commands as the daemon user with the same configuration. Replace `SERVICE` with the configured service ID.

| Command | Behavior |
| --- | --- |
| `sleepi init [--guide]` | Create the validated loopback example under `~/.sleepi/` without overwriting edits, or print configuration/recovery guidance and the [wiki pointer](https://github.com/ndx-au/sleepi/wiki) (owned by Neon). |
| `sleepi status` | Read versioned daemon snapshots as JSON, including pending wait identity and cancellation eligibility. Safe for passive monitoring. No application or provider probes. |
| `sleepi summary` | Export the versioned NDU mesh aggregate summary JSON (`providers.sleepi`) from local operator snapshots. |
| `sleepi --check` | Preview shutdown decisions. Uses fresh daemon observations when available and can run read-only activity probes otherwise. |
| `sleepi wake SERVICE` | Request startup. Repeated requests during startup join the same attempt. Check status for readiness. |
| `sleepi cancel SERVICE` | Cancel a matching eligible capacity wait after revalidating identity and generation. A service that has started is left running. |
| `sleepi tui` | Open the interactive terminal overview. |
| `sleepi dashboard` | Serve the browser overview on loopback by default (`--listen HOST:PORT` to override). |

### SSH and browser access

Run `sleepi tui` over SSH to see every managed service, its current state, the reason for its sleep decision, and the remaining keep-awake time. Select a sleeping service to wake it. Opening or refreshing the overview leaves the services alone. A system install uses `sleepi-system tui`, which passes the absolute system config path.

For a browser overview, run `sleepi dashboard` as the daemon user and open `http://127.0.0.1:8765/`. The dashboard is optional. The [operator guide](docs/systemd/operations.md#open-the-operator-overview) explains how to reach it through SSH and diagnose a disconnected daemon.

## Development

Build the native executable with `cargo +1.97.1 build --locked --release --bin sleepi` and run checks with `cargo +1.97.1 test --locked`. The [exit report](full-auto-exit.md) records independent checks, optional integrations and outstanding field trials.

See the [product requirements](PRD.md). Contributors follow the [agent guide](AGENTS.md), [roadmap](ROADMAP.md), and [progress log specification](.progress/README.md).

The bundled dotProgress specification and optional agent integration come from upstream revision `64c6d08`. Its MIT notice covers those materials. [Progress specification](.progress/README.md) · [Upstream](https://github.com/ndx-au/dotProgress) · [License](.progress/LICENSE)
