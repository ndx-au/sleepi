# Share operator access through the daemon

Each service daemon owns its lifecycle, its last activity decision and its
minimum-awake deadline. The terminal and dashboard read those values over a
private Unix socket. A snapshot has no side effects. When the daemon cannot
supply one, the UI reports the service as unreachable. A separate operator
socket preserves the existing read-only contract of the check socket.

Both operator interfaces submit a wake request for one service to the same
daemon that serves its visitor wake form. The daemon arbitrates concurrent
requests. A dashboard restart or an SSH disconnect therefore leaves the
accepted start and its minimum-awake deadline under daemon control.

The dashboard runs as an optional process and binds to loopback by default.
Operators can forward it over SSH or explicitly bind a private address under
their own access controls. Visitor front doors continue to serve one service
each, including its placeholder while asleep.
