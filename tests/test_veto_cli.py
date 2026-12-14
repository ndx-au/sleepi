import asyncio
import unittest

from aiohttp import ClientPayloadError, WSMsgType, web

from .sleep_support import APP, WATCHDOG, idle, sleep_fixture

FIRST = b"first part\x00"
LAST = b"second part\xff"
UPGRADE = {
    "Connection": "Upgrade",
    "Upgrade": "websocket",
    "Sec-WebSocket-Version": "13",
    "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
}


async def observed(event):
    await asyncio.wait_for(event.wait(), WATCHDOG)


class HeldTransfer:
    def __init__(self, direction):
        self.direction = direction
        self.first = asyncio.Event()
        self.release = asyncio.Event()
        self.uploaded = asyncio.Event()
        self.respond = asyncio.Event()
        self.disconnected = asyncio.Event()
        self.abort = False
        self.body = None

    async def upstream(self, request):
        if self.direction == "upload":
            prefix = await request.content.readexactly(len(FIRST))
            self.first.set()
            self.body = prefix + await request.read()
            self.uploaded.set()
            await self.respond.wait()
            return web.Response(status=201, body=self.body)

        response = web.StreamResponse(status=206)
        await response.prepare(request)
        try:
            await response.write(FIRST)
            await self.release.wait()
            if self.abort:
                request.transport.abort()
            else:
                await response.write(LAST)
                await response.write_eof()
        finally:
            self.disconnected.set()
        return response

    async def send(self):
        yield FIRST
        await self.release.wait()
        yield LAST


class TransferVetoCLI(unittest.IsolatedAsyncioTestCase):
    async def decision(self, fixture, number, *, veto, outcome):
        if outcome == "eligible":
            await fixture.confirm_idle()
        else:
            (await fixture.next_poll()).set_result(idle(1800))
        result = await fixture.decision(number)
        self.assertEqual(result["remaining_min_awake_seconds"], 0)
        self.assertEqual(result["idle_seconds"], 1800)
        self.assertIs(result["request_veto_active"], veto)
        self.assertEqual(result["decision"], outcome)
        return result

    async def assert_veto(self, fixture, number):
        report = await self.decision(fixture, number, veto=True, outcome="defer")
        self.assertEqual(
            report["decision_reasons"], ["An in-flight HTTP request vetoes shutdown."]
        )
        self.assertEqual(fixture.counts(), (0, 0))

    async def finish_stop(self, fixture):
        await fixture.wait_for_pid("A-stop-1-pid")
        fixture.release_stop(1, "success")
        await fixture.wait_view('data-state="asleep"')
        self.assertEqual(fixture.counts(), (0, 1))

    async def test_streaming_upload_veto_and_opt_out(self):
        for veto in (None, False):
            with self.subTest(veto=veto):
                transfer = HeldTransfer("upload")
                async with sleep_fixture(
                    handler=transfer.upstream, veto=veto
                ) as fixture:

                    async def upload(transfer=transfer):
                        async with fixture.session.post(
                            fixture.origin + "/fixture/upload", data=transfer.send()
                        ) as response:
                            return response.status, await response.read()

                    task = asyncio.create_task(upload())
                    try:
                        await observed(transfer.first)
                        self.assertFalse(transfer.uploaded.is_set())
                        if veto is None:
                            await self.assert_veto(fixture, 1)
                        else:
                            report = await self.decision(
                                fixture, 1, veto=True, outcome="eligible"
                            )
                            self.assertFalse(report["veto_inflight_requests"])
                            await fixture.wait_for_pid("A-stop-1-pid")
                            self.assertFalse(transfer.uploaded.is_set())
                            self.assertEqual((await fixture.read())[0], 503)
                        transfer.release.set()
                        await observed(transfer.uploaded)
                        self.assertEqual(transfer.body, FIRST + LAST)
                        if veto is None:
                            await self.assert_veto(fixture, 2)
                        transfer.respond.set()
                        self.assertEqual(await task, (201, FIRST + LAST))
                        if veto is None:
                            await self.decision(
                                fixture, 3, veto=False, outcome="eligible"
                            )
                        await self.finish_stop(fixture)
                    finally:
                        transfer.release.set()
                        transfer.respond.set()
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

    async def test_streaming_response_veto_and_independent_opt_out(self):
        for veto in (None, False):
            with self.subTest(veto=veto):
                transfer = HeldTransfer("response")
                peer_transfer = HeldTransfer("response")
                async with sleep_fixture(
                    handler=transfer.upstream,
                    veto=veto,
                    peer=veto is False,
                    peer_handler=peer_transfer.upstream,
                ) as fixture:
                    try:
                        async with fixture.session.get(
                            fixture.origin + "/fixture/body"
                        ) as response:
                            self.assertEqual(response.status, 206)
                            self.assertEqual(
                                await response.content.readexactly(len(FIRST)), FIRST
                            )
                            if veto is None:
                                await self.assert_veto(fixture, 1)
                            else:
                                peer = fixture.peer
                                async with fixture.session.get(
                                    peer.origin + "/fixture/body"
                                ) as other:
                                    self.assertEqual(
                                        await other.content.readexactly(len(FIRST)),
                                        FIRST,
                                    )
                                    await self.assert_veto(peer, 1)
                                    await self.decision(
                                        fixture, 1, veto=True, outcome="eligible"
                                    )
                                    await fixture.wait_for_pid("A-stop-1-pid")
                                    self.assertFalse(transfer.release.is_set())
                                    self.assertEqual(peer.counts(), (0, 0))
                                    peer_transfer.release.set()
                                    self.assertEqual(await other.read(), LAST)
                            transfer.release.set()
                            self.assertEqual(await response.read(), LAST)
                        if veto is None:
                            await self.decision(
                                fixture, 2, veto=False, outcome="eligible"
                            )
                        await self.finish_stop(fixture)
                    finally:
                        transfer.release.set()
                        peer_transfer.release.set()

    async def test_bidirectional_websocket_exits_veto_after_upgrade(self):
        received = []
        closed = asyncio.Event()

        async def upstream(request):
            socket = web.WebSocketResponse(protocols=("fixture.v1",), autoping=False)
            await socket.prepare(request)
            await socket.send_str("upstream welcome")
            async for message in socket:
                received.append((message.type, message.data))
                if message.type == WSMsgType.TEXT:
                    await socket.send_str("reply " + message.data)
                elif message.type == WSMsgType.BINARY:
                    await socket.send_bytes(message.data[::-1])
                elif message.type == WSMsgType.PING:
                    await socket.pong(message.data)
            received.append((WSMsgType.CLOSE, socket.close_code))
            closed.set()
            return socket

        async with sleep_fixture(handler=upstream) as fixture:
            async with fixture.session.ws_connect(
                fixture.origin + "/fixture/socket",
                protocols=("other", "fixture.v1"),
                autoping=False,
            ) as socket:
                self.assertEqual(socket.protocol, "fixture.v1")
                self.assertEqual(
                    await socket.receive_str(timeout=WATCHDOG), "upstream welcome"
                )
                await socket.send_str("hello")
                self.assertEqual(
                    await socket.receive_str(timeout=WATCHDOG), "reply hello"
                )
                await socket.send_bytes(b"\xfe\x00\x01")
                self.assertEqual(
                    await socket.receive_bytes(timeout=WATCHDOG), b"\x01\x00\xfe"
                )
                await socket.ping(b"echo ping")
                pong = await socket.receive(timeout=WATCHDOG)
                self.assertEqual((pong.type, pong.data), (WSMsgType.PONG, b"echo ping"))
                self.assertEqual(
                    received,
                    [
                        (WSMsgType.TEXT, "hello"),
                        (WSMsgType.BINARY, b"\xfe\x00\x01"),
                        (WSMsgType.PING, b"echo ping"),
                    ],
                )
                await self.decision(fixture, 1, veto=False, outcome="eligible")
                await fixture.wait_for_pid("A-stop-1-pid")
                self.assertFalse(socket.closed)
                self.assertFalse(closed.is_set())
                self.assertEqual(fixture.counts(), (0, 1))
                await socket.close(code=4001, message=b"done")
                await observed(closed)
                self.assertEqual(received[-1], (WSMsgType.CLOSE, 4001))
            await self.finish_stop(fixture)

    async def test_successful_upgrade_preserves_repeated_end_to_end_headers(self):
        cookies = ["sid=fixture; Path=/", "route=fixture; Path=/"]
        markers = ["first", "second"]
        upstream_accept = []

        async def upstream(request):
            socket = web.WebSocketResponse(protocols=("fixture.v1",))
            for value in cookies:
                socket.headers.add("Set-Cookie", value)
            for value in markers:
                socket.headers.add("X-Upstream-Handshake", value)
            socket.headers["Keep-Alive"] = "timeout=5"
            socket.headers["Sec-WebSocket-Version"] = "13"
            socket.headers["Sec-WebSocket-Extensions"] = "permessage-deflate"
            await socket.prepare(request)
            upstream_accept.append(socket.headers["Sec-WebSocket-Accept"])
            async for message in socket:
                await socket.send_str("echo:" + message.data)
            return socket

        async with (
            sleep_fixture(handler=upstream) as fixture,
            fixture.session.ws_connect(
                fixture.origin + "/fixture/socket", protocols=("fixture.v1",)
            ) as socket,
        ):
            await socket.send_str("handshake")
            self.assertEqual(
                await socket.receive_str(timeout=WATCHDOG), "echo:handshake"
            )
            headers = socket._response.headers
            self.assertEqual(headers.getall("Set-Cookie", []), cookies)
            self.assertEqual(headers.getall("X-Upstream-Handshake", []), markers)
            self.assertEqual(headers.getall("Sec-WebSocket-Protocol"), ["fixture.v1"])
            self.assertEqual(len(headers.getall("Sec-WebSocket-Accept")), 1)
            self.assertNotEqual(headers["Sec-WebSocket-Accept"], upstream_accept[0])
            for field in (
                "Keep-Alive",
                "Sec-WebSocket-Version",
                "Sec-WebSocket-Extensions",
            ):
                self.assertNotIn(field, headers)

    async def test_pending_upgrade_veto_and_rejected_response(self):
        entered, release = asyncio.Event(), asyncio.Event()
        paths = []

        async def upstream(request):
            paths.append(request.path)
            entered.set()
            await release.wait()
            return web.Response(
                status=302,
                text="upgrade rejected",
                headers={"Location": "/fixture/other"},
            )

        async with sleep_fixture(handler=upstream) as fixture:

            async def upgrade():
                async with fixture.session.get(
                    fixture.origin + "/fixture/socket",
                    headers=UPGRADE,
                    allow_redirects=False,
                ) as response:
                    return (
                        response.status,
                        response.headers["Location"],
                        await response.text(),
                    )

            task = asyncio.create_task(upgrade())
            try:
                await observed(entered)
                await self.assert_veto(fixture, 1)
                release.set()
                self.assertEqual(
                    await task, (302, "/fixture/other", "upgrade rejected")
                )
                self.assertEqual(paths, ["/fixture/socket"])
                await self.decision(fixture, 2, veto=False, outcome="eligible")
                await self.finish_stop(fixture)
            finally:
                release.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_admission_during_poll_and_transfer_cleanup(self):
        disconnect = HeldTransfer("response")
        upstream_error = HeldTransfer("response")
        upstream_error.abort = True

        async def upstream(request):
            transfer = (
                disconnect if request.path.endswith("/disconnect") else upstream_error
            )
            return await transfer.upstream(request)

        async with sleep_fixture(handler=upstream) as fixture:
            outstanding = await fixture.next_poll()
            try:
                async with (
                    fixture.session.get(
                        fixture.origin + "/fixture/disconnect"
                    ) as first,
                    fixture.session.get(fixture.origin + "/fixture/error") as second,
                ):
                    for response in (first, second):
                        self.assertEqual(
                            await response.content.readexactly(len(FIRST)), FIRST
                        )
                    outstanding.set_result(idle(1800))
                    result = await fixture.decision(1)
                    self.assertTrue(result["request_veto_active"])
                    self.assertEqual(result["decision"], "defer")

                    first.close()
                    await observed(disconnect.disconnected)
                    await self.assert_veto(fixture, 2)
                    upstream_error.release.set()
                    with self.assertRaises(ClientPayloadError):
                        await second.read()
                self.assertEqual(await fixture.read(), (200, APP))
                await self.decision(fixture, 3, veto=False, outcome="eligible")
                await self.finish_stop(fixture)
            finally:
                disconnect.release.set()
                upstream_error.release.set()
