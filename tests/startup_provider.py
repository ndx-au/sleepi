"""Disposable single-slot Resource Cop startup_lease v1 simulator."""

import asyncio
import json
import socket
import struct
import time


class Provider:
    def __init__(self):
        self.holder = None
        self.expires = 0
        self.closed = set()
        self.tickets = {}
        self.trace = []
        self.fault = None
        self.delay = 0
        self.serial = 0

    def respond(self, message, now, peer=1):
        request = message["params"]
        identity = request.get("request_id", "")
        reply = {"version": 1, "request_id": identity}
        if (
            message["jsonrpc"] != "2.0"
            or message["method"] != "startup_lease"
            or message["schema_version"] != 1
            or type(request.get("version")) is not int
            or request["version"] != 1
        ):
            return dict(reply, status="invalid")
        if self.holder and self.expires <= now:
            self.closed.add(self.holder)
            self.holder = None
        if request["op"] == "begin":
            self.tickets = {k: v for k, v in self.tickets.items() if v[1] > now}
            if len(self.tickets) >= 64:
                return dict(reply, status="retry", reason="request_limit", retry_ms=250)
            self.serial += 1
            identity = f"example-{self.serial}"
            self.tickets[identity] = (peer, now + 120)
            reply["request_id"] = identity
            return dict(
                reply, status="ready", reason="request_created", remaining_ms=120000
            )
        if not isinstance(identity, str) or not 1 <= len(identity) <= 64:
            return dict(reply, status="invalid")
        expired = dict(reply, status="expired", reason="expired_or_unknown")
        owner, deadline = self.tickets.get(identity, (None, 0))
        if owner != peer or deadline <= now:
            return expired
        if request["op"] == "release":
            if self.holder == identity:
                self.holder = None
            self.closed.add(identity)
            return dict(reply, status="released", reason="reservation_released")
        ttl = request.get("ttl_s")
        memory = request.get("ram_bytes")
        storage = request.get("storage", {})
        if (
            request["op"] != "acquire"
            or type(ttl) is not int
            or not 1 <= ttl <= 60
            or type(memory) is not int
            or memory <= 0
            or type(storage.get("expected_bytes")) is not int
            or storage["expected_bytes"] <= 0
            or not storage.get("destination", "").startswith("/")
        ):
            return dict(reply, status="invalid")
        if identity in self.closed:
            return expired
        if self.fault == "pressure":
            return dict(reply, status="retry", retry_ms=250, reason="memory_pressure")
        if self.holder and self.holder != identity:
            return dict(reply, status="retry", retry_ms=250, reason="slot_full")
        if not self.holder:
            self.holder = identity
            self.original = request
            self.expires = now + min(ttl, int(deadline - now))
        elif request != self.original:
            return dict(reply, status="invalid")
        return dict(
            reply,
            status="granted",
            remaining_ms=int((self.expires - now) * 1000),
            reason="capacity_reserved",
        )

    async def serve(self, reader, writer):
        try:
            message = json.loads(await reader.readline())
            request = message["params"]
            peer = 1
            if hasattr(socket, "SO_PEERCRED"):
                peer = struct.unpack(
                    "3i",
                    writer.get_extra_info("socket").getsockopt(
                        socket.SOL_SOCKET, socket.SO_PEERCRED, 12
                    ),
                )[0]
            now = time.monotonic()
            result = self.respond(message, now, peer)
            self.trace.append((now, request, result))
            reply = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "schema_version": 1,
                "result": result,
            }
            fault = None
            if request["op"] == "acquire":
                fault = self.fault
                if fault == "drop":
                    return
                if fault == "expired":
                    result["remaining_ms"] = 0
                if fault == "short":
                    result["remaining_ms"] = 1
                if fault == "version":
                    result["version"] = 2
                if fault == "wrong_id":
                    result["request_id"] = "another"
                if fault == "wrong_rpc":
                    reply["id"] += 1
                if fault == "restart":
                    self.tickets.clear()
                    self.holder = None
                await asyncio.sleep(1.5 if fault == "timeout" else self.delay)
            raw = json.dumps(reply)
            if fault == "duplicate":
                raw = raw.replace(
                    '"status": "granted"', '"status":"expired","status":"granted"'
                )
            if fault == "duplicate_outer":
                raw = '{"result":null,' + raw[1:]
            writer.write(raw.encode() + b"\n")
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()
