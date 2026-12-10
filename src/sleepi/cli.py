"""Installed entry point for the read-only operator check."""

import argparse
import json
import sys
from pathlib import Path

from .config import ConfigError, load_config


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

    for service in services:
        print(
            json.dumps(
                {
                    "id": service.id,
                    "idle_after_seconds": service.idle.after_seconds,
                    "min_awake_seconds": service.min_awake_seconds,
                    "veto_inflight_requests": service.idle.veto_inflight_requests,
                }
            )
        )
    return 0
