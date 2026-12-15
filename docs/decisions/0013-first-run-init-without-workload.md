# 0013 · First-run init without starting a workload

## Context

P12 requires a `sleepi init` entry point that produces a validated loopback example
under the user layout. The existing user installer already copies `share/user-kit`
and writes `~/.sleepi/config.json`, but it also creates a virtualenv and launcher.
Operators and agents need a setup path that works from an already-installed
command, leaves no listeners or lifecycle side effects, and recovers clearly when
configuration is missing, malformed, unreadable or ready.

## Decision

Implement `sleepi init` and `sleepi init --guide` inside the installed CLI.

- Init renders the same user-kit templates the installer uses, substitutes absolute
  paths for the invoking launcher and Python, and writes helpers before
  `config.json` so a cancelled run cannot look ready.
- Publishes each file with a temp write, fsync, and `os.replace`. Config mode is
  `0600`; helper scripts are owner-executable (`0700`); the user root is `0700`.
- Init never binds listeners, runs probes, or invokes start/stop/wake. Mesh and
  discovery stay deferred until an explicit future opt-in (NDU lifecycle).
- Existing files that already match the intended content are left unchanged
  (idempotent). Differing files are refused with the actual path and guide/wiki
  pointers; init never overwrites operator edits.
- Ordinary commands that refuse to proceed print the selected path, a next
  command, and https://github.com/ndx-au/sleepi/wiki. Machine JSON stays on
  stdout without diagnostic prose.

## Consequences

Standalone installs do not need a sibling NDU checkout. The installer remains the
path that creates the venv and launcher; init assumes `sleepi` is already on
`PATH` or invoked by absolute path. Shared NDU protocol fixtures stay pinned for
tests only.
