#!/usr/bin/env python3
"""Build an allowlisted printowl source tree and ZIP for a GitHub repository."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_FILES = (
    ".gitignore",
    "CHANGELOG.md",
    "docs/releases/0.2.2.md",
    "docs/releases/0.3.0.md",
    "docs/releases/0.5.3.md",
    "pyproject.toml",
    "print_guardian.py",
    "assets/printowl-icon.svg",
    "assets/printowl-designs/pictogram.svg",
    "assets/portfolio/mac-print-demo.png",
    "assets/portfolio/iphone-print-demo.png",
    "assets/portfolio/printowl-p1s-2026-12-26.svg",
    "assets/portfolio/printowl-overview.png",
    "assets/portfolio/server-map.svg",
    "assets/portfolio/multiple-printers.png",
    "docs/ALWAYS_ON.md",
    "docs/VISION_EVALUATION.md",
    "docs/printowl-server-guide.pdf",
    "docs/REMOTE_ACCESS.md",
    "docs/UBUNTU.md",
    "guardian/__init__.py",
    "guardian/__main__.py",
    "guardian/desktop_instance.py",
    "guardian/auto_vision.py",
    "guardian/drybox.py",
    "guardian/failure_cases.py",
    "guardian/failure_panel.py",
    "guardian/fast_vision.py",
    "guardian/harness.py",
    "guardian/inventory.py",
    "guardian/service_due.py",
    "guardian/supplies.py",
    "guardian/supply_panel.py",
    "guardian/job_months.py",
    "guardian/live_input.py",
    "guardian/live_link.py",
    "guardian/p1s_lan.py",
    "guardian/p1s_camera.py",
    "guardian/local_vision.py",
    "guardian/scenarios.py",
    "guardian/server.py",
    "guardian/dashboard_overview.py",
    "guardian/dashboard_observation.py",
    "guardian/dashboard_print.py",
    "guardian/dashboard_sdcard.py",
    "guardian/dashboard_setup.py",
    "guardian/dashboard_style.py",
    "guardian/mobile_live.py",
    "guardian/mobile_views.py",
    "guardian/movie.py",
    "guardian/mac_keychain.py",
    "guardian/native_push.py",
    "guardian/ntfy_push.py",
    "guardian/printer_setup.py",
    "guardian/fleet.py",
    "guardian/windows_vault.py",
    "guardian/push_monitor.py",
    "guardian/recording.py",
    "guardian/remote_dashboard.py",
    "guardian/remote_read.py",
    "guardian/web_app.py",
    "guardian/web_push.py",
    "tests/test_web_push.py",
    "guardian/pwa/app.css",
    "guardian/pwa/app.js",
    "guardian/pwa/icon-180.png",
    "guardian/pwa/icon-192.png",
    "guardian/pwa/icon-512.png",
    "guardian/pwa/index.html",
    "guardian/pwa/live.css",
    "guardian/pwa/live.js",
    "guardian/pwa/manifest.webmanifest",
    "guardian/pwa/records.css",
    "guardian/pwa/records.js",
    "guardian/pwa/settings.js",
    "guardian/pwa/sw.js",
    "guardian/store.py",
    "guardian/studio.py",
    "guardian/vision_review.py",
    "guardian/vision_pause.py",
    "guardian/weather.py",
    "guardian/fixtures/mock/anomaly-loose-filament.json",
    "guardian/fixtures/mock/anomaly-result-unknown.json",
    "guardian/fixtures/mock/anomaly-send-failed.json",
    "guardian/fixtures/mock/camera-lost.json",
    "guardian/fixtures/mock/printing-normal.json",
    "guardian/fixtures/replay/microsd-sample.json",
    "guardian/fixtures/ui/pictogram.svg",
    "ios/README.md",
    "ios/Printowl.xcodeproj/project.pbxproj",
    "ios/Printowl.xcodeproj/xcshareddata/xcschemes/Printowl.xcscheme",
    "ios/Printowl.xcodeproj/xcshareddata/xcschemes/PrintowlPush.xcscheme",
    "ios/Printowl/Assets.xcassets/Contents.json",
    "ios/Printowl/Assets.xcassets/AppIcon.appiconset/AppIcon.png",
    "ios/Printowl/Assets.xcassets/AppIcon.appiconset/Contents.json",
    "ios/Printowl/Assets.xcassets/Owl.imageset/Contents.json",
    "ios/Printowl/Assets.xcassets/Owl.imageset/pictogram.svg",
    "ios/Printowl/Monitor.swift",
    "ios/Printowl/PrintowlApp.swift",
    "ios/PrintowlNotificationService/Info.plist",
    "ios/PrintowlNotificationService/NotificationService.swift",
    "ios/Shared/MonitorEndpoint.swift",
    "ios/Shared/PushReceipt.swift",
    "ios/Signing/PrintowlPush.xcconfig",
    "ios/Signing/PrintowlPush-Info.plist",
    "ios/Signing/PrintowlPush.entitlements",
    "ios/Signing/PrintowlNotificationService.entitlements",
    "packaging/PUBLIC_README.md",
    "packaging/export_source.py",
    "packaging/prepare_tailnet.py",
    "packaging/linux/printowl.service",
    "packaging/macos/build.sh",
    "packaging/macos/distribute.sh",
    "packaging/macos/entrypoint.py",
    "packaging/macos/launcher.swift",
    "packaging/synology/docker-compose.yml",
    "packaging/synology/image/Dockerfile",
    "packaging/windows/build_install.py",
    "packaging/windows/build_upgrade.py",
    "packaging/windows/Install-Printowl.cmd",
    "packaging/windows/Install-Printowl.ps1",
    "packaging/windows/Install-Printowl-Vision.ps1",
    "packaging/windows/ble-requirements.txt",
    "packaging/windows/fast-requirements.txt",
    "packaging/windows/push-requirements.txt",
    "packaging/windows/run_printowl.py",
    "packaging/windows/Test-Printowl-Vision.py",
    "packaging/windows/Update-Printowl.cmd",
    "packaging/windows/Update-Printowl.ps1",
    "tests/test_guardian_job_order.py",
    "tests/test_dashboard_sdcard.py",
    "tests/test_auto_vision.py",
    "tests/test_auto_vision_integration.py",
    "tests/test_drybox.py",
    "tests/test_failure_cases.py",
    "tests/test_fast_vision.py",
    "tests/test_guardian_lan.py",
    "tests/test_guardian_live_input.py",
    "tests/test_guardian_studio.py",
    "tests/test_job_months.py",
    "tests/test_store.py",
    "tests/test_p1s_camera.py",
    "tests/test_local_vision.py",
    "tests/test_mobile_live.py",
    "tests/test_mobile_views.py",
    "tests/test_native_push.py",
    "tests/test_ntfy_push.py",
    "tests/test_printer_setup.py",
    "tests/test_fleet.py",
    "tests/test_inventory.py",
    "tests/test_vision_cycle.py",
    "tests/test_public_package.py",
    "tests/test_push_monitor.py",
    "tests/test_recording.py",
    "tests/test_remote_read.py",
    "tests/test_server.py",
    "tests/test_weather.py",
)
EXECUTABLES = {"packaging/export_source.py", "packaging/macos/build.sh", "packaging/macos/distribute.sh"}


def release_version(source):
    for statement in ast.parse(source).body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__version__" for target in statement.targets
        ):
            version = ast.literal_eval(statement.value)
            if isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version):
                return version
    raise ValueError("Expected a numeric release version in guardian/__init__.py.")


def public_snapshot():
    files = {}
    for name in PUBLIC_FILES:
        path = ROOT / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Expected a regular public release input at {name}.")
        files[name] = path.read_bytes()
    # The same document is displayed one directory higher on GitHub.
    files["README.md"] = (files["packaging/PUBLIC_README.md"]
                          .replace(b"](../", b"](")
                          .replace(b'src="../', b'src="'))
    return files


def write_snapshot(destination, files):
    for name, contents in sorted(files.items()):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents)
        target.chmod(0o755 if name in EXECUTABLES else 0o644)


def write_archive(archive, top_level, files):
    with ZipFile(archive, "w") as bundle:
        for name, contents in sorted(files.items()):
            entry = ZipInfo(f"{top_level}/{name}")
            entry.create_system = 3
            entry.external_attr = (0o100755 if name in EXECUTABLES else 0o100644) << 16
            bundle.writestr(entry, contents, compress_type=ZIP_DEFLATED)


def matches_snapshot(destination, files):
    entries = list(destination.rglob("*"))
    if any(entry.is_symlink() for entry in entries):
        return False
    current = {entry.relative_to(destination).as_posix() for entry in entries if entry.is_file()}
    return current == files.keys() and all((destination / name).read_bytes() == contents
                                          for name, contents in files.items())


def export(output):
    files = public_snapshot()
    version = release_version(files["guardian/__init__.py"])
    name = f"printowl-{version}-github-source"
    output.mkdir(parents=True, exist_ok=True)
    destination = output / name
    archive = output / f"{name}.zip"
    with TemporaryDirectory(prefix=".printowl-export-", dir=output) as directory:
        staging = Path(directory)
        new_archive = staging / archive.name
        write_archive(new_archive, name, files)
        if (destination.is_symlink() or (destination.exists() and (
                not destination.is_dir() or not matches_snapshot(destination, files)))):
            raise ValueError(f"Source export already differs at {destination}. Choose another --output-dir.")
        if archive.is_symlink() or (archive.exists() and (
                not archive.is_file() or archive.read_bytes() != new_archive.read_bytes())):
            raise ValueError(f"ZIP export already differs at {archive}. Choose another --output-dir.")
        if not destination.exists():
            write_snapshot(staging / name, files)
            (staging / name).rename(destination)
        if not archive.exists():
            new_archive.rename(archive)
    return destination, archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    try:
        destination, archive = export(args.output_dir)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(destination)
    print(archive)


if __name__ == "__main__":
    main()
