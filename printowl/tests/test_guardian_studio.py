"""Bambu Studio launcher: fixed argv, failure reporting, same-origin POST (offline, no app is started)."""

from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest

from guardian.server import App, request_allowed
from guardian.store import Store
from guardian.studio import BUNDLE_ID, OPEN_EXECUTABLE, StudioLauncher, StudioResult


class FakeRunner:
    def __init__(self, returncode=0, raises=None):
        self.returncode = returncode
        self.raises = raises
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.returncode)


def make_bundle(root, bundle_id=BUNDLE_ID):
    app = Path(root) / "BambuStudio.app"
    (app / "Contents").mkdir(parents=True)
    with (app / "Contents" / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleIdentifier": bundle_id}, handle)
    return app


class StudioLauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = make_bundle(self.tmp.name)

    def launcher(self, runner, platform="darwin", candidates=None):
        return StudioLauncher(runner=runner, platform=platform,
                              candidates=candidates if candidates is not None else (self.app,))

    def test_open_app_uses_fixed_argv_without_shell(self):
        runner = FakeRunner()
        result = self.launcher(runner).open_app()
        self.assertTrue(result.ok)
        self.assertEqual(result.code, "launched")
        argv, kwargs = runner.calls[0]
        self.assertEqual(argv, [OPEN_EXECUTABLE, "-b", BUNDLE_ID])
        self.assertFalse(kwargs["shell"])
        self.assertIn("timeout", kwargs)

    def test_not_installed_and_wrong_bundle_do_not_run_anything(self):
        runner = FakeRunner()
        missing = self.launcher(runner, candidates=(Path(self.tmp.name) / "nope.app",)).open_app()
        self.assertEqual(missing.code, "not_installed")
        self.assertIn("찾지 못했습니다", missing.message)
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        impostor = make_bundle(other.name, "com.example.other")
        self.assertEqual(self.launcher(runner, candidates=(impostor,)).open_app().code, "not_installed")
        self.assertEqual(runner.calls, [])

    def test_launch_failures_are_reported(self):
        self.assertEqual(self.launcher(FakeRunner(returncode=1)).open_app().code, "launch_failed")
        self.assertEqual(self.launcher(FakeRunner(raises=OSError("boom"))).open_app().code, "launch_failed")
        timeout = subprocess.TimeoutExpired(["open"], 15)
        result = self.launcher(FakeRunner(raises=timeout)).open_app()
        self.assertEqual(result.code, "launch_timeout")
        self.assertFalse(result.ok)
        self.assertNotIn("boom", result.message)

    def test_other_platforms_are_unsupported(self):
        runner = FakeRunner()
        self.assertEqual(self.launcher(runner, platform="linux").open_app().code, "unsupported_platform")
        self.assertEqual(runner.calls, [])

    def test_open_project_accepts_only_existing_3mf_files_as_absolute_paths(self):
        runner = FakeRunner()
        launcher = self.launcher(runner)
        base = Path(self.tmp.name)
        self.assertEqual(launcher.open_project(base / "missing.3mf").code, "file_missing")
        (base / "folder.3mf").mkdir()
        self.assertEqual(launcher.open_project(base / "folder.3mf").code, "file_missing")
        (base / "part.stl").write_bytes(b"solid")
        self.assertEqual(launcher.open_project(base / "part.stl").code, "file_not_3mf")
        self.assertEqual(runner.calls, [])

        tricky = base / "-a Calculator.3mf"
        tricky.write_bytes(b"PK")
        result = launcher.open_project(tricky)
        self.assertTrue(result.ok)
        argv = runner.calls[-1][0]
        self.assertEqual(argv[:3], [OPEN_EXECUTABLE, "-b", BUNDLE_ID])
        self.assertEqual(len(argv), 4)
        self.assertTrue(argv[3].startswith("/"))       # never parsed as an option by `open`
        self.assertEqual(Path(argv[3]), tricky.resolve())


class FakeStudio:
    def __init__(self, code="launched"):
        self.code = code
        self.calls = 0

    def open_app(self, *args, **kwargs):
        self.calls += 1
        assert not args and not kwargs
        return StudioResult(self.code)


class StudioRouteTests(unittest.TestCase):
    def test_post_needs_same_origin_for_studio_only(self):
        host = "127.0.0.1:8766"
        self.assertFalse(request_allowed(host, None, "/studio/open"))
        self.assertFalse(request_allowed(host, "http://evil.example", "/studio/open"))
        self.assertFalse(request_allowed(host, "http://localhost:8766", "/studio/open"))
        self.assertTrue(request_allowed(host, "http://127.0.0.1:8766", "/studio/open"))
        self.assertFalse(request_allowed(None, "http://127.0.0.1:8766", "/studio/open"))
        # Existing forms keep the earlier rule: Origin may be absent but must match when present.
        self.assertTrue(request_allowed(host, None, "/spools"))
        self.assertFalse(request_allowed(host, "http://evil.example", "/spools"))

    def test_form_values_never_reach_the_launcher(self):
        store = Store()
        self.addCleanup(store.close)
        studio = FakeStudio()
        app = App(store, studio=studio)
        location = app.handle_post("/studio/open", {"scenario": "lan", "path": "/etc/passwd",
                                                     "command": "rm -rf /", "args": "--evil"})
        self.assertEqual(studio.calls, 1)
        self.assertIn("scenario=lan", location)
        self.assertNotIn("msg_level", location)

        failed = App(store, studio=FakeStudio("not_installed")).handle_post("/studio/open", {"scenario": "bogus"})
        self.assertIn("msg_level=warn", failed)
        self.assertIn("scenario=lan", failed)

    def test_dashboard_shows_the_studio_button_and_failure_banner(self):
        store = Store()
        self.addCleanup(store.close)
        page = App(store, studio=FakeStudio()).render("mock-printing-normal", False, "열지 못했습니다", "warn")
        self.assertIn("action='/studio/open'", page)
        self.assertIn("Bambu Studio 열기", page)
        self.assertIn("class='banner banner-error' role='alert'>열지 못했습니다", page)


if __name__ == "__main__":
    unittest.main()
