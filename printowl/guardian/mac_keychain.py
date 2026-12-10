"""Store the P1S LAN Access Code in the user's login Keychain (macOS only).

The code moves only between this process and Security.framework, through the
generic-password ``SecItem`` API called with ``ctypes``. No helper process is
started, so the code never appears in process arguments, stdout or logs, and it
is never written to disk by this module. Items use the default (login, file-based)
Keychain, which needs no app entitlement.

Vault interface used by :mod:`guardian.printer_setup`::

    supported -> bool
    get(account) -> Secret | None     (None: no item for this account)
    put(account, secret)              (adds, or replaces the value of, one item)
    delete(account)                   (no error when the item is already gone)

Failures raise :class:`KeychainError` with a fixed ``code``. OS status numbers are
kept on the exception for diagnosis but never put in its message.

Honest limits: Python ``str`` objects cannot be wiped, so a copy of the code stays in
process memory until garbage collection. A temporary byte buffer passed to
Security.framework is zeroed after use. macOS may ask the user to allow Keychain
access for this Python or app binary; refusing is reported as ``denied``.
"""

from __future__ import annotations

import ctypes
import re
import sys
import threading

from guardian.p1s_lan import Secret


SERVICE = "printowl.p1s-lan-access-code"
LABEL = "printowl P1S LAN Access Code"
ACCOUNT_PATTERN = re.compile(r"^printowl-p1s-[0-9a-f]{32}$")
SECURITY_PATH = "/System/Library/Frameworks/Security.framework/Security"
CF_PATH = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
CF_UTF8 = 0x08000100

ERR_SUCCESS = 0
ERR_NOT_FOUND = -25300
ERR_DUPLICATE = -25299
STATUS_CODES = {
    -128: "denied",        # errSecUserCanceled
    -25293: "denied",      # errSecAuthFailed
    -25308: "locked",      # errSecInteractionNotAllowed
    -25291: "unavailable", # errSecNotAvailable
    -34018: "unavailable", # errSecMissingEntitlement
}


class KeychainError(Exception):
    """A Keychain failure with a fixed code: unsupported, denied, locked, unavailable, invalid, failed."""

    def __init__(self, code, status=None):
        super().__init__(code)
        self.code = code
        self.status = status


def _check_account(account):
    if not isinstance(account, str) or not ACCOUNT_PATTERN.match(account):
        raise KeychainError("invalid")


class _Native:
    """ctypes bindings. Loaded once; any missing symbol means "unsupported"."""

    def __init__(self):
        cf = ctypes.CDLL(CF_PATH)
        sec = ctypes.CDLL(SECURITY_PATH)
        vp, i32, clong = ctypes.c_void_p, ctypes.c_int32, ctypes.c_long

        def bind(lib, name, restype, *argtypes):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = restype, list(argtypes)
            return fn

        self.CFStringCreateWithCString = bind(cf, "CFStringCreateWithCString", vp, vp, ctypes.c_char_p, ctypes.c_uint32)
        self.CFDataCreate = bind(cf, "CFDataCreate", vp, vp, vp, clong)
        self.CFDataGetLength = bind(cf, "CFDataGetLength", clong, vp)
        self.CFDataGetBytePtr = bind(cf, "CFDataGetBytePtr", vp, vp)
        self.CFDataGetTypeID = bind(cf, "CFDataGetTypeID", ctypes.c_ulong)
        self.CFGetTypeID = bind(cf, "CFGetTypeID", ctypes.c_ulong, vp)
        self.CFDictionaryCreate = bind(cf, "CFDictionaryCreate", vp, vp, ctypes.POINTER(vp), ctypes.POINTER(vp),
                                       clong, vp, vp)
        self.CFRelease = bind(cf, "CFRelease", None, vp)
        self.SecItemAdd = bind(sec, "SecItemAdd", i32, vp, ctypes.POINTER(vp))
        self.SecItemCopyMatching = bind(sec, "SecItemCopyMatching", i32, vp, ctypes.POINTER(vp))
        self.SecItemUpdate = bind(sec, "SecItemUpdate", i32, vp, vp)
        self.SecItemDelete = bind(sec, "SecItemDelete", i32, vp)

        self.key_callbacks = ctypes.addressof(ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        self.value_callbacks = ctypes.addressof(ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        self.true = vp.in_dll(cf, "kCFBooleanTrue").value
        for name in ("kSecClass", "kSecClassGenericPassword", "kSecAttrService", "kSecAttrAccount", "kSecAttrLabel",
                     "kSecValueData", "kSecReturnData", "kSecMatchLimit", "kSecMatchLimitOne"):
            setattr(self, name, vp.in_dll(sec, name).value)

    # ---- CoreFoundation helpers (caller releases every returned object) ----
    def string(self, text):
        ref = self.CFStringCreateWithCString(None, text.encode("utf-8"), CF_UTF8)
        if not ref:
            raise KeychainError("failed")
        return ref

    def data(self, buffer):
        raw = (ctypes.c_char * len(buffer)).from_buffer(buffer) if buffer else None
        ref = self.CFDataCreate(None, ctypes.cast(raw, ctypes.c_void_p) if raw is not None else None, len(buffer))
        if not ref:
            raise KeychainError("failed")
        return ref

    def dictionary(self, pairs):
        count = len(pairs)
        keys = (ctypes.c_void_p * count)(*[key for key, _ in pairs])
        values = (ctypes.c_void_p * count)(*[value for _, value in pairs])
        ref = self.CFDictionaryCreate(None, keys, values, count, self.key_callbacks, self.value_callbacks)
        if not ref:
            raise KeychainError("failed")
        return ref


class MacKeychain:
    """Generic-password items, one per opaque account, under one fixed service."""

    def __init__(self, service=SERVICE):
        self.service = service
        self._lock = threading.Lock()
        self._native = None
        self._load_failed = False

    @property
    def supported(self):
        return self._load() is not None

    def _load(self):
        if sys.platform != "darwin" or self._load_failed:
            return None
        if self._native is None:
            try:
                self._native = _Native()
            except (OSError, AttributeError, ValueError):
                self._load_failed = True
                return None
        return self._native

    def _require(self):
        native = self._load()
        if native is None:
            raise KeychainError("unsupported")
        return native

    @staticmethod
    def _status(status):
        return KeychainError(STATUS_CODES.get(status, "failed"), status)

    def _query(self, native, account, owned, extra=()):
        """Base query for one item. Created CF objects are appended to ``owned``."""
        service = native.string(self.service)
        owned.append(service)
        account_ref = native.string(account)
        owned.append(account_ref)
        pairs = [(native.kSecClass, native.kSecClassGenericPassword), (native.kSecAttrService, service),
                 (native.kSecAttrAccount, account_ref), *extra]
        query = native.dictionary(pairs)
        owned.append(query)
        return query

    @staticmethod
    def _release(native, owned):
        for ref in reversed(owned):
            if ref:
                native.CFRelease(ref)

    # ---- vault interface -------------------------------------------------------
    def get(self, account):
        _check_account(account)
        native = self._require()
        owned, result = [], ctypes.c_void_p()
        with self._lock:
            try:
                query = self._query(native, account, owned, [(native.kSecReturnData, native.true),
                                                             (native.kSecMatchLimit, native.kSecMatchLimitOne)])
                status = native.SecItemCopyMatching(query, ctypes.byref(result))
                if status == ERR_NOT_FOUND:
                    return None
                if status != ERR_SUCCESS:
                    raise self._status(status)
                if not result.value or native.CFGetTypeID(result.value) != native.CFDataGetTypeID():
                    raise KeychainError("invalid")
                length = native.CFDataGetLength(result.value)
                if not 0 < length <= 256:
                    raise KeychainError("invalid")
                raw = ctypes.string_at(native.CFDataGetBytePtr(result.value), length)
            finally:
                if result.value:
                    native.CFRelease(result.value)
                self._release(native, owned)
        try:
            return Secret(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise KeychainError("invalid") from None

    def put(self, account, secret):
        _check_account(account)
        if not isinstance(secret, Secret):
            raise KeychainError("invalid")
        native = self._require()
        buffer = bytearray(secret.reveal().encode("utf-8"))
        owned = []
        with self._lock:
            try:
                value = native.data(buffer)
                owned.append(value)
                label = native.string(LABEL)
                owned.append(label)
                query = self._query(native, account, owned, [(native.kSecValueData, value),
                                                             (native.kSecAttrLabel, label)])
                status = native.SecItemAdd(query, None)
                if status == ERR_DUPLICATE:
                    match = self._query(native, account, owned)
                    update = native.dictionary([(native.kSecValueData, value)])
                    owned.append(update)
                    status = native.SecItemUpdate(match, update)
                if status != ERR_SUCCESS:
                    raise self._status(status)
            finally:
                buffer[:] = bytes(len(buffer))
                self._release(native, owned)

    def delete(self, account):
        _check_account(account)
        native = self._require()
        owned = []
        with self._lock:
            try:
                status = native.SecItemDelete(self._query(native, account, owned))
                if status not in (ERR_SUCCESS, ERR_NOT_FOUND):
                    raise self._status(status)
            finally:
                self._release(native, owned)
