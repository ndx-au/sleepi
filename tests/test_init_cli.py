"""P12 first-run init, recovery diagnostics, overwrite safety, and deferred mesh."""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from sleepi.config import load_config
from sleepi.init import WIKI_URL, classify_config

from .support import CLI

REPO = Path(__file__).resolve().parents[1]
NDU_SUMMARY = Path("/home/bilbo/code/ndu/protocol/examples/summary.json")
NDU_PIN = "09d0941"


def _listening_ports() -> set[int]:
    ports: set[int] = set()
    for family, path in (
        (socket.AF_INET, "/proc/net/tcp"),
        (socket.AF_INET6, "/proc/net/tcp6"),
    ):
        try:
            lines = Path(path).read_text(encoding="utf-8").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 4 or parts[3] != "0A":
                continue
            local = parts[1]
            port_hex = local.rsplit(":", 1)[-1]
            ports.add(int(port_hex, 16))
    return ports


def _process_cmdline_mentions(needle: str) -> list[str]:
    hits: list[str] = []
    proc = Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        text = raw.replace(b"\0", b" ").decode("utf-8", "replace")
        if needle in text:
            hits.append(text)
    return hits


class InitCLI(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix="sleepi-init-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "home"
        self.home.mkdir()
        self.workdir = Path(self.temp.name) / "workdir"
        self.workdir.mkdir()
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["PYTHONUNBUFFERED"] = "1"
        self.env.pop("SLEEPI_INIT_FAIL_AFTER", None)
        # Prefer the checkout kit so editable installs stay self-contained.
        self.env["SLEEPI_USER_KIT"] = str(REPO / "share" / "user-kit")
        self.env["SLEEPI_LAUNCHER"] = str(CLI)
        self.env["SLEEPI_PYTHON"] = sys.executable

    def run_sleepi(self, *args: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(CLI), *args],
            check=False,
            cwd=self.workdir,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def config_path(self) -> Path:
        return self.home / ".sleepi" / "config.json"

    def test_init_writes_validated_loopback_with_safe_atomic_layout(self):
        before_ports = _listening_ports()
        before_mesh = _process_cmdline_mentions("meshd")
        start_count = self.home / ".sleepi" / "svc" / "test" / "start.count"
        self.assertFalse(start_count.exists())

        result = self.run_sleepi("init")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        config = self.config_path()
        self.assertTrue(config.is_file())
        self.assertIn(str(config), result.stdout)
        self.assertIn(WIKI_URL, result.stdout)
        self.assertIn("Next command: sleepi", result.stdout)

        mode = stat.S_IMODE(config.stat().st_mode)
        self.assertEqual(mode, 0o600)
        root_mode = stat.S_IMODE((self.home / ".sleepi").stat().st_mode)
        self.assertEqual(root_mode, 0o700)

        services = load_config(config)
        self.assertEqual([service.id for service in services], ["test"])
        service = services[0]
        self.assertTrue(Path(service.start.argv[0]).is_absolute())
        self.assertTrue(str(service.start.argv[0]).startswith(str(self.home)))
        self.assertEqual(service.listen, "127.0.0.1:18766")

        helper = self.home / ".sleepi" / "svc" / "test" / "start.sh"
        self.assertEqual(stat.S_IMODE(helper.stat().st_mode), 0o700)
        self.assertIn(str(Path(sys.executable).resolve()), helper.read_text(encoding="utf-8"))
        notes = (self.home / ".sleepi" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(str(Path(CLI).resolve()), notes)

        self.assertFalse(start_count.exists())
        # Init must not bind the example front door or start mesh.
        self.assertNotIn(18766, _listening_ports() - before_ports)
        self.assertEqual(_process_cmdline_mentions("meshd"), before_mesh)

    def test_init_guide_and_four_state_recovery(self):
        guide = self.run_sleepi("init", "--guide")
        self.assertEqual(guide.returncode, 0, guide.stderr)
        expected = str(self.config_path().resolve())
        self.assertIn(expected, guide.stdout)
        self.assertIn("sleepi init", guide.stdout)
        self.assertIn(WIKI_URL, guide.stdout)
        self.assertFalse(self.config_path().exists())

        missing = self.run_sleepi("--check")
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(missing.stdout, "")
        self.assertIn("not found", missing.stderr)
        self.assertIn(expected, missing.stderr)
        self.assertIn("sleepi init", missing.stderr)
        self.assertIn(WIKI_URL, missing.stderr)
        self.assertNotIn("unreadable", missing.stderr)

        self.config_path().parent.mkdir(parents=True, exist_ok=True)
        self.config_path().write_text("{", encoding="utf-8")
        malformed = self.run_sleepi("--check")
        self.assertEqual(malformed.returncode, 1)
        self.assertEqual(malformed.stdout, "")
        self.assertIn("malformed", malformed.stderr)
        self.assertIn(expected, malformed.stderr)
        self.assertNotIn("not found", malformed.stderr)

        # Replace the broken file with a full init tree for the ready state.
        self.config_path().unlink()
        self.assertEqual(self.run_sleepi("init").returncode, 0)
        ready_guide = self.run_sleepi("init", "--guide")
        self.assertEqual(ready_guide.returncode, 0, ready_guide.stderr)
        self.assertIn("Configuration is ready", ready_guide.stdout)
        self.assertNotIn("Next command: sleepi init", ready_guide.stdout)
        self.assertIn("Next command: sleepi", ready_guide.stdout)
        ready_check = self.run_sleepi("--check")
        # Probe may fail if upstream is down; that is not first-run recovery.
        self.assertNotIn("not found", ready_check.stderr)
        self.assertNotIn("malformed", ready_check.stderr)
        self.assertNotIn("unreadable", ready_check.stderr)
        report = json.loads(ready_check.stdout.splitlines()[0])
        self.assertEqual(report["id"], "test")

        path = self.config_path()
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        unreadable = self.run_sleepi("--check")
        self.assertEqual(unreadable.returncode, 1)
        self.assertEqual(unreadable.stdout, "")
        self.assertIn("unreadable", unreadable.stderr)
        self.assertIn(expected, unreadable.stderr)
        self.assertNotIn("not found", unreadable.stderr)
        self.assertEqual(classify_config(path), "unreadable")

        bad_args = self.run_sleepi("not-a-command")
        self.assertEqual(bad_args.returncode, 2)
        self.assertIn(WIKI_URL, bad_args.stderr)
        self.assertIn("example: sleepi init", bad_args.stderr)

    def test_init_idempotent_cancel_safe_and_never_overwrites(self):
        first = self.run_sleepi("init")
        self.assertEqual(first.returncode, 0, first.stderr)
        config = self.config_path()
        before = {
            path: path.read_bytes()
            for path in (
                config,
                self.home / ".sleepi" / "AGENTS.md",
                self.home / ".sleepi" / "svc" / "test" / "start.sh",
            )
        }

        again = self.run_sleepi("init")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("unchanged:", again.stdout)
        for path, payload in before.items():
            self.assertEqual(path.read_bytes(), payload)

        marker = "\noperator-edit\n"
        config.write_text(config.read_text(encoding="utf-8") + marker, encoding="utf-8")
        helper = self.home / ".sleepi" / "svc" / "test" / "start.sh"
        helper.write_text(helper.read_text(encoding="utf-8") + marker, encoding="utf-8")
        notes = self.home / ".sleepi" / "AGENTS.md"
        notes.write_text(notes.read_text(encoding="utf-8") + marker, encoding="utf-8")
        edited = {path: path.read_text(encoding="utf-8") for path in (config, helper, notes)}

        refused = self.run_sleepi("init")
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assertIn("refusing to overwrite", refused.stderr)
        self.assertIn(str(helper), refused.stderr)
        self.assertIn("sleepi init --guide", refused.stderr)
        self.assertIn(WIKI_URL, refused.stderr)
        for path, text in edited.items():
            self.assertEqual(path.read_text(encoding="utf-8"), text)

        # Cancel / injected failure before publishing config leaves no ready file.
        fresh = Path(self.temp.name) / "cancel-home"
        fresh.mkdir()
        env = self.env.copy()
        env["HOME"] = str(fresh)
        target = fresh / ".sleepi" / "config.json"
        env["SLEEPI_INIT_FAIL_AFTER"] = str(target)
        cancelled = subprocess.run(
            [str(CLI), "init"],
            check=False,
            cwd=self.workdir,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(cancelled.returncode, 0)
        self.assertFalse(target.exists())
        # Helpers may exist; loader must not treat the tree as ready.
        self.assertEqual(classify_config(target), "missing")
        leftovers = list((fresh / ".sleepi").rglob(".sleepi-init-*"))
        self.assertEqual(leftovers, [])

    def test_bare_serve_check_and_ndu_deferred_activation(self):
        self.assertEqual(self.run_sleepi("init").returncode, 0)
        config = self.config_path()
        document = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(document["services"][0]["id"], "test")
        self.assertEqual(document["services"][0]["listen"], "127.0.0.1:18766")

        # Isolate from any host process already bound to the demo ports.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            front_port = sock.getsockname()[1]
        document["services"][0]["listen"] = f"127.0.0.1:{front_port}"
        config.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        services = load_config(config)
        self.assertEqual(services[0].listen, f"127.0.0.1:{front_port}")

        # Pin NDU summary shape for synthetic reference only (no live mesh).
        if NDU_SUMMARY.is_file():
            summary = json.loads(NDU_SUMMARY.read_text(encoding="utf-8"))
            self.assertEqual(summary["version"], 1)
            self.assertIn("sleepi", summary["providers"])
            self.assertEqual(
                set(summary["providers"]["sleepi"]), {"age_ms", "awake", "asleep"}
            )

        before_ports = _listening_ports()
        before_mesh = _process_cmdline_mentions("meshd")
        start_count = self.home / ".sleepi" / "svc" / "test" / "start.count"
        stop_count = self.home / ".sleepi" / "svc" / "test" / "stop.count"

        def counts() -> tuple[int, int]:
            starts = (
                len(start_count.read_text().splitlines()) if start_count.exists() else 0
            )
            stops = (
                len(stop_count.read_text().splitlines()) if stop_count.exists() else 0
            )
            return starts, stops

        before_counts = counts()
        state_dir = config.with_name(config.name + ".state")
        before_state = (
            {path: path.read_bytes() for path in state_dir.glob("*.json")}
            if state_dir.is_dir()
            else {}
        )

        check = self.run_sleepi("--check")
        self.assertTrue(check.stdout.strip(), check.stderr)
        report = json.loads(check.stdout.splitlines()[0])
        self.assertEqual(report["id"], "test")
        # Offline probe against a stopped upstream fails the probe path; still
        # must not mutate lifecycle counters or open mesh listeners.
        self.assertEqual(counts(), before_counts)
        after_state = (
            {path: path.read_bytes() for path in state_dir.glob("*.json")}
            if state_dir.is_dir()
            else {}
        )
        self.assertEqual(after_state, before_state)
        self.assertEqual(_process_cmdline_mentions("meshd"), before_mesh)
        self.assertNotIn(front_port, _listening_ports() - before_ports)

        log = self.home / "daemon.log"
        with log.open("wb") as stream:
            daemon = subprocess.Popen(
                [str(CLI)],
                cwd=self.workdir,
                env=self.env,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )
        try:
            asleep_body = None
            deadline = time.time() + 8
            while time.time() < deadline:
                if daemon.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{front_port}/", timeout=0.5
                    ) as response:
                        asleep_body = response.read().decode("utf-8", "replace")
                        if "asleep" in asleep_body.lower():
                            break
                except urllib.error.HTTPError as exc:
                    asleep_body = exc.read().decode("utf-8", "replace")
                    if "asleep" in asleep_body.lower():
                        break
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    pass
                time.sleep(0.05)
            self.assertIsNotNone(
                asleep_body, log.read_text(encoding="utf-8", errors="replace")
            )
            self.assertIn("asleep", asleep_body.lower())
            self.assertEqual(counts(), before_counts)
            self.assertEqual(_process_cmdline_mentions("meshd"), before_mesh)
            self.assertFalse(
                any("meshd" in hit for hit in _process_cmdline_mentions("meshd"))
            )
        finally:
            daemon.terminate()
            try:
                daemon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait(timeout=5)

        # Document deferred activation: ordinary paths never start mesh.
        self.assertEqual(NDU_PIN, "09d0941")


if __name__ == "__main__":
    unittest.main()
