"""Obtain a fresh idle observation from one configured probe."""

import asyncio
import json
import subprocess
from typing import Literal

import httpx

from .config import Command, HttpProbe, IdlePolicy


class ProbeError(Exception):
    def __init__(self, kind: Literal["failed", "timeout", "malformed"], message: str):
        super().__init__(message)
        self.kind = kind


async def observe_idle(policy: IdlePolicy) -> int:
    probe = policy.probe
    timeout = policy.timeout_seconds
    try:
        if isinstance(probe, Command):
            output = await asyncio.to_thread(_run_command, probe, timeout)
        else:
            output = await _request(probe, timeout)
    except (subprocess.TimeoutExpired, TimeoutError) as exc:
        raise ProbeError(
            "timeout", f"exceeded configured timeout ({timeout}s)"
        ) from exc
    return _parse_idle(output)


def _run_command(command: Command, timeout: int) -> bytes:
    try:
        result = subprocess.run(
            command.argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, ValueError, OverflowError) as exc:
        raise ProbeError(
            "failed", f"could not run command ({type(exc).__name__})"
        ) from exc
    if result.returncode:
        if result.returncode < 0:
            raise ProbeError(
                "failed", f"command terminated by signal {-result.returncode}"
            )
        raise ProbeError("failed", f"command exited with status {result.returncode}")
    return result.stdout


async def _request(probe: HttpProbe, timeout: int) -> bytes:
    try:
        async with (
            asyncio.timeout(timeout),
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
