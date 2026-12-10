"""Obtain a fresh idle observation from one configured probe."""

import asyncio
import json
import sys
from typing import Literal

import httpx

from .commands import CommandError, run_command
from .config import Command, HttpProbe, IdlePolicy


class ProbeError(Exception):
    def __init__(self, kind: Literal["failed", "timeout", "malformed"], message: str):
        super().__init__(message)
        self.kind = kind


async def observe_idle(policy: IdlePolicy) -> int:
    try:
        async with asyncio.timeout(min(policy.timeout_seconds, sys.float_info.max)):
            if isinstance(policy.probe, Command):
                output = await run_command(policy.probe, capture=True)
            else:
                output = await _request(policy.probe)
    except CommandError as exc:
        raise ProbeError("failed", str(exc)) from exc
    except TimeoutError as exc:
        raise ProbeError(
            "timeout", f"exceeded configured timeout ({policy.timeout_seconds}s)"
        ) from exc
    return _parse_idle(output)


async def _request(probe: HttpProbe) -> bytes:
    try:
        async with (
            httpx.AsyncClient(timeout=None, trust_env=False) as client,
            client.stream("GET", probe.url) as response,
        ):
            if not response.is_success:
                raise ProbeError("failed", f"HTTP status {response.status_code}")
            return await response.aread()
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError, OverflowError) as exc:
        raise ProbeError(
            "failed", f"HTTP request failed ({type(exc).__name__})"
        ) from exc


def _reject_json_constant(value: str):
    raise ValueError(f"invalid JSON constant {value}")


def _parse_idle(output: bytes) -> int:
    try:
        document = json.loads(output, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError) as exc:
        raise ProbeError(
            "malformed", "expected JSON with an idle_seconds field"
        ) from exc

    value = document.get("idle_seconds") if isinstance(document, dict) else None
    if type(value) is not int or value < 0:
        raise ProbeError("malformed", "idle_seconds must be a nonnegative integer")
    return value
