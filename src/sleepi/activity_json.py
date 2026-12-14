"""Decode activity evidence without silently choosing among conflicting values."""

import json


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("duplicate JSON field")
        fields[key] = value
    return fields


def _reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def read_activity_json(data: bytes):
    return json.loads(
        data, object_pairs_hook=_unique_fields, parse_constant=_reject_constant
    )
