"""Run configured argument arrays and reap cancelled children."""

import asyncio
import os
import signal

from .config import Command


class CommandError(Exception):
    """A configured command could not be run successfully."""


async def run_command(command: Command, *, capture: bool = False) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            *command.argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
    except (OSError, ValueError) as exc:
        raise CommandError(f"could not run command ({type(exc).__name__})") from exc

    output = b""
    try:
        if capture:
            output, _ = await process.communicate()
        else:
            await process.wait()
    except asyncio.CancelledError:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        # Drain the pipe as well as reaping the child. Waiting alone can hang
        # if the pipe transport was paused when communicate() was cancelled.
        if capture:
            await process.communicate()
        else:
            await process.wait()
        raise

    if process.returncode < 0:
        raise CommandError(f"command terminated by signal {-process.returncode}")
    if process.returncode:
        raise CommandError(f"command exited with status {process.returncode}")
    return output
