"""Line-oriented operator console for an SSH terminal."""

import asyncio
import select
import sys

from .config import ServiceConfig


def _text(value):
    return "".join(char if char.isprintable() else "?" for char in str(value))


def _screen(rows, selected):
    lines = ["", "Sleepi services"]
    for index, row in enumerate(rows, 1):
        marker = ">" if row["id"] == selected else " "
        state = "daemon unreachable" if row["state"] == "unreachable" else row["state"]
        remaining = row["remaining_min_awake_seconds"]
        hold = "unknown" if remaining is None else f"{remaining} s"
        lines.append(f"{marker} {index}. {_text(row['id'])} | {_text(state)} | hold: {hold}")
        details = [row.get("decision") or "decision unknown", row.get("freshness"), row["reason"]]
        lines.append("     " + " | ".join(_text(item) for item in details if item))
    row = next(row for row in rows if row["id"] == selected)
    wake = "w wake" if row["can_wake"] and row["state"] != "unreachable" else "wake unavailable"
    lines.append(f"Service number to select | r refresh | {wake} | q quit")
    return "\n".join(lines)


def run_tui(services: tuple[ServiceConfig, ...]) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("sleepi tui requires a terminal (use ssh -t).", file=sys.stderr)
        return 1

    from .operator import operator_snapshot, operator_wake

    by_id = {service.id: service for service in services}
    selected = services[0].id
    previous = None
    pending_default = None
    try:
        with asyncio.Runner() as runner:
            while True:
                rows = runner.run(operator_snapshot(services))
                row = next(row for row in rows if row["id"] == selected)
                available = row["can_wake"] and row["state"] != "unreachable"
                if pending_default is not None and not available:
                    print("\nWake unavailable. Confirmation cancelled.")
                    pending_default = None
                    previous = None
                if pending_default is None:
                    screen = _screen(rows, selected)
                    if screen != previous:
                        print(screen, flush=True)
                        previous = screen
                if not select.select([sys.stdin], [], [], 2)[0]:
                    continue
                command = input().strip().lower()
                previous = None
                if pending_default is not None:
                    default = pending_default
                    pending_default = None
                    if command == "c":
                        continue
                    if command and not (command.isascii() and command.isdecimal()):
                        print("Enter a nonnegative whole number of seconds.")
                        continue
                    try:
                        seconds = int(command) if command else default
                        runner.run(operator_wake(by_id[selected], seconds))
                    except ValueError as exc:
                        print(f"Wake rejected: {_text(exc)}")
                    except OSError:
                        print("Wake unavailable: daemon unreachable.")
                    else:
                        print(f"Wake requested for {_text(selected)}.")
                    continue
                if command == "q":
                    return 0
                if command in ("", "r"):
                    continue
                if command.isascii() and command.isdecimal():
                    index = int(command) if len(command) <= len(str(len(rows))) else 0
                    if 1 <= index <= len(rows):
                        selected = rows[index - 1]["id"]
                    else:
                        print("Choose a listed service number.")
                    continue
                if command != "w":
                    print("Choose a listed command.")
                    continue
                if not available:
                    print("Wake unavailable for the selected service.")
                    continue
                pending_default = row["min_awake_seconds"]
                print(f"Wake {_text(selected)} for seconds [{pending_default}] "
                      "(Enter confirms, c cancels): ", end="", flush=True)
    except (KeyboardInterrupt, EOFError):
        return 0
