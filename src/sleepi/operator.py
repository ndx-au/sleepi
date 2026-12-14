"""Bounded, same-user operator requests to each daemon-owned lifecycle."""

import asyncio
import json
from contextlib import asynccontextmanager
from time import monotonic_ns
from uuid import uuid4

from .config import ServiceConfig
from .lifecycle import ServiceLifecycle
from .status import (
    READ_SECONDS,
    _fingerprint,
    _private_directory,
    private_listener,
    status_path,
)


def _path(service):
    path = status_path(service)
    return path.with_suffix(".op") if path is not None else None


def _snapshot(lifecycle, current_poll):
    poll = current_poll()
    decision = None
    reason = ""
    expires_ns = None
    if poll is not None:
        report, expires_ns = poll
        decision = report["decision"]
        reason = " ".join(report["decision_reasons"])
    error = lifecycle.lifecycle_error or lifecycle.startup_error or lifecycle.stop_error
    lifecycle_reason = error or lifecycle.lifecycle_reason
    return {
        "id": lifecycle.config.id,
        "state": lifecycle.state,
        "reason": " ".join(filter(None, (lifecycle_reason, reason))),
        "lifecycle_reason": lifecycle_reason,
        "decision_reason": reason or None,
        "remaining_min_awake_seconds": (
            0
            if lifecycle.state == "asleep"
            else lifecycle.remaining_min_awake_seconds()
        ),
        "min_awake_seconds": lifecycle.config.min_awake_seconds,
        "can_wake": lifecycle.can_wake,
        "daemon_instance": lifecycle.daemon_instance,
        "observed_ns": monotonic_ns(),
        "freshness": "live",
        "decision": decision,
        "decision_expires_ns": expires_ns,
    }


@asynccontextmanager
async def serve_operator(lifecycle: ServiceLifecycle, current_poll):
    service = lifecycle.config
    path = _path(service)
    if path is None:
        yield
        return
    config = _fingerprint(service)
    clients = set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        clients.add(task)
        admission = lifecycle.wake_admission
        try:
            async with asyncio.timeout(READ_SECONDS):
                request = json.loads(await reader.readline())
                if not isinstance(request, dict):
                    return
                response = {"nonce": request.get("nonce"), "config": config}
                if request.get("id") != service.id or request.get("config") != config:
                    response["error"] = "Service configuration mismatch."
                elif request.get("op") == "snapshot":
                    response["row"] = _snapshot(lifecycle, current_poll)
                elif request.get("op") == "cancel":
                    if lifecycle.cancel_wait():
                        response["ok"] = True
                    else:
                        response["error"] = "No pending capacity wait."
                elif request.get("op") == "wake":
                    seconds = request.get("seconds")
                    if type(seconds) is not int or seconds < 0:
                        response["error"] = (
                            "Enter a nonnegative whole number of seconds."
                        )
                    elif lifecycle.state == "starting":
                        response["ok"] = True
                    elif admission is None or admission != lifecycle.wake_admission:
                        response["error"] = (
                            f"Cannot wake service while {lifecycle.state}."
                        )
                    else:
                        response["ok"] = lifecycle.begin_wake(seconds)
                else:
                    response["error"] = "Unknown operator action."
                writer.write(json.dumps(response).encode() + b"\n")
                await writer.drain()
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            writer.close()
            clients.discard(task)

    async with private_listener(path, handle, service.id):
        try:
            yield
        finally:
            for task in clients:
                task.cancel()
            await asyncio.gather(*clients, return_exceptions=True)


async def _request(service, op, **fields):
    path = _path(service)
    if path is None or not _private_directory(path.parent):
        raise OSError("daemon unreachable")
    config = _fingerprint(service)
    nonce = uuid4().hex
    request = dict(op=op, id=service.id, config=config, nonce=nonce, **fields)
    message = json.dumps(request).encode() + b"\n"
    try:
        async with asyncio.timeout(READ_SECONDS):
            reader, writer = await asyncio.open_unix_connection(path)
            try:
                writer.write(message)
                await writer.drain()
                response = json.loads(await reader.readline())
            finally:
                writer.close()
    except (ValueError, RecursionError, OSError) as exc:
        raise OSError("daemon unreachable") from exc
    if not isinstance(response, dict) or response.get("nonce") != nonce:
        raise OSError("Invalid or stale operator response.")
    if response.get("config") != config:
        raise ValueError("Service configuration mismatch.")
    if "error" in response:
        raise ValueError(response["error"])
    return response


async def operator_snapshot(services: tuple[ServiceConfig, ...]) -> list[dict]:
    async def read(service):
        try:
            row = (await _request(service, "snapshot")).get("row")
            if (
                not isinstance(row, dict)
                or row.get("id") != service.id
                or row.get("min_awake_seconds") != service.min_awake_seconds
                or row.get("state")
                not in (
                    "checking",
                    "asleep",
                    "starting",
                    "ready",
                    "failed",
                    "stopping",
                    "unavailable",
                )
                or type(row.get("can_wake")) is not bool
                or not isinstance(row.get("reason"), str)
                or not isinstance(row.get("daemon_instance"), str)
                or type(row.get("observed_ns")) is not int
                or (
                    row["remaining_min_awake_seconds"] is not None
                    and type(row["remaining_min_awake_seconds"]) is not int
                )
            ):
                raise OSError("Invalid snapshot.")
            expires = row["decision_expires_ns"]
            if expires is not None and monotonic_ns() >= expires:
                row.update(
                    decision=None,
                    reason=row["lifecycle_reason"],
                    decision_reason=None,
                    decision_expires_ns=None,
                )
            return row
        except (OSError, ValueError, TypeError, KeyError):
            return {
                "id": service.id,
                "state": "unreachable",
                "reason": "daemon unreachable",
                "remaining_min_awake_seconds": None,
                "min_awake_seconds": service.min_awake_seconds,
                "can_wake": False,
                "daemon_instance": None,
                "observed_ns": None,
                "freshness": "unknown",
                "decision": None,
                "decision_expires_ns": None,
                "lifecycle_reason": None,
                "decision_reason": None,
            }

    return list(await asyncio.gather(*(read(service) for service in services)))


async def operator_wake(service: ServiceConfig, seconds: int) -> None:
    if type(seconds) is not int or seconds < 0:
        raise ValueError("Enter a nonnegative whole number of seconds.")
    if (await _request(service, "wake", seconds=seconds)).get("ok") is not True:
        raise OSError("Wake acknowledgement unavailable.")


async def operator_cancel(service: ServiceConfig) -> None:
    if (await _request(service, "cancel")).get("ok") is not True:
        raise OSError("Cancellation acknowledgement unavailable.")
