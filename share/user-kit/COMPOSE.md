# Run one Compose application as one Sleepi service

Use the optional helper only with a local, pre-created Docker Compose project
and a trusted account already authorized to manage it. Sleepi itself needs no
Docker client. In the commands below, use the Python from the installation
(`__SLEEPI_PYTHON__`). Keep all helper and plan paths absolute.

## Decide whether sleep is safe

1. Inventory every project service, dependency, replica, health check and
   caller. Save the original Compose file, project name, runtime identity,
   restart policies, container states, volume locations, direct upstream URL,
   routing and Sleepi configuration. Keep this record private. Test direct
   recovery and back up stateful data before changing anything.
2. Reject scheduled producers, alternate routes, unattended clients unable
   to wake, independent writers and unobservable work. The front door must
   be the only source of new work. Check host timers, other containers,
   direct loopback callers, WebSockets and external queue publishers by hand.
   Labels cannot prove these facts. Keep the application awake when unsure.
3. Require one replica per service, one frontend with one loopback binding,
   no published worker or dependency ports, no host networking, graceful
   termination and persistent data mounts. Every owned service and required
   shared dependency needs a Docker health check that tests actual readiness.
   Use `restart: "no"` on owned members. Remove conflicting supervision.
   Record each original setting before any approved change. Never change a
   shared service for this integration.
4. In a **disposable copy**, assign the `io.sleepi.role` label on each
   service to its role below. For an existing shared or peer container
   without an approved label, leave the group unmanaged. Match Compose
   `depends_on` edges exactly in `needs`. Use a separate unique project
   name and absolute Compose file. Pre-create the containers and bring
   shared dependencies up independently. The helper never creates,
   recreates or removes containers or volumes.

## Plan and register

Write `group.json` in the service directory. Record all services, including
excluded members. Only `app`, `worker` and `dependency` are owned. No shared
service or peer may depend on an owned member.

```json
{
  "project": "documents",
  "port": 18081,
  "activity": ["/absolute/svc/docs/activity.sh"],
  "after_seconds": 1800,
  "alternate_routes": [],
  "schedules": [],
  "exclusive_ingress": true,
  "members": {
    "frontend": {"role": "app", "needs": ["worker", "db"]},
    "worker": {"role": "worker", "needs": ["queue"]},
    "queue": {"role": "dependency", "needs": []},
    "db": {"role": "shared", "needs": []},
    "peer": {"role": "peer", "needs": []}
  }
}
```

Write an application-specific, read-only activity command. Obtain a consistent
snapshot of all owned members and return one JSON object like
`{"observed_at":1730000000.25,"idle_seconds":{"frontend":90,"worker":0,"queue":0}}`.
Use the Unix time of the observation, never the time a cached result was read.
Collect fresh data during the call. Report zero for any running, queued,
reserved or transferring work. Track a job through handoff and completion.
Exit nonzero for unknown or incomplete activity. The minimum controls the
group. Reject the integration if the application can enqueue new work after
this check while the front door is closed.

Use this helper script, with the actual plan path, as `group.sh`.

```sh
#!/bin/sh
exec "__SLEEPI_PYTHON__" -m sleepi.compose /absolute/svc/docs/group.json "$1"
```

Run `group.sh status` first. It reads Docker metadata only. Resolve every
validation error. Register a single Sleepi service with the loopback upstream
matching the plan port and use command arrays of the form
`["/absolute/svc/docs/group.sh","start"]`. Set the second argument as follows.

| Service setting | Argument |
|---|---|
| start | start |
| stop | stop |
| idle.probe | idle |
| ready.probe | ready |
| ready.absent_probe | absent |

Use command probes, matching idle thresholds, in-flight veto enabled and
`on_boot` set to `restore`. Allow a readiness deadline long enough for
sequential starts and health checks (up to 30 seconds of health polling
per member). Require a single writer and a single plan. Never edit a plan
or run Compose operations during a transition. Keep helpers, plan and
activity command writable only by the trusted administrator.

Run `sleepi --check` while working and idle. Check that a busy worker vetoes
sleep behind an idle frontend. Rehearse concurrent explicit wake requests,
a failed dependency, restart and rollback. Record results in the service's
`AGENTS.md`. Do not change live routing without operator approval.

## Recover and remove

Use the passive operator view and `group.sh status` together. Running with
a failing health check is unavailable. A mixed group is neither ready nor
absent. During recovery Sleepi waits and then blocks automatic action if
membership remains uncertain. A failed explicit start can be retried after
repair. Healthy members are skipped. A failed stop can leave some members
running. Check for pending Docker operations before intervening.

For manual repair, withdraw the affected route and release this service
from daemon control in a maintenance window. Preserve its state directory.
After resolving unhealthy or missing dependencies and confirming there is
no transition in progress, use `group.sh start` and `group.sh ready` to
restore the whole group. Verify the original upstream directly before
returning traffic. Never issue a project-wide teardown.

To remove Sleepi, restore the recorded route, original Compose definition,
restart policies and exact running set under the original manager. For an
initially stopped group, drain all work before `group.sh stop` and confirm
`group.sh absent`. Compare the original and restored service states, verify
persisted data, shared services and peer availability, then archive the
notes and remove only this service's config entry and helpers. Preserve
other entries and the state directory.
