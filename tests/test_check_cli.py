import json
import socket
import sys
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


class OfflineCheckCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = self.enterContext(ProbeServer())
        self.command = service_config("command")
        self.http = service_config("http")
        self.http["listen"] = "127.0.0.1:8082"
        self.http["idle"].update(
            probe=self.server.probe, after_seconds=42, veto_inflight_requests=False
        )
        self.http["wake"] = {"min_awake_seconds": 13}
        self.probe_log = self.root / "probe.calls"

    def configure(self, command_seconds, http_seconds, *, command_status=0):
        self.command["idle"]["probe"] = command_probe(
            self.probe_log,
            json.dumps({"idle_seconds": command_seconds}),
            status=command_status,
        )
        self.server.body = json.dumps({"idle_seconds": http_seconds}).encode()
        write_config(self.root, [self.command, self.http])

    def healthy_reports(self, command_seconds, http_seconds):
        self.configure(command_seconds, http_seconds)
        result = check(self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        records = reports(result)
        self.assertEqual(
            [(r["id"], r["idle_seconds"]) for r in records],
            [("command", command_seconds), ("http", http_seconds)],
        )
        return records

    def test_below_threshold_defers_for_both_transports(self):
        for report in self.healthy_reports(1799, 41):
            with self.subTest(service=report["id"]):
                self.assertEqual(report["decision"], "defer")
                self.assertIn("below the threshold", report["decision_reasons"][0])
                self.assertEqual(report["remaining_min_awake_seconds"], "unknown")
                veto_status = (
                    "unknown" if report["id"] == "command" else "not_applicable"
                )
                self.assertEqual(report["request_veto_active"], veto_status)

    def test_exact_threshold_is_conditional_for_both_transports(self):
        for report in self.healthy_reports(1800, 42):
            with self.subTest(service=report["id"]):
                self.assertEqual(report["decision"], "conditional")
                conditions = ["Minimum-awake interval must have expired."]
                if report["id"] == "command":
                    conditions.append("No in-flight HTTP request may veto shutdown.")
                self.assertEqual(report["decision_reasons"], conditions)

    def test_zero_threshold_distinguishes_active_from_idle_for_both_transports(self):
        self.command["idle"]["after_seconds"] = 0
        self.http["idle"]["after_seconds"] = 0
        del self.http["wake"]
        for observed, decision in ((0, "defer"), (1, "conditional")):
            for report in self.healthy_reports(observed, observed):
                with self.subTest(service=report["id"], observed=observed):
                    self.assertEqual(report["idle_after_seconds"], 0)
                    self.assertEqual(report["min_awake_seconds"], 0)
                    self.assertIsNone(report["probe_error"])
                    self.assertEqual(report["decision"], decision)

    def test_reports_configured_values_and_unknown_observations(self):
        expected = {
            "command": (1800, 1800, True, "unknown", "unknown"),
            "http": (42, 13, False, "unknown", "not_applicable"),
        }
        fields = (
            "idle_after_seconds",
            "min_awake_seconds",
            "veto_inflight_requests",
            "remaining_min_awake_seconds",
            "request_veto_active",
        )
        for report in self.healthy_reports(1800, 42):
            with self.subTest(service=report["id"]):
                for field in fields:
                    self.assertIn(field, report)
                self.assertEqual(
                    tuple(report[field] for field in fields), expected[report["id"]]
                )
                self.assertIs(
                    report["veto_inflight_requests"], expected[report["id"]][2]
                )

    def test_failed_probe_defers_with_a_diagnostic(self):
        self.configure(1800, 42, command_status=7)
        result = check(self.root)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(
            "service 'command': probe failed: command exited with status 7",
            result.stderr,
        )
        failed, healthy = reports(result)
        self.assertIsNone(failed["idle_seconds"])
        self.assertEqual(
            failed["probe_error"],
            {"kind": "failed", "message": "command exited with status 7"},
        )
        self.assertEqual(failed["decision"], "defer")
        self.assertEqual(failed["decision_reasons"], ["Idle probe failed."])
        self.assertEqual(healthy["idle_seconds"], 42)
        self.assertEqual(healthy["decision"], "conditional")

    def test_invalid_config_does_not_run_probes(self):
        self.configure(1800, 42)
        self.http["idle"]["after_seconds"] = -1
        write_config(self.root, [self.command, self.http])
        result = check(self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("service 'http'.idle.after_seconds", result.stderr)
        self.assertFalse(self.probe_log.exists())
        self.assertEqual(self.server.requests, [])

    def test_upstream_fragment_rejects_config_before_probing(self):
        for fragment in ("#label", "#"):
            with self.subTest(fragment=fragment):
                self.http["upstream"] = f"http://127.0.0.1:8081/{fragment}"
                self.configure(1800, 42)
                result = check(self.root)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("config error", result.stderr)
                self.assertIn("service 'http'.upstream", result.stderr)
                self.assertIn("without a fragment", result.stderr)
                self.assertFalse(self.probe_log.exists())
                self.assertEqual(self.server.requests, [])

    def test_encoded_upstream_hash_is_accepted(self):
        self.http["upstream"] = "http://127.0.0.1:8081/%23"
        self.healthy_reports(1800, 42)
        self.assertEqual(self.probe_log.read_bytes(), b"probe\n")
        self.assertEqual(self.server.requests, ["/idle"])

    def assert_holder_responds(self, holder):
        with (
            socket.create_connection(holder.getsockname(), timeout=2) as client,
            holder.accept()[0] as connection,
            client.makefile("rb") as stream,
        ):
            connection.sendall(b"held")
            self.assertEqual(stream.read(4), b"held")

    def assert_check_is_read_only(self, *, seed_state, command_status):
        holder = self.enterContext(socket.create_server(("127.0.0.1", 0)))
        holder.settimeout(2)
        self.assert_holder_responds(holder)
        host, port = holder.getsockname()
        self.command["listen"] = f"{host}:{port}"

        hook_log = self.root / "lifecycle.calls"
        hook_log.write_bytes(b"start\nstop\n")
        for action in ("start", "stop"):
            self.command[action] = {
                "argv": [
                    sys.executable,
                    "-c",
                    (
                        "from pathlib import Path\n"
                        "import sys\n"
                        "with Path(sys.argv[1]).open('a') as log:\n"
                        "    print(sys.argv[2], file=log)\n"
                    ),
                    str(hook_log),
                    action,
                ]
            }
            self.http[action] = self.command[action]

        state = self.root / "sleepi.state.json"
        if seed_state:
            state.write_bytes(b'{ "command": "awake" }\n')
        self.configure(1800, 42, command_status=command_status)
        before = {
            path.name: path.read_bytes()
            for path in self.root.iterdir()
            if path != self.probe_log
        }
        result = check(self.root)
        self.assert_holder_responds(holder)
        self.assertEqual(result.returncode, int(command_status != 0), result.stderr)
        self.assertEqual(self.probe_log.read_bytes(), b"probe\n")
        self.assertEqual(self.server.requests, ["/idle"])
        self.assertEqual(hook_log.read_bytes(), b"start\nstop\n")
        self.assertIs(state.exists(), seed_state)
        after = {
            path.name: path.read_bytes()
            for path in self.root.iterdir()
            if path != self.probe_log
        }
        self.assertEqual(after, before)

    def test_healthy_check_preserves_seeded_state(self):
        self.assert_check_is_read_only(seed_state=True, command_status=0)

    def test_healthy_check_does_not_create_state(self):
        self.assert_check_is_read_only(seed_state=False, command_status=0)

    def test_failed_check_preserves_seeded_state(self):
        self.assert_check_is_read_only(seed_state=True, command_status=7)

    def test_failed_check_does_not_create_state(self):
        self.assert_check_is_read_only(seed_state=False, command_status=7)
