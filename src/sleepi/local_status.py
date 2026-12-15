"""Versioned local operator status for Ops Man and other local consumers.

This is Sleepi's local status schema. It is not an NDU mesh aggregate frame.
Mesh publication remains P14. Pin NDU protocol framing context at revision
09d0941 (protocol/README.md, protocol/examples/summary.json) for suite
vocabulary only.
"""

from __future__ import annotations

LOCAL_STATUS_SCHEMA = 1
NDU_PROTOCOL_PIN = "09d0941"

LIFECYCLE_STATES = frozenset(
    {
        "checking",
        "asleep",
        "starting",
        "ready",
        "failed",
        "stopping",
        "unavailable",
    }
)


def pending_wait_eligible(wait) -> bool:
    """Return True only for an explicit true. Missing/null/false are not eligible."""
    return isinstance(wait, dict) and wait.get("cancellation_eligible") is True


def classify_status(row) -> str:
    """Consumer action for a status document: accept, unknown, or reject."""
    if not isinstance(row, dict):
        return "reject"
    schema = row.get("schema")
    freshness = row.get("freshness")
    state = row.get("state")
    if freshness == "unsupported" or state == "unsupported":
        return "unknown"
    if type(schema) is not int or schema != LOCAL_STATUS_SCHEMA:
        return "unknown"
    if state == "unreachable" or freshness == "unknown":
        return "unknown"
    if state not in LIFECYCLE_STATES:
        return "reject"
    wait = row.get("pending_wait")
    if wait is None:
        return "accept"
    if not isinstance(wait, dict):
        return "reject"
    if "cancellation_eligible" not in wait:
        return "reject"
    eligible = wait.get("cancellation_eligible")
    if eligible is not None and type(eligible) is not bool:
        return "reject"
    if (
        not isinstance(wait.get("identity"), str)
        or not wait["identity"]
        or type(wait.get("generation")) is not int
        or wait["generation"] < 1
        or not isinstance(wait.get("reason"), str)
        or type(wait.get("expires_ns")) is not int
    ):
        return "reject"
    return "accept"


def classify_cancel(request, current_wait) -> str:
    """Consumer-facing cancel outcome against a revalidated wait snapshot."""
    if not isinstance(request, dict):
        return "reject"
    identity = request.get("wait_identity")
    generation = request.get("wait_generation")
    if not isinstance(identity, str) or type(generation) is not int:
        return "reject"
    if not isinstance(current_wait, dict):
        return "reject"
    if current_wait.get("identity") != identity:
        return "reject"
    if current_wait.get("generation") != generation:
        return "reject"
    if current_wait.get("cancellation_eligible") is not True:
        return "reject"
    return "accept"
