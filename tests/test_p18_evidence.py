"""Tests and known-bad controls for P18-S02 evidence capture, comparison, and protocols."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from .p18_evidence import (
    EvidenceError,
    build_comparison_report,
    extract_p15_baseline_summary,
    validate_evidence_report,
    validate_host_retirement,
    validate_platform_gaps,
    validate_runtime_decision_gates,
    validate_sanitized_payload,
)
from .p18_rehearsal import run_rehearsal


def _sample_p15_report() -> dict[str, object]:
    """Sanitized projection of actual P15 CLI output at the recorded revision."""
    fixture = Path(__file__).with_name("fixtures") / "p18" / "p15-baseline-v1-projection.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


class P18EvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_comparison_report_and_gap_preservation(self):
        rehearsal = await run_rehearsal(mode="simulated")
        p15_summary = extract_p15_baseline_summary(_sample_p15_report())
        report = build_comparison_report(rehearsal, p15_summary)
        validate_evidence_report(report)

        self.assertEqual(len(report["simulation_fixture_runs"]), 1)
        self.assertEqual(report["live_host_runs"], [])
        self.assertEqual(
            report["platform_gaps"],
            {"macos": "unverified", "freebsd": "unverified", "wsl2": "unverified"},
        )
        comp = report["linux_baseline_comparison"]
        self.assertIn("cpu", comp)
        self.assertIn("memory", comp)
        self.assertEqual(
            comp["startup_latency_ms"],
            {"rehearsal_front_door_ms": rehearsal["metrics"]["startup_latency_ms"]},
        )
        self.assertEqual(
            comp["wake_latency_ms"],
            {
                "p15_front_door_wait_p50_ms": p15_summary["timing_p50_ms"]["end_to_end_wait_ms"],
                "rehearsal_health_response_ms": rehearsal["metrics"]["wake_latency_ms"],
                "matched_workload": False,
            },
        )
        self.assertEqual(report["runtime_decision_gate"]["visibility_posture"], "unverified")
        self.assertEqual(report["runtime_decision_gate"]["target_issues"], [86, 87])
        self.assertEqual(report["runtime_decision_gate"]["retained_beta_issues"], [94, 95, 96])

    def test_p15_extractor_uses_recorded_producer_fields(self):
        producer_report = _sample_p15_report()
        pair = producer_report["s01_resource_and_overhead"]["pairs"][0]["summary"]
        timings = producer_report["s03_wake_to_readiness"]["summary"]
        extracted = extract_p15_baseline_summary(producer_report)
        self.assertEqual(extracted["revision"], producer_report["revision"])
        self.assertEqual(extracted["cpu"]["awake_daemon_own_cpu_ticks"], pair["awake_daemon_own_cpu_ticks"])
        self.assertEqual(extracted["memory"]["asleep_daemon_rss_bytes"], pair["asleep_daemon_rss_bytes"])
        self.assertEqual(
            extracted["timing_p50_ms"]["application_readiness_ms"],
            timings["application_readiness_ms"]["p50_ms"],
        )

        del pair["awake_daemon_own_cpu_ticks"]
        with self.assertRaisesRegex(EvidenceError, "malformed P15 resource pair"):
            extract_p15_baseline_summary(producer_report)

    def test_cli_rejects_malformed_p15_metrics_without_output(self):
        inputs = (
            ("awake_daemon_own_cpu_ticks", "2001:db8::1"),
            ("awake_daemon_own_cpu_ticks", -1),
            ("awake_daemon_own_cpu_ticks", float("inf")),
            ("asleep_daemon_own_cpu_ticks", True),
            ("awake_host_idle_cpu_pct", 101),
            ("awake_daemon_rss_bytes", 1.5),
        )
        with TemporaryDirectory() as temp:
            input_path = Path(temp) / "baseline.json"
            output_path = Path(temp) / "report.json"
            for key, value in inputs:
                with self.subTest(key=key, value=value):
                    source = _sample_p15_report()
                    source["s01_resource_and_overhead"]["pairs"][0]["summary"][key] = value
                    input_path.write_text(json.dumps(source), encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-B", "-m", "tests.p18_evidence",
                         "--p15-json", str(input_path), "--out", str(output_path)],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("P18 evidence:", result.stderr)
                    self.assertIn(key, result.stderr)
                    self.assertFalse(output_path.exists())

    async def test_report_validator_rejects_metrics_changed_after_capture(self):
        report = build_comparison_report(
            await run_rehearsal(mode="simulated"),
            extract_p15_baseline_summary(_sample_p15_report()),
        )
        for bad_value in (False, 1.5, -1, float("inf")):
            with self.subTest(value=bad_value):
                invalid = copy.deepcopy(report)
                measures = invalid["linux_baseline_comparison"]
                measures["cpu"]["p15_linux_awake_ticks"] = bad_value
                with self.assertRaisesRegex(EvidenceError, "p15_linux_awake_ticks"):
                    validate_evidence_report(invalid)

                measures["cpu"]["p15_linux_awake_ticks"] = 0
                measures["p15_linux_baseline"]["cpu"]["awake_daemon_own_cpu_ticks"] = bad_value
                with self.assertRaisesRegex(EvidenceError, "awake_daemon_own_cpu_ticks"):
                    validate_evidence_report(invalid)

        invalid = copy.deepcopy(report)
        invalid["linux_baseline_comparison"]["cpu"]["p15_linux_awake_ticks"] = 42
        with self.assertRaisesRegex(EvidenceError, "does not match"):
            validate_evidence_report(invalid)

    def test_known_bad_unsanitized_evidence_controls(self):
        """Known-bad control: non-loopback IP, hostname, token, or email fails sanitization."""
        for bad_payload in (
            {"endpoint": "http://192.168.1.50:8080"},
            {"endpoint": "http://[2001:db8::1]:8080"},
            {"note": "endpoint fe80::2%eth0."},
            {"2001:db8::1": "peer"},
            {"peer": "frodo.lan"},
            {"hostname": "my-macbook"},
            {"auth": "gho_secretToken123456"},
            {"contact": "operator@example.com"},
        ):
            with self.assertRaises(EvidenceError):
                validate_sanitized_payload(bad_payload)

        # Loopback-only is allowed.
        validate_sanitized_payload({"endpoint": "http://127.0.0.1:8080"})
        validate_sanitized_payload({"endpoint": "http://[::1]:8080"})
        validate_sanitized_payload({"endpoint": "http://[::ffff:127.0.0.1]:8080"})
        validate_sanitized_payload({"note": "fixture::cleanup elapsed: 01:02:03"})

    async def test_known_bad_platform_gap_overclaim_controls(self):
        """Known-bad control: classifying Linux/fixture or unexecuted platform as live pass fails."""
        rehearsal = await run_rehearsal(mode="simulated")
        p15_summary = extract_p15_baseline_summary(_sample_p15_report())
        report = build_comparison_report(rehearsal, p15_summary)

        bad_gap = copy.deepcopy(report)
        bad_gap["platform_gaps"]["macos"] = "verified"
        with self.assertRaises(EvidenceError):
            validate_platform_gaps(bad_gap)

        bad_class = copy.deepcopy(report)
        bad_class["simulation_fixture_runs"][0]["classification"] = "live_host"
        with self.assertRaises(EvidenceError):
            validate_platform_gaps(bad_class)

        bad_linux_claim = copy.deepcopy(report)
        bad_linux_claim["live_host_runs"] = [
            {
                "classification": "live_host",
                "platform": "linux",
                "revision": "180d67f",
                "live_non_linux_claim": True,
            }
        ]
        with self.assertRaises(EvidenceError):
            validate_platform_gaps(bad_linux_claim)

    def test_known_bad_host_retirement_controls(self):
        """Known-bad control: restarting after host retirement without baseline or approval fails."""
        no_baseline = {
            "retired_host": True,
            "trial_restarted": True,
            "replacement_baseline_documented": False,
            "operator_approval": True,
            "approved_by": "operator",
        }
        with self.assertRaises(EvidenceError):
            validate_host_retirement(no_baseline)

        no_approval = {
            "retired_host": True,
            "trial_restarted": True,
            "replacement_baseline_documented": True,
            "replacement_baseline_id": "deb13-r2",
            "replacement_baseline_revision": "180d67f",
            "operator_approval": False,
        }
        with self.assertRaises(EvidenceError):
            validate_host_retirement(no_approval)

        approved = {
            "retired_host": True,
            "trial_restarted": True,
            "replacement_baseline_documented": True,
            "replacement_baseline_id": "deb13-r2",
            "replacement_baseline_revision": "180d67f",
            "operator_approval": True,
            "approved_by": "operator",
        }
        validate_host_retirement(approved)

    async def test_known_bad_premature_decision_and_beta_gate_controls(self):
        """Known-bad control: Rust decision without live evidence or dropping #94-#96 fails."""
        rehearsal = await run_rehearsal(mode="simulated")
        p15_summary = extract_p15_baseline_summary(_sample_p15_report())
        report = build_comparison_report(rehearsal, p15_summary)

        premature = copy.deepcopy(report)
        premature["runtime_decision_gate"]["decision_ready"] = True
        with self.assertRaises(EvidenceError):
            validate_runtime_decision_gates(premature)

        dropped_beta = copy.deepcopy(report)
        dropped_beta["runtime_decision_gate"]["retained_beta_issues"] = [94, 95]
        with self.assertRaises(EvidenceError):
            validate_runtime_decision_gates(dropped_beta)


if __name__ == "__main__":
    unittest.main()
