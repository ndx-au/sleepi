"""Load and validate service settings shared by check mode and the daemon."""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from .admission import Admission


class ConfigError(ValueError):
    """A configuration could not be read or did not match the service schema."""


@dataclass(frozen=True)
class Command:
    argv: tuple[str, ...]


@dataclass(frozen=True)
class HttpProbe:
    url: str


@dataclass(frozen=True)
class IdlePolicy:
    probe: Command | HttpProbe
    after_seconds: int
    poll_seconds: int
    timeout_seconds: int
    veto_inflight_requests: bool


@dataclass(frozen=True)
class Readiness:
    probe: Command | HttpProbe
    deadline_seconds: int
    absent_probe: Command | None = None


@dataclass(frozen=True)
class ServiceConfig:
    id: str
    listen: str
    upstream: str
    idle: IdlePolicy
    min_awake_seconds: int
    start: Command
    stop: Command
    ready: Readiness
    on_boot: Literal["awake", "restore", "asleep"]
    admission: Admission | None = None


def load_config(path: Path) -> tuple[ServiceConfig, ...]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        root = _object(document, "config", {"services", "mesh"})
        _validate_mesh(root.get("mesh"))
        entries = root.get("services")
        if not isinstance(entries, list) or not entries:
            raise ConfigError("services must be a nonempty array")

        services = []
        ids = set()
        for index, entry in enumerate(entries):
            service = _service(entry, f"services[{index}]")
            if service.id in ids:
                raise ConfigError(f"duplicate service id {service.id!r}")
            ids.add(service.id)
            services.append(service)
        return tuple(services)
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigError(f"{str(path)!r}: {exc}") from exc


def load_mesh_share(path: Path) -> bool:
    """Return True only when config explicitly sets mesh.share to true."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    if not isinstance(document, dict):
        return False
    mesh = document.get("mesh")
    if mesh is None:
        return False
    try:
        _validate_mesh(mesh)
    except ConfigError:
        return False
    return isinstance(mesh, dict) and mesh.get("share") is True


def _validate_mesh(mesh) -> None:
    if mesh is None:
        return
    settings = _object(mesh, "mesh", {"share"})
    share = settings.get("share", False)
    if type(share) is not bool:
        raise ConfigError("mesh.share must be a boolean")


def _object(value, label, fields):
    if not isinstance(value, dict):
        raise ConfigError(f"{label} must be an object")
    unknown = value.keys() - fields
    if unknown:
        raise ConfigError(f"{label} has unknown fields: {', '.join(sorted(unknown))}")
    return value


def _seconds(value, label, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ConfigError(f"{label} must be an integer of at least {minimum} seconds")
    return value


def _url(value, label):
    if (
        isinstance(value, str)
        and value
        and not any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value
        )
    ):
        try:
            url = urlsplit(value)
            if (
                url.scheme in {"http", "https"}
                and url.hostname
                and (url.port is None or url.port > 0)
                and "#" not in value
            ):
                return value
        except ValueError:
            pass
    raise ConfigError(
        f"{label} must be an absolute HTTP or HTTPS URL without a fragment"
    )


def _listen(value, label):
    if isinstance(value, str):
        match = re.fullmatch(r"(\[[^\s\[\]]+\]|[^\s:/?#@\[\]]+):([0-9]{1,5})", value)
        if (
            match
            and 1 <= int(match[2]) <= 65535
            and not any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            try:
                # urlsplit validates bracketed IPv6 addresses.
                if urlsplit(f"//{value}").hostname:
                    return value
            except ValueError:
                pass
    raise ConfigError(f"{label} must be host:port (use [host]:port for IPv6)")


def _argv(value, label):
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(arg, str) and "\x00" not in arg for arg in value)
        or not value[0]
    ):
        raise ConfigError(
            f"{label} must be an array of strings with an executable first"
        )
    return Command(tuple(value))


def _action(value, label):
    action = _object(value, label, {"argv"})
    return _argv(action.get("argv"), f"{label}.argv")


def _probe(value, label):
    probe = _object(value, label, {"type", "argv", "url"})
    if probe.get("type") == "command":
        _object(probe, label, {"type", "argv"})
        return _argv(probe.get("argv"), f"{label}.argv")
    if probe.get("type") == "http":
        _object(probe, label, {"type", "url"})
        return HttpProbe(_url(probe.get("url"), f"{label}.url"))
    raise ConfigError(f"{label}.type must be 'command' or 'http'")


def _admission(value, label, ready):
    settings = _object(
        value,
        label,
        {"socket", "memory_bytes", "wait_seconds", "destination", "expected_bytes"},
    )
    path = settings.get("socket")
    if not isinstance(path, str) or not Path(path).is_absolute() or "\0" in path:
        raise ConfigError(f"{label}.socket must be an absolute Unix socket path")
    memory = settings.get("memory_bytes")
    if type(memory) is not int or not 1 <= memory < 2**63:
        raise ConfigError(f"{label}.memory_bytes must be a positive 63-bit integer")
    wait = _seconds(
        settings.get("wait_seconds", 30), f"{label}.wait_seconds", minimum=1
    )
    destination = settings.get("destination")
    if (
        not isinstance(destination, str)
        or not Path(destination).is_absolute()
        or ".." in Path(destination).parts
        or "\0" in destination
        or len(os.fsencode(destination)) > 4096
    ):
        raise ConfigError(f"{label}.destination must be an absolute startup directory")
    expected = settings.get("expected_bytes")
    if type(expected) is not int or not 1 <= expected < 2**63:
        raise ConfigError(f"{label}.expected_bytes must be a positive 63-bit integer")
    if wait > 3600:
        raise ConfigError(f"{label}.wait_seconds cannot exceed 3600")
    if "absent_probe" not in ready:
        raise ConfigError(f"{label} requires ready.absent_probe")
    deadline = _seconds(
        ready.get("deadline_seconds"), "ready.deadline_seconds", minimum=1
    )
    if deadline > 55:
        raise ConfigError(f"{label} requires ready.deadline_seconds at most 55")
    return Admission(path, memory, wait, destination, expected)


def _service(value, label):
    service = _object(
        value,
        label,
        {
            "id",
            "listen",
            "upstream",
            "idle",
            "wake",
            "start",
            "stop",
            "ready",
            "on_boot",
            "admission",
        },
    )
    service_id = service.get("id")
    if not isinstance(service_id, str) or not service_id.strip():
        raise ConfigError(f"{label}.id must be a nonempty string")
    label = f"service {service_id!r}"

    idle_label = f"{label}.idle"
    idle = _object(
        service.get("idle"),
        idle_label,
        {
            "probe",
            "after_seconds",
            "poll_seconds",
            "timeout_seconds",
            "veto_inflight_requests",
        },
    )
    threshold = _seconds(idle.get("after_seconds", 1800), f"{idle_label}.after_seconds")
    veto = idle.get("veto_inflight_requests", True)
    if type(veto) is not bool:
        raise ConfigError(f"{idle_label}.veto_inflight_requests must be a boolean")

    wake = _object(service.get("wake", {}), f"{label}.wake", {"min_awake_seconds"})
    ready_label = f"{label}.ready"
    ready = _object(
        service.get("ready"), ready_label, {"probe", "deadline_seconds", "absent_probe"}
    )
    on_boot = service.get("on_boot")
    if on_boot not in ("awake", "restore", "asleep"):
        raise ConfigError(f"{label}.on_boot must be 'awake', 'restore' or 'asleep'")

    return ServiceConfig(
        id=service_id,
        listen=_listen(service.get("listen"), f"{label}.listen"),
        upstream=_url(service.get("upstream"), f"{label}.upstream"),
        idle=IdlePolicy(
            probe=_probe(idle.get("probe"), f"{idle_label}.probe"),
            after_seconds=threshold,
            poll_seconds=_seconds(
                idle.get("poll_seconds", 60), f"{idle_label}.poll_seconds", minimum=1
            ),
            timeout_seconds=_seconds(
                idle.get("timeout_seconds", 5),
                f"{idle_label}.timeout_seconds",
                minimum=1,
            ),
            veto_inflight_requests=veto,
        ),
        min_awake_seconds=_seconds(
            wake.get("min_awake_seconds", threshold), f"{label}.wake.min_awake_seconds"
        ),
        start=_action(service.get("start"), f"{label}.start"),
        stop=_action(service.get("stop"), f"{label}.stop"),
        ready=Readiness(
            probe=_probe(ready.get("probe"), f"{ready_label}.probe"),
            deadline_seconds=_seconds(
                ready.get("deadline_seconds"),
                f"{ready_label}.deadline_seconds",
                minimum=1,
            ),
            absent_probe=(
                _action(ready["absent_probe"], f"{ready_label}.absent_probe")
                if "absent_probe" in ready
                else None
            ),
        ),
        on_boot=on_boot,
        admission=(
            _admission(service["admission"], f"{label}.admission", ready)
            if "admission" in service
            else None
        ),
    )
