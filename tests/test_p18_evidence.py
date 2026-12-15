"""Tests and known-bad controls for P18-S02 evidence capture, comparison, and protocols."""

from __future__ import annotations

import copy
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
    """Minimal valid P15 baseline structure matching tests/p15_baseline.py schema."""
    return {
        "schema_version": "p15-baseline-v1",
        "revision": "180d67f",
        "environment": {"platform": "linux", "loopback_only": True},
        "s01_resource_and_overhead": {
            "pairs": [
                {
                    "summary": {
                        "awake": {
                            "daemon_own_cpu_ticks": 4,
                            "host_idle_cpu_pct": 98.5,
                            "daemon_rss_bytes": 24 * 1024 * 1024,
                            "daemon_pss_bytes": 18 * 1024 * 1024,
                        },
                        "asleep": {
                            "daemon_own_cpu_ticks": 1,
                            "host_idle_cpu_pct": 99.1,
                            "daemon_rss_bytes": 22 * 1024 * 1024,
                            "daemon_pss_bytes": 16 * 1024 * 1024,
                        },
                    }
                }
            ]
        },
        "s03_wake_to_readiness": {
            "summary": {
                "application_readiness_ms": {"p50_ms": 12.4, "p95_ms": 18.2},
                "end_to_end_wait_ms": {"p50_ms": 19.7, "p95_ms": 27.5},
            }
        },
    }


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
        self.assertIn("startup_latency_ms", comp)
        self.assertIn("wake_latency_ms", comp)
        self.assertEqual(report["runtime_decision_gate"]["target_issues"], [86, 87])
        self.assertEqual(report["runtime_decision_gate"]["retained_beta_issues"], [94, 95, 96])

    def test_known_bad_unsanitized_evidence_controls(self):
        """Known-bad control: non-loopback IP, hostname, token, or email fails sanitization."""
        for bad_payload in (
            {"endpoint": "http://192.168.1.50:8080"},
            {"peer": "frodo.lan"},
            {"hostname": "my-macbook"},
            {"auth": "gho_secretToken123456"},
            {"contact": "operator@example.com"},
        ):
            with self.assertRaises(EvidenceError):
                validate_sanitized_payload(bad_payload)

        # Loopback-only is allowed.
        validate_sanitized_payload({"endpoint": "http://127.0.0.1:8080"})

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
