import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from sleepi.admission import Admission, AdmissionError, Reservation, storage, validate

from .startup_provider import Provider


class StartupContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rc = json.loads(
            (Path(__file__).parents[1] / "docs/startup-v1.json").read_text()
        )
        self.provider = Provider()
        self.assertEqual(self.provider.respond(self.rc["begin"], 0), self.rc["ready"])

    def test_examples(self):
        rc = self.rc
        p = self.provider
        p.holder = "busy"
        p.expires = 1
        self.assertEqual(p.respond(rc["acquire"], 0), rc["retry"])
        self.assertEqual(validate(rc["retry"], 15000), 250)
        self.assertEqual(p.respond(rc["acquire"], 1), rc["grant"])
        self.assertEqual(validate(rc["grant"], 15000), 0)
        self.assertEqual(p.respond(rc["acquire"], 2)["remaining_ms"], 14000)
        self.assertEqual(p.respond(rc["release"], 2, peer=2), rc["expired"])
        for _ in range(2):
            self.assertEqual(p.respond(rc["release"], 2), rc["released"])
        self.assertEqual(p.respond(rc["acquire"], 2), rc["expired"])
        self.assertIsNone(p.holder)
        with self.assertRaises(AdmissionError):
            validate(rc["unavailable"], 15000)

    def test_invalid(self):
        acquire = self.rc["acquire"]
        for change in [
            {"version": 2},
            {"request_id": None},
            {"ttl_s": 0},
            {"ttl_s": 61},
            {"ram_bytes": True},
            {"storage": {}},
        ]:
            req = acquire | {"params": acquire["params"] | change}
            self.assertEqual(self.provider.respond(req, 0)["status"], "invalid")
            self.assertIsNone(self.provider.holder)
        grant = self.provider.respond(acquire, 0)
        for change in [
            {"remaining_ms": 0},
            {"remaining_ms": True},
            {"remaining_ms": 15001},
            {"reason": ""},
            {"status": "retry", "retry_ms": -1},
            {"status": "expired"},
        ]:
            with self.assertRaises(AdmissionError):
                validate(grant | change, 15000)
        self.assertEqual(self.provider.respond(acquire, 15), self.rc["expired"])
        self.assertIsNone(self.provider.holder)

    async def test_prelaunch_checks(self):
        with TemporaryDirectory() as directory:
            config = Admission("test", 1, 1, directory, 1024)
            inode, observed = storage(config)
            req = self.rc["acquire"]["params"] | {"storage": observed}
            grant = Reservation(config, req, inode, float("inf"))
            with patch(
                "sleepi.admission.exchange", AsyncMock(return_value=self.rc["grant"])
            ):
                await grant.confirm(1)
                for change in (
                    {"available_bytes": 0},
                    {"mount_id": -1},
                    {"root_filesystem": -1},
                    {"root_available_bytes": 0},
                ):
                    with (
                        patch(
                            "sleepi.admission.storage",
                            return_value=(inode, observed | change),
                        ),
                        self.assertRaises(AdmissionError),
                    ):
                        await grant.confirm(1)
                with (
                    patch("sleepi.admission.monotonic", side_effect=[0, 15]),
                    self.assertRaises(AdmissionError),
                ):
                    await grant.confirm(1)
