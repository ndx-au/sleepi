# Stream HTTP at each front door

Use aiohttp for both sides of the daemon's HTTP proxy. Each listener has
a separate upstream client session, readiness state and count of in-flight
HTTP requests. The client and server turn off automatic decompression so
the forwarded encodings, lengths and bytes agree. Bounded chunks flow with
backpressure and connection-specific headers are removed on each hop.
Sleepi forwards repeated end-to-end headers and returns the upstream status
and Location unchanged. The upstream URL supplies the Host header. Browser
cookies pass through as headers and the proxy holds no cookie jar.
[Aiohttp server reference](https://docs.aiohttp.org/en/stable/web_reference.html) ·
[Aiohttp client reference](https://docs.aiohttp.org/en/stable/client_reference.html)

Use one read-only readiness attempt per service at daemon start. Bind the
front doors before starting the attempts, so a slow readiness probe does
not delay an already-ready peer. Keep the CLI check on its existing path and
keep idle-policy decisions in the shared P00 policy function. P03 owns
the interpretation of the saved state and boot policy.

Keep manual startup transitions in the per-service lifecycle. Admission
checks and changes state synchronously on the daemon's event loop. An
admitted task owns the start command and readiness polling within one
deadline. On cancellation the daemon kills and reaps the command before
making failure available for retry. On POSIX it signals the command's
process group. A failed connection can end the current ready session.
The generation check keeps a stale connection failure from affecting
a later successful wake.

The admitted wake owns its duration. Readiness records the monotonic
origin of the interval using an injectable clock. The front door can
supply a `ShutdownObservations` snapshot from the lifecycle interval and
the proxy's active HTTP count. The remaining interval is rounded up
to whole seconds so a positive fraction still defers shutdown. The
offline CLI continues to supply unknown runtime values.
