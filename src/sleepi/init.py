"""First-run layout: generate a validated loopback example without starting it."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from pathlib import Path

from .config import ConfigError, load_config

WIKI_URL = "https://github.com/ndx-au/sleepi/wiki"
_TEMPLATE_FILES = (
    ("AGENTS.md", Path("AGENTS.md"), 0o644),
    ("COMPOSE.md", Path("COMPOSE.md"), 0o644),
    ("svc/test/AGENTS.md", Path("svc/test/AGENTS.md"), 0o644),
    ("svc/test/start.sh", Path("svc/test/start.sh"), 0o700),
    ("svc/test/stop.sh", Path("svc/test/stop.sh"), 0o700),
    ("svc/test/idle.sh", Path("svc/test/idle.sh"), 0o700),
    ("svc/test/absent.sh", Path("svc/test/absent.sh"), 0o700),
    ("svc/test/server.py", Path("svc/test/server.py"), 0o600),
)


def default_home() -> Path:
    return Path.home().expanduser().resolve()


def user_root(home: Path | None = None) -> Path:
    base = home if home is not None else default_home()
    return (base / ".sleepi").resolve()


def default_config_path(home: Path | None = None) -> Path:
    return user_root(home) / "config.json"


def kit_root() -> Path:
    """Locate the bundled user-kit templates without requiring a sibling NDU tree."""
    override = os.environ.get("SLEEPI_USER_KIT")
    if override:
        path = Path(override).expanduser().resolve()
        if (path / "AGENTS.md").is_file():
            return path
        raise FileNotFoundError(f"SLEEPI_USER_KIT is missing AGENTS.md: {path}")

    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "share" / "user-kit",
        Path(sys.prefix) / "share" / "sleepi" / "user-kit",
        here.parent / "user_kit",
    ]
    for path in candidates:
        if (path / "AGENTS.md").is_file():
            return path.resolve()
    raise FileNotFoundError(
        "sleepi user-kit templates are missing; reinstall Sleepi or set SLEEPI_USER_KIT"
    )


def launcher_path() -> Path:
    override = os.environ.get("SLEEPI_LAUNCHER")
    if override:
        return Path(override).expanduser().resolve()
    argv0 = Path(sys.argv[0]).expanduser()
    if argv0.is_file():
        return argv0.resolve()
    found = shutil.which("sleepi")
    if found:
        return Path(found).resolve()
    return Path(sys.executable).with_name("sleepi")


def python_path() -> Path:
    override = os.environ.get("SLEEPI_PYTHON")
    if override:
        return Path(override).expanduser().resolve()
    return Path(sys.executable).resolve()


def substitutions(home: Path | None = None) -> dict[str, str]:
    root = user_root(home)
    launcher = launcher_path()
    python = python_path()
    local_bin = launcher.parent
    venv = python.parent.parent if python.parent.name == "bin" else python.parent
    return {
        "SLEEPI_LAUNCHER": str(launcher),
        "SLEEPI_HOME": str(root),
        "SLEEPI_VENV": str(venv),
        "SLEEPI_PYTHON": str(python),
        "LOCAL_BIN": str(local_bin),
    }


def render_template(text: str, mapping: dict[str, str]) -> str:
    for key, value in mapping.items():
        text = text.replace(f"__{key}__", value)
    return text


def example_config(root: Path) -> dict:
    svc = root / "svc" / "test"
    return {
        "services": [
            {
                "id": "test",
                "listen": "127.0.0.1:18766",
                "upstream": "http://127.0.0.1:18767",
                "idle": {
                    "probe": {"type": "command", "argv": [str(svc / "idle.sh")]},
                    "after_seconds": 3,
                    "poll_seconds": 1,
                    "timeout_seconds": 5,
                    "veto_inflight_requests": True,
                },
                "wake": {"min_awake_seconds": 3},
                "start": {"argv": [str(svc / "start.sh")]},
                "stop": {"argv": [str(svc / "stop.sh")]},
                "ready": {
                    "probe": {
                        "type": "http",
                        "url": "http://127.0.0.1:18767/health",
                    },
                    "absent_probe": {"argv": [str(svc / "absent.sh")]},
                    "deadline_seconds": 15,
                },
                "on_boot": "asleep",
            }
        ]
    }


def atomic_write_bytes(path: Path, data: bytes, mode: int) -> None:
    """Replace ``path`` atomically so concurrent readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = path.parent
    temporary = None
    try:
        fd, temporary_name = _temp_file(directory)
        temporary = Path(temporary_name)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        fail_after = os.environ.get("SLEEPI_INIT_FAIL_AFTER")
        if fail_after and fail_after == str(path):
            raise RuntimeError(f"injected init failure before publishing {path}")
        os.replace(temporary, path)
        temporary = None
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _temp_file(directory: Path) -> tuple[int, str]:
    import tempfile

    return tempfile.mkstemp(prefix=".sleepi-init-", dir=directory)


def atomic_write_text(path: Path, text: str, mode: int) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode)


def print_guide(home: Path | None = None, *, ready: bool | None = None) -> int:
    config = default_config_path(home)
    state = classify_config(config) if ready is None else ("ready" if ready else "missing")
    print(f"Default configuration path: {config}")
    print(f"Wiki: {WIKI_URL}")
    if state == "ready":
        print("Configuration is ready. Do not re-run init.")
        print(f"Next command: sleepi")
        print(f"Read-only check: sleepi --check")
    elif state == "missing":
        print("Configuration is missing.")
        print(f"Next command: sleepi init")
    elif state == "malformed":
        print("Configuration is present but malformed.")
        print(f"Inspect or repair: {config}")
        print(f"Guide: sleepi init --guide")
    else:
        print("Configuration is present but unreadable.")
        print(f"Fix permissions on: {config}")
        print(f"Guide: sleepi init --guide")
    return 0


def classify_config(path: Path) -> str:
    """Return missing, unreadable, malformed, or ready for the selected path."""
    try:
        present = path.is_file()
    except OSError:
        return "unreadable"
    if not present:
        return "missing"
    try:
        load_config(path)
    except ConfigError as exc:
        cause = exc.__cause__
        if isinstance(cause, OSError):
            return "unreadable"
        message = str(exc).lower()
        if "permission denied" in message or "not permitted" in message:
            return "unreadable"
        return "malformed"
    except OSError:
        return "unreadable"
    return "ready"


def run_init(*, home: Path | None = None, guide: bool = False) -> int:
    if guide:
        return print_guide(home)

    root = user_root(home)
    config_path = root / "config.json"
    kit = kit_root()
    mapping = substitutions(home)

    root.mkdir(mode=0o700, exist_ok=True)
    os.chmod(root, 0o700)

    planned: list[tuple[Path, str, int]] = []
    for relative, dest_rel, mode in _TEMPLATE_FILES:
        source = kit / relative
        if not source.is_file():
            print(f"sleepi: init error: missing template {source}", file=sys.stderr)
            return 1
        text = render_template(source.read_text(encoding="utf-8"), mapping)
        planned.append((root / dest_rel, text, mode))

    config_text = json.dumps(example_config(root), indent=2) + "\n"
    # Write helpers first; publish config last so a cancelled run never looks ready.
    refused: list[Path] = []
    created: list[Path] = []
    unchanged: list[Path] = []

    for path, text, mode in planned:
        action = _publish(path, text, mode)
        if action == "refused":
            refused.append(path)
        elif action == "created":
            created.append(path)
        else:
            unchanged.append(path)

    if refused:
        for path in refused:
            print(f"sleepi: refusing to overwrite edited file: {path}", file=sys.stderr)
        print(
            f"sleepi: leave the tree as-is, or run: sleepi init --guide",
            file=sys.stderr,
        )
        print(f"Wiki: {WIKI_URL}", file=sys.stderr)
        return 1

    action = _publish(config_path, config_text, 0o600)
    if action == "refused":
        print(
            f"sleepi: refusing to overwrite edited file: {config_path}",
            file=sys.stderr,
        )
        print(
            f"sleepi: leave the tree as-is, or run: sleepi init --guide",
            file=sys.stderr,
        )
        print(f"Wiki: {WIKI_URL}", file=sys.stderr)
        return 1
    if action == "created":
        created.append(config_path)
    else:
        unchanged.append(config_path)

    try:
        load_config(config_path)
    except ConfigError as exc:
        print(f"sleepi: init error: generated config is invalid: {exc}", file=sys.stderr)
        return 1

    for path in created:
        print(f"created: {path}")
    for path in unchanged:
        print(f"unchanged: {path}")
    print(f"Initialized configuration: {config_path}")
    print(f"Next command: sleepi")
    print(f"Wiki: {WIKI_URL}")
    return 0


def _publish(path: Path, text: str, mode: int) -> str:
    if path.exists():
        try:
            existing = path.read_text(encoding="utf-8")
        except OSError:
            return "refused"
        if existing == text:
            os.chmod(path, mode)
            return "unchanged"
        return "refused"
    atomic_write_text(path, text, mode)
    return "created"


def usage_hint() -> str:
    return (
        "usage: sleepi [init [--guide] | --check | tui | dashboard | wake ID | "
        f"cancel ID | status | summary]\n"
        f"example: sleepi init\n"
        f"wiki: {WIKI_URL}"
    )
