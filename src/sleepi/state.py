"""Durable records for a single daemon writer and a persistent state directory."""

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from .boot import BootSource
from .boot import read_boot_id as _read_boot_id

StableState = Literal["ready", "asleep"]
Transition = Literal["starting", "stopping"]
_SCHEMA_VERSION = 1


def read_boot_id(source: BootSource | None = None) -> UUID:
    """Return the current boot UUID. See sleepi.boot.read_boot_id."""
    return _read_boot_id(source)


def _nonnegative_integer(value: object) -> bool:
    return type(value) is int and value >= 0


@dataclass(frozen=True)
class WakeHold:
    seconds: int
    ready_ns: int

    def __post_init__(self) -> None:
        if not _nonnegative_integer(self.seconds) or not _nonnegative_integer(
            self.ready_ns
        ):
            raise ValueError("wake hold requires nonnegative integer timing")

    @property
    def deadline_ns(self) -> int:
        return self.ready_ns + self.seconds * 1_000_000_000


@dataclass(frozen=True)
class SavedState:
    boot_id: UUID
    stable: StableState | None
    transition: Transition | None = None
    wake_hold: WakeHold | None = None
    pending_wake_seconds: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.boot_id, UUID):
            raise TypeError("boot ID must be a UUID")
        if self.stable not in ("ready", "asleep", None):
            raise ValueError("invalid stable state")
        if self.transition not in ("starting", "stopping", None):
            raise ValueError("invalid transition")
        if self.stable is None and self.transition is None:
            raise ValueError("record needs a confirmed state or a transition")
        if self.wake_hold is not None and (
            not isinstance(self.wake_hold, WakeHold)
            or self.stable != "ready"
            or self.transition == "starting"
        ):
            raise ValueError("wake hold requires a confirmed ready session")
        if self.pending_wake_seconds is not None and (
            self.transition != "starting"
            or not _nonnegative_integer(self.pending_wake_seconds)
        ):
            raise ValueError("pending wake duration requires a starting transition")


@dataclass(frozen=True)
class StateReadError:
    kind: Literal["missing", "unreadable", "invalid"]
    detail: str


class StateStore:
    """One replaceable record per service in an existing persistent directory.

    The daemon owns the directory and serializes each service's publications.
    A transition record must be durable before its action starts. Publish a
    stable record after confirmation. An interrupted transition is recovered
    through observation, including when it had no previously confirmed state.
    """

    def __init__(self, directory: Path):
        self.directory = directory

    @classmethod
    @contextmanager
    def open(cls, directory: Path):
        """Create the state directory and hold exclusive ownership while serving."""
        try:
            import fcntl
        except ImportError as exc:
            raise OSError(
                "durable daemon state requires POSIX filesystem support"
            ) from exc

        directory.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise OSError(f"state directory already in use: {directory}") from exc
            parent = os.open(directory.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
            yield cls(directory)
        finally:
            os.close(fd)

    def path_for(self, service_id: str) -> Path:
        digest = hashlib.sha256(service_id.encode("utf-8", "surrogatepass")).hexdigest()
        return self.directory / f"{digest}.json"

    def load(self, service_id: str) -> SavedState | StateReadError:
        path = self.path_for(service_id)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    return StateReadError("unreadable", f"not a regular file: {path}")
                raw = stream.read()
        except FileNotFoundError as exc:
            return StateReadError("missing", str(exc))
        except OSError as exc:
            return StateReadError("unreadable", str(exc))

        try:
            return _decode(raw, service_id)
        except (ValueError, TypeError, RecursionError) as exc:
            return StateReadError("invalid", str(exc))

    def save(self, service_id: str, state: SavedState) -> None:
        """Publish a complete record and sync its directory entry on Linux."""
        payload = {
            **asdict(state),
            "version": _SCHEMA_VERSION,
            "service_id": service_id,
            "boot_id": str(state.boot_id),
        }
        encoded = (json.dumps(payload) + "\n").encode("ascii")

        target = self.path_for(service_id)
        directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        temporary = None
        try:
            with NamedTemporaryFile(
                dir=self.directory, prefix=".state-", delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            temporary = None
            os.fsync(directory_fd)
        finally:
            try:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            finally:
                os.close(directory_fd)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for field, value in pairs:
        if field in result:
            raise ValueError(f"duplicate state field {field!r}")
        result[field] = value
    return result


def _decode(raw: bytes, service_id: str) -> SavedState:
    record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(record, dict) or record.keys() != {
        "version",
        "service_id",
        "boot_id",
        "stable",
        "transition",
        "wake_hold",
        "pending_wake_seconds",
    }:
        raise ValueError("invalid state record fields")
    if type(record["version"]) is not int or record["version"] != _SCHEMA_VERSION:
        raise ValueError("unsupported state schema version")
    if record["service_id"] != service_id:
        raise ValueError("state record belongs to a different service")
    if not isinstance(record["boot_id"], str):
        raise TypeError("boot ID field must be a string")

    hold = record["wake_hold"]
    if hold is not None:
        if not isinstance(hold, dict) or hold.keys() != {"seconds", "ready_ns"}:
            raise ValueError("invalid wake hold fields")
        hold = WakeHold(**hold)
    return SavedState(
        UUID(record["boot_id"]),
        record["stable"],
        record["transition"],
        hold,
        record["pending_wake_seconds"],
    )
