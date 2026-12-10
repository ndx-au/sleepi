# Run Sleepi under systemd

The reference unit uses Linux, one Sleepi process and a local persistent
filesystem. The virtual environment lives at `/opt/sleepi`, the config and
working directory at `/etc/sleepi`, and saved records at `/var/lib/sleepi`.
Use a different front-door and upstream address for each service. For a local
fixture, use `127.0.0.1:8080` to reach an app on `127.0.0.1:8081`, and
`127.0.0.1:8082` to reach a peer on `127.0.0.1:8083`.

Before changing the client route, save its current URL or reverse proxy
configuration. Record the app's current listener, `systemctl cat APP.service`,
`systemctl is-enabled APP.service`, and an HTTP response from the client URL
with an identifying application marker. Use this baseline in the rollback.
For each app, configure read-only readiness, absence and idle probes along
with lifecycle actions. Follow the [configuration reference](../configuration.md)
in the source distribution, or `share/sleepi/configuration.md` in the installed
environment.

## Install and start

Create a dedicated account and config directory on the disposable host.
Install the wheel built at the revision under test.

```sh
sudo useradd --system --user-group --shell /usr/sbin/nologin sleepi
sudo install -d -o root -g sleepi -m 0750 /etc/sleepi
sudo python3 -m venv /opt/sleepi
sudo /opt/sleepi/bin/python -m pip install /path/to/sleepi-0.1.0-py3-none-any.whl
sudo install -o root -g sleepi -m 0640 ./sleepi.json /etc/sleepi/sleepi.json
sudo install -m 0644 /opt/sleepi/share/sleepi/sleepi.service /etc/systemd/system/sleepi.service
```

Install the configured scripts at their configured paths. Grant the
`sleepi` account only the specific lifecycle operations it needs, and
verify it can run each read-only probe. For app units that must start
independently of Sleepi, enable each app through its own unit. Add a Sleepi
drop-in with `After=APP.service` for those units, and make their startup
completion reflect app readiness, for example with `Type=notify` and
`READY=1` sent by the app only after it is ready. `After=` orders jobs that
are both scheduled. Keep app units for disabled-autostart rows out of
Sleepi's start dependencies. Verify their enablement and readiness behavior
before rebooting.

Run the config and idle check as the service account from the unit's working
directory. A successful offline report can be conditional when runtime
observations are unknown.

```sh
sudo -u sleepi sh -c 'cd /etc/sleepi && exec /opt/sleepi/bin/sleepi --check --config /etc/sleepi/sleepi.json'
sudo systemctl daemon-reload
sudo systemctl enable --now sleepi.service
systemctl status sleepi.service
journalctl -b -u sleepi.service
curl -si http://127.0.0.1:8080/
curl -si http://127.0.0.1:8082/
```

Once the unit is running, repeat the check using its runtime directory.

```sh
sudo -u sleepi sh -c 'cd /etc/sleepi && XDG_RUNTIME_DIR=/run/sleepi exec /opt/sleepi/bin/sleepi --check --config /etc/sleepi/sleepi.json'
```

Inspect the individual `sleepi recovery` records in the journal for service ID,
boot ID, daemon invocation, observation, reason and action. Compare the
front-door response with readiness and the direct upstream. Check the record
under `/var/lib/sleepi` before and after `systemctl restart sleepi.service`.
The Linux boot ID stays constant across a daemon restart. Use
`journalctl -b -1 -u sleepi.service` to inspect the preceding boot when the
fixture retains its journal.

If a service has an invalid or unreadable record, the journal identifies its
ID and problem. Stop Sleepi, keep a copy of the original record and investigate
the filesystem and the actual upstream before restoring a verified record or
intentionally initializing fresh history. Removing a record enables the
configured first-initialization policy at the next launch.

## Return to direct access

1. Start with the chosen application asleep. Record the client's Sleepi URL,
   both current listener owners (`ss -ltnp`) and the unit's enablement and
   status. Save the applicable journal lines and both upstream and client
   HTTP results.
2. Stop and disable Sleepi with `sudo systemctl disable --now sleepi.service`.
   Check `systemctl is-active sleepi.service` and
   `systemctl is-enabled sleepi.service` for `inactive` and `disabled`.
   Verify that Sleepi released its listener with `ss -ltnp`.
3. Restore the app's prior settings. If the app previously owned Sleepi's
   listener, restore that bind setting only after verifying the address is
   free. Reload systemd if any unit changed. Start the app using its own
   control mechanism, restore its prior enablement and wait for its readiness
   probe to succeed. Keep its data directories and volumes.
4. Restore the pre-Sleepi client URL or reverse proxy target from the
   captured baseline. Make an HTTP request to that **client-visible URL**
   and verify its status and the original application marker. Also inspect
   the direct upstream for the app marker and confirm Sleepi is still
   stopped and disabled. An HTTP probe of the direct backend alone leaves
   the client route unverified.
5. For the next supervised run, restore the separate upstream bind,
   prearranged app-unit enablement and readiness ordering, then verify the
   fixture's desired saved states. Enable and start Sleepi and switch the
   client route only after verifying both front doors.

## Open the operator overview

Run the client on the daemon host. Use the daemon's configuration, Unix user and runtime directory. For the reference unit, connect over SSH and run:

```sh
sudo -u sleepi env XDG_RUNTIME_DIR=/run/sleepi \
  /opt/sleepi/bin/sleepi tui --config /etc/sleepi/sleepi.json
```

The optional dashboard runs as a separate process. Start it on the daemon host:

```sh
sudo -u sleepi env XDG_RUNTIME_DIR=/run/sleepi \
  /opt/sleepi/bin/sleepi dashboard --config /etc/sleepi/sleepi.json
```

Its default address is `127.0.0.1:8765`. To use a desktop browser, forward that port through an authenticated SSH session:

```sh
ssh -N -L 8765:127.0.0.1:8765 operator@daemon-host
```

Open `http://127.0.0.1:8765/` on the desktop. The dashboard checks the browser host and port against its listener, so keep the same address and port when forwarding. The dashboard has no login. If you select an explicit private listener with `--listen`, restrict network access to operators who can wake the configured services. Starting the daemon alone opens only the configured visitor front doors.

Both overviews list the services in the selected configuration. They read the current lifecycle, reason, and remaining hold without contacting the applications or running idle probes. Select a sleeping service to request a wake. An accepted wake starts the configured hold when the service is ready. Concurrent wake requests share the first accepted start and duration.

If a row says **daemon unreachable**, check the daemon unit, Unix user, runtime directory and configuration. A client with an old configuration must reconnect with the daemon's effective configuration. A service that reports a startup failure has a reachable daemon; inspect the failure before retrying. If the dashboard process itself stops, restart the dashboard to restore the browser overview.
