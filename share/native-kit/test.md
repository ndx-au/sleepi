# Native demo service

The test service starts asleep. Start `sleepi` in one terminal and browse
`http://127.0.0.1:8080/`. Click Wake service or run `sleepi wake test`.
After readiness, the page displays `Sleepi native demo service is awake!`.
The loopback demo uses upstream port 18080. After 30 seconds without
activity, it becomes eligible to sleep. The minimum awake time is ten
seconds. Health checks leave the idle timer unchanged.

The config invokes the lifecycle scripts under `~/.sleepi/svc/test/`.
For existing installs, check the actual ports and timings in the preserved
configuration.
