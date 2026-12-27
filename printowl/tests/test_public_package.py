"""AT-27: the published sources and Windows bundle work without private inputs."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from posixpath import dirname, join, normpath
import re
import runpy
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


class PublicPackageTests(unittest.TestCase):
    def test_snapshot_contains_remote_views_and_only_public_data(self):
        files = runpy.run_path(str(ROOT / "packaging/export_source.py"))["public_snapshot"]()
        self.assertIn(b"](docs/ALWAYS_ON.md)", files["README.md"])
        self.assertIn(b"](../docs/ALWAYS_ON.md)", files["packaging/PUBLIC_README.md"])
        # A link may refer to a directory, such as the Xcode project bundle.
        targets = set(files)
        for name in files:
            targets.update(parent.as_posix() for parent in Path(name).parents)
        for page, contents in files.items():
            if not page.endswith(".md"):
                continue
            for target in re.findall(r'(?:\]\(|<img\s+src=")([^)"#\s]+)', contents.decode("utf-8")):
                if not target.startswith(("https://", "http://", "mailto:")):
                    self.assertIn(normpath(join(dirname(page), target)), targets, f"{page} links to {target}")
        self.assertIn("guardian/remote_dashboard.py", files)
        self.assertIn("guardian/fleet.py", files)
        self.assertIn("guardian/windows_vault.py", files)
        self.assertIn("docs/printowl-server-guide.pdf", files)
        for name in files:
            self.assertFalse(name.startswith(("data/", "dist/", ".git/", "build/")))
            self.assertFalse(name.endswith((".sqlite3", ".dpapi", ".cer", ".p8", ".ntfy.json")))
            self.assertNotIn(Path(name).name, {"printer-preset.json", "weather-location.json", "remote.json"})

    def test_public_build_includes_optional_sources_and_tests_without_private_data(self):
        files = runpy.run_path(str(ROOT / "packaging/export_source.py"))["public_snapshot"]()
        for feature in ("drybox", "failure_cases", "fast_vision", "recording"):
            self.assertIn(f"tests/test_{feature}.py", files)
        for dependency in ("ble", "fast", "push"):
            self.assertIn(f"packaging/windows/{dependency}-requirements.txt", files)
        for name in files:
            self.assertFalse(name.lower().endswith((".jpg", ".jpeg", ".avi", ".mp4", ".onnx", ".mobileprovision")))
            self.assertNotIn(Path(name).name, {"recording-path.txt", "timeline.csv"})

    def test_first_install_bundle_is_clean_and_rejects_bad_runtime(self):
        build = runpy.run_path(str(ROOT / "packaging/windows/build_install.py"))["build"]
        runtime = BytesIO()
        with ZipFile(runtime, "w") as archive:
            archive.writestr("python.exe", b"fixture")
            archive.writestr("python314.zip", b"fixture")
        with TemporaryDirectory() as root:
            target = Path(root) / "install"
            with self.assertRaises(ValueError):
                build(runtime.getvalue(), target)
            self.assertFalse(target.exists())
            build.__globals__["RUNTIME_SHA256"] = sha256(runtime.getvalue()).hexdigest()
            build(runtime.getvalue(), target)
            self.assertEqual({p.name for p in target.iterdir()}, {
                "runtime", "app", "Install-Printowl.cmd", "Install-Printowl.ps1", "run_printowl.py",
            })
            self.assertEqual((target / "runtime/python314._pth").read_text().splitlines(),
                             ["python314.zip", ".", r"..\app"])
            for name in ("guardian/remote_dashboard.py", "guardian/fleet.py", "guardian/windows_vault.py",
                         "guardian/failure_cases.py", "guardian/failure_panel.py", "guardian/drybox.py",
                         "guardian/fast_vision.py", "guardian/movie.py", "guardian/recording.py",
                         "guardian/ntfy_push.py", "guardian/fixtures/ui/pictogram.svg"):
                self.assertTrue((target / "app" / name).is_file())
            with self.assertRaises(FileExistsError):
                build(runtime.getvalue(), target)
