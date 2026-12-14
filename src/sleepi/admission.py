"""Optional, local startup reservations. Never consulted for shutdown."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

VERSION = "startup.v1"
LOGGER = logging.getLogger(__name__)


class AdmissionError(Exception):
    """A reservation could not be confirmed."""


@dataclass(frozen=True)
class Admission:
    socket: str
    memory_bytes: int
    wait_seconds: int


async def exchange(path, message):
    try:
        async with asyncio.timeout(1):
            reader, writer = await asyncio.open_unix_connection(path, limit=8192)
            try:
                writer.write(json.dumps(message).encode() + b"\n")
                await writer.drain()
                reply = json.loads(await reader.readuntil(b"\n"))
            finally:
                writer.close()
    except (OSError, ValueError, EOFError, asyncio.LimitOverrunError, RecursionError):
        raise AdmissionError("Capacity provider unavailable or invalid.") from None
    if (
        not isinstance(reply, dict)
        or reply.get("version") != VERSION
        or reply.get("request_id") != message["request_id"]
    ):
        raise AdmissionError("Capacity response mismatch.")
    return reply


def validate(reply, lifetime_ms):
    reason = reply.get("reason")
    if (
        not isinstance(reason, str)
        or not reason.isprintable()
        or not 1 <= len(reason) <= 160
    ):
        raise AdmissionError("Invalid capacity reason.")
    if reply.get("status") == "granted":
        ttl = reply.get("ttl_ms")
        if type(ttl) is int and ttl == lifetime_ms:
            return 0
    if reply.get("status") == "retry":
        delay = reply.get("retry_ms")
        if type(delay) is int and 1 <= delay <= 3_600_000:
            return delay
    raise AdmissionError("No valid startup reservation.")


@asynccontextmanager
async def reserve(config, service_id, deadline_seconds, progress):
    identity = {"version": VERSION, "request_id": uuid4().hex}
    lifetime_ms = (deadline_seconds + 5) * 1000
    request = dict(
        identity,
        op="acquire",
        service=service_id,
        memory_bytes=config.memory_bytes,
        ttl_ms=lifetime_ms,
    )
    try:
        try:
            async with asyncio.timeout(config.wait_seconds):
                while True:
                    sent = time.monotonic()
                    reply = await exchange(config.socket, request)
                    delay = validate(reply, lifetime_ms)
                    if not delay:
                        break
                    progress(
                        f"Waiting for capacity ({reply['reason']}). Retry in {delay} ms."
                    )
                    await asyncio.sleep(delay / 1000)
        except TimeoutError:
            raise AdmissionError("Startup capacity wait timed out.") from None
        # Use the earliest possible grant time, including transport latency.
        yield sent + lifetime_ms / 1000
    finally:
        # Even a lost reply may have reserved a slot. Release by request ID.
        try:
            reply = await exchange(config.socket, dict(identity, op="release"))
            if reply.get("status") != "released":
                raise AdmissionError("Release unconfirmed.")
        except AdmissionError:
            LOGGER.warning(
                "Service %r: capacity release unconfirmed. Relying on expiry.",
                service_id,
            )
