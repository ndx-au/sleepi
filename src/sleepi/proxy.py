"""Relay HTTP and WebSockets between one front door and its upstream."""

import asyncio
import logging
from contextvars import ContextVar
from string import printable
from urllib.parse import quote, urlsplit

from aiohttp import (
    ClientConnectorError,
    ClientError,
    ClientOSError,
    ClientResponse,
    ClientSession,
    ClientWSTimeout,
    ServerDisconnectedError,
    WSCloseCode,
    WSMsgType,
    WSServerHandshakeError,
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
WEBSOCKET_NEGOTIATION_HEADERS = {
    "sec-websocket-accept",
    "sec-websocket-key",
    "sec-websocket-version",
    "sec-websocket-protocol",
    "sec-websocket-extensions",
}
_handshake_headers: ContextVar[CIMultiDict[str] | None] = ContextVar(
    "handshake_headers", default=None
)


class UpstreamUnreachable(Exception):
    """The configured upstream could not be reached to start a transfer."""


class UpgradeRejected(Exception):
    def __init__(self, response: ClientResponse):
        self.response = response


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


async def websocket_handshake(request, send):
    if request.headers.get(hdrs.UPGRADE) != "websocket":
        return await send(request)
    response = await send_once(request, send)
    if response.status != 101:
        # Take ownership of this response before ws_connect can follow a
        # redirect or discard the HTTP response from a rejected upgrade.
        raise UpgradeRejected(response)
    headers = _handshake_headers.get()
    if headers is not None:
        headers.extend(
            end_to_end_headers(
                response.headers,
                exclude=WEBSOCKET_NEGOTIATION_HEADERS | {"content-length"},
            )
        )
    return response


async def relay_messages(source, destination) -> tuple[int, bytes]:
    while True:
        message = await source.receive()
        match message.type:
            case WSMsgType.TEXT:
                await destination.send_str(message.data)
            case WSMsgType.BINARY:
                await destination.send_bytes(message.data)
            case WSMsgType.PING:
                await destination.ping(message.data)
            case WSMsgType.PONG:
                await destination.pong(message.data)
            case WSMsgType.CLOSE:
                return message.data or WSCloseCode.OK, message.extra.encode("utf-8")
            case WSMsgType.ERROR:
                return WSCloseCode.INTERNAL_ERROR, b""
            case _:
                return WSCloseCode.GOING_AWAY, b""


async def relay_websocket(downstream, upstream) -> None:
    pumps = (
        asyncio.create_task(relay_messages(downstream, upstream)),
        asyncio.create_task(relay_messages(upstream, downstream)),
    )
    code, reason = WSCloseCode.GOING_AWAY, b""
    try:
        done, _ = await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        code, reason = next(iter(done)).result()
    except (ClientError, OSError, TimeoutError) as exc:
        LOGGER.info("Upstream WebSocket transfer failed (%s)", type(exc).__name__)
        code = WSCloseCode.INTERNAL_ERROR
    finally:
        for pump in pumps:
            pump.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)
        await asyncio.gather(
            downstream.close(code=code, message=reason),
            upstream.close(code=code, message=reason),
            return_exceptions=True,
        )


class HttpProxy:
    def __init__(self, upstream: str, client: ClientSession):
        self.upstream = _configured_upstream(upstream)
        self.client = client
        self.inflight_requests = 0
        self.veto_revision = 0

    def _change_inflight(self, delta: int) -> None:
        active = self.inflight_requests > 0
        self.inflight_requests += delta
        if active != (self.inflight_requests > 0):
            self.veto_revision += 1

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
        upgrade = request.headers.get(hdrs.UPGRADE, "").lower().strip()
        if request.method == hdrs.METH_CONNECT or (upgrade and upgrade != "websocket"):
            return web.Response(
                status=501, text="HTTP protocol upgrades are unavailable.\n"
            )
        if not request.rel_url.raw_path.startswith("/"):
            return web.Response(status=400, text="An HTTP path is required.\n")

        self._change_inflight(1)
        counted = True

        def release_http():
            nonlocal counted
            if counted:
                self._change_inflight(-1)
                counted = False

        try:
            if upgrade == "websocket":
                return await self._forward_websocket(request, release_http)
            return await self._forward_http(request)
        except ClientConnectorError as exc:
            raise UpstreamUnreachable from exc
        except (ClientError, OSError, TimeoutError, ValueError, UnicodeError) as exc:
            LOGGER.info("Upstream HTTP transfer failed (%s)", type(exc).__name__)
            return web.Response(status=503, text="Upstream unavailable.\n")
        finally:
            release_http()

    async def _forward_http(self, request: web.Request) -> web.StreamResponse:
        headers = end_to_end_headers(request.headers, exclude={"expect", "host"})
        body = request.content.iter_chunked(CHUNK_SIZE) if request.body_exists else None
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
            return await self._write_http(request, upstream)

    async def _forward_websocket(self, request: web.Request, release_http):
        protocols = tuple(
            token.strip()
            for value in request.headers.getall(hdrs.SEC_WEBSOCKET_PROTOCOL, ())
            for token in value.split(",")
            if token.strip()
        )
        if request.method != hdrs.METH_GET or not web.WebSocketResponse(
            protocols=protocols
        ).can_prepare(request):
            return web.Response(status=400, text="Invalid WebSocket upgrade.\n")
        headers = end_to_end_headers(
            request.headers,
            exclude=WEBSOCKET_NEGOTIATION_HEADERS
            | {"expect", "host", "content-length"},
        )
        response_headers = CIMultiDict()
        # The middleware sees the HTTP response before ws_connect hands us
        # the WebSocket. Scope its header collector to this handshake's task.
        token = _handshake_headers.set(response_headers)
        try:
            async with self.client.ws_connect(
                self._target(request, headers),
                headers=headers,
                protocols=protocols,
                autoping=False,
                autoclose=False,
                timeout=ClientWSTimeout(ws_close=2),
            ) as upstream:
                downstream = web.WebSocketResponse(
                    protocols=(upstream.protocol,) if upstream.protocol else (),
                    autoping=False,
                    autoclose=False,
                    compress=False,
                    timeout=2,
                )
                downstream.headers.extend(response_headers)
                await downstream.prepare(request)
                release_http()
                await relay_websocket(downstream, upstream)
                return downstream
        except UpgradeRejected as exc:
            async with exc.response as response:
                return await self._write_http(request, response)
        except WSServerHandshakeError:
            return web.Response(
                status=502, text="Invalid upstream WebSocket upgrade.\n"
            )
        finally:
            _handshake_headers.reset(token)

    async def _write_http(self, request, upstream):
        response = web.StreamResponse(
            status=upstream.status,
            reason=upstream.reason,
            headers=end_to_end_headers(upstream.headers),
        )
        try:
            await response.prepare(request)
            async for chunk in upstream.content.iter_chunked(CHUNK_SIZE):
                await response.write(chunk)
            await response.write_eof()
        except (ClientError, OSError, TimeoutError, ValueError, UnicodeError) as exc:
            if not response.prepared:
                raise
            LOGGER.info("Upstream HTTP transfer failed (%s)", type(exc).__name__)
            # An incomplete upstream body must not look like a successful EOF.
            if request.transport is not None:
                request.transport.abort()
        return response
