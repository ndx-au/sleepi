"""Installed commands for the daemon and its clients."""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from .config import ConfigError, ServiceConfig, load_config, load_mesh_share
from .daemon import run_daemon
from .init import WIKI_URL, classify_config, run_init, usage_hint
from .mesh_summary import export_document
from .policy import ShutdownObservations, decide_shutdown
from .probe import ProbeError, observe_idle
from .status import read_status


def selected_config(path: Path | None) -> Path:
    """Resolve the file for this launch. Launch scope chooses the default."""
    chosen = path if path is not None else Path.home() / ".sleepi" / "config.json"
    return chosen.expanduser().resolve()


class _CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"sleepi: error: {message}", file=sys.stderr)
        print(usage_hint(), file=sys.stderr)
        self.exit(2)


def main() -> int:
    # First-run setup must work before a configuration exists.
    if len(sys.argv) >= 2 and sys.argv[1] == "init":
        guide = False
        for arg in sys.argv[2:]:
            if arg in ("--guide", "-g"):
                guide = True
            elif arg in ("-h", "--help"):
                print(
                    "usage: sleepi init [--guide]\n"
                    "Write a validated loopback example under ~/.sleepi, or print "
                    f"recovery guidance.\nwiki: {WIKI_URL}"
                )
                return 0
            else:
                print(f"sleepi: error: unrecognized init argument: {arg}", file=sys.stderr)
                print(usage_hint(), file=sys.stderr)
                return 2
        return run_init(guide=guide)

    parser = _CliParser(prog="sleepi")
    parser.add_argument(
        "view",
        nargs="?",
        choices=("tui", "dashboard", "wake", "cancel", "status", "summary"),
        help=(
            "open an overview, request startup, cancel a capacity wait, "
            "show status or export the mesh aggregate summary"
        ),
    )
    parser.add_argument("service", nargs="?", help="service ID for wake or cancel")
    parser.add_argument(
        "--listen",
        metavar="HOST:PORT",
        help="dashboard listening address (default: 127.0.0.1:8765)",
    )
    parser.add_argument("--check", action="store_true", help="check each service once")
    parser.add_argument(
        "--config",
        type=Path,
        help="configuration file (default: ~/.sleepi/config.json)",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        help="persistent daemon state directory (default: CONFIG.state)",
    )
    args = parser.parse_args()
    if (args.view in ("wake", "cancel")) != (args.service is not None):
        parser.error("wake and cancel require one service ID")
    if args.view and (args.check or args.state_dir):
        parser.error("operator clients cannot use --check or --state-dir")
    if args.listen is not None and args.view != "dashboard":
        parser.error("--listen requires the dashboard command")
    config_path = selected_config(args.config)
    services, error = _load_or_diagnose(config_path)
    if error is not None:
        return error
    assert services is not None

    if args.check:
        return asyncio.run(_check(services))

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        if args.view in ("wake", "cancel", "status", "summary"):
            from .operator import operator_cancel, operator_snapshot, operator_wake

            if args.view == "status":
                print(json.dumps(asyncio.run(operator_snapshot(services))))
                return 0
            if args.view == "summary":
                rows = asyncio.run(operator_snapshot(services))
                print(json.dumps(export_document(rows)))
                return 0
            service = next((s for s in services if s.id == args.service), None)
            if service is None:
                raise ValueError("Unknown service ID.")
            if args.view == "cancel":
                asyncio.run(operator_cancel(service))
            else:
                asyncio.run(operator_wake(service, service.min_awake_seconds))
            return 0
        if args.view == "tui":
            from .tui import run_tui

            return run_tui(services)
        if args.view == "dashboard":
            from .dashboard import run_dashboard

            listen = args.listen if args.listen is not None else "127.0.0.1:8765"
            asyncio.run(run_dashboard(services, listen))
            return 0
        state_dir = args.state_dir or config_path.with_name(config_path.name + ".state")
        asyncio.run(
            run_daemon(services, state_dir, mesh_share=load_mesh_share(config_path))
        )
    except (OSError, ValueError) as exc:
        print(f"sleepi: {args.view or 'daemon'} error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


def _load_or_diagnose(
    config_path: Path,
) -> tuple[tuple[ServiceConfig, ...] | None, int | None]:
    state = classify_config(config_path)
    if state == "missing":
        print(
            f"sleepi: config error: configuration file not found: {config_path}",
            file=sys.stderr,
        )
        print(
            f"sleepi: next command: sleepi init   (or: sleepi init --guide)",
            file=sys.stderr,
        )
        print(f"Wiki: {WIKI_URL}", file=sys.stderr)
        return None, 1
    if state == "unreadable":
        print(
            f"sleepi: config error: configuration file unreadable: {config_path}",
            file=sys.stderr,
        )
        print(
            f"sleepi: the file is present but cannot be read; "
            f"fix permissions or run: sleepi init --guide",
            file=sys.stderr,
        )
        print(f"Wiki: {WIKI_URL}", file=sys.stderr)
        return None, 1
    if state == "malformed":
        try:
            load_config(config_path)
        except ConfigError as exc:
            detail = str(exc)
        else:
            detail = "invalid configuration"
        print(
            f"sleepi: config error: configuration file malformed: {config_path}: {detail}",
            file=sys.stderr,
        )
        print(
            f"sleepi: the file is present but unusable; repair it or run: sleepi init --guide",
            file=sys.stderr,
        )
        print(f"Wiki: {WIKI_URL}", file=sys.stderr)
        return None, 1
    try:
        return load_config(config_path), None
    except ConfigError as exc:
        print(f"sleepi: config error: {exc}", file=sys.stderr)
        print(f"Wiki: {WIKI_URL}", file=sys.stderr)
        return None, 1


async def _check(services: tuple[ServiceConfig, ...]) -> int:
    failed = False
    for service in services:
        live = await read_status(service)
        if live is None:
            probe_error = None
            try:
                idle_seconds = await observe_idle(service.idle)
            except ProbeError as exc:
                idle_seconds = None
                probe_error = {"kind": exc.kind, "message": str(exc)}
            observations = ShutdownObservations(idle_seconds)
            decision = decide_shutdown(service.idle, observations)
        else:
            observations = live.observations
            decision = live.decision
            probe_error = live.probe_error

        if probe_error is not None:
            failed = True
            print(
                f"sleepi: service {service.id!r}: probe "
                f"{probe_error['kind']}: {probe_error['message']}",
                file=sys.stderr,
            )
        remaining = observations.remaining_min_awake_seconds
        active_veto = observations.request_veto_active
        request_veto = "unknown" if active_veto is None else active_veto
        report = {
            "id": service.id,
            "idle_seconds": observations.idle_seconds,
            "probe_error": probe_error,
            "idle_after_seconds": service.idle.after_seconds,
            "min_awake_seconds": service.min_awake_seconds,
            "remaining_min_awake_seconds": "unknown"
            if remaining is None
            else remaining,
            "veto_inflight_requests": service.idle.veto_inflight_requests,
            "request_veto_active": (
                request_veto
                if service.idle.veto_inflight_requests
                else "not_applicable"
            ),
            "decision": decision.outcome,
            "decision_reasons": decision.reasons,
            "observation_source": "live" if live is not None else "offline",
        }
        if live is not None:
            report.update(live.identity)
        print(json.dumps(report), flush=True)
    return int(failed)
