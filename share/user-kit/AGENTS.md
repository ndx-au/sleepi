# Sleepi installation

The installer created this file for the current user. A later installer run leaves this file, `config.json`, and edited helper scripts in place.

## Files created by the installer

| Path | Role |
| --- | --- |
| `__SLEEPI_LAUNCHER__` | User launcher. This is the absolute path of the `sleepi` command. |
| `__SLEEPI_VENV__` | Isolated Python environment for this user |
| `__SLEEPI_PYTHON__` | Python runtime used by the bundled test helpers |
| `__SLEEPI_HOME__/config.json` | User configuration. An unmarked `sleepi` reads this file. |
| `__SLEEPI_HOME__/svc/<service>/` | One directory per service. The directory name is a single path component. |
| `__SLEEPI_HOME__/svc/test/` | Bundled loopback test service, including its scripts and `AGENTS.md` |
| `__LOCAL_BIN__` | Directory that must be on `PATH` for a bare `sleepi` command |

Saved state is `__SLEEPI_HOME__/config.json.state`. The daemon creates that directory on its first run. It is not inside `/etc/sleepi`.

If `command -v sleepi` does not print `__SLEEPI_LAUNCHER__`, add the launcher directory for this shell and for later logins:

```sh
export PATH="__LOCAL_BIN__:$PATH"
```

For a Compose group, read [COMPOSE.md](COMPOSE.md) before registering any actions.

## Bundled test

Read `__SLEEPI_HOME__/svc/test/AGENTS.md` and follow that trial. Start `__SLEEPI_LAUNCHER__` from any working directory. The test service id is `test`, the front door is `http://127.0.0.1:18766/`, and a passive visit leaves it asleep. Wake it from the page, wait until the upstream is ready, then let the short idle interval stop it once. Run `__SLEEPI_LAUNCHER__ --check` afterward and confirm the counts and saved state did not change.

## Check eligibility before enabling sleep

Inventory every direct route, queue, scheduled producer, worker, transfer
and client. Include long requests and work over upgraded sockets. Hold each
kind of work past the idle threshold and run `sleepi --check` as the runtime
user. Verify that each defers shutdown and that a disconnected submitter's
job still finishes. Test an unattended request while asleep. A required
client that cannot tolerate the wake page, a schedule that must run while
asleep, or an unobserved work source **blocks automatic sleep**.

The stop helper must prevent new producers from submitting work while it
atomically checks for pending work and begins graceful shutdown. On doubt
refuse to stop and restore admissions. If the application cannot guarantee
this, leave it awake. Save the original route, manager state, restart policy
and configuration. Rehearse removing only this registration, restoring the
original manager and route, and checking direct access and all job results.

Record these attestations in a separate assessment file beside the evidence.
Set each to true only after verifying it. Run the Sleepi environment's Python
with `-m sleepi.activity --assess assessment.json`. A missing or false check
blocks onboarding. This checklist cannot discover hidden routes or verify
the operator's statements.

```json
{"routes_covered":false,"schedules_covered":false,"workers_covered":false,
 "transfers_covered":false,"clients_compatible":false,"stop_guarded":false}
```

For cached observations use a command probe with the following argument
array, substituting absolute paths and the agreed freshness limit.

```json
["/path/to/venv/bin/python","-m","sleepi.activity","--max-age","5","/path/to/activity.json"]
```

Have the application atomically replace that file at least once a second.
Aggregate all sources from one consistent snapshot. Use the oldest source's
Unix timestamp in whole seconds for `observed_at`. Never refresh the timestamp
on a stale source. Report nonnegative integer counts of waiting jobs, busy
workers and open transfers. Measure quiet time since the last work finished.

```json
{"observed_at":1700000000,"queued":1,"workers":0,"transfers":0,"idle_seconds":90}
```

This example is expired. With a fresh timestamp it reports zero idle seconds.
Sleepi rejects repeated JSON fields in assessments, snapshots and idle probe
results. Missing, future, expired or malformed observations fail the probe. A plain
`idle_seconds` probe must enforce freshness itself.

## Move one service to system scope

Run these steps as an administrator. They move one service off the user daemon and onto the system supervisor.

1. Stop the user launcher and confirm it released the front door (`ss -ltnp`). Remove that service's object from `__SLEEPI_HOME__/config.json` so a later user daemon does not own it. Keep a copy of the object and of `__SLEEPI_HOME__/svc/<service>/`.
2. Install the same source tree for the system account:

   ```sh
   sudo python3 -m venv /opt/sleepi
   sudo /opt/sleepi/bin/python -m pip install /path/to/the/sleepi/checkout
   sudo install -d -o root -g sleepi -m 0750 /etc/sleepi /etc/sleepi/svc
   sudo install -m 0755 scripts/sleepi-system /usr/local/bin/sleepi-system
   ```

   Create the `sleepi` system user and group if they do not exist (`sudo useradd --system --user-group --create-home --shell /usr/sbin/nologin sleepi`). `sleepi-system` always passes `--config /etc/sleepi/config.json`.
3. Copy the service directory to `/etc/sleepi/svc/<service>/`. Keep the same single-component directory name. Copy the service object into `/etc/sleepi/config.json` and keep its `id` unchanged. Rewrite every command path to an absolute path under `/etc/sleepi/svc/<service>/`. Do not register any other service in that system config.
4. If a copied helper runs `systemctl --user` (or any other command that talks to the operator's user manager), rewrite it before the system supervisor starts. The system daemon runs as the `sleepi` account. That account's user manager does not have the operator's units, `/run/user/<operator-uid>` is mode 0700 so `sleepi` cannot open it, and `sleepi` cannot start a system unit by itself.

   As root, stop and disable the operator's unit so it cannot keep the upstream port:

   ```sh
   sudo -u <user> env XDG_RUNTIME_DIR=/run/user/$(id -u <user>) systemctl --user disable --now <unit>
   ```

   Rewrite the copies of `start.sh`, `stop.sh`, and `absent.sh` so `sleepi` runs and stops the upstream program directly. Use an absolute interpreter and a program copied under `/etc/sleepi/svc/<service>/`. Store the pid file and the idle signal in a directory `sleepi` can write that is not under `/etc/sleepi`, such as `/var/lib/sleepi/<service>/`. Do not call `systemctl --user` from the rewritten copies. Point `idle.sh` at that signal file and keep a missing signal as a nonzero exit. Leave the service directory mode 0750. A directory `sleepi` can write would let it unlink the scripts.
5. Set ownership and mode so the `sleepi` account can read the config and execute the helpers, and cannot write them. Administrators remain the writers.

   ```sh
   sudo chown -R root:sleepi /etc/sleepi
   sudo find /etc/sleepi -type d -exec chmod 0750 {} +
   sudo chmod 0640 /etc/sleepi/config.json
   sudo find /etc/sleepi/svc -type f -name '*.sh' -exec chmod 0750 {} +
   ```

   Writable daemon state stays at the existing directory `__SLEEPI_HOME__/config.json.state`. Do not point the system daemon at a new empty directory. Do not put that state under `/etc/sleepi`. Give the `sleepi` account ownership of that existing directory so it can write the records. Make every ancestor traversable by that account. The immediate parent must also be readable: the daemon opens it to sync the directory entry, and execute permission alone fails with `Permission denied`.
6. Install the systemd unit from `docs/systemd/sleepi.service`. Set `User=sleepi` and set `ExecStart` to `/opt/sleepi/bin/sleepi --config /etc/sleepi/config.json --state-dir` plus the absolute existing state directory. `WorkingDirectory` must be a directory `sleepi` can stat (`/etc/sleepi` is mode 0750 `root:sleepi`). The ready probe runs before the absent probe. When the saved record for this boot is ready, start the rewritten `start.sh` as `sleepi` before enabling the unit, so recovery keeps that record. An absent upstream on the same boot adopts asleep and replaces the record. Then:

   ```sh
   sudo systemctl daemon-reload
   sudo systemctl enable --now sleepi.service
   ```

7. Verify. `systemctl is-active sleepi.service` is `active`. `journalctl -u sleepi.service` shows recovery `reason` `same_boot` and `action` `adopt_ready` for that id when the upstream was already ready. `sudo -u sleepi /usr/local/bin/sleepi-system --check` reports the same service id. The saved record for that id is the record from before the move. The user launcher is not running and the user config does not list that id. `sudo -u sleepi test -r /etc/sleepi/config.json` succeeds, `sudo -u sleepi test -x /etc/sleepi/svc/<service>/start.sh` succeeds, and `sudo -u sleepi` cannot create or rewrite those files.

## Rollback

1. `sudo systemctl disable --now sleepi.service`. Confirm `systemctl is-active sleepi.service` is `inactive` and `systemctl is-enabled sleepi.service` is `disabled`. Confirm the front door is no longer held by Sleepi.
2. Put the service object and helper directory back under `__SLEEPI_HOME__/config.json` and `__SLEEPI_HOME__/svc/<service>/`, with the same service id. Return ownership of the existing state directory to the user who runs the user launcher.
3. Direct access: run the service's own start command from its `AGENTS.md` and request the upstream URL recorded there. The application marker is present while `sleepi.service` stays inactive. To resume user-scope Sleepi control instead, start `__SLEEPI_LAUNCHER__` again.

## Legacy sleepi.json

`__SLEEPI_LAUNCHER__ --config /absolute/path/to/sleepi.json` keeps that file's command behavior. Relative command paths still resolve from the process working directory. The state directory is that file's path plus `.state` unless `--state-dir` is set.

To migrate, keep every service `id`. Rewrite relative command paths to absolute paths based on the working directory where the legacy process ran. Pass the existing state directory with `--state-dir`. After that, the same ids, the same command behavior, and the same saved records remain.
