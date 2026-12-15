"""Tests and known-bad controls for P18-S01 portable lifecycle rehearsal harness."""

from __future__ import annotations

import copy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from .p18_rehearsal import (
    CleanupTracker,
    RehearsalError,
    run_rehearsal,
    validate_rehearsal_report,
    verify_cleanup_state,
)


class P18RehearsalTests(unittest.IsolatedAsyncioTestCase):
    async def test_simulated_rehearsal_passes_and_cleans_up(self):
        report = await run_rehearsal(mode="simulated")
        validate_rehearsal_report(report)
        self.assertEqual(report["classification"], "simulation/fixture")
        self.assertTrue(report["environment"]["loopback_only"])
        self.assertFalse(report["environment"]["opt_in_live_service"])
        self.assertTrue(report["scenarios"]["sleep_resume"]["same_boot_preserved"])
        self.assertEqual(report["scenarios"]["lost_network"]["lost_network_status"], 503)
        self.assertEqual(report["scenarios"]["lost_network"]["recovered_status"], 200)
        self.assertTrue(report["scenarios"]["interrupted_shutdown"]["port_released_on_abort"])
        self.assertTrue(report["cleanup_verification"]["passed"])
        self.assertEqual(report["cleanup_verification"]["orphaned_pids"], [])
        self.assertEqual(report["cleanup_verification"]["bound_ports"], [])
        self.assertEqual(report["cleanup_verification"]["leftover_dirs"], [])
        self.assertEqual(report["cleanup_verification"]["leftover_state"], [])

    async def test_live_macos_mode_fails_closed_on_non_macos(self):
        if sys.platform == "darwin":
            self.skipTest("only applicable on non-macOS hosts")
        with self.assertRaises(RehearsalError):
            await run_rehearsal(mode="live-macos")

    def test_known_bad_cleanup_leak_control(self):
        """Known-bad control: orphaned child process and temp state/lock artifact fail cleanup."""
        with TemporaryDirectory(prefix="sleepi-p18-leak-") as folder:
            leak_dir = Path(folder)
            lock_file = leak_dir / "sleepi.lock"
            lock_file.write_text("stale-lock\n", encoding="utf-8")
            orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                tracker = CleanupTracker(
                    temp_dirs=[leak_dir],
                    pids=[orphan.pid],
                    state_paths=[lock_file],
                )
                result = verify_cleanup_state(tracker)
                self.assertFalse(result["passed"])
                self.assertIn(orphan.pid, result["orphaned_pids"])
                self.assertIn(str(leak_dir), result["leftover_dirs"])
                self.assertIn(str(lock_file), result["leftover_state"])
                self.assertGreaterEqual(len(result["failures"]), 3)
            finally:
                orphan.terminate()
                orphan.wait(timeout=5)

    async def test_known_bad_report_validation_controls(self):
        report = await run_rehearsal(mode="simulated")
        bad_loopback = copy.deepcopy(report)
        bad_loopback["environment"]["loopback_only"] = False
        with self.assertRaises(RehearsalError):
            validate_rehearsal_report(bad_loopback)

        bad_cleanup = copy.deepcopy(report)
        bad_cleanup["cleanup_verification"]["passed"] = False
        with self.assertRaises(RehearsalError):
            validate_rehearsal_report(bad_cleanup)


if __name__ == "__main__":
    unittest.main()
