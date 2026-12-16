# Sleepi installation

Sleepi reads `~/.sleepi/config.json` by default. Its default state directory
is `~/.sleepi/config.json.state`. Re-running `sleepi init` preserves existing
configuration and helper files.

Run `sleepi --check` to preview the configured actions. Read
[the bundled demo instructions](svc/test/AGENTS.md) to try a fresh installation.
Review the activity probes and boot policy for every registered service before
starting the daemon. See the [setup guide](https://github.com/ndx-au/sleepi/blob/main/docs/setup.md)
before adding a service.

For Compose groups or existing helper scripts, see [COMPOSE.md](COMPOSE.md).
