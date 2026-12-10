# Reconcile durable lifecycle state

Keep one durable record per service. Publish lifecycle intent before running
a command and retain the previous confirmed stable state inside that intent.
After confirmation, publish a replacement stable record. Sync each new file
before replacement and sync the directory afterward. Hold a directory lock
for the daemon lifetime. Run per-service record I/O off the event loop so a
held publication does not block another front door. Join pending writes before
releasing the lock on shutdown.

Use the Linux boot ID to compare sessions. A same-boot restart observes
reality and never replays a persisted action. A known new boot applies
`on_boot` to the previous stable state and observed upstream. A confirmed
manual wake keeps its original monotonic deadline only on the same boot.
If intent was durable before a manual wake became ready, start the hold at
the readiness observation that recovers it.

An unsuccessful readiness probe leaves the outcome unknown. An explicit
absence probe can confirm that upstream and launcher work have settled
down. Until recovery can classify the upstream, keep its action gate closed.
Keep damaged records for diagnosis and suppress lifecycle actions for the
affected service. A live ready service can continue to proxy.
