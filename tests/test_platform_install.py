import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "scripts" / "install-user.sh"


def home_tree(home: Path) -> tuple[str, ...]:
    if not home.exists():
        return ()
    return tuple(sorted(str(path.relative_to(home)) for path in home.rglob("*")))


def assert_refusal_left_home_unchanged(before, after) -> None:
    """Reject a refusal that created an installer path."""
    if before != after:
        raise AssertionError(f"new installer path after refusal: {after}")


class UnsupportedPlatform(unittest.TestCase):
    def run_installer(self, home: Path, token: str, **extra: str):
        home.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        for name in ("SLEEPI_PLATFORM", "SLEEPI_WSL", "WSL_DISTRO_NAME", "WSL_INTEROP"):
            env.pop(name, None)
        env["HOME"] = str(home)
        env["PATH"] = "/usr/bin:/bin"
        env["SLEEPI_PLATFORM"] = token
        env.update(extra)
        return subprocess.run(
            [str(INSTALLER)],
            check=False,
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_unsupported_token_writes_nothing(self):
        with TemporaryDirectory(prefix="sleepi-platform-") as folder:
            home = Path(folder) / "netbsd"
            before = home_tree(home)
            result = self.run_installer(home, "NetBSD")
            after = home_tree(home)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("platform 'NetBSD'", result.stderr)
            self.assertIn("the install did not proceed", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("Traceback", result.stdout)
            assert_refusal_left_home_unchanged(before, after)
            self.assertEqual(after, ())

    def test_windows_without_wsl_marker_writes_nothing(self):
        with TemporaryDirectory(prefix="sleepi-platform-") as folder:
            home = Path(folder) / "windows"
            before = home_tree(home)
            result = self.run_installer(home, "windows")
            after = home_tree(home)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("platform 'windows'", result.stderr)
            self.assertIn("the install did not proceed", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            assert_refusal_left_home_unchanged(before, after)

    def test_supported_tokens_stop_before_a_real_install(self):
        tokens = {
            "Linux": "linux",
            "macOS": "macos",
            "FreeBSD": "freebsd",
            "WSL": "wsl",
        }
        with TemporaryDirectory(prefix="sleepi-platform-ok-") as folder:
            root = Path(folder)
            for token, accepted in tokens.items():
                with self.subTest(token=token):
                    home = root / accepted
                    before = home_tree(home)
                    result = self.run_installer(
                        home,
                        token,
                        SLEEPI_INSTALL_STOP_AFTER_PLATFORM_CHECK="1",
                    )
                    after = home_tree(home)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(
                        f"platform {accepted} accepted; stopped before writing files",
                        result.stdout,
                    )
                    self.assertNotIn("did not proceed", result.stderr)
                    self.assertEqual(before, after)

    def test_windows_with_wsl_marker_is_not_refused(self):
        with TemporaryDirectory(prefix="sleepi-platform-wsl-") as folder:
            home = Path(folder) / "marked"
            result = self.run_installer(
                home,
                "windows",
                SLEEPI_WSL="1",
                SLEEPI_INSTALL_STOP_AFTER_PLATFORM_CHECK="1",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("platform wsl accepted", result.stdout)
            self.assertEqual(home_tree(home), ())

    def test_known_bad_path_created_before_the_check_is_rejected(self):
        before = ()
        for created in ((".local/bin",), (".sleepi",), (".local/share/sleepi",)):
            with self.subTest(created=created):
                with self.assertRaises(AssertionError) as caught:
                    assert_refusal_left_home_unchanged(before, created)
                self.assertIn("new installer path after refusal", str(caught.exception))
