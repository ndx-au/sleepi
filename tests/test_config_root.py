import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.daemon_support import listen_address
from tests.support import CLI, reports, service_config, write_config
from tests.test_tui import terminal

REPO = Path(__file__).resolve().parents[1]
WRAPPER = REPO / "scripts" / "sleepi-system"


def _service(service_id, listen, probe):
    service = service_config(service_id)
    service["listen"] = listen
    service["on_boot"] = "asleep"
    service["ready"]["absent_probe"] = {
        "argv": [sys.executable, "-c", "raise SystemExit(0)"]
    }
    service["idle"]["probe"] = {"type": "command", "argv": probe}
    return service


class ConfigRoot(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.workdir = self.root / "workdir"
        self.runtime = self.root / "runtime"
        self.marker = self.root / "legacy-probe"
        for path in (self.home / ".sleepi", self.workdir, self.runtime):
            path.mkdir(parents=True)
        self.user_listen = listen_address()
        self.legacy_listen = listen_address()
        self.explicit_listen = listen_address()
        quiet = [sys.executable, "-c", "print('{\"idle_seconds\": 5}')"]
        legacy_probe = [
            sys.executable,
            "-c",
            (
                "from pathlib import Path; "
                f"Path({str(self.marker)!r}).write_text('hit'); "
                "print('{\"idle_seconds\": 5}')"
            ),
        ]
        write_config(
            self.home / ".sleepi",
            [_service("user-scope", self.user_listen, quiet)],
            "config.json",
        )
        write_config(
            self.workdir,
            [_service("legacy-cwd", self.legacy_listen, legacy_probe)],
        )
        write_config(
            self.root,
            [_service("explicit-file", self.explicit_listen, quiet)],
            "explicit.json",
        )
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["XDG_RUNTIME_DIR"] = str(self.runtime)
        self.env["PYTHONUNBUFFERED"] = "1"

    def run_check(self, *args):
        return subprocess.run(
            [CLI, "--check", *args],
            check=False,
            cwd=self.workdir,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=12,
        )

    def test_unmarked_commands_use_the_user_file_from_another_directory(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([report["id"] for report in reports(result)], ["user-scope"])
        self.assertFalse(self.marker.exists())

        with terminal([str(CLI), "tui"], cwd=self.workdir, env=self.env) as (
            term,
            process,
        ):
            screen = term.read()
            term.enter("q")
            self.assertEqual(process.wait(timeout=5), 0)
        self.assertIn("user-scope", screen)
        self.assertNotIn("legacy-cwd", screen)
        self.assertFalse(self.marker.exists())

        listen = listen_address()
        dashboard = subprocess.Popen(
            [CLI, "dashboard", "--listen", listen],
            cwd=self.workdir,
            env=self.env,
        )
        self.addCleanup(dashboard.terminate)
        body = self._dashboard(listen)
        dashboard.terminate()
        dashboard.wait(timeout=5)
        self.assertEqual([row["id"] for row in body["services"]], ["user-scope"])

        log = self.root / "daemon.err"
        self._daemon_log = log.open("wb")
        self.addCleanup(self._daemon_log.close)
        daemon = subprocess.Popen(
            [CLI],
            cwd=self.workdir,
            env=self.env,
            stdout=self._daemon_log,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(daemon.terminate)
        page = self._text(f"http://{self.user_listen}/", "Service is asleep")
        daemon.terminate()
        daemon.wait(timeout=5)
        self.assertIn("Service is asleep", page)
        host, port = self.legacy_listen.rsplit(":", 1)
        with self.assertRaises(OSError):
            socket.create_connection((host, int(port)), timeout=0.2)
        self.assertTrue((self.home / ".sleepi" / "config.json.state").is_dir())
        self.assertFalse((self.workdir / "sleepi.json.state").exists())
        self.assertFalse(self.marker.exists())

    def test_explicit_config_selects_each_file(self):
        selected = {
            str(self.home / ".sleepi" / "config.json"): "user-scope",
            str(self.workdir / "sleepi.json"): "legacy-cwd",
            str(self.root / "explicit.json"): "explicit-file",
        }
        for path, service_id in selected.items():
            with self.subTest(path=path):
                result = self.run_check("--config", path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    [report["id"] for report in reports(result)], [service_id]
                )

    def test_missing_user_default_reports_the_full_path_before_probes(self):
        (self.home / ".sleepi" / "config.json").unlink()
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        expected = str((self.home / ".sleepi" / "config.json").resolve())
        self.assertIn(f"configuration file not found: {expected}", result.stderr)
        self.assertFalse(self.marker.exists())

    def test_unreadable_selected_config_is_a_config_error(self):
        if os.geteuid() == 0:
            self.skipTest("root can stat a mode 000 directory")
        blocked = self.root / "blocked"
        blocked.mkdir()
        target = blocked / "config.json"
        target.write_text("{}\n", encoding="utf-8")
        expected = str(target.resolve())
        blocked.chmod(0)
        self.addCleanup(blocked.chmod, 0o755)
        result = subprocess.run(
            [CLI, "--check", "--config", expected],
            check=False,
            cwd=self.workdir,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=12,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("sleepi: config error:", result.stderr)
        self.assertIn(expected, result.stderr)
        self.assertNotIn("not found", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.marker.exists())

    def test_system_wrapper_inserts_the_system_path_and_a_later_flag_wins(self):
        stub = self.root / "stub.sh"
        stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n", encoding="utf-8")
        stub.chmod(0o755)
        inserted = subprocess.run(
            [WRAPPER, "tui"],
            check=False,
            env={**self.env, "SLEEPI_BIN": str(stub)},
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(inserted.returncode, 0, inserted.stderr)
        self.assertEqual(
            inserted.stdout.splitlines(),
            ["--config", "/etc/sleepi/config.json", "tui"],
        )
        chosen = self.root / "explicit.json"
        result = subprocess.run(
            [WRAPPER, "--config", str(chosen), "--check"],
            check=False,
            cwd=self.workdir,
            env={**self.env, "SLEEPI_BIN": str(CLI)},
            capture_output=True,
            text=True,
            timeout=12,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [report["id"] for report in reports(result)], ["explicit-file"]
        )

    def _dashboard(self, listen):
        url = f"http://{listen}/api/status?poll=rootcheck"
        deadline = time.monotonic() + 5
        while True:
            try:
                with urllib.request.urlopen(url, timeout=1) as response:
                    return json.load(response)
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if time.monotonic() > deadline or self._dead_dashboard():
                    raise
                time.sleep(0.05)

    def _dead_dashboard(self):
        return False

    def _text(self, url, needle=None):
        deadline = time.monotonic() + 5
        last = ""
        while True:
            try:
                with urllib.request.urlopen(url, timeout=1) as response:
                    last = response.read().decode()
            except urllib.error.HTTPError as exc:
                last = exc.read().decode()
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                last = ""
            if last and (needle is None or needle in last):
                return last
            if time.monotonic() > deadline:
                log = self.root / "daemon.err"
                detail = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
                raise AssertionError(f"{last}\n{detail}")
            time.sleep(0.05)
