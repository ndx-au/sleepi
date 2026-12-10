"""Stream ordinary HTTP between one front door and its upstream."""

import logging
from string import printable
from urllib.parse import quote, urlsplit

from aiohttp import (
    ClientConnectorError,
    ClientError,
    ClientOSError,
    ClientSession,
    ServerDisconnectedError,
    hdrs,
    web,
)
from multidict import CIMultiDict
from yarl import URL

LOGGER = logging.getLogger(__name__)
CHUNK_SIZE = 64 * 1024
HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


class UpstreamUnreachable(Exception):
    """The configured upstream could not be reached to start a transfer."""


def end_to_end_headers(headers, *, exclude=()):
    excluded = HOP_HEADERS.union(exclude)
    for value in headers.getall(hdrs.CONNECTION, ()):
        excluded.update(token.strip().lower() for token in value.split(","))
    return CIMultiDict(
        (name, value) for name, value in headers.items() if name.lower() not in excluded
    )


async def send_once(request, send):
    # A streamed request body cannot be replayed after a connection drops.
    try:
        return await send(request)
    except ClientConnectorError:
        raise
    except (ClientOSError, ServerDisconnectedError) as exc:
        raise ClientError("Upstream connection lost") from exc


def _configured_upstream(upstream: str) -> URL:
    if upstream.isascii():
        return URL(upstream, encoded=True)

    parts = urlsplit(upstream)
    userinfo, separator, host_port = parts.netloc.rpartition("@")
    host_port = URL(f"//{host_port}").raw_authority
    # Keep the host's IDNA encoding separate from UTF-8 quoting. Preserve
    # all existing ASCII in the other components, including percent escapes.
    return URL.build(
        scheme=parts.scheme,
        authority=quote(userinfo, safe=printable) + separator + host_port,
        path=quote(parts.path, safe=printable),
        query_string=quote(parts.query, safe=printable),
        encoded=True,
    )


class HttpProxy:
    def __init__(self, upstream: str, client: ClientSession):
        self.upstream = _configured_upstream(upstream)
        self.client = client
        self.inflight_requests = 0

    def _target(self, request: web.Request, headers) -> URL:
        # Join raw components without treating the visitor path as a relative URL.
        path = self.upstream.raw_path.removesuffix("/") + request.rel_url.raw_path
        query = "&".join(
            value
            for value in (
                self.upstream.raw_query_string,
                request.rel_url.raw_query_string,
            )
            if value
        )
        authority = (
            self.upstream.origin().raw_authority
            if hdrs.AUTHORIZATION in headers
            else self.upstream.raw_authority
        )
        return URL.build(
            scheme=self.upstream.scheme,
            authority=authority,
            path=path,
            query_string=query,
            encoded=True,
        )

    async def forward(self, request: web.Request) -> web.StreamResponse:
        if request.method == hdrs.METH_CONNECT or hdrs.UPGRADE in request.headers:
            return web.Response(
                status=501, text="HTTP protocol upgrades are unavailable.\n"
            )
        if not request.rel_url.raw_path.startswith("/"):
            return web.Response(status=400, text="An HTTP path is required.\n")

        self.inflight_requests += 1
        try:
            return await self._forward_http(request)
        finally:
            self.inflight_requests -= 1

    async def _forward_http(self, request: web.Request) -> web.StreamResponse:
        headers = end_to_end_headers(request.headers, exclude={"expect", "host"})
        body = request.content.iter_chunked(CHUNK_SIZE) if request.body_exists else None
        response = None
        try:
            async with self.client.request(
                request.method,
                self._target(request, headers),
                headers=headers,
                data=body,
                allow_redirects=False,
                middlewares=(send_once,),
                skip_auto_headers={
                    hdrs.ACCEPT,
                    hdrs.ACCEPT_ENCODING,
                    hdrs.CONTENT_TYPE,
                    hdrs.USER_AGENT,
                },
            ) as upstream:
                response = web.StreamResponse(
                    status=upstream.status,
                    reason=upstream.reason,
                    headers=end_to_end_headers(upstream.headers),
                )
                await response.prepare(request)
                async for chunk in upstream.content.iter_chunked(CHUNK_SIZE):
                    await response.write(chunk)
                await response.write_eof()
        except ClientConnectorError as exc:
            raise UpstreamUnreachable from exc
        except (ClientError, OSError, TimeoutError, ValueError, UnicodeError) as exc:
            LOGGER.info("Upstream HTTP transfer failed (%s)", type(exc).__name__)
            if response is None or not response.prepared:
                return web.Response(status=503, text="Upstream unavailable.\n")
            # An incomplete upstream body must not look like a successful EOF.
            if request.transport is not None:
                request.transport.abort()
        return response
