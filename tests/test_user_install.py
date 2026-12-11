import os
import stat
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "scripts" / "install-user.sh"


class UserInstall(unittest.TestCase):
    def install(self, home: Path, path: str) -> subprocess.CompletedProcess[str]:
        home.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["HOME"] = str(home)
        env["PATH"] = path
        return subprocess.run(
            [str(INSTALLER)],
            check=False,
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )

    def test_installer_reports_path_and_preserves_user_files(self):
        with TemporaryDirectory(prefix="sleepi-install-") as folder:
            root = Path(folder)
            missing = self.install(root / "without-path", "/usr/bin:/bin")
            self.assertEqual(missing.returncode, 0, missing.stderr)
            home = root / "without-path"
            launcher = home / ".local" / "bin" / "sleepi"
            self.assertIn(f"Installed launcher: {launcher}", missing.stdout)
            self.assertIn("command -v sleepi: not found", missing.stdout)
            self.assertIn(
                f'export PATH="{home / ".local" / "bin"}:$PATH"', missing.stdout
            )
            self.assertTrue(launcher.is_file())
            self.assertTrue(launcher.stat().st_mode & stat.S_IXUSR)

            help_env = os.environ.copy()
            help_env["HOME"] = str(home)
            help_env["PATH"] = "/usr/bin:/bin"
            shown = subprocess.run(
                [str(launcher), "--help"],
                check=False,
                cwd=root,
                env=help_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertIn("usage: sleepi", shown.stdout)

            notes = (home / ".sleepi" / "AGENTS.md").read_text(encoding="utf-8")
            config = home / ".sleepi" / "config.json"
            helper = home / ".sleepi" / "svc" / "test" / "start.sh"
            service_notes = home / ".sleepi" / "svc" / "test" / "AGENTS.md"
            for path in (
                config,
                helper,
                service_notes,
                home / ".sleepi" / "svc" / "test" / "server.py",
            ):
                self.assertTrue(path.is_file(), path)
            self.assertIn(str(launcher), notes)
            self.assertIn(str(home / ".sleepi" / "config.json"), notes)
            self.assertIn(str(home / ".sleepi" / "svc" / "test"), notes)
            self.assertIn("/etc/sleepi/config.json", notes)
            self.assertIn("/etc/sleepi/svc/<service>/", notes)
            self.assertIn("Rollback", notes)
            self.assertIn("systemctl disable --now sleepi.service", notes)
            self.assertIn(str(launcher), service_notes.read_text(encoding="utf-8"))

            marker = "\nuser-edit-marker\n"
            notes_path = home / ".sleepi" / "AGENTS.md"
            notes_path.write_text(notes + marker, encoding="utf-8")
            config.write_text(
                config.read_text(encoding="utf-8") + marker, encoding="utf-8"
            )
            helper.write_text(
                helper.read_text(encoding="utf-8") + marker, encoding="utf-8"
            )
            before = {
                path: path.read_text(encoding="utf-8")
                for path in (notes_path, config, helper)
            }
            again = self.install(home, "/usr/bin:/bin")
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn(f"preserved: {notes_path}", again.stdout)
            self.assertIn(f"preserved: {config}", again.stdout)
            self.assertIn(f"preserved: {helper}", again.stdout)
            self.assertIn("Successfully installed sleepi", again.stdout)
            for path, text in before.items():
                self.assertEqual(path.read_text(encoding="utf-8"), text)

            present = self.install(
                root / "with-path",
                f"{root / 'with-path' / '.local' / 'bin'}:/usr/bin:/bin",
            )
            self.assertEqual(present.returncode, 0, present.stderr)
            ready = root / "with-path" / ".local" / "bin" / "sleepi"
            self.assertIn(f"Installed launcher: {ready}", present.stdout)
            self.assertIn(f"command -v sleepi: {ready}", present.stdout)
            self.assertNotIn("Add ", present.stdout)
