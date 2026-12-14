"""Resource Cop startup_lease v1. Never consulted for shutdown."""

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from time import monotonic

from .activity_json import read_activity_json

LOGGER = logging.getLogger(__name__)
IDS = count(1)


class AdmissionError(Exception):
    """A reservation could not be confirmed."""


@dataclass(frozen=True)
class Admission:
    socket: str
    memory_bytes: int
    wait_seconds: int
    destination: str
    expected_bytes: int


def positive(value, maximum):
    return type(value) is int and 1 <= value <= maximum


def storage(config):
    """Observe the existing destination and root in the daemon's mount namespace."""
    try:
        path = Path(config.destination).resolve(strict=True)
        fd = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = Path(f"/proc/self/fdinfo/{fd}").read_text()
            mount = next(
                int(x.split()[1]) for x in info.splitlines() if x.startswith("mnt_id:")
            )
            stat = os.fstat(fd)
            fs = os.fstatvfs(fd)
            root = os.statvfs("/")
            return stat.st_ino, {
                "destination": str(path),
                "required_mount": None,
                "filesystem": stat.st_dev,
                "mount_id": mount,
                "expected_bytes": config.expected_bytes,
                "available_bytes": fs.f_bavail * fs.f_frsize,
                "root_filesystem": os.stat("/").st_dev,
                "root_available_bytes": root.f_bavail * root.f_frsize,
            }
        finally:
            os.close(fd)
    except (
        AttributeError,
        StopIteration,
        IndexError,
        ValueError,
        RuntimeError,
        OSError,
    ):
        raise AdmissionError("Cannot observe startup storage.") from None


async def observe_storage(config):
    # A stalled filesystem must not block the front doors or passive status.
    try:
        async with asyncio.timeout(1):
            return await asyncio.to_thread(storage, config)
    except TimeoutError:
        raise AdmissionError("Startup storage observation timed out.") from None


def require(condition):
    if not condition:
        raise AdmissionError("Capacity provider unavailable or invalid.")


async def exchange(path, params):
    sequence = next(IDS)
    message = {
        "jsonrpc": "2.0",
        "schema_version": 1,
        "id": sequence,
        "method": "startup_lease",
        "params": params,
    }
    try:
        async with asyncio.timeout(1):
            reader, writer = await asyncio.open_unix_connection(path, limit=8192)
            try:
                writer.write(json.dumps(message).encode() + b"\n")
                await writer.drain()
                raw = await reader.readuntil(b"\n")
                reply = read_activity_json(raw.decode("utf-8"))
            finally:
                writer.close()
    except (OSError, ValueError, EOFError, asyncio.LimitOverrunError, RecursionError):
        raise AdmissionError("Capacity provider unavailable or invalid.") from None
    require(
        isinstance(reply, dict)
        and set(reply) == {"jsonrpc", "schema_version", "id", "result"}
        and reply["jsonrpc"] == "2.0"
        and positive(reply["schema_version"], 1)
        and type(reply["id"]) is int
        and reply["id"] == sequence
    )
    result = reply["result"]
    require(isinstance(result, dict) and positive(result.get("version"), 1))
    reason = result.get("reason")
    require(
        isinstance(reason, str) and reason.isprintable() and 1 <= len(reason) <= 160
    )
    identity = result.get("request_id")
    if params["op"] == "begin":
        if result.get("status") == "ready":
            require(
                set(result)
                == {"version", "request_id", "reason", "status", "remaining_ms"}
                and reason == "request_created"
                and isinstance(identity, str)
                and identity.strip() == identity
                and identity.isascii()
                and identity.isprintable()
                and 1 <= len(identity) <= 64
                and positive(result.get("remaining_ms"), 120000)
            )
        else:
            require(result.get("status") == "retry" and identity == "")
    else:
        require(identity == params["request_id"])
    return result


def validate(reply, lifetime_ms):
    """Accept only a clean grant or a bounded explicit deferral."""
    require(positive(reply.get("version"), 1))
    if reply.get("status") == "granted":
        require(
            set(reply) == {"version", "request_id", "reason", "status", "remaining_ms"}
            and reply["reason"] == "capacity_reserved"
            and positive(reply["remaining_ms"], lifetime_ms)
        )
        return 0
    require(
        set(reply) == {"version", "request_id", "reason", "status", "retry_ms"}
        and reply.get("status") == "retry"
        and positive(reply.get("retry_ms"), 3_600_000)
    )
    return reply["retry_ms"]


@dataclass(frozen=True)
class Reservation:
    config: Admission
    request: dict
    inode: int
    expires: float

    async def confirm(self, deadline):
        # A restart during the absence probe invalidates the old ID. Replay
        # exactly the original estimates without extending the first grant.
        sent = monotonic()
        reply = await exchange(self.config.socket, self.request)
        require(validate(reply, self.request["ttl_s"] * 1000) == 0)
        inode, current = await observe_storage(self.config)
        old = self.request["storage"]
        if (
            inode != self.inode
            or any(
                current[k] != old[k]
                for k in ("destination", "mount_id", "filesystem", "root_filesystem")
            )
            or current["available_bytes"] < self.config.expected_bytes
            or not current["root_available_bytes"]
        ):
            raise AdmissionError("Startup storage changed or lacks space.")
        if monotonic() + deadline >= min(
            self.expires, sent + reply["remaining_ms"] / 1000
        ):
            raise AdmissionError("Startup reservation expired before launch.")


@asynccontextmanager
async def reserve(config, service_id, deadline_seconds, progress):
    identity = None
    try:
        try:
            async with asyncio.timeout(config.wait_seconds):
                while True:
                    if identity is None:
                        reply = await exchange(
                            config.socket, {"version": 1, "op": "begin"}
                        )
                        if reply["status"] == "ready":
                            identity = reply["request_id"]
                            continue
                    else:
                        inode, estimate = await observe_storage(config)
                        request = {
                            "version": 1,
                            "op": "acquire",
                            "request_id": identity,
                            "ram_bytes": config.memory_bytes,
                            "ttl_s": deadline_seconds + 5,
                            "storage": estimate,
                        }
                        sent = monotonic()
                        reply = await exchange(config.socket, request)
                    delay = validate(reply, (deadline_seconds + 5) * 1000)
                    if not delay:
                        break
                    progress(
                        f"Waiting for capacity ({reply['reason']}). Retry in {delay} ms."
                    )
                    await asyncio.sleep(delay / 1000)
        except TimeoutError:
            raise AdmissionError("Startup capacity wait timed out.") from None
        yield Reservation(config, request, inode, sent + reply["remaining_ms"] / 1000)
    finally:
        if identity is not None:
            try:
                reply = await exchange(
                    config.socket,
                    {"version": 1, "request_id": identity, "op": "release"},
                )
                require(reply.get("status") == "released")
            except AdmissionError:
                LOGGER.warning(
                    "Service %r: capacity release unconfirmed. Relying on expiry.",
                    service_id,
                )
