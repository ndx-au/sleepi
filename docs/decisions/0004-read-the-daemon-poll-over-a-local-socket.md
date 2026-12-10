# Read the daemon poll over a local socket

Give each service a Unix socket in a directory private to the daemon's
user. The socket path is derived from the configured listener and the
report carries a fingerprint of the validated service configuration.
This lets `sleepi --check` match the observations to its own effective
configuration without adding a route to the application front door. The
server sends a single snapshot on connection. The client only reads and
uses a bounded deadline. Systems without Unix sockets use offline checks.

The snapshot uses the same observations, decision, daemon instance, service,
ready generation and poll number as the daemon log. The daemon retires it
when the next poll is due, the ready session ends, the minimum-awake deadline
passes, or the enabled veto crosses between idle and active. Every veto edge
advances a revision so a request that comes and goes still invalidates an
earlier snapshot. The snapshot carries an expiration based on the host
monotonic clock. The CLI validates it before reporting the captured decision
or falling back to a fresh probe for that service.
