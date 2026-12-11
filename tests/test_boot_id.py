import json
import logging
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from aiohttp import ClientSession

from sleepi.boot import (
    FREEBSD_BOOT_SYSCTL,
    LINUX_BOOT_ID_PATH,
    MACOS_BOOT_SYSCTL,
    BootIdentityUnavailable,
    DarwinBootSessionSource,
    FreeBSDBootTimeSource,
    LinuxProcSource,
    freebsd_boot_uuid,
    parse_boot_session_uuid,
    parse_freebsd_boottime,
    read_boot_id,
    source_kind_for_system,
)
from sleepi.config import load_config
from sleepi.lifecycle import ServiceLifecycle
from sleepi.recovery import RestartDecision, decide_restart
from sleepi.state import SavedState, StateStore

BOOT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
NOW = 6_000_000_001


def assert_missing_source_mints_nothing(reader) -> None:
    """A missing source raises twice and never returns a UUID."""
    minted = []
    for _ in range(2):
        try:
            minted.append(reader())
        except BootIdentityUnavailable:
            minted.append(None)
    if minted != [None, None]:
        raise AssertionError(f"missing boot identity minted a UUID: {minted}")


def assert_unchanged_identity_skips_on_boot(saved_boot, current, decision, on_boot):
    """Reject on_boot when the UUID did not change."""
    if saved_boot != current:
        raise AssertionError("control requires an unchanged boot identity")
    applied = (
        decision.reason == "new_boot"
        or (on_boot == "awake" and decision.action == "start")
        or (on_boot == "asleep" and decision.action == "stop")
    )
    if applied:
        raise AssertionError(f"{on_boot} ran while the boot identity was unchanged")


class BootIdentityReader(unittest.TestCase):
    def test_sources_are_selected_without_claiming_a_live_host(self):
        self.assertEqual(source_kind_for_system("Linux"), "linux-proc")
        self.assertEqual(source_kind_for_system("Darwin"), "macos-bootsessionuuid")
        self.assertEqual(source_kind_for_system("FreeBSD"), "freebsd-boottime")
        self.assertEqual(LINUX_BOOT_ID_PATH, Path("/proc/sys/kernel/random/boot_id"))
        self.assertEqual(MACOS_BOOT_SYSCTL, "kern.bootsessionuuid")
        self.assertEqual(FREEBSD_BOOT_SYSCTL, "kern.boottime")
        with self.assertRaises(BootIdentityUnavailable) as caught:
            source_kind_for_system("Windows")
        self.assertIn("boot identity", str(caught.exception).lower())

    def test_fixture_file_can_supply_withhold_and_change_identity(self):
        with TemporaryDirectory(prefix="sleepi-boot-") as folder:
            path = Path(folder) / "boot_id"
            path.write_text(f"{BOOT}\n", encoding="utf-8")
            source = LinuxProcSource(path)
            self.assertEqual(read_boot_id(source), BOOT)
            self.assertEqual(read_boot_id(source), read_boot_id(LinuxProcSource(path)))
            path.write_text(f"{OTHER}\n", encoding="utf-8")
            self.assertEqual(read_boot_id(LinuxProcSource(path)), OTHER)
            path.unlink()
            assert_missing_source_mints_nothing(
                lambda: read_boot_id(LinuxProcSource(path))
            )

    def test_known_bad_minted_uuid_is_rejected(self):
        with self.assertRaises(AssertionError) as caught:
            assert_missing_source_mints_nothing(uuid4)
        self.assertIn("minted a UUID", str(caught.exception))

    def test_macos_uuid_parses_once_and_garbage_is_unavailable(self):
        raw = b"33333333-3333-4333-8333-333333333333\0"
        self.assertEqual(
            parse_boot_session_uuid(raw),
            parse_boot_session_uuid(raw),
        )
        with self.assertRaises(BootIdentityUnavailable) as caught:
            parse_boot_session_uuid(b"not-a-uuid")
        self.assertIn("boot identity", str(caught.exception).lower())
        self.assertIn(MACOS_BOOT_SYSCTL, str(caught.exception))
        self.assertTrue(callable(DarwinBootSessionSource.read_uuid))

    def test_freebsd_boottime_is_stable_and_missing_text_mints_nothing(self):
        text = "{ sec = 1710000000, usec = 42 }\n"
        sec, usec = parse_freebsd_boottime(text)
        self.assertEqual(freebsd_boot_uuid(sec, usec), freebsd_boot_uuid(sec, usec))
        self.assertNotEqual(
            freebsd_boot_uuid(sec, usec),
            freebsd_boot_uuid(sec + 1, usec),
        )
        assert_missing_source_mints_nothing(
            lambda: freebsd_boot_uuid(*parse_freebsd_boottime("no timeval"))
        )
        self.assertTrue(callable(FreeBSDBootTimeSource.read_uuid))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux kernel boot ID")
    def test_production_reader_matches_proc_file_and_a_second_process(self):
        proc = LINUX_BOOT_ID_PATH.read_text(encoding="utf-8").strip()
        self.assertEqual(read_boot_id(), UUID(proc))
        child = subprocess.check_output(
            [
                sys.executable,
                "-c",
                "from sleepi.state import read_boot_id; print(read_boot_id())",
            ],
            text=True,
            timeout=5,
        )
        self.assertEqual(UUID(child.strip()), UUID(proc))


class BootIdentityPolicy(unittest.TestCase):
    def test_same_fixture_identity_does_not_apply_on_boot(self):
        with TemporaryDirectory(prefix="sleepi-boot-policy-") as folder:
            root = Path(folder)
            path = root / "boot_id"
            path.write_text(f"{BOOT}\n", encoding="utf-8")
            (root / "reboot-boundary").write_text("marked\n", encoding="utf-8")
            current = read_boot_id(LinuxProcSource(path))
            self.assertEqual(current, BOOT)
            saved = SavedState(BOOT, "asleep")
            for on_boot, observed, action in (
                ("awake", "absent", "adopt_asleep"),
                ("asleep", "ready", "adopt_ready"),
                ("restore", "absent", "adopt_asleep"),
            ):
                with self.subTest(on_boot=on_boot):
                    decision = decide_restart(
                        saved,
                        boot_id=current,
                        on_boot=on_boot,
                        observed=observed,
                        now_ns=NOW,
                    )
                    self.assertEqual(decision.reason, "same_boot")
                    self.assertEqual(decision.action, action)
                    assert_unchanged_identity_skips_on_boot(
                        BOOT, current, decision, on_boot
                    )

    def test_changed_fixture_identity_applies_existing_recovery_rules(self):
        with TemporaryDirectory(prefix="sleepi-boot-new-") as folder:
            path = Path(folder) / "boot_id"
            path.write_text(f"{OTHER}\n", encoding="utf-8")
            current = read_boot_id(LinuxProcSource(path))
            cases = (
                ("awake", "absent", "asleep", "start"),
                ("asleep", "ready", "ready", "stop"),
                ("restore", "absent", "asleep", "adopt_asleep"),
                ("restore", "absent", "ready", "start"),
                ("restore", "ready", "asleep", "stop"),
                ("restore", "ready", "ready", "adopt_ready"),
            )
            for on_boot, observed, stable, action in cases:
                with self.subTest(on_boot=on_boot, observed=observed, stable=stable):
                    decision = decide_restart(
                        SavedState(BOOT, stable),
                        boot_id=current,
                        on_boot=on_boot,
                        observed=observed,
                        now_ns=NOW,
                    )
                    self.assertEqual(decision, RestartDecision(action, "new_boot"))

    def test_known_bad_policy_on_unchanged_identity_is_rejected(self):
        for on_boot, action in (
            ("awake", "start"),
            ("asleep", "stop"),
            ("restore", "start"),
        ):
            with self.subTest(on_boot=on_boot):
                bad = RestartDecision(action, "new_boot")
                with self.assertRaises(AssertionError) as caught:
                    assert_unchanged_identity_skips_on_boot(BOOT, BOOT, bad, on_boot)
                self.assertIn("unchanged", str(caught.exception))


class MissingBootLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_missing_identity_blocks_lifecycle_commands(self):
        with TemporaryDirectory(prefix="sleepi-boot-life-") as folder:
            root = Path(folder)
            started = root / "started"
            stopped = root / "stopped"
            quiet = [sys.executable, "-c", "raise SystemExit(0)"]
            config_path = root / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "services": [
                            {
                                "id": "test",
                                "listen": "127.0.0.1:9",
                                "upstream": "http://127.0.0.1:9",
                                "idle": {
                                    "probe": {"type": "command", "argv": quiet},
                                    "after_seconds": 1,
                                    "poll_seconds": 1,
                                    "timeout_seconds": 1,
                                },
                                "start": {
                                    "argv": [
                                        sys.executable,
                                        "-c",
                                        f"from pathlib import Path; Path({str(started)!r}).write_text('started')",
                                    ]
                                },
                                "stop": {
                                    "argv": [
                                        sys.executable,
                                        "-c",
                                        f"from pathlib import Path; Path({str(stopped)!r}).write_text('stopped')",
                                    ]
                                },
                                "ready": {
                                    "probe": {
                                        "type": "http",
                                        "url": "http://127.0.0.1:9/health",
                                    },
                                    "absent_probe": {"argv": quiet},
                                    "deadline_seconds": 1,
                                },
                                "on_boot": "awake",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            service = load_config(config_path)[0]
            state_dir = root / "state"
            state_dir.mkdir()
            store = StateStore(state_dir)
            store.save("test", SavedState(OTHER, "asleep"))
            async with ClientSession() as client:
                lifecycle = ServiceLifecycle(
                    service,
                    client,
                    daemon_instance="boot-test",
                    store=store,
                    boot_id=None,
                )
                with self.assertLogs("sleepi.lifecycle", level=logging.WARNING) as logs:
                    await lifecycle._recover()
            self.assertTrue(
                any("Boot identity is unavailable." in line for line in logs.output)
            )
            self.assertIsNotNone(lifecycle.lifecycle_error)
            self.assertFalse(lifecycle.can_wake)
            self.assertFalse(started.exists())
            self.assertFalse(stopped.exists())
            self.assertEqual(store.load("test"), SavedState(OTHER, "asleep"))
