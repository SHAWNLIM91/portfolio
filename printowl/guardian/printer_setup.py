"""Saved registration and read-only adapters for one authenticated P1S.

``PrinterSetup`` owns the lifecycle of the single registered printer:

* metadata (host, serial, camera flag and an opaque Keychain account) lives in the
  Store (``printer_profile`` / ``save_printer_profile`` / ``clear_printer_profile``);
* the LAN Access Code lives only in the vault (Mac login Keychain by default);
* the active ``LiveLink`` and optional ``CameraLink`` are created from both and are
  read-only (MQTT subscribe and camera JPEG only, no PUBLISH, no control).

Rotation order (a failure at any step leaves the previous registration usable):
new code → new opaque account in the vault → Store saved → old account deleted
(best effort). If the Store save fails, the new vault item is removed again.

Lifecycle operations are serialized by one lock. Old clients are stopped before new
ones start, so one printer never has two readers. ``active()`` uses a separate,
short lock, so it does not wait for a slow stop or a Keychain prompt.

Errors shown to the user are fixed Korean messages. No exception text, OS status,
host, serial or code is copied into them.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sys
import threading

from guardian.mac_keychain import ACCOUNT_PATTERN, KeychainError, MacKeychain
from guardian.p1s_lan import LanConfig, Secret


MESSAGES = {
    "duplicate": "이미 등록된 일련번호 또는 IP입니다. 기존 프린터의 연결 정보를 확인하세요.",
    "identity": "다른 프린터는 별도로 추가하세요. 우선 첫 프린터의 등록을 유지해 주세요.",
    "invalid_label": "프린터 이름은 서로 다른 1~28자로 지정하세요. IP, 일련번호와 코드는 입력하지 마세요.",
    "unsupported": "이 환경에서는 Mac 키체인을 사용할 수 없어 프린터 Access Code를 저장하거나 읽을 수 없습니다.",
    "invalid_host": "프린터 IP는 사설 LAN 주소여야 합니다.",
    "invalid_serial": "프린터 일련번호는 영문자와 숫자 6–32자여야 합니다.",
    "invalid_code": "LAN Access Code는 공백 없는 1–64자의 문자여야 합니다.",
    "invalid_camera": "카메라 사용 여부 값이 올바르지 않습니다.",
    "code_required": "새 프린터를 등록하려면 LAN Access Code를 입력하세요. "
                     "같은 일련번호로 이미 등록된 경우에만 비워 둘 수 있습니다.",
    "keychain_missing": "키체인에서 저장된 Access Code를 찾지 못했습니다. Access Code를 다시 입력해 등록하세요.",
    "keychain_denied": "키체인 접근이 거부되었거나 취소되었습니다. 접근을 허용한 뒤 다시 시도하세요.",
    "keychain_locked": "로그인 키체인이 잠겨 있습니다. 잠금을 해제한 뒤 다시 시도하세요.",
    "keychain_invalid": "키체인에 저장된 Access Code 형식이 올바르지 않습니다. Access Code를 다시 입력해 등록하세요.",
    "keychain_failed": "키체인 작업에 실패했습니다. 잠시 후 다시 시도하세요.",
    "store_failed": "프린터 등록 정보를 저장하지 못했습니다. 기존 등록과 연결은 바뀌지 않았습니다.",
    "store_failed_secret_left": "프린터 등록 정보를 저장하지 못했습니다. 기존 등록과 연결은 바뀌지 않았지만, "
                                "새로 저장한 키체인 항목을 지우지 못했습니다. 키체인 접근 앱에서 printowl 항목을 확인하세요.",
    "profile_invalid": "저장된 프린터 정보가 올바르지 않습니다. 프린터를 다시 등록하세요.",
    "store_unreadable": "저장된 프린터 정보를 읽지 못했습니다.",
    "not_registered": "등록된 프린터가 없습니다.",
    "start_failed": "프린터 읽기 연결을 시작하지 못했습니다. 다시 연결을 눌러 재시도하세요.",
    "remove_failed": "프린터 등록 정보를 삭제하지 못했습니다. 연결은 중지했습니다.",
    "secret_left": "프린터 등록을 삭제하고 연결을 중지했지만 키체인의 Access Code 항목을 지우지 못했습니다. "
                   "키체인 접근 앱에서 printowl 항목을 직접 삭제하세요.",
    "old_secret_left": "새 Access Code로 저장했지만 이전 키체인 항목을 지우지 못했습니다. "
                       "키체인 접근 앱에서 이전 printowl 항목을 삭제할 수 있습니다.",
}
if sys.platform == "win32":
    MESSAGES.update({
        "unsupported": "이 서버에서는 보안 저장소를 사용할 수 없습니다. 설치한 Windows 서버에서 추가하세요.",
        "keychain_missing": "저장된 코드를 찾지 못했습니다. 이 프린터의 Access Code를 다시 입력하세요.",
        "keychain_failed": "Windows 보안 저장소를 열지 못했습니다. 서버 실행 계정과 데이터 폴더를 확인하세요.",
        "keychain_invalid": "저장된 코드가 올바르지 않습니다. Access Code를 다시 입력하세요.",
        "store_failed_secret_left": "등록에 실패하고 암호화된 항목이 남았습니다. 서버의 데이터 폴더를 확인하세요.",
        "secret_left": "등록을 해제했지만 암호화된 항목이 남았습니다. 서버의 데이터 폴더를 확인하세요.",
        "old_secret_left": "새 코드를 저장했지만 이전 암호화 항목을 지우지 못했습니다.",
    })

KEYCHAIN_MESSAGES = {"unsupported": "unsupported", "denied": "keychain_denied", "locked": "keychain_locked",
                     "invalid": "keychain_invalid"}


class PrinterSetupError(Exception):
    """A user-displayable failure. ``str(error)`` is always one fixed message."""

    def __init__(self, code):
        self.code = code if code in MESSAGES else "keychain_failed"
        super().__init__(MESSAGES[self.code])

    @property
    def message(self):
        return MESSAGES[self.code]


def device_id_for(serial):
    """Stable local device id per serial, so a new printer never inherits older telemetry."""
    return "p1s-" + hashlib.sha256(serial.encode("utf-8")).hexdigest()[:16]


def new_account():
    return "printowl-p1s-" + secrets.token_hex(16)


def _keychain_code(exc):
    return KEYCHAIN_MESSAGES.get(exc.code, "keychain_failed") if isinstance(exc, KeychainError) else "keychain_failed"


def _config(host, serial):
    if not isinstance(host, str):
        raise PrinterSetupError("invalid_host")
    if not isinstance(serial, str):
        raise PrinterSetupError("invalid_serial")
    host, serial = host.strip(), serial.strip()
    try:
        return LanConfig(host=host, serial=serial, device_id=device_id_for(serial))
    except ValueError as exc:
        # LanConfig messages are fixed strings of this project; only their category is used.
        raise PrinterSetupError("invalid_host" if str(exc).startswith("printer host") else "invalid_serial") from None


class PrinterSetup:
    """One saved printer registration and its active read-only clients."""

    def __init__(self, store, *, vault=None, link_factory=None, camera_factory=None, ca_file=None):
        self.store = store
        self._ca_file = ca_file
        self._vault = vault if vault is not None else MacKeychain()
        self._link_factory = link_factory or self._default_link
        self._camera_factory = camera_factory or self._default_camera
        self._ops = threading.RLock()      # serializes register/start/retry/remove/stop
        self._state = threading.Lock()     # guards the published clients and the error
        self._link = None
        self._camera = None
        self._error = None

    # ---- default adapters -------------------------------------------------------
    def _default_link(self, config, secret):
        from guardian.live_link import LiveLink
        return LiveLink(config, secret, self.store)

    @staticmethod
    def _default_camera(config, secret):
        from guardian.p1s_camera import CameraLink
        return CameraLink(config, secret)

    # ---- read-only views ------------------------------------------------------
    @property
    def supported(self):
        try:
            return bool(self._vault.supported)
        except Exception:  # noqa: BLE001 - an unusable vault is simply unsupported
            return False

    def _profile(self):
        """The stored profile validated, or None. Raises PrinterSetupError for a broken one."""
        try:
            profile = self.store.printer_profile()
        except Exception:  # noqa: BLE001
            raise PrinterSetupError("store_unreadable") from None
        if profile is None:
            return None
        if not isinstance(profile, dict):
            raise PrinterSetupError("profile_invalid")
        account = profile.get("keychain_account")
        if (not isinstance(account, str) or not ACCOUNT_PATTERN.match(account)
                or type(profile.get("camera_enabled")) is not bool):
            raise PrinterSetupError("profile_invalid")
        try:
            config = _config(profile.get("host"), profile.get("serial"))
        except PrinterSetupError:
            raise PrinterSetupError("profile_invalid") from None
        return {"host": config.host, "serial": config.serial, "camera_enabled": profile["camera_enabled"],
                "keychain_account": account, "config": config}

    def saved(self):
        """``{host, serial, camera_enabled}`` of the registration, or None. No account or secret."""
        try:
            profile = self._profile()
        except PrinterSetupError:
            return None
        if profile is None:
            return None
        return {"host": profile["host"], "serial": profile["serial"], "camera_enabled": profile["camera_enabled"]}

    def active(self):
        """``(link, camera)`` published together; either may be None."""
        with self._state:
            return self._link, self._camera

    def error(self):
        with self._state:
            return self._error

    def _set_error(self, code):
        with self._state:
            self._error = MESSAGES[code] if code else None

    # ---- client swap (caller holds _ops) ------------------------------------------
    def _stop_clients(self):
        with self._state:
            link, camera, self._link, self._camera = self._link, self._camera, None, None
        for client in (camera, link):
            if client is not None:
                try:
                    client.stop()
                except Exception:  # noqa: BLE001 - keep stopping the other client
                    pass

    def _activate(self, config, secret, camera_enabled):
        if self._ca_file:
            config.ca_file = self._ca_file
        self._stop_clients()
        link = camera = None
        try:
            link = self._link_factory(config, secret)
            camera = self._camera_factory(config, secret) if camera_enabled else None
            link.start()
            if camera is not None:
                camera.start()
        except Exception:  # noqa: BLE001 - adapter details are not shown to the user
            for client in (camera, link):
                if client is not None:
                    try:
                        client.stop()
                    except Exception:  # noqa: BLE001
                        pass
            raise PrinterSetupError("start_failed") from None
        with self._state:
            self._link, self._camera = link, camera

    def _read_secret(self, account):
        try:
            secret = self._vault.get(account)
        except Exception as exc:  # noqa: BLE001
            raise PrinterSetupError(_keychain_code(exc)) from None
        if secret is None:
            raise PrinterSetupError("keychain_missing")
        if not isinstance(secret, Secret):
            raise PrinterSetupError("keychain_invalid")
        return secret

    def _require_supported(self):
        if not self.supported:
            raise PrinterSetupError("unsupported")

    # ---- lifecycle --------------------------------------------------------------
    def register(self, host, serial, access_code, camera_enabled):
        """Validate, save and activate. Raises PrinterSetupError with a fixed message."""
        with self._ops:
            try:
                self._register(host, serial, access_code, camera_enabled)
            except PrinterSetupError as exc:
                if exc.code == "start_failed":  # a saved registration without a running reader
                    self._set_error(exc.code)
                raise

    def _register(self, host, serial, access_code, camera_enabled):
        if type(camera_enabled) is not bool:
            raise PrinterSetupError("invalid_camera")
        config = _config(host, serial)
        blank = access_code is None or (isinstance(access_code, str) and not access_code.strip())
        new_secret = None
        if not blank:
            try:
                new_secret = Secret(access_code)
            except ValueError:
                raise PrinterSetupError("invalid_code") from None
        self._require_supported()
        try:
            existing = self._profile()
        except PrinterSetupError:
            existing = None  # a broken profile is replaced; it cannot supply a code
        if blank:
            if existing is None or existing["serial"] != config.serial:
                raise PrinterSetupError("code_required")
            account, secret = existing["keychain_account"], self._read_secret(existing["keychain_account"])
        else:
            account, secret = new_account(), new_secret
            try:
                self._vault.put(account, secret)
            except Exception as exc:  # noqa: BLE001
                raise PrinterSetupError(_keychain_code(exc)) from None
        profile = {"host": config.host, "serial": config.serial, "camera_enabled": camera_enabled,
                   "keychain_account": account}
        try:
            self.store.save_printer_profile(profile)
        except Exception:  # noqa: BLE001
            if blank:
                raise PrinterSetupError("store_failed") from None
            try:
                self._vault.delete(account)
            except Exception:  # noqa: BLE001
                raise PrinterSetupError("store_failed_secret_left") from None
            raise PrinterSetupError("store_failed") from None
        notice = None
        if not blank and existing is not None and existing["keychain_account"] != account:
            try:
                self._vault.delete(existing["keychain_account"])
            except Exception:  # noqa: BLE001
                notice = "old_secret_left"
        self._activate(config, secret, camera_enabled)
        self._set_error(notice)

    def _load_and_activate(self):
        profile = self._profile()
        if profile is None:
            self._stop_clients()
            raise PrinterSetupError("not_registered")
        self._require_supported()
        secret = self._read_secret(profile["keychain_account"])
        self._activate(profile["config"], secret, profile["camera_enabled"])

    def start_saved(self):
        """Activate the saved printer at startup. Never raises; returns True when started."""
        with self._ops:
            try:
                self._load_and_activate()
            except PrinterSetupError as exc:
                self._set_error(None if exc.code == "not_registered" else exc.code)
                return False
            except Exception:  # noqa: BLE001 - startup must not fail because of the printer
                self._set_error("start_failed")
                return False
            self._set_error(None)
            return True

    def retry(self):
        """Reconnect the saved printer on an explicit user action."""
        with self._ops:
            try:
                self._load_and_activate()
            except PrinterSetupError as exc:
                if exc.code != "not_registered":
                    self._set_error(exc.code)
                raise
            except Exception:  # noqa: BLE001
                self._set_error("start_failed")
                raise PrinterSetupError("start_failed") from None
            self._set_error(None)

    def remove(self):
        """Disconnect, delete the registration, then delete its Keychain item."""
        with self._ops:
            self._stop_clients()
            try:
                profile = self.store.printer_profile()
            except Exception:  # noqa: BLE001
                profile = None
            account = profile.get("keychain_account") if isinstance(profile, dict) else None
            try:
                self.store.clear_printer_profile()
            except Exception:  # noqa: BLE001
                self._set_error("remove_failed")
                raise PrinterSetupError("remove_failed") from None
            self._set_error(None)
            if isinstance(account, str) and ACCOUNT_PATTERN.match(account):
                try:
                    self._vault.delete(account)
                except Exception:  # noqa: BLE001
                    self._set_error("secret_left")
                    raise PrinterSetupError("secret_left") from None

    def stop(self):
        """Stop the active clients. The registration and Keychain item stay."""
        with self._ops:
            self._stop_clients()
