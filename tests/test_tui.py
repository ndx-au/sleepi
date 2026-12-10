import os
import select
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

if os.name == "posix":
    import pty

MENU = "q quit"
CONFIRM = "c cancels): "


class Terminal:
    def __init__(self, fd):
        self.fd = fd
        self.pending = b""

    def read(self, marker=MENU):
        marker = marker.encode()
        deadline = time.monotonic() + 10
        while marker not in self.pending:
            if not select.select([self.fd], [], [], max(0, deadline - time.monotonic()))[0]:
                raise AssertionError(f"Timed out waiting for {marker!r}: {self.pending!r}")
            self.pending += os.read(self.fd, 65536)
        before, _, self.pending = self.pending.partition(marker)
        return (before + marker).decode()

    def enter(self, command):
        os.write(self.fd, command.encode() + b"\n")


@contextmanager
def terminal(args, **kwargs):
    master, slave = pty.openpty()
    try:
        with subprocess.Popen(args, stdin=slave, stdout=slave, stderr=slave, **kwargs) as process:
            try:
                yield Terminal(master), process
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(master)
        os.close(slave)


# Exercise the real terminal UI with only the IPC boundary substituted.
FIXTURE = """
from pathlib import Path
from types import SimpleNamespace, ModuleType
import sys
from sleepi.tui import run_tui
services = tuple(SimpleNamespace(id=name) for name in ('A', 'B'))
async def snapshot(services):
    state = Path('state').read_text()
    return [dict(id=s.id, state=state, can_wake=state == 'asleep',
                 reason='test reason', freshness='stale', decision='unknown',
                 remaining_min_awake_seconds=None, min_awake_seconds=32) for s in services]
async def wake(service, seconds):
    with open('wake', 'a') as f:
        print(service.id, seconds, file=f)
module = ModuleType('sleepi.operator')
module.operator_snapshot = snapshot
module.operator_wake = wake
sys.modules[module.__name__] = module
raise SystemExit(run_tui(services))
"""


@unittest.skipUnless(os.name == "posix", "requires a POSIX terminal")
class TerminalTest(unittest.TestCase):
    def test_selection_duration_disconnect_and_reconnect(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            def set_state(value):
                updated = root / "next-state"
                updated.write_text(value)
                updated.replace(state)

            set_state("asleep")
            wake = root / "wake"
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            with terminal([sys.executable, "-c", FIXTURE], cwd=root, env=env) as (term, process):
                screen = term.read()
                self.assertIn("> 1. A | asleep | hold: unknown", screen)
                self.assertIn("unknown | stale | test reason", screen)
                term.enter("2")
                self.assertIn("> 2. B", term.read())
                for reply in ("c", "-5", "0", ""):
                    term.enter("w")
                    self.assertIn("Wake B for seconds [32]", term.read(CONFIRM))
                    term.enter(reply)
                    term.read()
                    if reply in ("c", "-5"):
                        self.assertFalse(wake.exists())
                self.assertEqual(wake.read_text(), "B 0\nB 32\n")
                term.enter("w")
                term.read(CONFIRM)
                set_state("unreachable")
                # Idle terminals must observe loss without an operator keystroke.
                screen = term.read()
                self.assertIn("Confirmation cancelled", screen)
                self.assertIn("> 2. B | daemon unreachable", screen)
                self.assertIn("wake unavailable", screen)
                term.enter("w")
                self.assertIn("Wake unavailable", term.read())
                set_state("asleep")
                term.enter("r")
                self.assertIn("> 2. B | asleep", term.read())
                term.enter("w")
                term.read(CONFIRM)
                term.enter("")
                term.read()
                term.enter("q")
                self.assertEqual(process.wait(5), 0)
                self.assertEqual(wake.read_text(), "B 0\nB 32\nB 32\n")
