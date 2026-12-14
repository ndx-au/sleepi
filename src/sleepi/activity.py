"""Turn a complete, recent application snapshot into a command probe."""

import argparse
import json
import time
from pathlib import Path

from .activity_json import read_activity_json

CHECKS = (
    "routes_covered",
    "schedules_covered",
    "workers_covered",
    "transfers_covered",
    "clients_compatible",
    "stop_guarded",
)


def assess(record):
    if not isinstance(record, dict):
        raise TypeError("expected an assessment object")
    blockers = [key for key in CHECKS if record.get(key) is not True]
    if blockers:
        raise ValueError("automatic sleep blocked by " + ", ".join(blockers))


def observation(record, max_age):
    if not isinstance(record, dict):
        raise TypeError("expected an activity object")
    for key in ("observed_at", "queued", "workers", "transfers", "idle_seconds"):
        value = record.get(key)
        if type(value) is not int or value < 0:
            raise ValueError(f"missing or invalid {key}")
    if not 0 <= time.time() - record["observed_at"] <= max_age:
        raise ValueError("expired or future activity snapshot")
    if record["queued"] or record["workers"] or record["transfers"]:
        return 0
    return record["idle_seconds"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--assess", action="store_true")
    mode.add_argument("--max-age", type=int, metavar="SECONDS")
    args = parser.parse_args()
    try:
        record = read_activity_json(args.file.read_bytes())
        if args.assess:
            assess(record)
            print("All setup checks attested.")
        else:
            print(json.dumps({"idle_seconds": observation(record, args.max_age)}))
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        parser.exit(1, f"activity unavailable: {exc}\n")


if __name__ == "__main__":
    main()
