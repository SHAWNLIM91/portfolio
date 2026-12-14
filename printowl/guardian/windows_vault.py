"""DPAPI storage for locally added printers under the service's protected data folder."""

import ctypes
import sys

from guardian.mac_keychain import ACCOUNT_PATTERN, KeychainError
from guardian.p1s_lan import Secret


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _crypt(value, protect):
    # Use the current service identity. No interactive prompt or machine-wide flag.
    crypt32 = ctypes.WinDLL("crypt32.dll", winmode=0x800)
    transform = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    free = ctypes.WinDLL("kernel32.dll", winmode=0x800).LocalFree
    pointer = ctypes.POINTER(_Blob)
    transform.argtypes = (pointer, ctypes.c_void_p, pointer, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, pointer)
    transform.restype = ctypes.c_int
    free.argtypes = (ctypes.c_void_p,)
    free.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(value)
    source = _Blob(len(value), ctypes.addressof(buf))
    result = _Blob()
    try:
        if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise KeychainError("failed")
        if not result.data or not 1 <= result.size <= (4096 if protect else 256):
            raise KeychainError("invalid")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(source.data, 0, source.size)
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            free(result.data)


class WindowsVault:
    supported = sys.platform == "win32"

    def __init__(self, folder):
        self.folder = folder

    def _item(self, account):
        if not self.supported or not ACCOUNT_PATTERN.fullmatch(account):
            raise KeychainError("invalid")
        path = self.folder / (account + ".dpapi")
        if path.is_symlink():
            raise KeychainError("invalid")
        return path

    def put(self, account, secret):
        path = self._item(account)
        value = _crypt(secret.reveal().encode("utf-8"), True)
        with path.open("xb") as handle:
            handle.write(value)

    def get(self, account):
        try:
            with self._item(account).open("rb") as handle:
                blob = handle.read(4097)
        except FileNotFoundError:
            return None
        if not 1 <= len(blob) <= 4096:
            raise KeychainError("invalid")
        return Secret(_crypt(blob, False).decode("utf-8"))

    def delete(self, account):
        self._item(account).unlink(missing_ok=True)
