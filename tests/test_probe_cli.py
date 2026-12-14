import json
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    ProbeServer,
    check,
    command_probe,
    reports,
    service_config,
    write_config,
)

ZERO = '{"idle_seconds": 0}'


class ProbeCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / "argv probe count"
        self.server = self.enterContext(ProbeServer())
        self.command = service_config("command")
        self.http = service_config("http")
        self.http["idle"].update(probe=self.server.probe, timeout_seconds=1)

    def run_probes(
        self, payload=ZERO, *, command_status=0, command_delay=0, reverse=False
    ):
        self.command["idle"].update(
            probe=command_probe(
                self.log, payload, status=command_status, delay=command_delay
            ),
            timeout_seconds=1,
        )
        self.log.unlink(missing_ok=True)
        self.server.requests.clear()
        services = [self.http, self.command] if reverse else [self.command, self.http]
        write_config(self.root, services)
        result = check(self.root)
        self.assertEqual(
            [r["id"] for r in reports(result)], [s["id"] for s in services]
        )
        self.assertEqual(self.log.read_bytes(), b"probe\n")
        self.assertEqual(self.server.requests, ["/idle"])
        return result, {report["id"]: report for report in reports(result)}

    def assert_probe_error(self, result, by_id, service, kind, message):
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIsNone(by_id[service]["idle_seconds"])
        self.assertEqual(by_id[service]["probe_error"]["kind"], kind)
        self.assertIn(message, by_id[service]["probe_error"]["message"])
        self.assertIn(f"service '{service}': probe {kind}", result.stderr)
        healthy = "http" if service == "command" else "command"
        self.assertEqual(by_id[healthy]["idle_seconds"], 0)
        self.assertIsNone(by_id[healthy]["probe_error"])

    def test_one_attempt_and_exact_values_for_both_transports(self):
        for command, http in ((0, 41), (39, 0)):
            with self.subTest(command=command, http=http):
                self.server.body = json.dumps({"idle_seconds": http}).encode()
                result, by_id = self.run_probes(
                    json.dumps(
                        {"idle_seconds": command, "label": "two words; $literal"}
                    )
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(by_id["command"]["idle_seconds"], command)
                self.assertEqual(by_id["http"]["idle_seconds"], http)
                self.assertIsNone(by_id["command"]["probe_error"])
                self.assertIsNone(by_id["http"]["probe_error"])

    def test_command_failure_in_both_service_orders(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                result, by_id = self.run_probes(command_status=17, reverse=reverse)
                self.assert_probe_error(result, by_id, "command", "failed", "status 17")

    def test_http_failure_in_both_service_orders(self):
        self.server.status = 503
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                result, by_id = self.run_probes(reverse=reverse)
                self.assert_probe_error(result, by_id, "http", "failed", "status 503")

    def test_http_does_not_follow_redirects(self):
        self.server.status = 302
        result, by_id = self.run_probes()
        self.assert_probe_error(result, by_id, "http", "failed", "status 302")

    def test_command_timeout(self):
        result, by_id = self.run_probes(command_delay=2)
        self.assert_probe_error(result, by_id, "command", "timeout", "(1s)")

    def test_http_timeout_before_headers(self):
        self.server.delay = 2
        result, by_id = self.run_probes(reverse=True)
        self.assert_probe_error(result, by_id, "http", "timeout", "(1s)")

    def test_http_timeout_while_reading_body(self):
        self.server.chunk_delay = 0.15
        result, by_id = self.run_probes()
        self.assert_probe_error(result, by_id, "http", "timeout", "(1s)")

    def test_command_malformed_observations(self):
        for payload in (
            "{",
            "{}",
            '{"idle_seconds":-1}',
            '{"idle_seconds":0,"idle_seconds":300}',
            '{"idle_seconds":0.5}',
            '{"idle_seconds":"0"}',
            '{"idle_seconds":false}',
            '{"idle_seconds":0,"extra":NaN}',
        ):
            with self.subTest(payload=payload):
                result, by_id = self.run_probes(payload)
                self.assert_probe_error(
                    result, by_id, "command", "malformed", "idle_seconds"
                )

    def test_http_malformed_observations(self):
        for payload in (
            b"{",
            b"{}",
            b'{"idle_seconds":-1}',
            b'{"idle_seconds":0,"idle_seconds":300}',
            b'{"idle_seconds":0.5}',
            b'{"idle_seconds":"0"}',
            b'{"idle_seconds":false}',
            b"\xff",
        ):
            with self.subTest(payload=payload):
                self.server.body = payload
                result, by_id = self.run_probes()
                self.assert_probe_error(
                    result, by_id, "http", "malformed", "idle_seconds"
                )
