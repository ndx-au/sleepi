import tempfile
import unittest
from pathlib import Path

from tests.support import check, reports, service_config, write_config


class ConfigCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_fixture_file_selects_both_services(self):
        write_config(self.root, [service_config("first"), service_config("second")])
        result = check(self.root, "--config", "sleepi.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [report["id"] for report in reports(result)], ["first", "second"]
        )

    def test_explicit_config_takes_precedence(self):
        write_config(self.root, [service_config("default")])
        write_config(self.root, [service_config("chosen")], "explicit.json")
        result = check(self.root, "--config", "explicit.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([report["id"] for report in reports(result)], ["chosen"])

    def test_missing_or_invalid_explicit_file_cannot_fall_back(self):
        write_config(self.root, [service_config("default")])
        (self.root / "broken.json").write_text("{", encoding="utf-8")
        for filename in ("missing.json", "broken.json"):
            with self.subTest(filename=filename):
                result = check(self.root, "--config", filename)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("config error", result.stderr)
                self.assertIn(filename, result.stderr)

    def test_missing_fixture_file(self):
        result = check(self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("configuration file not found", result.stderr)
        self.assertIn(str((self.root / "sleepi.json").resolve()), result.stderr)
        self.assertIn("config error", result.stderr)

    def test_invalid_json(self):
        (self.root / "sleepi.json").write_text("{", encoding="utf-8")
        result = check(self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("config error", result.stderr)
        self.assertIn("line 1", result.stderr)

    def test_invalid_field_and_duplicate_ids(self):
        bad = service_config("bad")
        bad["idle"]["after_seconds"] = True
        write_config(self.root, [service_config("valid"), bad])
        result = check(self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("service 'bad'.idle.after_seconds", result.stderr)

        write_config(self.root, [service_config("same"), service_config("same")])
        result = check(self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate service id 'same'", result.stderr)

    def test_defaults_and_per_service_overrides(self):
        inherited = service_config("inherits")
        inherited["idle"]["after_seconds"] = 42
        custom = service_config("custom")
        custom["idle"].update(after_seconds=21, veto_inflight_requests=False)
        custom["wake"] = {"min_awake_seconds": 0}
        write_config(self.root, [service_config("defaults"), inherited, custom])
        result = check(self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        by_id = {report["id"]: report for report in reports(result)}
        expected = {
            "defaults": (1800, 1800, True),
            "inherits": (42, 42, True),
            "custom": (21, 0, False),
        }
        for service_id, values in expected.items():
            with self.subTest(service=service_id):
                report = by_id[service_id]
                self.assertEqual(
                    (
                        report["idle_after_seconds"],
                        report["min_awake_seconds"],
                        report["veto_inflight_requests"],
                    ),
                    values,
                )
                self.assertIs(report["veto_inflight_requests"], values[2])
