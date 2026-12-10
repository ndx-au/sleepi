"""Installed entry point for the read-only operator check."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from .config import ConfigError, ServiceConfig, load_config
from .probe import ProbeError, observe_idle


def main() -> int:
    parser = argparse.ArgumentParser(prog="sleepi")
    parser.add_argument(
        "--check", action="store_true", required=True, help="check each service once"
    )
    parser.add_argument(
        "--config", type=Path, default=Path("sleepi.json"), help="configuration file"
    )
    args = parser.parse_args()
    try:
        services = load_config(args.config)
    except ConfigError as exc:
        print(f"sleepi: config error: {exc}", file=sys.stderr)
        return 1

    return asyncio.run(_check(services))


async def _check(services: tuple[ServiceConfig, ...]) -> int:
    failed = False
    for service in services:
        probe_error = None
        try:
            idle_seconds = await observe_idle(service.idle)
        except ProbeError as exc:
            failed = True
            idle_seconds = None
            probe_error = {"kind": exc.kind, "message": str(exc)}
            print(
                f"sleepi: service {service.id!r}: probe {exc.kind}: {exc}",
                file=sys.stderr,
            )
        print(
            json.dumps(
                {
                    "id": service.id,
                    "idle_seconds": idle_seconds,
                    "probe_error": probe_error,
                    "idle_after_seconds": service.idle.after_seconds,
                    "min_awake_seconds": service.min_awake_seconds,
                    "veto_inflight_requests": service.idle.veto_inflight_requests,
                }
            )
        )
    return int(failed)
