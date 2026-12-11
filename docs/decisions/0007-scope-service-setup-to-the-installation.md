# Scope service setup to the installation

P06 gives the daemon, check mode and operator clients one configuration rule.
Use the invoking user's default path for a user launch and pass the system path
explicitly for a system launch. A systemd unit can run under a dedicated user,
so launch scope gives a more reliable answer than process identity. Resolving
paths independently of the working directory also lets an operator open a
client from any SSH session.

Use the existing command and HTTP interfaces to integrate each application.
Keep deployment-specific shell helpers and continuity notes next to the
installation's config. The deployment can evolve its service manager or
activity signal through those files while preserving the service ID used for
restart recovery. Keep the system daemon's writable state outside the
administrator-managed configuration tree.

Use `~/.local/bin` for the user installer's launcher, following the XDG
convention for user executables. Report the installed path and PATH setup so
the command is usable in a shell that starts with a different search path.
The installed `~/.sleepi/AGENTS.md` explains how to move to system scope
because that move depends on the host's supervisor and service account.
[XDG Base Directory Specification](https://specifications.freedesktop.org/basedir/latest/)

See [the P06 layout and setup workflow](../../PRD.md#agent-assisted-service-setup).
