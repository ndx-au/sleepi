"""P18-S02 sanitized cross-platform evidence capture, comparison, and protocol validators."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import re
from typing import Any

from .p18_rehearsal import run_rehearsal, validate_rehearsal_report

SCHEMA_VERSION = "p18-evidence-v1"
UNVERIFIED_PLATFORMS = ("macos", "freebsd", "wsl2")

_IPV4_RE = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TOKEN_RE = re.compile(r"(gho_[A-Za-z0-9_]+|ghp_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|Bearer\s+\S+)")
_FORBIDDEN_HOST_RE = re.compile(
    r"(\b\S+\.(?:lan|local|internal)\b|\bfrodo\b|\bbilbo\b|\bgandalf\b)",
    re.IGNORECASE,
)
_FORBIDDEN_KEYS = frozenset(
    {"hostname", "host_name", "token", "secret", "password", "api_key", "email", "username"}
)


class EvidenceError(ValueError):
    """Raised when evidence sanitization, classification, or protocol checks fail."""


def validate_sanitized_payload(payload: Any, *, path: str = "root") -> None:
    """Recursively verify payload contains no non-loopback IPs, hostnames, tokens, or PII."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            key_str = str(key)
            if key_str.lower() in _FORBIDDEN_KEYS:
                raise EvidenceError(f"forbidden sensitive key {key_str!r} at {path}")
            validate_sanitized_payload(value, path=f"{path}.{key_str}")
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            validate_sanitized_payload(item, path=f"{path}[{idx}]")
    elif isinstance(payload, str):
        for match in _IPV4_RE.finditer(payload):
            ip = match.group(1)
            octets = [int(part) for part in ip.split(".")]
            if all(0 <= o <= 255 for o in octets) and ip != "127.0.0.1":
                raise EvidenceError(f"non-loopback IPv4 {ip!r} found at {path}")
        if _TOKEN_RE.search(payload):
            raise EvidenceError(f"token/credential pattern found at {path}")
        if _FORBIDDEN_HOST_RE.search(payload):
            raise EvidenceError(f"non-sanitized hostname/domain found at {path}")
        if _EMAIL_RE.search(payload):
            raise EvidenceError(f"email/PII pattern found at {path}")


def validate_platform_gaps(report: dict[str, Any]) -> None:
    """Ensure simulation/fixture runs stay separated and missing platforms stay unverified."""
    sim_runs = report.get("simulation_fixture_runs")
    live_runs = report.get("live_host_runs")
    if not isinstance(sim_runs, list) or not isinstance(live_runs, list):
        raise EvidenceError("simulation_fixture_runs and live_host_runs must be lists")

    for idx, run in enumerate(sim_runs):
        if run.get("classification") != "simulation/fixture":
            raise EvidenceError(
                f"simulation_fixture_runs[{idx}] has invalid classification {run.get('classification')!r}"
            )
        if not run.get("revision"):
            raise EvidenceError(f"simulation_fixture_runs[{idx}] missing revision")

    live_platforms: set[str] = set()
    for idx, run in enumerate(live_runs):
        if run.get("classification") != "live_host":
            raise EvidenceError(
                f"live_host_runs[{idx}] has invalid classification {run.get('classification')!r}"
            )
        if run.get("platform") == "linux" and run.get("live_non_linux_claim") is True:
            raise EvidenceError("Linux run cannot claim live non-Linux platform pass")
        if not run.get("revision"):
            raise EvidenceError(f"live_host_runs[{idx}] missing revision")
        if isinstance(run.get("platform"), str):
            live_platforms.add(run["platform"].lower())

    gaps = report.get("platform_gaps")
    if not isinstance(gaps, dict):
        raise EvidenceError("missing platform_gaps mapping")
    for plat in UNVERIFIED_PLATFORMS:
        status = gaps.get(plat)
        if status is None:
            raise EvidenceError(f"missing platform gap entry for {plat!r}")
        if status in ("verified", "pass", "passed") and plat not in live_platforms:
            raise EvidenceError(
                f"platform {plat!r} marked {status!r} without matching live_host_runs evidence"
            )


def validate_host_retirement(record: dict[str, Any] | None) -> None:
    """Validate host-retirement / replacement-baseline protocol."""
    if record is None or not record.get("retired_host"):
        return
    if record.get("trial_restarted") is True:
        if record.get("replacement_baseline_documented") is not True:
            raise EvidenceError(
                "host-retirement protocol violation: trial restarted without documented replacement baseline"
            )
        if not record.get("replacement_baseline_id") or not record.get("replacement_baseline_revision"):
            raise EvidenceError(
                "host-retirement protocol violation: missing replacement_baseline_id or revision"
            )
        if record.get("operator_approval") is not True or not record.get("approved_by"):
            raise EvidenceError(
                "host-retirement protocol violation: trial restarted without explicit operator approval"
            )


def validate_runtime_decision_gates(report: dict[str, Any]) -> None:
    """Validate #86/#87 evidence feeding and #94-#96 public-beta gate retention."""
    gate = report.get("runtime_decision_gate")
    if not isinstance(gate, dict):
        raise EvidenceError("missing runtime_decision_gate")
    if gate.get("target_issues") != [86, 87]:
        raise EvidenceError("runtime_decision_gate must target issues [86, 87]")
    if gate.get("retained_beta_issues") != [94, 95, 96]:
        raise EvidenceError("runtime_decision_gate must retain beta issues [94, 95, 96]")
    if gate.get("decision_ready") is True and not gate.get("live_host_evidence_refs"):
        raise EvidenceError(
            "cannot mark Rust decision_ready=True without live_host_evidence_refs"
        )


def validate_evidence_report(report: dict[str, Any]) -> None:
    """Run all P18-S02 validators on a comparison report."""
    if report.get("schema_version") != SCHEMA_VERSION:
        raise EvidenceError(f"unexpected schema_version: {report.get('schema_version')!r}")
    validate_sanitized_payload(report)
    validate_platform_gaps(report)
    validate_host_retirement(report.get("host_retirement"))
    validate_runtime_decision_gates(report)
    comp = report.get("linux_baseline_comparison")
    if not isinstance(comp, dict):
        raise EvidenceError("missing linux_baseline_comparison")
    for metric in ("cpu", "memory", "startup_latency_ms", "wake_latency_ms"):
        if metric not in comp:
            raise EvidenceError(f"linux_baseline_comparison missing {metric!r}")


def extract_p15_baseline_summary(p15_report: dict[str, Any]) -> dict[str, Any]:
    """Extract sanitized CPU, memory, startup, and wake metrics from a P15 report."""
    if not isinstance(p15_report, dict) or p15_report.get("schema_version") != "p15-baseline-v1":
        raise EvidenceError("expected a p15-baseline-v1 report")
    try:
        pair = p15_report["s01_resource_and_overhead"]["pairs"][0]["summary"]
        stages = p15_report["s03_wake_to_readiness"]["summary"]
        return {
            "schema_version": p15_report["schema_version"],
            "revision": p15_report["revision"],
            "platform": p15_report["environment"]["platform"],
            "cpu": {
                key: pair[key]
                for key in (
                    "awake_daemon_own_cpu_ticks",
                    "asleep_daemon_own_cpu_ticks",
                    "awake_host_idle_cpu_pct",
                )
            },
            "memory": {
                key: pair[key]
                for key in (
                    "awake_daemon_rss_bytes",
                    "awake_daemon_pss_bytes",
                    "asleep_daemon_rss_bytes",
                    "asleep_daemon_pss_bytes",
                )
            },
            "timing_p50_ms": {
                key: stages[key]["p50_ms"]
                for key in ("dependency_startup_ms", "application_readiness_ms", "end_to_end_wait_ms")
            },
        }
    except (KeyError, IndexError, TypeError) as exc:
        raise EvidenceError("missing or malformed P15 resource pair or wake stage summary") from exc


def build_comparison_report(
    rehearsal_report: dict[str, Any],
    p15_summary: dict[str, Any],
    *,
    live_host_reports: list[dict[str, Any]] | None = None,
    host_retirement: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and validate a sanitized P18-S02 cross-platform comparison report."""
    validate_rehearsal_report(rehearsal_report)
    rehearsal_metrics = rehearsal_report["metrics"]

    sim_entry = {
        "classification": rehearsal_report["classification"],
        "revision": rehearsal_report["revision"],
        "platform": rehearsal_report["environment"]["platform"],
        "mode": rehearsal_report["environment"]["mode"],
        "metrics": rehearsal_metrics,
    }
    sim_runs = [sim_entry] if rehearsal_report["classification"] == "simulation/fixture" else []
    live_runs = list(live_host_reports or [])
    if rehearsal_report["classification"] == "live_host":
        live_runs.append(
            {
                "classification": "live_host",
                "revision": rehearsal_report["revision"],
                "platform": rehearsal_report["environment"]["platform"],
                "metrics": rehearsal_metrics,
            }
        )

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "simulation_fixture_runs": sim_runs,
        "live_host_runs": live_runs,
        "linux_baseline_comparison": {
            "p15_linux_baseline": p15_summary,
            "portable_rehearsal": {
                "classification": rehearsal_report["classification"],
                "revision": rehearsal_report["revision"],
                "platform": rehearsal_report["environment"]["platform"],
            },
            "cpu": {
                "p15_linux_awake_ticks": p15_summary["cpu"]["awake_daemon_own_cpu_ticks"],
                "rehearsal_user_seconds": rehearsal_metrics["cpu_user_seconds"],
                "rehearsal_system_seconds": rehearsal_metrics["cpu_system_seconds"],
            },
            "memory": {
                "p15_linux_awake_rss_bytes": p15_summary["memory"]["awake_daemon_rss_bytes"],
                "rehearsal_daemon_rss_bytes": rehearsal_metrics["daemon_rss_bytes"],
                "rehearsal_max_rss_bytes": rehearsal_metrics["max_rss_bytes"],
            },
            "startup_latency_ms": {
                "rehearsal_front_door_ms": rehearsal_metrics["startup_latency_ms"],
            },
            "wake_latency_ms": {
                "p15_front_door_wait_p50_ms": p15_summary["timing_p50_ms"]["end_to_end_wait_ms"],
                "rehearsal_health_response_ms": rehearsal_metrics["wake_latency_ms"],
                "matched_workload": False,
            },
        },
        "platform_gaps": {
            "macos": "unverified",
            "freebsd": "unverified",
            "wsl2": "unverified",
        },
        "host_retirement": host_retirement
        or {
            "retired_host": False,
            "protocol_doc": "docs/trials/host-retirement-protocol.md",
        },
        "runtime_decision_gate": {
            "target_issues": [86, 87],
            "retained_beta_issues": [94, 95, 96],
            "decision_ready": False,
            "live_host_evidence_refs": [],
            "visibility_posture": "unverified",
        },
    }
    validate_evidence_report(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build sanitized P18-S02 comparison report from P18-S01 and P15"
    )
    parser.add_argument("--p15-json", type=Path, required=True, help="Path to P15 baseline JSON")
    parser.add_argument("--out", type=Path, help="Optional output path")
    args = parser.parse_args()

    try:
        p15_raw = json.loads(args.p15_json.read_text(encoding="utf-8"))
        p15_summary = extract_p15_baseline_summary(p15_raw)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"P18 evidence: {exc}\n")
    rehearsal = asyncio.run(run_rehearsal(mode="simulated"))
    report = build_comparison_report(rehearsal, p15_summary)
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
