# Commit automatic stop from a fresh poll

Each service has an idle worker on the daemon event loop. It evaluates a
fresh probe only while ready, then checks that the same ready generation
still owns the result. The worker evaluates the current wake timer and
request count with the shared shutdown policy and takes ownership of the
stopping transition in the same event-loop turn. A request admitted before
that decision contributes to the veto. Requests after it see the stopping
page. The service waits one configured interval after the work completes,
so a slow probe or teardown cannot queue decisions for later replay.

A successful stop leads to the wake form. On a failed stop, keep the
transition closed to new actions while a bounded readiness check determines
whether to resume proxying or offer an explicit wake. Preserve the stop
failure in the service log and show it on an unavailable service's wake
page. A later automatic stop requires a fresh poll after the interval.

Command probes and lifecycle commands use asynchronous child processes. On
daemon shutdown, cancel and join all service workers before tearing down
listeners and upstream clients. Cancellation kills the owned command group
on POSIX and reaps the direct child. Each service owns its own readiness,
poll, and actions so a held operation cannot delay another service's worker.
