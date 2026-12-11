"""One boot UUID for recovery. A missing source never mints a random UUID."""

import platform
import re
import subprocess
import uuid
from pathlib import Path
from typing import Protocol
from uuid import UUID

LINUX_BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
MACOS_BOOT_SYSCTL = "kern.bootsessionuuid"
FREEBSD_BOOT_SYSCTL = "kern.boottime"
FREEBSD_BOOT_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://github.com/ndx-au/sleepi/boot/freebsd-boottime",
)
_BOOTTIME = re.compile(
    r"sec\s*[=:]\s*(-?\d+)\b.*usec\s*[=:]\s*(-?\d+)\b",
    re.DOTALL,
)


class BootIdentityUnavailable(OSError):
    """The platform boot identity could not be read. No UUID was minted."""


class BootSource(Protocol):
    def read_uuid(self) -> UUID:
        """Return the current boot UUID or raise BootIdentityUnavailable."""


def source_kind_for_system(system: str) -> str:
    """Name the boot-identity source selected for a platform.

    Linux includes WSL 2. A WSL 2 distribution runs a Linux kernel, so it
    reads the same proc file inside that distribution. Calling this function
    does not observe a live macOS, FreeBSD, or WSL host.
    """
    if system == "Linux":
        return "linux-proc"
    if system == "Darwin":
        return "macos-bootsessionuuid"
    if system == "FreeBSD":
        return "freebsd-boottime"
    raise BootIdentityUnavailable(
        f"Boot identity is unavailable: unsupported system {system}"
    )


def read_boot_id(source: BootSource | None = None) -> UUID:
    """Return the current boot UUID.

    The default source is the host platform. Tests pass a source so they can
    supply, withhold, or change an identity without the Linux proc file. A
    missing source raises BootIdentityUnavailable and does not mint a UUID.
    """
    chosen = production_source() if source is None else source
    return chosen.read_uuid()


def production_source() -> BootSource:
    kind = source_kind_for_system(platform.system())
    if kind == "linux-proc":
        return LinuxProcSource()
    if kind == "macos-bootsessionuuid":
        return DarwinBootSessionSource()
    return FreeBSDBootTimeSource()


class LinuxProcSource:
    """Linux and WSL 2. The kernel writes one UUID per boot."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = LINUX_BOOT_ID_PATH if path is None else path

    def read_uuid(self) -> UUID:
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise BootIdentityUnavailable(
                f"Boot identity is unavailable: {self.path}"
            ) from exc
        return _parse_uuid(text, str(self.path))


class DarwinBootSessionSource:
    """macOS kern.bootsessionuuid. This module was not run on macOS here."""

    def read_uuid(self) -> UUID:
        import ctypes
        import ctypes.util

        library = ctypes.util.find_library("c")
        if not library:
            raise BootIdentityUnavailable(
                f"Boot identity is unavailable: {MACOS_BOOT_SYSCTL}"
            )
        libc = ctypes.CDLL(library, use_errno=True)
        libc.sysctlbyname.argtypes = [
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        libc.sysctlbyname.restype = ctypes.c_int
        buffer = ctypes.create_string_buffer(128)
        size = ctypes.c_size_t(ctypes.sizeof(buffer))
        if libc.sysctlbyname(
            MACOS_BOOT_SYSCTL.encode("ascii"),
            buffer,
            ctypes.byref(size),
            None,
            0,
        ):
            raise BootIdentityUnavailable(
                f"Boot identity is unavailable: {MACOS_BOOT_SYSCTL}"
            )
        return parse_boot_session_uuid(buffer.raw[: size.value])


def parse_boot_session_uuid(raw: bytes) -> UUID:
    text = raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()
    return _parse_uuid(text, MACOS_BOOT_SYSCTL)


class FreeBSDBootTimeSource:
    """FreeBSD has no boot-session UUID. Derive one from kern.boottime.

    This module was not run on FreeBSD here. A missing or unparsed sysctl
    raises and does not mint a random UUID.
    """

    def read_uuid(self) -> UUID:
        try:
            result = subprocess.run(
                ["sysctl", "-n", FREEBSD_BOOT_SYSCTL],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BootIdentityUnavailable(
                f"Boot identity is unavailable: {FREEBSD_BOOT_SYSCTL}"
            ) from exc
        if result.returncode != 0:
            raise BootIdentityUnavailable(
                f"Boot identity is unavailable: {FREEBSD_BOOT_SYSCTL}"
            )
        return freebsd_boot_uuid(*parse_freebsd_boottime(result.stdout))


def parse_freebsd_boottime(text: str) -> tuple[int, int]:
    match = _BOOTTIME.search(text)
    if match is None:
        raise BootIdentityUnavailable(
            f"Boot identity is unavailable: {FREEBSD_BOOT_SYSCTL}"
        )
    return int(match.group(1)), int(match.group(2))


def freebsd_boot_uuid(sec: int, usec: int) -> UUID:
    """Same timeval always yields the same UUID. A reboot changes the timeval."""
    return uuid.uuid5(FREEBSD_BOOT_NAMESPACE, f"{sec}.{usec}")


def _parse_uuid(text: str, label: str) -> UUID:
    try:
        return UUID(text.strip())
    except ValueError as exc:
        raise BootIdentityUnavailable(f"Boot identity is unavailable: {label}") from exc
