"""Expose a service's latest decision to local, read-only check clients."""

import asyncio
import errno
import hashlib
import json
import logging
import os
import socket
import stat
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic_ns

from .config import ServiceConfig
from .policy import ShutdownDecision, ShutdownObservations, decide_shutdown

LOGGER = logging.getLogger(__name__)
READ_SECONDS = 0.5
SCHEMA = 1


def status_path(service: ServiceConfig) -> Path | None:
    if os.name != "posix":
        return None
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    if not base.is_absolute():
        return None
    listener = hashlib.sha256(service.listen.encode()).hexdigest()[:24]
    return base / f"sleepi-{os.getuid()}" / f"{listener}.sock"


def _private_directory(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
    )


def _fingerprint(service: ServiceConfig) -> str:
    return hashlib.sha256(
        json.dumps(asdict(service), sort_keys=True).encode()
    ).hexdigest()


def _inode(path: Path) -> tuple[int, int]:
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode):
        raise OSError("Status path is not a socket")
    return info.st_dev, info.st_ino


async def _bind(sock: socket.socket, path: Path) -> None:
    try:
        sock.bind(str(path))
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        previous = _inode(path)
        async with asyncio.timeout(READ_SECONDS):
            try:
                _, writer = await asyncio.open_unix_connection(path)
            except ConnectionRefusedError:
                if _inode(path) != previous:
                    raise OSError("Status socket changed during bind") from exc
                path.unlink()
                sock.bind(str(path))
            else:
                writer.close()
                raise OSError("Status socket already has a listener") from exc


@asynccontextmanager
async def serve_status(
    service: ServiceConfig, snapshot: Callable[[], tuple[dict, int] | None]
):
    path = status_path(service)
    if path is None:
        yield
        return

    fingerprint = _fingerprint(service)

    def publish(_reader, writer):
        try:
            current = snapshot()
            if current is not None:
                report, expires_ns = current
                payload = {
                    "schema": SCHEMA,
                    "config": fingerprint,
                    "expires_ns": expires_ns,
                    "report": report,
                }
                writer.write(json.dumps(payload).encode() + b"\n")
        finally:
            writer.close()

    async with private_listener(path, publish, service.id):
        yield


@asynccontextmanager
async def private_listener(path: Path, publish, service_id: str):
    server = None
    identity = None
    try:
        try:
            path.parent.mkdir(mode=0o700, exist_ok=True)
            if not _private_directory(path.parent):
                raise OSError("Status directory must be private to the daemon user")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                await _bind(sock, path)
                identity = _inode(path)
                # asyncio takes ownership of the duplicate. The original can close.
                listener = sock.dup()
                try:
                    server = await asyncio.start_unix_server(publish, sock=listener)
                except BaseException:
                    listener.close()
                    raise
        except (OSError, TimeoutError) as exc:
            LOGGER.warning("Service %r: Local socket unavailable (%s).", service_id, exc)
        yield
    finally:
        if server is not None:
            server.close()
            await server.wait_closed()
        if identity is not None:
            try:
                if _inode(path) == identity:
                    path.unlink()
            except OSError:
                pass


@dataclass(frozen=True)
class LiveStatus:
    observations: ShutdownObservations
    decision: ShutdownDecision
    probe_error: dict[str, str] | None
    identity: dict[str, int | str]


def _nonnegative(value) -> bool:
    return type(value) is int and value >= 0


def _validate(service: ServiceConfig, payload) -> LiveStatus | None:
    if not isinstance(payload, dict):
        return None
    schema = payload.get("schema")
    if type(schema) is not int or schema != SCHEMA:
        return None
    expires_ns = payload.get("expires_ns")
    if not _nonnegative(expires_ns) or expires_ns <= monotonic_ns():
        return None
    report = payload.get("report")
    if payload.get("config") != _fingerprint(service) or not isinstance(report, dict):
        return None
    if (
        report.get("service") != service.id
        or not _nonnegative(report.get("idle_after_seconds"))
        or report.get("idle_after_seconds") != service.idle.after_seconds
        or report.get("veto_inflight_requests")
        is not service.idle.veto_inflight_requests
    ):
        return None
    instance = report.get("daemon_instance")
    identity = {
        field: report.get(field)
        for field in ("poll", "ready_generation", "evaluated_ns")
    }
    if (
        not isinstance(instance, str)
        or not instance
        or not all(_nonnegative(value) for value in identity.values())
        or not identity["poll"]
        or not identity["ready_generation"]
    ):
        return None
    identity["daemon_instance"] = instance

    idle = report.get("idle_seconds")
    remaining = report.get("remaining_min_awake_seconds")
    veto = report.get("request_veto_active")
    if not _nonnegative(remaining) or type(veto) is not bool:
        return None
    error = report.get("probe_error")
    if "idle_seconds" not in report or "probe_error" not in report:
        return None
    if idle is None:
        if (
            not isinstance(error, dict)
            or error.get("kind") not in ("failed", "malformed", "timeout")
            or not isinstance(error.get("message"), str)
        ):
            return None
    elif not _nonnegative(idle) or error is not None:
        return None

    changed = report.get("request_activity_changed", False)
    if type(changed) is not bool:
        return None
    observations = ShutdownObservations(
        idle, remaining, veto, request_activity_changed=changed
    )
    decision = decide_shutdown(service.idle, observations)
    if report.get("decision") != decision.outcome or report.get(
        "decision_reasons"
    ) != list(decision.reasons):
        return None
    return LiveStatus(observations, decision, error, identity)


async def read_status(service: ServiceConfig) -> LiveStatus | None:
    path = status_path(service)
    if path is None or not _private_directory(path.parent):
        return None
    try:
        async with asyncio.timeout(READ_SECONDS):
            reader, writer = await asyncio.open_unix_connection(path)
            try:
                line = await reader.readline()
                if line.endswith(b"\n"):
                    return _validate(service, json.loads(line))
            finally:
                writer.close()
    except (OSError, TimeoutError, ValueError, RecursionError):
        pass
    return None
