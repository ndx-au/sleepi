"""Tests and fault-injection controls for P19 differential trace harness."""

from __future__ import annotations

import copy
import hashlib
import unittest

from .p19_diff import (
    FROZEN_PYTHON_SHA,
    NORMALIZATION_RULES,
    STREAM_BYTES,
    STREAM_SHA256,
    DifferentialMismatchError,
    compare_traces,
    run_double_replay_and_baseline,
)


class P19DifferentialHarnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_double_replay_and_four_fault_injections(self) -> None:
        result = await run_double_replay_and_baseline()
        self.assertTrue(result["double_replay_equal"])
        self.assertEqual(result["provenance"]["frozen_python_sha"], FROZEN_PYTHON_SHA)
        self.assertGreater(result["cold_baseline"]["cold_startup_ms"], 0.0)
        self.assertGreater(result["warm_baseline"]["warm_request_ms"], 0.0)
        self.assertEqual(
            set(NORMALIZATION_RULES.keys()),
            {"temp_root", "ephemeral_port", "boot_id", "daemon_instance", "timestamps_ns"},
        )

        trace = result["_sample_trace"]
        self.assertEqual([s["exit_code"] for s in trace["cli_steps"]], [1, 2, 0])
        self.assertEqual(trace["lifecycle_actions"], ["start"])
        self.assertEqual(trace["stream"]["byte_length"], len(STREAM_BYTES))
        self.assertEqual(trace["stream"]["sha256"], STREAM_SHA256)
        self.assertEqual(trace["state_record"]["stable"], "ready")
        self.assertEqual(trace["state_record"]["wake_hold"]["seconds"], 60)

        # Known-bad fault-injection controls (all 4 required by P19-S02)
        def mutate_exit_code(bad: dict) -> None:
            bad["cli_steps"][2]["exit_code"] = 1

        def mutate_drop_body_byte(bad: dict) -> None:
            truncated = STREAM_BYTES[:-1]
            bad["stream"]["byte_length"] = len(truncated)
            bad["stream"]["sha256"] = hashlib.sha256(truncated).hexdigest()

        def mutate_premature_stop(bad: dict) -> None:
            bad["lifecycle_actions"].append("stop")

        def mutate_duplicate_wake(bad: dict) -> None:
            bad["lifecycle_actions"].append("start")

        controls = [
            ("changed_exit_code", mutate_exit_code, "exit_code"),
            ("dropped_body_byte", mutate_drop_body_byte, "stream"),
            ("premature_stop", mutate_premature_stop, "lifecycle_actions"),
            ("duplicate_wake", mutate_duplicate_wake, "lifecycle_actions"),
        ]
        for name, mutate, expected_field in controls:
            with self.subTest(control=name):
                bad = copy.deepcopy(trace)
                mutate(bad)
                with self.assertRaises(DifferentialMismatchError) as ctx:
                    compare_traces(trace, bad)
                self.assertIn(expected_field, str(ctx.exception))
