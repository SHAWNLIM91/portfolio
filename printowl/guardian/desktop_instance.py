"""Coordinate the Mac app and CLI that share the installed printowl database."""

from contextlib import contextmanager
import errno
from http.client import HTTPConnection, HTTPException
import json
import os
import stat
import time


class DesktopInstance:
    def __init__(self, lock, address=None):
        self._lock = lock
        self.address = address

    def publish(self, port):
        self._lock.seek(0)
        self._lock.truncate(0)
        self._lock.write(f"{port}\n".encode("ascii"))


def _read_address(lock):
    lock.seek(0)
    value = lock.read(8)
    if not value.endswith(b"\n") or not value[:-1].isdigit():
        return None
    port = int(value)
    if not 1 <= port <= 65535:
        return None
    connection = HTTPConnection("127.0.0.1", port, timeout=0.25)
    try:
        connection.request("GET", "/healthz")
        with connection.getresponse() as response:
            status = json.loads(response.read(1024)) if response.status == 200 else None
            if isinstance(status, dict) and status.get("ok") is True and "lan_link" in status:
                return f"http://127.0.0.1:{port}/"
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        connection.close()
    return None


@contextmanager
def desktop_instance(path, *, wait=8):
    """Hold a private OS lock until shutdown, or discover the running dashboard."""
    import fcntl

    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o600), "r+b", buffering=0) as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise RuntimeError("printowl 실행 상태 파일의 접근 권한을 확인하세요.")
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                address = _read_address(lock)
                if address:
                    yield DesktopInstance(lock, address)
                    return
                if time.monotonic() >= deadline:
                    raise RuntimeError("실행 중인 printowl이 응답하지 않습니다. 잠시 후 다시 열어 주세요.") from None
                time.sleep(0.15)
            else:
                lock.truncate(0)
                try:
                    yield DesktopInstance(lock)
                finally:
                    lock.truncate(0)
                return
