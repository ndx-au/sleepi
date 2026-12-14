# Set up a service

Open this guide from the repository [AGENTS.md](../AGENTS.md). For a service
that is already integrated, read `AGENTS.md` in that service directory before
changing anything.

Inputs are a service id, the install scope, and the requested manager. The
service id is a single path component (`[A-Za-z0-9._-]+`). It is also the
saved-state key, so do not rename it later.

| Scope | Config | Service directory | Who writes |
| --- | --- | --- | --- |
| User | `~/.sleepi/config.json` | `~/.sleepi/svc/<id>/` | The user who runs the launcher |
| System | `/etc/sleepi/config.json` | `/etc/sleepi/svc/<id>/` | An administrator |

An unmarked user command reads the user file from any working directory. The
system launcher `scripts/sleepi-system` always passes
`--config /etc/sleepi/config.json`. Put every helper path in `config.json` as
an absolute path. Keep credentials in the deployment's secret store, not in
these notes.

## What to identify first

Name the actual manager and the one target it may touch:

- User systemd: the unit name, for example `app.service`, in the user's
  `systemctl --user` instance. Enable lingering (`loginctl enable-linger`)
  when the user manager must run without a login.
- Docker Compose: the project name and the absolute compose file. The account
  that runs the helpers must be able to talk to the Docker socket.
- Any other manager: the narrowest start and stop commands for that one
  service.

Also name the runtime account, the Sleepi front door (`listen`), the upstream
URL, and the direct-access URL that reaches the upstream while Sleepi is
stopped. Pick a loopback port that nothing else is using.

## Activity, readiness, and absence

Choose a signal that separates recent work from quiet. A successful command
probe prints one JSON object, `{"idle_seconds": N}`, where `N` is a
nonnegative integer. Zero means work is in progress now. A value at or above
`idle.after_seconds` is quiet. A failed, timed-out, or malformed probe is not
quiet: Sleepi keeps the service running.

Document the signal's limits in the service notes. Typical limits: health
checks are excluded, a request counts only after it finishes, and a missing
signal fails the probe instead of reporting zero.

Readiness is an HTTP request to the upstream health URL, or a command that
exits 0 only when traffic can be served. Absence is a command that exits 0
only when that same target is confirmed down. Point it at the same unit or
project as start and stop.

For a disposable trial, `idle.after_seconds`, `idle.poll_seconds`, and
`wake.min_awake_seconds` can be a few seconds. A real service should use the
operator's idle window. The default threshold is 1800 seconds.

## Helpers

Write `start.sh`, `stop.sh`, `idle.sh`, and `absent.sh` in the service
directory. They run as the Sleepi account for that scope. They must not
`sudo` to another account, and they must not start, stop, or inspect a second
unit or Compose project.

User systemd shape. `DIR` is the service directory and `UNIT` is the one unit:

```sh
#!/bin/sh
set -eu
DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
export XDG_RUNTIME_DIR=/run/user/$(id -u)
systemctl --user start "$UNIT"
```

Stop uses `systemctl --user stop "$UNIT"`. Absence exits 0 only when
`systemctl --user is-active --quiet "$UNIT"` is false. After writing the unit,
run `systemctl --user daemon-reload` once. `ExecStart` in the unit is the
upstream process, not Sleepi.

These user-manager helpers belong to the account that owns the unit. The system
`sleepi` account cannot run them: its user manager does not have the unit, and
it cannot open another user's `/run/user` directory. The move section of the
installed `~/.sleepi/AGENTS.md` says to disable that user unit and rewrite the
system copies so `sleepi` runs the upstream program directly.

For a group, follow the [installed Compose guide](../share/user-kit/COMPOSE.md).
The whole-project commands below are safe only for a dedicated single-service
project with no shared dependencies or unrelated services.

Compose shape. `PROJECT` and `FILE` select one project:

```sh
#!/bin/sh
set -eu
docker compose -p "$PROJECT" -f "$FILE" up -d
```

Stop uses `docker compose -p "$PROJECT" -f "$FILE" down`. Absence exits 0
only when `docker compose -p "$PROJECT" -f "$FILE" ps -q` prints nothing.

Record one line in `start.count` or `stop.count` before the manager call when
the trial needs a lifecycle count. Log `id -un` beside that action when the
trial needs the runtime account.

`idle.sh` prints the JSON object and exits nonzero when the signal cannot be
read. Do not treat a missing signal as `idle_seconds: 0`.

## Register the service

Add one object to the scope's `config.json`. Keep every other service's object
unchanged. Example, with the short trial intervals:

```json
{
  "id": "app",
  "listen": "127.0.0.1:18080",
  "upstream": "http://127.0.0.1:18081",
  "idle": {
    "probe": {"type": "command", "argv": ["/absolute/svc/app/idle.sh"]},
    "after_seconds": 3,
    "poll_seconds": 1,
    "timeout_seconds": 5,
    "veto_inflight_requests": true
  },
  "wake": {"min_awake_seconds": 3},
  "start": {"argv": ["/absolute/svc/app/start.sh"]},
  "stop": {"argv": ["/absolute/svc/app/stop.sh"]},
  "ready": {
    "probe": {"type": "http", "url": "http://127.0.0.1:18081/health"},
    "absent_probe": {"argv": ["/absolute/svc/app/absent.sh"]},
    "deadline_seconds": 15
  },
  "on_boot": "asleep"
}
```

`on_boot` stays whatever the operator asked for. `asleep` is the right trial
default when a wake should be explicit.

## System scope permissions

Run the writes as an administrator. The `sleepi` account can read the config
and execute the helpers, and cannot write them. Writable daemon state stays
outside `/etc/sleepi`. A new system install uses `/var/lib/sleepi`. A move from
a user install keeps the state directory that already holds that service id;
do not point the daemon at a new empty directory. See the installed
`~/.sleepi/AGENTS.md` for that move.

```sh
sudo install -d -o root -g sleepi -m 0750 /etc/sleepi /etc/sleepi/svc /etc/sleepi/svc/<id>
sudo install -o root -g sleepi -m 0640 config.json /etc/sleepi/config.json
sudo install -o root -g sleepi -m 0750 start.sh stop.sh idle.sh absent.sh /etc/sleepi/svc/<id>/
sudo install -d -o sleepi -g sleepi -m 0700 /var/lib/sleepi
```

Confirm:

```sh
sudo -u sleepi test -r /etc/sleepi/config.json
sudo -u sleepi test -x /etc/sleepi/svc/<id>/start.sh
sudo -u sleepi sh -c 'echo x >> /etc/sleepi/config.json'   # must fail
```

`stat` should show `root:sleepi` and mode `0640` for the config, `0750` for
the helpers. The state directory's path must not be under `/etc/sleepi`.

## Notes in the service directory

Write `AGENTS.md` next to the helpers. Include all of these:

- manager and the exact unit or Compose project
- runtime user
- front door and upstream
- direct-access recovery: stop Sleepi, run this directory's `start.sh`, request
  the upstream URL, and expect the application marker
- activity signal and its limits
- permissions (who can write the helpers and the config, and where state lives)
- verification already performed
- rollback commands that restore direct access

## Verify before automatic sleep

From a directory that is not the service directory, as the intended account:

```sh
sleepi --check
```

During known work the idle reading is 0. During quiet it is at or beyond the
threshold. A broken probe is a probe error, not a quiet reading. Then start
the launcher, wake once, confirm the upstream body at the front door, and
confirm one stop after both timers. A peer service keeps its own body and its
start and stop counts do not change. `sleepi --check` does not change those
counts or the saved state directory.

Rollback of the integration is `stop.sh`, then the direct upstream URL with
Sleepi stopped. Rollback of a user-to-system move is in the installed
`~/.sleepi/AGENTS.md`.
