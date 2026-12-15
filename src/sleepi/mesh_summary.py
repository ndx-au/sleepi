"""Versioned Sleepi aggregate for opt-in mesh publication.

Sleepi owns only the local ``providers.sleepi`` document. NDU owns meshd,
discovery and release assembly. Pin framing at revision 09d0941.
"""

from __future__ import annotations

from time import monotonic_ns
from typing import Any

NDU_PROTOCOL_PIN = "09d0941"
MESH_SUMMARY_VERSION = 1
PROVIDER_NAME = "sleepi"
PROVIDER_FIELDS = frozenset({"age_ms", "awake", "asleep"})

# NDU draft: five-second samples; stale after three missed intervals.
SAMPLE_INTERVAL_MS = 5_000
STALE_AFTER_MS = 3 * SAMPLE_INTERVAL_MS
EXPIRE_AFTER_MS = 12 * SAMPLE_INTERVAL_MS

# Lifecycle buckets for aggregate counters. Missing/unreachable stay unknown.
ASLEEP_STATES = frozenset({"asleep"})
AWAKE_STATES = frozenset({"ready", "starting", "stopping", "checking", "failed"})

FORBIDDEN_KEYS = frozenset(
    {
        "id",
        "name",
        "names",
        "service",
        "services",
        "listen",
        "port",
        "ports",
        "url",
        "urls",
        "upstream",
        "path",
        "paths",
        "argv",
        "command",
        "queue",
        "queues",
        "action",
        "actions",
        "wake",
        "cancel",
        "sleep",
        "hostname",
        "address",
        "addresses",
        "token",
        "tokens",
        "journal",
        "environment",
        "env",
        "peer",
        "session",
    }
)


class MeshSummaryError(ValueError):
    """Aggregate export failed closed for privacy or shape reasons."""


def classify_bucket(state: Any) -> str | None:
    """Return ``awake``, ``asleep``, or None when the observation is unknown."""
    if state in ASLEEP_STATES:
        return "asleep"
    if state in AWAKE_STATES:
        return "awake"
    return None


def provider_from_rows(
    rows: list[dict],
    *,
    now_ns: int | None = None,
    sampled_ns: int | None = None,
) -> dict | None:
    """Build a privacy-safe Sleepi provider sample, or None when unknown.

    Any unreachable, unsupported or otherwise unclassifiable row makes the
    whole fleet sample unknown. Missing must never become zero counts.
    """
    if not rows:
        return None
    awake = 0
    asleep = 0
    newest = None
    for row in rows:
        if not isinstance(row, dict):
            return None
        bucket = classify_bucket(row.get("state"))
        if bucket is None:
            return None
        if bucket == "awake":
            awake += 1
        else:
            asleep += 1
        observed = row.get("observed_ns")
        if type(observed) is int:
            newest = observed if newest is None else max(newest, observed)
    clock = now_ns if now_ns is not None else monotonic_ns()
    sample = sampled_ns if sampled_ns is not None else newest
    if sample is None:
        sample = clock
    age_ms = max(0, (clock - sample) // 1_000_000)
    return redact_provider({"age_ms": age_ms, "awake": awake, "asleep": asleep})


def redact_provider(candidate: Any) -> dict:
    """Accept only ``age_ms`` / ``awake`` / ``asleep``. Fail closed otherwise."""
    if not isinstance(candidate, dict):
        raise MeshSummaryError("provider must be an object")
    unknown = set(candidate) - PROVIDER_FIELDS
    forbidden = unknown & FORBIDDEN_KEYS
    if forbidden or unknown:
        raise MeshSummaryError(
            "provider exposes forbidden or unknown fields: "
            + ", ".join(sorted(unknown))
        )
    age_ms = candidate.get("age_ms")
    awake = candidate.get("awake")
    asleep = candidate.get("asleep")
    if type(age_ms) is not int or age_ms < 0:
        raise MeshSummaryError("age_ms must be a nonnegative integer")
    if type(awake) is not int or awake < 0:
        raise MeshSummaryError("awake must be a nonnegative integer")
    if type(asleep) is not int or asleep < 0:
        raise MeshSummaryError("asleep must be a nonnegative integer")
    return {"age_ms": age_ms, "awake": awake, "asleep": asleep}


def freshness(provider: dict | None, *, now_age_ms: int | None = None) -> str:
    """Classify a provider sample: live, stale, expired or unknown."""
    if provider is None:
        return "unknown"
    try:
        sample = redact_provider(provider)
    except MeshSummaryError:
        return "unknown"
    age = now_age_ms if now_age_ms is not None else sample["age_ms"]
    if age > EXPIRE_AFTER_MS:
        return "expired"
    if age > STALE_AFTER_MS:
        return "stale"
    return "live"


def export_document(
    rows: list[dict],
    *,
    now_ns: int | None = None,
    sampled_ns: int | None = None,
) -> dict:
    """Build a versioned summary document with an optional Sleepi provider."""
    provider = provider_from_rows(rows, now_ns=now_ns, sampled_ns=sampled_ns)
    providers: dict[str, dict] = {}
    if provider is not None and freshness(provider) == "live":
        providers[PROVIDER_NAME] = provider
    return {"version": MESH_SUMMARY_VERSION, "providers": providers}


def consumer_counts(document: Any) -> tuple[str, int | None, int | None]:
    """Return (freshness, awake, asleep). Missing/stale never look like zeros."""
    if not isinstance(document, dict):
        return "unknown", None, None
    version = document.get("version")
    if type(version) is not int or version != MESH_SUMMARY_VERSION:
        return "unknown", None, None
    providers = document.get("providers")
    if not isinstance(providers, dict):
        return "unknown", None, None
    if PROVIDER_NAME not in providers:
        return "unknown", None, None
    provider = providers.get(PROVIDER_NAME)
    state = freshness(provider if isinstance(provider, dict) else None)
    if state != "live":
        return state, None, None
    assert isinstance(provider, dict)
    sample = redact_provider(provider)
    return "live", sample["awake"], sample["asleep"]
