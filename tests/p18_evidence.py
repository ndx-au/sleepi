"""P18-S02 sanitized cross-platform evidence capture, comparison, and protocol validators."""

from __future__ import annotations

import argparse
import asyncio
from ipaddress import IPv4Address, IPv6Address
import json
import math
from pathlib import Path
import re
from typing import Any

from .p18_rehearsal import run_rehearsal, validate_rehearsal_report

SCHEMA_VERSION = "p18-evidence-v1"
UNVERIFIED_PLATFORMS = ("macos", "freebsd", "wsl2")
_IPV4_LOOPBACK = IPv4Address("127.0.0.1")
_P15_SCHEMA = "p15-baseline-v1"
_AWAKE_TICKS = "awake_daemon_own_cpu_ticks"
_AWAKE_RSS = "awake_daemon_rss_bytes"
_FRONT_DOOR_WAIT = "end_to_end_wait_ms"
_INTEGER = (int,)
_NUMBER = (int, float)
_OPTIONAL_BYTES = (int, type(None))
_P15_CPU = {
    _AWAKE_TICKS: _INTEGER,
    "asleep_daemon_own_cpu_ticks": _INTEGER,
    "awake_host_idle_cpu_pct": _NUMBER,
}
_P15_MEMORY = {
    _AWAKE_RSS: _INTEGER,
    "asleep_daemon_rss_bytes": _INTEGER,
    "awake_daemon_pss_bytes": _OPTIONAL_BYTES,
    "asleep_daemon_pss_bytes": _OPTIONAL_BYTES,
}
_P15_TIMINGS = {
    "dependency_startup_ms": _NUMBER,
    "application_readiness_ms": _NUMBER,
    _FRONT_DOOR_WAIT: _NUMBER,
}

_IPV4_RE = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")
_IPV6_RE = re.compile(r"(?<![A-Za-z0-9_:])(?:[0-9A-Fa-f.]*:){2}[0-9A-Fa-f:.]*(?![A-Za-z0-9_:])")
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
            validate_sanitized_payload(key_str, path=f"{path} key")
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
        for match in _IPV6_RE.finditer(payload):
            try:
                address = IPv6Address(match.group().rstrip("."))
            except ValueError:
                continue
            if not (address.is_loopback or address.ipv4_mapped == _IPV4_LOOPBACK):
                raise EvidenceError(f"non-loopback IPv6 found at {path}")
        if _TOKEN_RE.search(payload):
            raise EvidenceError(f"token/credential pattern found at {path}")
        if _FORBIDDEN_HOST_RE.search(payload):
            raise EvidenceError(f"non-sanitized hostname/domain found at {path}")
        if _EMAIL_RE.search(payload):
            raise EvidenceError(f"email/PII pattern found at {path}")
    elif isinstance(payload, float) and not math.isfinite(payload):
        raise EvidenceError(f"nonfinite number found at {path}")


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


def _validate_metrics(
    group: Any, fields: dict[str, tuple[type, ...]], *, source: str,
) -> None:
    if not isinstance(group, dict):
        raise EvidenceError(f"missing {source} metric group")
    for key, allowed_types in fields.items():
        value = group.get(key)
        if key not in group or type(value) not in allowed_types:
            raise EvidenceError(f"missing or invalid {source} metric {key}")
        if value is None:
            continue
        if (
            (type(value) is float and not math.isfinite(value))
            or value < 0
            or (key == "awake_host_idle_cpu_pct" and value > 100)
        ):
            raise EvidenceError(f"out of range {source} metric {key}")


def _validate_p15_summary(summary: Any) -> None:
    if not isinstance(summary, dict) or summary.get("schema_version") != _P15_SCHEMA:
        raise EvidenceError("expected a p15-baseline-v1 summary")
    if summary.get("platform") != "linux":
        raise EvidenceError("P15 baseline platform must be linux")
    revision = summary.get("revision")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision):
        raise EvidenceError("P15 baseline revision must be a full Git hash")
    _validate_metrics(summary.get("cpu"), _P15_CPU, source="P15 CPU")
    _validate_metrics(summary.get("memory"), _P15_MEMORY, source="P15 memory")
    _validate_metrics(summary.get("timing_p50_ms"), _P15_TIMINGS, source="P15 timing")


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
    baseline = comp.get("p15_linux_baseline")
    _validate_p15_summary(baseline)
    _validate_metrics(
        comp.get("cpu"),
        {"p15_linux_awake_ticks": _INTEGER, "rehearsal_user_seconds": _NUMBER,
         "rehearsal_system_seconds": _NUMBER},
        source="comparison CPU",
    )
    _validate_metrics(
        comp.get("memory"),
        {"p15_linux_awake_rss_bytes": _INTEGER, "rehearsal_daemon_rss_bytes": _OPTIONAL_BYTES,
         "rehearsal_max_rss_bytes": _INTEGER},
        source="comparison memory",
    )
    _validate_metrics(
        comp.get("startup_latency_ms"), {"rehearsal_front_door_ms": _NUMBER},
        source="comparison startup",
    )
    _validate_metrics(
        comp.get("wake_latency_ms"),
        {"p15_front_door_wait_p50_ms": _NUMBER, "rehearsal_health_response_ms": _NUMBER},
        source="comparison wake",
    )
    if comp["wake_latency_ms"].get("matched_workload") is not False:
        raise EvidenceError("P15 and P18 used different wake workloads")
    if (
        comp["cpu"]["p15_linux_awake_ticks"] != baseline["cpu"][_AWAKE_TICKS]
        or comp["memory"]["p15_linux_awake_rss_bytes"] != baseline["memory"][_AWAKE_RSS]
        or comp["wake_latency_ms"]["p15_front_door_wait_p50_ms"]
        != baseline["timing_p50_ms"][_FRONT_DOOR_WAIT]
    ):
        raise EvidenceError("comparison does not match the P15 baseline summary")


def extract_p15_baseline_summary(p15_report: dict[str, Any]) -> dict[str, Any]:
    """Extract sanitized CPU, memory, startup, and wake metrics from a P15 report."""
    if not isinstance(p15_report, dict) or p15_report.get("schema_version") != _P15_SCHEMA:
        raise EvidenceError("expected a p15-baseline-v1 report")
    try:
        pair = p15_report["s01_resource_and_overhead"]["pairs"][0]["summary"]
        stages = p15_report["s03_wake_to_readiness"]["summary"]
        summary = {
            "schema_version": p15_report["schema_version"],
            "revision": p15_report["revision"],
            "platform": p15_report["environment"]["platform"],
            "cpu": {key: pair[key] for key in _P15_CPU},
            "memory": {key: pair[key] for key in _P15_MEMORY},
            "timing_p50_ms": {key: stages[key]["p50_ms"] for key in _P15_TIMINGS},
        }
    except (KeyError, IndexError, TypeError) as exc:
        raise EvidenceError("missing or malformed P15 resource pair or wake stage summary") from exc
    _validate_p15_summary(summary)
    return summary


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
        rehearsal = asyncio.run(run_rehearsal(mode="simulated"))
        report = build_comparison_report(rehearsal, p15_summary)
        text = json.dumps(report, indent=2, allow_nan=False)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"P18 evidence: {exc}\n")
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
