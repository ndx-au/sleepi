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
