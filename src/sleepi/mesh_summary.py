"""Versioned Sleepi aggregate for opt-in mesh publication.

Sleepi owns only the local ``providers.sleepi`` document. NDU owns meshd,
discovery and release assembly. Pin framing at revision 1a5dc00.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from time import monotonic_ns
from typing import Any, Callable

NDU_PROTOCOL_PIN = "1a5dc00"
NDU_PROTOCOL_REVISION = "1a5dc004c8489c1bc5ef3d9abee3db11901bd6a9"
MESH_SUMMARY_VERSION = 1
PROVIDER_NAME = "sleepi"
PROVIDER_FIELDS = frozenset({"age_ms", "awake", "asleep"})
MAX_FRAME_BYTES = 16 * 1024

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


def _extract_sample(
    rows: list[dict] | None,
    *,
    now_ns: int | None = None,
    sampled_ns: int | None = None,
    allow_empty: bool = False,
) -> tuple[int, int, int] | None:
    """Extract (captured_ns, awake, asleep) or None when unknown/absent."""
    if rows is None:
        return None
    clock = now_ns if now_ns is not None else monotonic_ns()
    if not rows:
        if not allow_empty:
            return None
        sample = sampled_ns if sampled_ns is not None else clock
        return sample, 0, 0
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
    sample = sampled_ns if sampled_ns is not None else newest
    if sample is None:
        sample = clock
    return sample, awake, asleep


def provider_from_rows(
    rows: list[dict] | None,
    *,
    now_ns: int | None = None,
    sampled_ns: int | None = None,
    allow_empty: bool = False,
) -> dict | None:
    """Build a privacy-safe Sleepi provider sample, or None when unknown.

    Any unreachable, unsupported or otherwise unclassifiable row makes the
    whole fleet sample unknown. Missing must never become zero counts.
    """
    clock = now_ns if now_ns is not None else monotonic_ns()
    extracted = _extract_sample(
        rows, now_ns=clock, sampled_ns=sampled_ns, allow_empty=allow_empty
    )
    if extracted is None:
        return None
    sample, awake, asleep = extracted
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
    rows: list[dict] | None,
    *,
    now_ns: int | None = None,
    sampled_ns: int | None = None,
    allow_empty: bool = False,
) -> dict:
    """Build a versioned summary document with an optional Sleepi provider."""
    provider = provider_from_rows(
        rows, now_ns=now_ns, sampled_ns=sampled_ns, allow_empty=allow_empty
    )
    providers: dict[str, dict] = {}
    if provider is not None and freshness(provider) == "live":
        providers[PROVIDER_NAME] = provider
    return {"version": MESH_SUMMARY_VERSION, "providers": providers}


def classify_summary_state(document: Any) -> tuple[str, int | None, int | None]:
    """Distinguish absent, stale, expired, empty, and live provider states."""
    if not isinstance(document, dict):
        return "absent", None, None
    version = document.get("version")
    if type(version) is not int or version != MESH_SUMMARY_VERSION:
        return "absent", None, None
    providers = document.get("providers")
    if not isinstance(providers, dict) or PROVIDER_NAME not in providers:
        return "absent", None, None
    provider = providers.get(PROVIDER_NAME)
    if not isinstance(provider, dict):
        return "absent", None, None
    state = freshness(provider)
    if state in ("stale", "expired"):
        return state, None, None
    if state != "live":
        return "absent", None, None
    sample = redact_provider(provider)
    if sample["awake"] == 0 and sample["asleep"] == 0:
        return "empty", 0, 0
    return "live", sample["awake"], sample["asleep"]


def consumer_counts(document: Any) -> tuple[str, int | None, int | None]:
    """Return (freshness, awake, asleep). Missing/stale never look like zeros."""
    state, awake, asleep = classify_summary_state(document)
    if state == "absent":
        return "unknown", None, None
    if state in ("stale", "expired"):
        return state, None, None
    return "live", awake, asleep


def encode_frame(document: dict) -> bytes:
    """Validate redaction and 16 KiB frame ceiling before wire emission."""
    if not isinstance(document, dict):
        raise MeshSummaryError("document must be an object")
    providers = document.get("providers")
    if isinstance(providers, dict) and PROVIDER_NAME in providers:
        redact_provider(providers[PROVIDER_NAME])
    encoded = json.dumps(document, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(encoded) > MAX_FRAME_BYTES:
        raise MeshSummaryError(
            f"mesh frame exceeds {MAX_FRAME_BYTES} byte ceiling: {len(encoded)}"
        )
    return encoded


@dataclass(frozen=True)
class AggregateSample:
    """Captured aggregate counts tied to their original monotonic timestamp."""

    captured_ns: int
    awake: int
    asleep: int

    def to_document(self, *, now_ns: int | None = None) -> dict:
        """Build a summary document preserving elapsed age from captured_ns."""
        clock = now_ns if now_ns is not None else monotonic_ns()
        age_ms = max(0, (clock - self.captured_ns) // 1_000_000)
        provider = redact_provider(
            {"age_ms": age_ms, "awake": self.awake, "asleep": self.asleep}
        )
        providers: dict[str, dict] = {}
        if freshness(provider) == "live":
            providers[PROVIDER_NAME] = provider
        return {"version": MESH_SUMMARY_VERSION, "providers": providers}


class AggregateExporter:
    """Bounded single-latest-frame exporter that preserves sample age on retry."""

    def __init__(self) -> None:
        self._latest: AggregateSample | None = None

    @property
    def queue_depth(self) -> int:
        return 1 if self._latest is not None else 0

    @property
    def latest_sample(self) -> AggregateSample | None:
        return self._latest

    def record_rows(
        self,
        rows: list[dict] | None,
        *,
        now_ns: int | None = None,
        sampled_ns: int | None = None,
        allow_empty: bool = False,
    ) -> AggregateSample | None:
        """Capture a new sample, or clear to absent when rows are unknown."""
        extracted = _extract_sample(
            rows, now_ns=now_ns, sampled_ns=sampled_ns, allow_empty=allow_empty
        )
        if extracted is None:
            self._latest = None
            return None
        captured_ns, awake, asleep = extracted
        self._latest = AggregateSample(
            captured_ns=captured_ns, awake=awake, asleep=asleep
        )
        return self._latest

    def export_pending(self, *, now_ns: int | None = None) -> dict:
        """Render the latest sample at now_ns without resetting captured_ns."""
        if self._latest is None:
            return {"version": MESH_SUMMARY_VERSION, "providers": {}}
        return self._latest.to_document(now_ns=now_ns)

    def try_export(
        self,
        transport: Callable[[bytes], bool | None],
        *,
        now_ns: int | None = None,
    ) -> tuple[bool, dict]:
        """Attempt wire export; retain original sample age on transient failure."""
        document = self.export_pending(now_ns=now_ns)
        frame = encode_frame(document)
        try:
            accepted = transport(frame)
        except Exception:
            return False, document
        if accepted is False:
            return False, document
        return True, document
