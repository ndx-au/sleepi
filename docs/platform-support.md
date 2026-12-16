# Platform support

The native Rust alpha supplies Linux and macOS executables for x86_64 and
arm64. Installed native lifecycle and Ops Man compatibility were
independently rehearsed on Linux at [P24](https://github.com/ndx-au/sleepi/issues/130).
Hosted macOS packaging and tests cover the release build. Physical platform
and operator qualifications remain tracked in
[#119](https://github.com/ndx-au/sleepi/issues/119).

The Python measurements and installer behavior below are historical
reference evidence. Python remains available for legacy helper commands,
rollback and comparisons.

## Tested environments

| Field | Debian |
| --- | --- |
| OS | `Linux frodo 6.12.121+deb13-amd64 #1 SMP PREEMPT_DYNAMIC Debian 6.12.121-1 (2026-12-06) x86_64 GNU/Linux` |
| Python | CPython 3.13.5 |
| Revision | `c71e96f425097e5bc1befbbf1ead0334ebc452b9` |
| Evidence | [P07-S03](https://github.com/ndx-au/sleepi/issues/41) (user install, bundled test, operator tools) and [P07-S04](https://github.com/ndx-au/sleepi/issues/42) (sockets, locking, same-boot restart) |

## Filesystem

[P07-S04](https://github.com/ndx-au/sleepi/issues/42) recorded these properties
on ext4 (`/dev/mapper/frodo--vg-root` mounted at `/`). No other filesystem
type was observed.

- Status clients use a private Unix-domain socket. The socket directory was
  mode `700` and not world-traversable.
- The state directory is held with an advisory lock. A second writer was
  refused with `state directory already in use` and did not replace the
  record.
- Saved records survived a daemon restart on the same boot. The production
  boot identity stayed `9e17f730-da35-4db8-951a-e25ab47d40ca`, and `on_boot`
  was not applied.

## Boot identity

Linux reads `/proc/sys/kernel/random/boot_id`. A missing or unparsed source
raises and does not mint a UUID. The source selection for macOS, FreeBSD,
and WSL 2 is [0008 — Read a platform boot identity](decisions/0008-read-a-platform-boot-identity.md),
qualified in code by [P07-S01](https://github.com/ndx-au/sleepi/issues/39).
This page does not report a live macOS, FreeBSD, or WSL run of those sources.

## Installer refusal

The user installer decides the platform before it creates any path. An
unsupported platform exits 1 and writes no files. The diagnostic is:

```text
sleepi: platform '<token>' is not supported; the install did not proceed
```

[P07-S02](https://github.com/ndx-au/sleepi/issues/40) accepted `linux`,
`macos`, `freebsd`, and `wsl`, and refused a native Windows token that had
no WSL marker. Native Windows is unsupported outside WSL. Run the installer
and Sleepi inside the WSL distribution.

## systemd on Debian

[P07-S06](https://github.com/ndx-au/sleepi/issues/43) handed one service to
the reference unit on the Debian host and Python version above, at revision
`c71e96f425097e5bc1befbbf1ead0334ebc452b9`.

- The process identity is `User=sleepi` (uid 999), not the installing user.
- The command systemd ran was
  `/opt/sleepi/bin/sleepi --config /etc/sleepi/config.json --state-dir`
  plus the absolute existing state directory
  (`/home/sleepi-p07/.sleepi/config.json.state` in that trial). The config
  path is the absolute system file. Saved records stayed in that existing
  directory, outside `/etc/sleepi`.
- Automatic start is `WantedBy=multi-user.target`. `systemctl enable --now
  sleepi.service` created
  `/etc/systemd/system/multi-user.target.wants/sleepi.service`. The unit
  was `active` and the main process uid was 999.
- The `sleepi` account could read `/etc/sleepi/config.json` and execute the
  helpers, and could not write those administrator-owned files.
- `sleepi-system --check` reports the service id from
  `/etc/sleepi/config.json`. In the trial it reported `test` and did not
  change the saved record or the lifecycle counts.
- The documented rollback is `systemctl disable --now sleepi.service`, then
  direct access to the upstream. After that rollback this host's unit was
  `disabled` and `inactive`, and the front door was not held by Sleepi.
  The qualified automatic-start condition is enablement for
  `multi-user.target`. This host does not keep the unit enabled.

The reference unit file is `docs/systemd/sleepi.service`. Operator steps that
are not the trial above stay in
[Run Sleepi under systemd](systemd/operations.md).

## Debian restart boundary

[P07-S05](https://github.com/ndx-au/sleepi/issues/45) recorded this on a
disposable KVM guest, not on the `frodo` coordinator. The guest was
`Linux p07-s05 6.12.121+deb13-cloud-amd64 #1 SMP PREEMPT_DYNAMIC Debian 6.12.121-1 (2026-12-06) x86_64 GNU/Linux`,
CPython 3.13.5, startup mode the installed user daemon
(`/home/p07/venv/bin/sleepi` with an absolute `--config` and `--state-dir`).
The revision installed in the guest was
`df66f4e0642fa8a617dbb682b28e94935995d1f5`.

The boundary was a kernel reboot of that guest (`sudo reboot` inside the
guest). The production reader, `/proc/sys/kernel/random/boot_id`, changed
from `862aaf2c-5944-483f-842c-9defd4a34313` to
`f73518c1-2955-4be3-913f-e02be19dc590`. `frodo` was not rebooted. Its boot
identity stayed `9e17f730-da35-4db8-951a-e25ab47d40ca`.

Priors were saved on the first guest boot, then the guest was rebooted
before the daemon started again:

| Service | `on_boot` | Prior stable state | After the new boot |
| --- | --- | --- | --- |
| `awake` | `awake` | `ready` | `new_boot` / `start`. Front door returned `up-18811`. `start.count` went from 1 to 2. |
| `asleep` | `asleep` | `asleep` | `new_boot` / `adopt_asleep`. Front door was HTTP 503 `Service is asleep`. `start.count` stayed 0. |
| `restore-ready` | `restore` | `ready` | `new_boot` / `start`. Front door returned `up-18813`. `start.count` went from 1 to 2. |
| `restore-asleep` | `restore` | `asleep` | `new_boot` / `adopt_asleep`. Front door was HTTP 503 `Service is asleep`. `start.count` stayed 0. |

Feeding the pre-restart boot identity back in as the post-restart identity
produced `same_boot` / `adopt_asleep` for every service, including `awake`.
That check rejects a new-boot policy running on an unchanged UUID. A
unit-test UUID swap is not this boundary.

## Not live-qualified

| Host or boundary | Status |
| --- | --- |
| macOS | Not live-qualified. [P07-S08](https://github.com/ndx-au/sleepi/issues/46) |
| FreeBSD | Not live-qualified. [P07-S09](https://github.com/ndx-au/sleepi/issues/47) |
| WSL 2 | Not live-qualified. [P07-S10](https://github.com/ndx-au/sleepi/issues/48) |
| Debian `awake`, `asleep`, and `restore` across a restart that changes the production boot identity | Recorded in [P07-S05](https://github.com/ndx-au/sleepi/issues/45). See the restart boundary below. A process restart that keeps the boot identity is the same-boot result in [P07-S04](https://github.com/ndx-au/sleepi/issues/42), not this boundary. |
| Native Windows | Unsupported outside WSL. The installer refuses it before writing files. |
