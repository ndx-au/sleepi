# Share shutdown decisions between check mode and the daemon

P00 needs to explain shutdown eligibility before a daemon is available. The
daemon will have runtime information that an offline check cannot obtain,
including the current wake interval and whether requests veto shutdown.

`sleepi.policy.decide_shutdown` takes a validated `IdlePolicy` and a snapshot
of `ShutdownObservations`. A caller supplies the result of the current idle
probe, the remaining minimum-awake time, and whether requests currently veto
shutdown. A failed probe is represented by an absent idle value. An absent
wake timer or veto observation represents unavailable runtime information.
A disabled request veto is ignored by the policy. The configured minimum is
the default offered on a wake. The runtime timer reflects how long that
individual wake actually has left.

The same side-effect-free function returns `defer` if any known condition
prevents shutdown and `conditional` if every known condition passes and
required observations are missing. It returns `eligible` when the idle probe
reports a positive value that meets the inclusive threshold, the wake
interval has expired, and the request veto is inactive or disabled.

The future daemon supplies the observations, including request accounting
that excludes upgraded WebSockets, and owns any lifecycle action. Check mode
loads the config, runs the idle probes, and presents the decision. P00
supplies unknown runtime values for every check. P02 will supply live
observations when available. [Product requirements](../../PRD.md)
