# Test service

Service id `test`. This directory name is the single path component `test`.

| Item | Value |
| --- | --- |
| Manager | Shell helpers in this directory. No systemd unit and no Compose project. |
| Runtime user | The user who runs `__SLEEPI_LAUNCHER__` |
| Front door | `http://127.0.0.1:18766/` |
| Upstream | `http://127.0.0.1:18767/` |
| Python | `__SLEEPI_PYTHON__` |
| Idle interval | 3 seconds, polled every 1 second |
| Minimum awake | 3 seconds, starting when the upstream is ready |
| Activity signal | Seconds since the last non-health request to the upstream. A missing upstream fails the probe and is not idle. Health checks do not count as activity. |
| Direct access | Stop Sleepi, run `__SLEEPI_HOME__/svc/test/start.sh`, then request `http://127.0.0.1:18767/`. The body is `sleepi-test-upstream`. Restore Sleepi control by running `stop.sh` and starting the launcher again. |

## Run the bundled trial

1. From any working directory, start the launcher in the foreground: `__SLEEPI_LAUNCHER__`. An unmarked command reads `__SLEEPI_HOME__/config.json`.
2. Request `http://127.0.0.1:18766/`. The response is the sleeping page (`Service is asleep`) and `start.count` in this directory is absent or unchanged.
3. Request that URL again. The page stays asleep and `start.count` still does not change.
4. Submit the wake form on that page, or send `POST http://127.0.0.1:18766/.sleepi/wake` with body `seconds=3&return_to=/`.
5. Request the front door until the body is `sleepi-test-upstream`. That is readiness. `start.count` has one line.
6. Leave the upstream quiet. After the 3 second idle interval and the 3 second minimum-awake interval, Sleepi stops the service once. `stop.count` has one line, and the front door shows the sleeping page again.
7. With the launcher still running, from another directory run `__SLEEPI_LAUNCHER__ --check`. The report id is `test` and it matches the page (asleep after the stop, or ready while the upstream is serving). `start.count`, `stop.count`, and the files under `__SLEEPI_HOME__/config.json.state` are unchanged by the check.

`start.sh`, `stop.sh`, `idle.sh` and `absent.sh` are the lifecycle and probe commands. `server.py` is the upstream. The config file passes these scripts as absolute paths.
