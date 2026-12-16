# Native alpha migration and rollback

The native binary is the shipping Sleepi alpha. When migrating from a Python
alpha, preserve the original launcher, virtual environment, config and state
for recovery. Rehearse in a disposable user home and loopback fixture first.
Keep the Python virtual environment for any registered commands that invoke
it. Live field and platform qualifications remain tracked in
[#119](https://github.com/ndx-au/sleepi/issues/119).

## Prepare the rollback

1. Stop the Python supervisor and suspend any automatic restart. Confirm the
   process and front-door listener have stopped. Finish or defer active timers
   and application work before stopping. The P22 rehearsal starts the migration
   with the fixture confirmed asleep and its state saved. The separate Linux
   restart check preserves an active wake hold within a runtime. This migration
   rehearsal verifies the switch between runtimes using a stable asleep snapshot.
2. Locate the selected config and its state directory. The default user config
   is `~/.sleepi/config.json` and its default state directory is
   `~/.sleepi/config.json.state`. If the supervisor uses `--state-dir`, use the
   same explicit directory in both launch commands and in the backup. Preserve
   the launch command and supervisor configuration with the snapshot.
3. Back up the config, service helpers, agent notes, Python launcher and state.
   Keep the existing Python virtual environment at
   `~/.local/share/sleepi/venv`. The launcher points there. Keep the backup
   private and outside the install paths.

   For default paths, run the following as the user who owns the installation,
   after stopping the supervisor. Choose a fresh private backup directory.

   ```sh
   umask 077
   backup=/path/to/private/sleepi-backup
   mkdir "$backup"
   cp -p "$HOME/.local/bin/sleepi" "$backup/python-launcher"
   cp -pR "$HOME/.sleepi" "$backup/home-config"
   ```

4. Validate the backup before switching. The installed Python state reader can
   validate each configured service without starting a daemon. The command
   fails if a record is missing, invalid or unreadable. Adjust the state path
   for a nondefault state directory.

   ```sh
   "$HOME/.local/share/sleepi/venv/bin/python" -I - \
     "$backup/home-config/config.json" "$backup/home-config/config.json.state" <<'PY'
   from pathlib import Path
   import sys
   from sleepi.config import load_config
   from sleepi.state import StateReadError, StateStore

   store = StateStore(Path(sys.argv[2]))
   for service in load_config(Path(sys.argv[1])):
       result = store.load(service.id)
       if isinstance(result, StateReadError):
           raise SystemExit(f"{service.id}: {result.kind}: {result.detail}")
       if result.stable != "asleep" or result.transition is not None:
           raise SystemExit(f"{service.id}: restore requires a stable asleep snapshot")
       print(service.id, result.stable)
   PY
   ```

## Install and verify

With Python fully stopped, verify the checksum of the selected native release
artifact against its trusted release record. Run the following from the
candidate source checkout as the installation user.

```sh
SLEEPI_NATIVE_BIN=/absolute/path/to/verified/sleepi sh scripts/install-native.sh
"$HOME/.local/bin/sleepi" --validate-config "$HOME/.sleepi/config.json"
"$HOME/.local/bin/sleepi" --check
```

The installer replaces the user launcher and preserves existing config and
customized helpers. Start the native supervisor with the same config and state
paths. Confirm that plain visits leave the fixture asleep. Submit a wake from
the original front door. Verify application readiness, exactly one start,
automatic sleep, exactly one stop and readable stable state. If the launcher,
configuration, state, proxy, or lifecycle checks fail, stop the native
supervisor and roll back. Keep both supervisors serialized throughout.

## Return to Python

1. Stop the native supervisor and suspend automatic restart. Verify that the
   process and front-door listener are gone. Run the backup validation above
   before changing the active state or launcher. If validation fails, keep the
   backup and active files available for diagnosis.
2. With the supervisor stopped, save the current alpha state aside and
   restore a copy of the validated snapshot and the saved Python launcher. The
   staging launcher is moved into place on the same filesystem. If a copy
   fails, keep the supervisor stopped and restore the moved alpha state before
   retrying.

   ```sh
   state="$HOME/.sleepi/config.json.state"
   launcher="$HOME/.local/bin/sleepi"
   cp -pR "$backup/home-config/config.json.state" "$state.restore" &&
     cp -p "$backup/python-launcher" "$launcher.restore" &&
     mv "$state" "$state.alpha" &&
     mv "$state.restore" "$state" &&
     mv -f "$launcher.restore" "$launcher"
   ```

3. Check the config, helper bytes and restored state against the snapshot.
   Leave intentional operator changes in place only after reviewing them.
   Run `"$launcher" --check`, then use the saved Python supervisor command.
   Verify passive sleep, a full wake and sleep cycle, and one start and stop.
   Retain the validation logs privately.

## Reference and packaging

The frozen Python executable reference is commit `2bf28fc`. The archived alpha.3 wheel and the original installation remain available for
rollback. Download the signed alpha.4 native executable for your platform
and verify the release checksum before switching.
See the Rust runtime decision and the Linux comparison for scope and limits.

- [Rust runtime decision](decisions/0015-rust-runtime.md)
- [Linux comparison](p22-linux-comparison.md)
