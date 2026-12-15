"""Opt-in local publication of the Sleepi mesh aggregate.

Default configuration adds no listeners. When share is enabled, the daemon
exposes a private Unix socket that serves only the passive aggregate. There is
no wake, cancel or sleep path on that surface. NDU meshd performs network
publication; Sleepi does not announce peers or bind mesh TCP ports.
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic_ns
from typing import Awaitable, Callable

from .mesh_summary import (
    MAX_FRAME_BYTES,
    MeshSummaryError,
    encode_frame,
    export_document,
    freshness,
    redact_provider,
)
from .status import READ_SECONDS, _private_directory, private_listener

MeshSnapshot = Callable[[], Awaitable[list[dict]]]


def mesh_share_enabled(document: dict | None) -> bool:
    """Return True only for an explicit mesh.share=true. Missing is off."""
    if not isinstance(document, dict):
        return False
    mesh = document.get("mesh")
    if mesh is None:
        return False
    if not isinstance(mesh, dict):
        return False
    return mesh.get("share") is True


def mesh_summary_path() -> Path | None:
    if os.name != "posix":
        return None
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    if not base.is_absolute():
        return None
    return base / f"sleepi-{os.getuid()}" / "mesh-summary.sock"


def reject_control(request: dict) -> str | None:
    """Return an error when a mesh client attempts remote control."""
    op = request.get("op")
    if op in {"wake", "cancel", "sleep", "stop", "start"}:
        return f"mesh publication rejects {op}"
    if any(key in request for key in ("wake", "cancel", "sleep", "action")):
        return "mesh publication rejects control fields"
    return None


@asynccontextmanager
async def serve_mesh_summary(snapshot: MeshSnapshot, *, enabled: bool):
    """Publish the aggregate on a private Unix socket only when opted in."""
    if not enabled:
        yield None
        return
    path = mesh_summary_path()
    if path is None:
        yield None
        return

    async def handle(reader, writer):
        try:
            async with asyncio.timeout(READ_SECONDS):
                raw = await reader.readline()
                if not raw:
                    return
                request = json.loads(raw)
                if not isinstance(request, dict):
                    return
                response: dict = {"ok": False}
                control = reject_control(request)
                if control is not None:
                    response["error"] = control
                elif request.get("op") not in {None, "summary", "snapshot"}:
                    response["error"] = "Unknown mesh publication action."
                else:
                    rows = await snapshot()
                    document = export_document(rows, now_ns=monotonic_ns())
                    encode_frame(document)
                    response = {"ok": True, "document": document}
                payload = json.dumps(response).encode("utf-8") + b"\n"
                if len(payload) > MAX_FRAME_BYTES:
                    raise MeshSummaryError(
                        f"mesh response exceeds {MAX_FRAME_BYTES} byte ceiling"
                    )
                writer.write(payload)
                await writer.drain()
        except (OSError, ValueError, RecursionError, TimeoutError, MeshSummaryError):
            pass
        finally:
            writer.close()

    async with private_listener(path, handle, "mesh-summary"):
        yield path


async def read_mesh_summary(path: Path | None = None) -> dict | None:
    """Read one published document, or None when absent/unreachable."""
    target = path if path is not None else mesh_summary_path()
    if target is None or not target.exists():
        return None
    if not _private_directory(target.parent):
        return None
    try:
        async with asyncio.timeout(READ_SECONDS):
            reader, writer = await asyncio.open_unix_connection(target)
            try:
                writer.write(b'{"op":"summary"}\n')
                await writer.drain()
                response = json.loads(await reader.readline())
            finally:
                writer.close()
    except (OSError, ValueError, RecursionError, TimeoutError):
        return None
    if not isinstance(response, dict) or response.get("ok") is not True:
        return None
    document = response.get("document")
    return document if isinstance(document, dict) else None


def apply_peer_frame(document: dict | None, peer: dict | None) -> dict | None:
    """Synthetic peer ingress for tests. Malformed/failed peers change nothing.

    Sleepi's publication surface is read-only. Injected peer frames never mutate
    lifecycle state; callers use this helper only to classify whether a peer
    frame could be mistaken for a control path.
    """
    if peer is None or not isinstance(peer, dict):
        return document
    if reject_control(peer) is not None:
        return document
    if peer.get("status") in {
        "failed",
        "stalled",
        "malformed",
        "replaying",
        "disconnected",
        "reconnecting",
    }:
        return document
    provider = peer.get("providers", {}).get("sleepi") if isinstance(
        peer.get("providers"), dict
    ) else None
    if provider is None:
        return document
    try:
        redact_provider(provider)
    except MeshSummaryError:
        return document
    if freshness(provider) != "live":
        return document
    # A well-formed foreign summary is observational only; Sleepi does not adopt it.
    return document
