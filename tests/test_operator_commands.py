import subprocess
import unittest
from tempfile import TemporaryDirectory

from .support import CLI


class OperatorCommands(unittest.TestCase):
    def test_help_lists_both_overviews(self):
        result = subprocess.run(
            [CLI, "--help"], capture_output=True, text=True, check=True
        )
        self.assertIn("tui", result.stdout)
        self.assertIn("dashboard", result.stdout)

    def test_incompatible_modes_fail_before_reading_config(self):
        with TemporaryDirectory() as empty:
            for args in (
                ["--check", "tui"],
                ["dashboard", "--state-dir", "unused"],
                ["--listen", "127.0.0.1:8080"],
                ["tui", "--listen", "127.0.0.1:8080"],
            ):
                with self.subTest(args=args):
                    result = subprocess.run(
                        [CLI, *args],
                        check=False,
                        cwd=empty,
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertNotIn("config error", result.stderr)
