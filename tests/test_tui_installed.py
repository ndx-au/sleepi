"""Run on the disposable host with the integrated wheel in the test interpreter.

SLEEPI_TUI_TRANSPORT=pty runs the installed local entry. A loopback SSH alias
instead exercises ssh -tt as the same user on this host; e.g.
SLEEPI_TUI_TRANSPORT=localhost python -m unittest -v tests.test_tui_installed
SLEEPI_TUI_SSH_CONFIG may name a disposable OpenSSH client configuration.
SSH must already accept a noninteractive login with a trusted host key.
The test prints observed terminal screens and fixture lifecycle counts.
"""

import asyncio
import os
import shlex
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .daemon_support import daemon
from .support import CLI
from .test_tui import CONFIRM, MENU, terminal
from .wake_support import wake_fixture


@unittest.skipUnless(
    os.environ.get("SLEEPI_TUI_TRANSPORT"), "installed terminal qualification"
)
class InstalledTerminal(unittest.IsolatedAsyncioTestCase):
    async def test_installed_operator_session(self):
        transport = os.environ["SLEEPI_TUI_TRANSPORT"]
        with (
            TemporaryDirectory() as runtime,
            patch.dict(os.environ, XDG_RUNTIME_DIR=runtime),
        ):
            async with wake_fixture(deadline=10) as fixture:
                for explicit in (False, True):
                    root = fixture.root
                    args = [str(CLI), "tui", "--config", str(root / "sleepi.json")]
                    cwd = Path(runtime) if explicit else root
                    if transport != "pty":
                        remote = f"cd {shlex.quote(str(cwd))} && exec " + shlex.join(
                            ["env", f"XDG_RUNTIME_DIR={runtime}", *args]
                        )
                        ssh_config = os.environ.get("SLEEPI_TUI_SSH_CONFIG")
                        ssh_options = ["-F", ssh_config] if ssh_config else []
                        args = [
                            "ssh",
                            *ssh_options,
                            "-tt",
                            "-oBatchMode=yes",
                            "-oStrictHostKeyChecking=yes",
                            "-oConnectTimeout=5",
                            "--",
                            transport,
                            remote,
                        ]
                    with terminal(args, cwd=cwd) as (term, process):

                        async def screen(marker=MENU):
                            observed = await asyncio.to_thread(term.read, marker)
                            print(observed, flush=True)
                            return observed

                        async def until(marker):
                            async with asyncio.timeout(15):
                                observed = await screen()
                                while marker not in observed:
                                    await asyncio.sleep(0.1)
                                    term.enter("r")
                                    observed = await screen()
                                return observed

                        def counts(expected):
                            actual = fixture.counts()
                            print("A start/stop, B start/stop:", actual, flush=True)
                            self.assertEqual(actual, expected)

                        initial = await until("2. B | ready")
                        self.assertIn("> 1. A | asleep", initial)
                        counts([0, 0, 0, 0])
                        if explicit:
                            term.enter("2")
                            await until("> 2. B | ready")
                            term.enter("1")
                            await until("> 1. A | asleep")
                            term.enter("w")
                            await screen(CONFIRM)
                            term.enter("c")
                            await screen()
                            counts([0, 0, 0, 0])
                            fixture.process.terminate()
                            await asyncio.wait_for(fixture.process.wait(), 5)
                            offline = await until("> 1. A | daemon unreachable")
                            self.assertIn("2. B | daemon unreachable", offline)
                            self.assertIn("wake unavailable", offline)
                            term.enter("w")
                            await until("Wake unavailable for the selected service")
                            counts([0, 0, 0, 0])
                            async with daemon(root):
                                await until("> 1. A | asleep")
                                term.enter("w")
                                await screen(CONFIRM)
                                term.enter("7")
                                await fixture.wait_starts(1)
                                await fixture.start_app("ready")
                                fixture.release_start()
                                await until("> 1. A | ready")
                                counts([1, 0, 0, 0])
                                self.assertEqual(
                                    await fixture.read_b(), (201, "B application")
                                )
                                term.enter("q")
                                self.assertEqual(
                                    await asyncio.to_thread(process.wait, 5), 0
                                )
                        else:
                            term.enter("q")
                            self.assertEqual(
                                await asyncio.to_thread(process.wait, 5), 0
                            )
                            counts([0, 0, 0, 0])
