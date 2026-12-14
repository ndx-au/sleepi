import json
import unittest
from pathlib import Path

from sleepi.admission import AdmissionError, validate

from .startup_provider import Provider


class StartupContract(unittest.TestCase):
    def test_examples(self):
        provider = Provider()
        examples = Path(__file__).parents[1] / "docs/startup-v1.json"
        for now, message, expected in json.loads(examples.read_text()):
            self.assertEqual(provider.respond(message, now), expected)
            if message["op"] == "acquire" and expected["status"] != "expired":
                self.assertEqual(
                    validate(expected, message["ttl_ms"]), expected.get("retry_ms", 0)
                )

    def test_invalid(self):
        provider = Provider()
        acquire = {
            "version": "startup.v1",
            "op": "acquire",
            "request_id": "a",
            "ttl_ms": 6000,
            "service": "a",
            "memory_bytes": 1024,
        }
        for change in [
            {"version": "startup.v2"},
            {"request_id": None},
            {"ttl_ms": 0},
            {"ttl_ms": 3600001},
            {"memory_bytes": True},
        ]:
            self.assertEqual(provider.respond(acquire | change, 0)["status"], "invalid")
            self.assertIsNone(provider.holder)
        grant = provider.respond(acquire, 0)
        for change in [
            {"ttl_ms": 0},
            {"ttl_ms": True},
            {"ttl_ms": 6001},
            {"reason": ""},
            {"status": "retry", "retry_ms": -1},
            {"status": "expired"},
        ]:
            with self.assertRaises(AdmissionError):
                validate(grant | change, 6000)
        # Repeating a request must never extend its original deadline.
        self.assertEqual(provider.respond(acquire, 1)["ttl_ms"], 5000)
        self.assertEqual(provider.respond(acquire, 6)["status"], "expired")
