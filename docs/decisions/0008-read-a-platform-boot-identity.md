# Read a platform boot identity

Recovery compares one UUID for the current boot with the UUID stored in a
service record. The same UUID is the same boot: the daemon observes the
upstream and does not apply `on_boot`. A different UUID is a new boot, and
`awake`, `asleep`, and `restore` follow the existing recovery rules. A
fixture can mark a reboot boundary and still be the same boot when the UUID
is unchanged. Reusing the saved UUID must not run `on_boot`.

Linux reads `/proc/sys/kernel/random/boot_id`. The kernel writes that UUID
once per boot, and every process on the boot sees the same value. WSL 2
uses that same Linux source inside the distribution. A WSL 2 kernel is
Linux; the Microsoft marker does not select another source.

macOS reads `kern.bootsessionuuid` through `sysctlbyname`. That sysctl is a
UUID for the current boot session. FreeBSD does not publish a boot-session
UUID. It reads `kern.boottime` and derives a UUID version 5 of the decimal
`sec.usec` timeval under the namespace UUID5(NAMESPACE_URL,
`https://github.com/ndx-au/sleepi/boot/freebsd-boottime`). The same timeval
always yields the same UUID. A reboot changes the timeval.

A missing, unreadable, or unparsed source raises and does not mint a UUID.
Two reads of a missing source fail the same way. Lifecycle stays blocked,
and the diagnostic says the boot identity is unavailable. A confirmed-ready
upstream can still be proxied. Lifecycle commands stay disabled until the
identity can be read and the daemon is restarted.

This decision selects those sources. It does not report a live macOS,
FreeBSD, or WSL run. Live observation of each source belongs to later
qualification slices. Native Windows is not a boot-identity host. Windows
runs Sleepi inside WSL, and the installer refuses any other platform before
it writes files.

See [durable lifecycle state](0005-reconcile-durable-lifecycle-state.md)
and [supported platforms](../../PRD.md#supported-platforms).
