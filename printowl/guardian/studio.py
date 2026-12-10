"""Open the installed Bambu Studio on macOS with a fixed argv.

The dashboard and the CLI may only ask for two things:

* open the Bambu Studio application itself, and
* (CLI only) open one local ``.3mf`` project file the user chose with Studio.

Nothing here accepts a path, command or argument from the web. The executable
(``/usr/bin/open``) and the application bundle identifier are constants, the
argv is a list (no shell), and printing is started and managed by the user in
Studio. This module never talks to a printer.
"""

from __future__ import annotations

from pathlib import Path
import plistlib
import subprocess
import sys


BUNDLE_ID = "com.bambulab.bambu-studio"
OPEN_EXECUTABLE = "/usr/bin/open"
APP_CANDIDATES = (
    Path("/Applications/BambuStudio.app"),
    Path.home() / "Applications" / "BambuStudio.app",
)
PROJECT_SUFFIX = ".3mf"
LAUNCH_TIMEOUT_S = 15

# Fixed, user-facing messages. Exception text is never shown because it may
# contain local paths; the result code tells the user what to check.
MESSAGES = {
    "launched": "Bambu Studio 실행을 요청했습니다. 출력 시작과 관리는 Studio에서 직접 하세요.",
    "unsupported_platform": "Bambu Studio 열기는 macOS에서만 지원합니다.",
    "not_installed": "Bambu Studio를 찾지 못했습니다. /Applications 또는 ~/Applications에 "
                     "BambuStudio.app이 설치돼 있는지 확인하세요.",
    "launch_failed": "Bambu Studio를 열지 못했습니다. Finder에서 직접 실행해 보고, 앱이 손상되지 않았는지 확인하세요.",
    "launch_timeout": "Bambu Studio 실행 요청이 제한 시간 안에 끝나지 않았습니다. 잠시 후 Studio 창이 열렸는지 확인하세요.",
    "file_missing": "선택한 파일이 없거나 일반 파일이 아닙니다.",
    "file_not_3mf": "Studio로 여는 파일은 .3mf 프로젝트만 허용합니다.",
}


class StudioResult:
    """Outcome of a launch request. ``ok`` is True only for ``launched``."""

    __slots__ = ("code", "app_path")

    def __init__(self, code, app_path=None):
        self.code = code
        self.app_path = app_path

    @property
    def ok(self):
        return self.code == "launched"

    @property
    def message(self):
        return MESSAGES[self.code]

    def as_dict(self):
        return {"code": self.code, "ok": self.ok, "message": self.message,
                "app_path": str(self.app_path) if self.app_path else None}

    def __repr__(self):  # pragma: no cover - debugging aid
        return "StudioResult(%r)" % self.code


def _bundle_identifier(app_path):
    """Return CFBundleIdentifier of an .app bundle, or None if unreadable."""
    info = Path(app_path) / "Contents" / "Info.plist"
    try:
        with info.open("rb") as handle:
            data = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    value = data.get("CFBundleIdentifier") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


class StudioLauncher:
    """Launch Bambu Studio through ``open -b <bundle id>``.

    ``runner``, ``platform`` and ``candidates`` are injectable so tests can
    verify the argv and every failure branch without starting an app.
    """

    def __init__(self, *, runner=None, platform=None, candidates=APP_CANDIDATES, bundle_reader=None):
        self._runner = runner or subprocess.run
        self._platform = platform or sys.platform
        self._candidates = tuple(Path(path) for path in candidates)
        self._bundle_reader = bundle_reader or _bundle_identifier

    def installed_app(self):
        """The first candidate bundle whose identifier matches, or None."""
        for path in self._candidates:
            if path.is_dir() and self._bundle_reader(path) == BUNDLE_ID:
                return path
        return None

    def open_app(self):
        return self._launch([OPEN_EXECUTABLE, "-b", BUNDLE_ID])

    def open_project(self, path):
        """Open one local .3mf project with Studio (CLI only, never from the web)."""
        try:
            resolved = Path(path).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            return StudioResult("file_missing")
        if not resolved.is_file():
            return StudioResult("file_missing")
        if resolved.suffix.lower() != PROJECT_SUFFIX:
            return StudioResult("file_not_3mf")
        # An absolute path always starts with "/", so ``open`` cannot read it as an option.
        return self._launch([OPEN_EXECUTABLE, "-b", BUNDLE_ID, str(resolved)])

    def _launch(self, argv):
        if self._platform != "darwin":
            return StudioResult("unsupported_platform")
        app = self.installed_app()
        if app is None:
            return StudioResult("not_installed")
        try:
            completed = self._runner(argv, check=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, timeout=LAUNCH_TIMEOUT_S, shell=False)
        except subprocess.TimeoutExpired:
            return StudioResult("launch_timeout", app)
        except OSError:
            return StudioResult("launch_failed", app)
        if getattr(completed, "returncode", 1) != 0:
            return StudioResult("launch_failed", app)
        return StudioResult("launched", app)
