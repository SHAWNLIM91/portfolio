"""Run printowl under the Windows scheduled task's Local Service account."""

import codecs
from contextlib import redirect_stderr, redirect_stdout
import ctypes
import json
from pathlib import Path
import sqlite3
import sys

from guardian.p1s_lan import LanConfig, Secret
from guardian.server import serve
from guardian.store import Store


ROOT = Path(__file__).resolve().parent
LOCAL_PORT = 8765
REMOTE_PORT = 8770
MAX_CONFIG_BYTES = 4096
CRYPTPROTECT_UI_FORBIDDEN = 0x01
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800


class DataBlob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def read_secret(path):
    """Read the installer-protected DPAPI blob and wipe the native plaintext buffer."""
    with path.open("rb") as handle:
        encrypted = handle.read(MAX_CONFIG_BYTES + 1)
    if not 1 <= len(encrypted) <= MAX_CONFIG_BYTES:
        raise ValueError("invalid Windows credential")

    unprotect = ctypes.WinDLL("crypt32.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32).CryptUnprotectData
    free = ctypes.WinDLL("kernel32.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32).LocalFree
    blob_pointer = ctypes.POINTER(DataBlob)
    unprotect.argtypes = (blob_pointer, ctypes.c_void_p, blob_pointer, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_uint32, blob_pointer)
    unprotect.restype = ctypes.c_int
    free.argtypes = (ctypes.c_void_p,)
    free.restype = ctypes.c_void_p

    buffer = ctypes.create_string_buffer(encrypted)
    source = DataBlob(len(encrypted), ctypes.addressof(buffer))
    plaintext = DataBlob()
    try:
        if not unprotect(ctypes.byref(source), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN,
                         ctypes.byref(plaintext)) or not plaintext.data or not 1 <= plaintext.size <= 256:
            raise ValueError("invalid Windows credential")
        view = (ctypes.c_ubyte * plaintext.size).from_address(plaintext.data)
        return Secret(codecs.decode(view, "utf-8"))
    finally:
        if plaintext.data:
            ctypes.memset(plaintext.data, 0, plaintext.size)
            free(plaintext.data)


def run(root):
    config_path = root / "config"
    with (config_path / "settings.json").open("rb") as handle:
        payload = handle.read(MAX_CONFIG_BYTES + 1)
    if len(payload) > MAX_CONFIG_BYTES:
        raise ValueError("invalid Windows server configuration")
    config = json.loads(payload)
    if not isinstance(config, dict) or config.keys() != {"host", "serial", "remote"}:
        raise ValueError("invalid Windows server configuration")
    remote = config["remote"]
    if (not isinstance(remote, dict) or not {"owner", "hostname"} <= remote.keys()
            or remote.keys() - {"owner", "hostname", "port"}
            or type(remote.get("port", REMOTE_PORT)) is not int or remote.get("port", REMOTE_PORT) != REMOTE_PORT):
        raise ValueError("invalid Windows server configuration")
    ca_file = config_path / "printer.cer"
    if not ca_file.is_file():
        raise ValueError("missing printer certificate bundle")

    lan_config = LanConfig(host=config["host"], serial=config["serial"], ca_file=ca_file)
    secret = read_secret(config_path / "access-code.dpapi")
    database = root / "data" / "print_guardian.sqlite3"
    weather_path = config_path / "weather-location.json"
    if not database.exists() and weather_path.is_file():
        with weather_path.open("rb") as handle:
            payload = handle.read(MAX_CONFIG_BYTES + 1)
        if len(payload) > MAX_CONFIG_BYTES:
            raise ValueError("invalid weather location")
        location = json.loads(payload)
        store = Store(str(database))
        try:
            store.set_weather_location(location["label"], location["latitude"], location["longitude"])
        finally:
            store.close()
    serve(str(database), "127.0.0.1", LOCAL_PORT, lan_config=lan_config,
          secret=secret, camera_enabled=True, remote_config=remote)


def main():
    if sys.platform != "win32":
        print("Windows에서 실행하세요.", file=sys.stderr)
        return 1
    failure = "printowl Windows 서버를 시작할 수 없습니다. 설치 설정과 로컬 포트를 확인해 주세요."
    try:
        with (ROOT / "data" / "server.log").open("a", encoding="utf-8", buffering=1) as log:
            with redirect_stdout(log), redirect_stderr(log):
                try:
                    run(ROOT)
                except (OSError, KeyError, RuntimeError, sqlite3.Error, TypeError, ValueError):
                    print(failure, file=sys.stderr)
                    return 1
    except OSError:
        print(failure, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
