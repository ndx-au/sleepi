"""Tests and known-bad controls for P15 Python baseline harness (S01-S05)."""

from __future__ import annotations

import copy
import sys
import unittest

from .p15_baseline import (
    run_all,
    validate_report,
    validate_s01,
    validate_s02,
    validate_s03,
    validate_s04,
    validate_s05,
)


class P15BaselineTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(sys.platform == "linux", "requires Linux procfs")
    async def test_p15_full_baseline_and_known_bad_controls(self):
        report = await run_all(
            commands=["python -m unittest tests/test_p15_baseline.py"]
        )
        validate_report(report)

        # S01: passing assertions
        s01 = report["s01_resource_and_overhead"]
        self.assertGreaterEqual(len(s01["pairs"]), 2)
        self.assertEqual(s01["request_overhead"]["concurrency"], 1)
        self.assertTrue(s01["request_overhead"]["comparison_valid"])

        # S01: known-bad controls
        s01_controls = [
            ("s01 truncated window", lambda d: d["pairs"][0]["windows"]["awake"]["samples"].pop()),
            ("s01 omitted daemon pid", lambda d: d["pairs"][0]["windows"]["awake"]["samples"][0]["daemon"].pop("pid")),
            ("s01 omitted overhead", lambda d: d["request_overhead"].pop("overhead_median_ms")),
            ("s01 mismatched co_load", lambda d: d["pairs"][0]["windows"]["asleep"].update(co_load="mismatched")),
            ("s01 mismatched boot_id", lambda d: d["pairs"][0]["windows"]["asleep"].update(boot_id="00000000-0000-0000-0000-000000000000")),
            ("s01 dropped direct_upstream", lambda d: d["request_overhead"].pop("direct_upstream")),
        ]
        for name, mutate in s01_controls:
            with self.subTest(control=name):
                bad = copy.deepcopy(s01)
                mutate(bad)
                with self.assertRaises((ValueError, KeyError)):
                    validate_s01(bad)

        # S02: passing assertions
        s02 = report["s02_streaming_and_concurrency"]
        self.assertTrue(s02["streaming_upload"]["byte_exact"])
        self.assertTrue(s02["streaming_response"]["byte_exact"])
        self.assertEqual(s02["concurrent_wakes"]["start_count"], 1)
        self.assertEqual(s02["concurrent_ready_requests"]["failed_count"], 0)

        # S02: known-bad controls
        s02_controls = [
            ("s02 truncated stream", lambda d: d["streaming_upload"].update(received_sha256="0" * 64)),
            ("s02 double-counted wake", lambda d: d["concurrent_wakes"].update(start_count=2)),
        ]
        for name, mutate in s02_controls:
            with self.subTest(control=name):
                bad = copy.deepcopy(s02)
                mutate(bad)
                with self.assertRaises((ValueError, KeyError)):
                    validate_s02(bad)

        # S03: passing assertions
        s03 = report["s03_wake_to_readiness"]
        self.assertGreaterEqual(s03["sample_count"], 3)
        self.assertEqual(s03["entry_point"], "sleepi_front_door")

        # S03: known-bad controls
        s03_controls = [
            ("s03 missing dep_ready marker", lambda d: d["traces"][0].pop("dependency_ready_ns")),
            (
                "s03 swapped stage order",
                lambda d: d["traces"][0].update(
                    dependency_ready_ns=d["traces"][0]["dependency_start_ns"] - 1
                ),
            ),
            ("s03 direct upstream bypass", lambda d: d["traces"][0].update(via_proxy=False)),
        ]
        for name, mutate in s03_controls:
            with self.subTest(control=name):
                bad = copy.deepcopy(s03)
                mutate(bad)
                with self.assertRaises((ValueError, KeyError)):
                    validate_s03(bad)

        # S04: passing assertions
        s04 = report["s04_install_burden"]
        self.assertGreaterEqual(s04["summary"]["cold_sample_count"], 2)
        self.assertTrue(s04["rerun_sample"]["user_files_preserved"])

        # S04: known-bad controls
        s04_controls = [
            ("s04 warm cache as cold", lambda d: d["cold_samples"][0].update(cache_mode="warm")),
            ("s04 overwrote user files", lambda d: d["rerun_sample"].update(user_files_preserved=False)),
            ("s04 omitted launcher_path", lambda d: d["summary"].pop("launcher_path")),
        ]
        for name, mutate in s04_controls:
            with self.subTest(control=name):
                bad = copy.deepcopy(s04)
                mutate(bad)
                with self.assertRaises((ValueError, KeyError)):
                    validate_s04(bad)

        # S05: passing assertions
        s05 = report["s05_failure_pack"]
        self.assertTrue(s05["reboot_recovery"]["boot_id_changed"])
        self.assertEqual(s05["admission"]["start_count"], 1)
        self.assertTrue(s05["active_upload_veto"]["veto_deferred"])

        # S05: known-bad controls
        s05_controls = [
            ("s05 skip reboot recovery", lambda d: d["reboot_recovery"].update(executed=False)),
            (
                "s05 forged same-boot identity",
                lambda d: d["reboot_recovery"].update(
                    post_boot_id=d["reboot_recovery"]["pre_boot_id"],
                    boot_id_changed=False,
                ),
            ),
            ("s05 admission double start", lambda d: d["admission"].update(start_count=2)),
            ("s05 upload veto ignored", lambda d: d["active_upload_veto"].update(veto_deferred=False)),
        ]
        for name, mutate in s05_controls:
            with self.subTest(control=name):
                bad = copy.deepcopy(s05)
                mutate(bad)
                with self.assertRaises((ValueError, KeyError)):
                    validate_s05(bad)
