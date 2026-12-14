# Scope Compose actions to pre-created members

Use one ordinary Sleepi service and the optional `python -m sleepi.compose`
command helper. This keeps the daemon's wake admission, action journal,
operator snapshots and request veto authoritative. Standalone deployments
never import the helper or invoke Docker.

Use the local Docker project's current inventory. Check Compose dependency
labels and explicit ownership labels against the whole reviewed plan. Pin
actions to full container IDs within that transition. Compose-wide recreation
and teardown can affect neighbors and storage. Only start and gracefully stop
the existing owned containers. Treat project or policy drift as a blocker.
No independent producer may introduce work once the front door closes.
The activity command must account for queued work and every owned member.
Recheck at stop, including boot-policy stops that bypass regular idle polling.

Declare readiness only for a healthy group, absence only for a fully stopped
owned set. A partial transition after a crash requires inspection. Silently
replaying stop risks losing work. Silently replaying start can conflict with
a live launcher. Retain the intent and follow the [repair procedure](../../share/user-kit/COMPOSE.md)
when the bounded recovery window expires.
