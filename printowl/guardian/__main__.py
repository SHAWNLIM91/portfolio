"""printowl local app.

    printowl serve [--port 8765] [--db PATH] [--open-browser]
        [--printer-host IP --printer-serial SERIAL [--tls-name NAME] [--ca-file PEM]
         [--access-code-file PATH] [--device-id ID] [--camera]]
    printowl studio [PROJECT.3mf]

The LAN Access Code is never accepted as a command-line argument. It is read
from an interactive prompt (not echoed) or from an owner-only file.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import getpass
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

from guardian import __version__
from guardian.server import serve
from guardian.studio import StudioLauncher


def read_access_code(path=None, *, prompt=getpass.getpass, stdin=sys.stdin):
    """Return a Secret from an owner-only file or an interactive prompt."""
    from guardian.p1s_lan import Secret

    if path is not None:
        target = Path(path).expanduser()
        try:
            info = target.stat()
        except OSError:
            raise SystemExit("Access Code 파일을 읽을 수 없습니다.") from None
        if not stat.S_ISREG(info.st_mode) or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise SystemExit("Access Code 파일은 소유자만 읽을 수 있는 일반 파일이어야 합니다(chmod 600).")
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            raise SystemExit("Access Code 파일의 소유자가 현재 사용자가 아닙니다.")
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise SystemExit("Access Code 파일을 읽을 수 없습니다.") from None
    else:
        if not (stdin and stdin.isatty()):
            raise SystemExit("터미널에서 실행하거나 --access-code-file로 소유자 전용 파일을 지정하세요.")
        text = prompt("P1S LAN Access Code(화면에 표시되지 않음): ")
    try:
        return Secret(text)
    except ValueError:
        raise SystemExit("Access Code 형식이 올바르지 않습니다.") from None


def installed_db():
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", ""))
        if not base.is_absolute():
            base = home / "AppData" / "Local"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", ""))
        if not base.is_absolute():
            base = home / ".local" / "share"
    return base / "printowl" / "print_guardian.sqlite3"


def read_remote_config(path):
    """Load opt-in Tailscale monitoring from an owner-only local file."""
    try:
        with path.expanduser().open(encoding="utf-8") as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
                    or (hasattr(os, "getuid") and info.st_uid != os.getuid()) or not 0 < info.st_size <= 4096):
                raise ValueError
            config = json.load(source)
        if (not isinstance(config, dict) or set(config) - {"owner", "hostname", "port"}
                or not all(isinstance(config.get(key), str) for key in ("owner", "hostname"))
                or type(config.get("port", 8770)) is not int or not 1024 <= config.get("port", 8770) <= 65535):
            raise ValueError
        return config
    except (OSError, ValueError):
        raise SystemExit("외부 모니터 설정은 소유자 전용 JSON 파일이어야 합니다(chmod 600).") from None


def installed_main(argv=None):
    return main(argv, installed=True)


def main(argv=None, *, installed=False):
    parser = argparse.ArgumentParser(prog="printowl" if installed else "guardian", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"printowl {__version__}")
    modes = parser.add_subparsers(dest="mode", required=True)
    run = modes.add_parser("serve", help="run the loopback dashboard")
    run.add_argument("--port", type=int, default=8765)
    run.add_argument("--db", type=Path, help="SQLite file for local print history")
    run.add_argument("--open-browser", action="store_true", help="open the dashboard after it starts")
    run.add_argument("--reuse-running", action="store_true", help=argparse.SUPPRESS)
    run.add_argument("--remote-config", type=Path, help="owner-only JSON for the separate Tailscale monitor")
    lan = run.add_argument_group("P1S LAN read-only link (optional)")
    lan.add_argument("--printer-host", help="printer private IP address")
    lan.add_argument("--printer-serial", help="printer serial (report topic and default TLS name)")
    lan.add_argument("--tls-name", help="certificate name to verify (default: the serial)")
    lan.add_argument("--ca-file", type=Path, help="PEM CA bundle (default: Bambu Studio printer.cer)")
    lan.add_argument("--access-code-file", type=Path, help="owner-only file holding the LAN Access Code")
    lan.add_argument("--device-id", default="p1s-local", help="local label used in records")
    lan.add_argument("--camera", action="store_true", help="also read the authenticated P1S camera")
    studio = modes.add_parser("studio", help="open Bambu Studio, optionally with one local .3mf project")
    studio.add_argument("project", nargs="?", type=Path)
    args = parser.parse_args(argv)

    if args.mode == "studio":
        launcher = StudioLauncher()
        result = launcher.open_project(args.project) if args.project else launcher.open_app()
        print(result.message)
        return 0 if result.ok else 1

    lan_config = secret = None
    if args.printer_host or args.printer_serial:
        if not (args.printer_host and args.printer_serial):
            parser.error("--printer-host and --printer-serial are used together")
        from guardian.p1s_lan import LanConfig

        try:
            lan_config = LanConfig(host=args.printer_host, serial=args.printer_serial, tls_name=args.tls_name,
                                   ca_file=args.ca_file, device_id=args.device_id)
        except ValueError as exc:
            parser.error(str(exc))
        secret = read_access_code(args.access_code_file)
    elif args.access_code_file or args.tls_name or args.ca_file or args.camera:
        parser.error("LAN options need --printer-host and --printer-serial")
    if args.db is not None:
        db = args.db
    elif installed or not (Path(__file__).resolve().parents[1] / "AGENTS.md").is_file():
        db = installed_db()
    else:
        db = Path("data") / "print_guardian.sqlite3"
    use_desktop_lock = installed and sys.platform == "darwin" and args.db is None
    if args.reuse_running and (not use_desktop_lock or lan_config is not None):
        parser.error("--reuse-running requires the installed Mac dashboard and its default printer settings")

    def notice(message):
        print(("PRINTOWL_NOTICE=" if args.reuse_running else "") + message, flush=True)

    try:
        db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if use_desktop_lock:
            from guardian.desktop_instance import desktop_instance

            lifetime = desktop_instance(db.with_suffix(".desktop.lock"))
        else:
            lifetime = nullcontext()
        with lifetime as instance:
            if instance and instance.address:
                if args.reuse_running:
                    print(f"PRINTOWL_EXISTING={instance.address}", flush=True)
                    return 0
                parser.exit(1, f"printowl이 이미 실행 중입니다. {instance.address}\n")

            def ready(port):
                if instance:
                    instance.publish(port)
                if args.reuse_running:
                    print(f"PRINTOWL_DASHBOARD=http://127.0.0.1:{port}/", flush=True)

            remote_config = None
            if args.remote_config is not None:
                remote_config = read_remote_config(args.remote_config)
            elif installed and args.db is None and db.with_name("remote.json").is_file():
                try:
                    remote_config = read_remote_config(db.with_name("remote.json"))
                except SystemExit as error:
                    notice(str(error))
            serve(str(db), "127.0.0.1", args.port, lan_config=lan_config, secret=secret, open_browser=args.open_browser,
                  camera_enabled=args.camera, remote_config=remote_config, on_ready=ready, on_notice=notice)
    except (OSError, sqlite3.Error, RuntimeError) as error:
        message = str(error) if type(error) is RuntimeError else "Mac 대시보드를 시작할 수 없습니다. 로컬 저장소와 포트를 확인해 주세요."
        parser.exit(1, f"{'PRINTOWL_ERROR=' if args.reuse_running else ''}{message}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
