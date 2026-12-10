import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from sleepi.state import SavedState, StateReadError, StateStore, WakeHold, read_boot_id

BOOT = UUID("296f0f5f-6904-4e24-85c1-ffad1ad225c3")
ASLEEP = SavedState(BOOT, "asleep")
STARTING = SavedState(BOOT, "asleep", "starting", pending_wake_seconds=41)
READY = SavedState(BOOT, "ready", wake_hold=WakeHold(41, 5_000_000_001))
STOPPING = SavedState(BOOT, "ready", "stopping", READY.wake_hold)


class PersistentState(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.store = StateStore(Path(directory))

    def test_round_trip_preserves_stable_state_and_unfinished_intent(self):
        for state in (
            ASLEEP,
            STARTING,
            READY,
            STOPPING,
            SavedState(BOOT, None, "starting"),
        ):
            with self.subTest(state=state):
                self.store.save("A", state)
                self.assertEqual(StateStore(self.store.directory).load("A"), state)

    def test_state_isolated_by_service_id_even_with_path_characters(self):
        first, second = "../α/A", "α/A"
        self.store.save(first, READY)
        self.store.save(second, ASLEEP)
        first_path = self.store.path_for(first)
        self.assertEqual(first_path.parent, self.store.directory)
        self.assertEqual(self.store.load(first), READY)
        self.assertEqual(self.store.load(second), ASLEEP)
        self.assertEqual(stat.S_IMODE(first_path.stat().st_mode), 0o600)
        first_path.write_bytes(self.store.path_for(second).read_bytes())
        error = self.store.load(first)
        self.assertIsInstance(error, StateReadError)
        self.assertEqual(error.kind, "invalid")
        self.assertIn("different service", error.detail)
        self.assertEqual(self.store.load(second), ASLEEP)

    def test_missing_and_permission_failure_are_distinct(self):
        path = self.store.path_for("A")
        self.assertEqual(self.store.load("A").kind, "missing")
        self.assertFalse(path.exists())
        self.store.save("A", ASLEEP)
        if os.geteuid() != 0:
            path.chmod(0)
            self.addCleanup(path.chmod, 0o600)
            error = self.store.load("A")
        else:
            with patch.object(
                "sleepi.state.os.open", side_effect=PermissionError("denied")
            ):
                error = self.store.load("A")
        self.assertEqual(error.kind, "unreadable")
        self.assertTrue(error.detail)

    def test_invalid_records_do_not_supply_history(self):
        self.store.save("A", READY)
        path = self.store.path_for("A")
        record = json.loads(path.read_bytes())
        malformed = [
            b"{",
            b"\xff",
            b'{"stable":"asleep",' + path.read_bytes()[1:],
            json.dumps({**record, "version": True}).encode(),
            json.dumps({**record, "version": 2}).encode(),
            json.dumps({**record, "boot_id": "invalid"}).encode(),
            json.dumps({**record, "boot_id": 12}).encode(),
            json.dumps({**record, "stable": "asleep"}).encode(),
            json.dumps({**record, "transition": "checking"}).encode(),
            json.dumps({**record, "pending_wake_seconds": 41}).encode(),
            json.dumps(
                {**record, "wake_hold": {"seconds": 41, "ready_ns": -1}}
            ).encode(),
        ]
        for raw in malformed:
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                error = self.store.load("A")
                self.assertIsInstance(error, StateReadError)
                self.assertEqual(error.kind, "invalid")
                self.assertTrue(error.detail)
                self.assertEqual(path.read_bytes(), raw)

    def test_file_is_synced_before_replace_and_directory_after(self):
        self.store.save("A", READY)
        sync, replace = os.fsync, os.replace
        operations = []

        def track_sync(fd):
            sync(fd)
            is_directory = stat.S_ISDIR(os.fstat(fd).st_mode)
            operations.append("directory sync" if is_directory else "file sync")

        def track_replace(source, destination):
            self.assertEqual(self.store.load("A"), READY)
            self.assertEqual(json.loads(source.read_bytes())["transition"], "stopping")
            replace(source, destination)
            self.assertEqual(self.store.load("A"), STOPPING)
            operations.append("replace")

        with (
            patch("sleepi.state.os.fsync", side_effect=track_sync),
            patch("sleepi.state.os.replace", side_effect=track_replace),
        ):
            self.store.save("A", STOPPING)
        self.assertEqual(operations, ["file sync", "replace", "directory sync"])
        self.assertEqual(
            list(self.store.directory.iterdir()), [self.store.path_for("A")]
        )

    def test_publication_failure_is_visible_and_cleans_temporary_file(self):
        self.store.save("A", READY)
        with (
            patch("sleepi.state.os.replace", side_effect=OSError("replace failed")),
            self.assertRaisesRegex(OSError, "replace failed"),
        ):
            self.store.save("A", STOPPING)
        self.assertEqual(self.store.load("A"), READY)
        self.assertEqual(
            list(self.store.directory.iterdir()), [self.store.path_for("A")]
        )

    def test_abrupt_exit_during_publish_leaves_complete_record(self):
        child = """
import os
import sys
from pathlib import Path
from uuid import UUID

from sleepi.state import SavedState, StateStore

directory, boot_id, boundary = sys.argv[1:]
real_replace = os.replace

def interrupt(source, target):
    if boundary == "after":
        real_replace(source, target)
    os._exit(73)

os.replace = interrupt
StateStore(Path(directory)).save("A", SavedState(UUID(boot_id), "asleep"))
"""
        for boundary, expected in (("before", STOPPING), ("after", ASLEEP)):
            with self.subTest(boundary=boundary):
                self.store.save("A", STOPPING)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        child,
                        str(self.store.directory),
                        str(BOOT),
                        boundary,
                    ],
                    check=False,
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 73, result.stderr)
                self.assertEqual(StateStore(self.store.directory).load("A"), expected)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux kernel boot ID")
    def test_new_process_reads_same_kernel_boot_identity(self):
        child = subprocess.check_output(
            [
                sys.executable,
                "-c",
                "from sleepi.state import read_boot_id; print(read_boot_id())",
            ],
            text=True,
            timeout=5,
        )
        self.assertEqual(UUID(child.strip()), read_boot_id())
