"""Disposable, single-slot startup.v1 simulator."""

import asyncio
import json
import time


class Provider:
    def __init__(self):
        self.holder = None
        self.expires = 0
        self.closed = set()
        self.trace = []
        self.fault = None
        self.delay = 0

    def respond(self, request, now):
        identity = request.get("request_id")
        reply = {"version": "startup.v1", "request_id": identity}
        if (
            request.get("version") != "startup.v1"
            or not isinstance(identity, str)
            or not identity
        ):
            return dict(reply, status="invalid")
        if self.holder and self.expires <= now:
            self.closed.add(self.holder)
            self.holder = None
        if request.get("op") == "release":
            if self.holder == identity:
                self.holder = None
            self.closed.add(identity)
            return dict(reply, status="released")
        ttl = request.get("ttl_ms")
        memory = request.get("memory_bytes")
        if (
            request.get("op") != "acquire"
            or type(ttl) is not int
            or not 1 <= ttl <= 3600000
            or type(memory) is not int
            or memory <= 0
        ):
            return dict(reply, status="invalid")
        if identity in self.closed:
            return dict(reply, status="expired", reason="request closed")
        if self.holder and self.holder != identity:
            return dict(reply, status="retry", retry_ms=200, reason="slot busy")
        if not self.holder:
            self.holder = identity
            self.expires = now + ttl / 1000
        else:
            ttl = int((self.expires - now) * 1000)
        return dict(reply, status="granted", ttl_ms=ttl, reason="slot free")

    async def serve(self, reader, writer):
        try:
            request = json.loads(await reader.readline())
            now = time.monotonic()
            reply = self.respond(request, now)
            self.trace.append((now, request, reply))
            if request["op"] == "acquire":
                if self.fault == "drop":
                    return
                if self.fault == "expired":
                    reply["ttl_ms"] = 0
                if self.fault == "version":
                    reply["version"] = "startup.v2"
                if self.fault == "wrong_id":
                    reply["request_id"] = "another"
                await asyncio.sleep(1.5 if self.fault == "timeout" else self.delay)
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()
