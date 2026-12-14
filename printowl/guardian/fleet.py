"""A primary database plus independent, locally enrolled P1S runtimes."""

import re
import sqlite3
import sys
import threading
from pathlib import Path

from guardian.mac_keychain import MacKeychain
from guardian.printer_setup import PrinterSetup, PrinterSetupError, _config, device_id_for
from guardian.store import Store


def prefix(key):
    return "" if key == "main" else "/p/" + key


def split_path(path):
    """Only a literal printer segment can select an extra. Never guess a missing device."""
    if not path.startswith("/p/"):
        return "main", path
    match = re.fullmatch(r"/p/(p1s-[a-f0-9]{16})(/[^/].*|/)", path)
    if not match:
        return None, None
    return match.groups()


def _identity(serial):
    return device_id_for(serial.upper())


def _profile(app):
    if app.printer_setup:
        return app.printer_setup.saved()
    if app.link:
        return {"host": app.link.config.host, "serial": app.link.config.serial}
    return None


class PrinterFleet:
    """Serialize enrollment, publish an immutable-by-convention directory for fast reads."""

    def __init__(self, primary, *, vault=None, setup_factory=PrinterSetup):
        self.primary = primary
        self.folder = (Path(primary.store.path).resolve().with_suffix(".printers")
                       if primary.store.path != ":memory:" else None)
        if vault is None and sys.platform == "win32":
            from guardian.windows_vault import WindowsVault
            vault = WindowsVault(self.folder)
        self.vault = vault if vault is not None else MacKeychain()
        self.setup_factory = setup_factory
        self._ops = threading.Lock()
        self._devices = {"main": primary}
        self.restore_error = False
        primary.fleet = self

    def get(self, key):
        return self._devices.get(key)

    def members(self):
        return tuple(self._devices.values())

    def can_add(self):
        return bool(self.folder and self.vault.supported and _profile(self.primary))

    def directory(self):
        printers = []
        for key, app in self._devices.items():
            try:
                data = app.remote_snapshot()
                status = data["print"]
                alert = data["vision"].get("alert") or {}
            except Exception:  # A failed reader must not hide the remaining printers.
                status, alert = {}, {}
            fresh = status.get("status_fresh") is True
            pct = status.get("progress_pct")
            printers.append({"id": key, "name": app.printer_name,
                             "state": status.get("job_state", "unknown") if fresh else "unknown",
                             "progress_pct": pct if fresh and type(pct) in (int, float) and 0 <= pct <= 100 else None,
                             "alert": alert.get("reviewed_normal") is False})
        return {"printers": printers}

    def _validate(self, key, host, serial, name=None):
        for other, app in self._devices.items():
            if other == key:
                continue
            profile = _profile(app)
            if profile and (profile["host"] == host or profile["serial"].upper() == serial.upper()):
                raise PrinterSetupError("duplicate")
            if name and name.casefold() == app.printer_name.casefold():
                raise PrinterSetupError("invalid_label")

    def _open(self, path):
        if path.is_symlink() or self.folder.is_symlink():
            raise PrinterSetupError("store_failed")
        store = Store(path)
        try:
            ca = self.primary.link.config.ca_file if self.primary.link else None
            setup = self.setup_factory(store, vault=self.vault, ca_file=ca)
            app = type(self.primary)(store, printer_setup=setup)
            app.printer_id = path.stem
            app.fleet = self
            app.push_sends, app.push_delivery = self.primary.push_sends, self.primary.push_delivery
            return app
        except Exception:
            store.close()
            raise

    def _publish(self, app):
        app.auto_vision.start()
        self._devices = {**self._devices, app.printer_id: app}

    @staticmethod
    def _stop(app):
        app.auto_vision.stop()
        app.printer_setup.stop()
        app.store.close()

    def restore(self):
        with self._ops:
            if not self.folder or not self.folder.exists():
                return
            try:
                files = sorted(self.folder.iterdir())
            except OSError:
                self.restore_error = True
                return
            for path in files:
                if not re.fullmatch(r"p1s-[a-f0-9]{16}\.sqlite3", path.name) or path.stem in self._devices:
                    continue
                app = None
                try:
                    app = self._open(path)
                    if not app.store.printer_profile():  # removed, retain history
                        continue
                    profile = _profile(app)
                    if not profile or _identity(profile["serial"]) != path.stem:
                        raise PrinterSetupError("profile_invalid")
                    name = app.store.printer_label()
                    if not name or not name.isprintable() or len(name) > 28:
                        raise PrinterSetupError("invalid_label")
                    self._validate(path.stem, profile["host"], profile["serial"], name)
                    app.printer_name = name
                    app.printer_setup.start_saved()  # keep failed registrations available for retry
                    self._publish(app)
                except (OSError, sqlite3.Error, PrinterSetupError):
                    self.restore_error = True
                finally:
                    if app and self.get(path.stem) is not app:
                        self._stop(app)

    def _add(self, form):
        if not self.can_add():
            raise PrinterSetupError("identity")
        cfg = _config(form.get("host"), form.get("serial"))
        name = form.get("name", "").strip()
        code = form.get("access_code", "").strip()
        if not code:
            raise PrinterSetupError("code_required")
        if (not 1 <= len(name) <= 28 or not name.isprintable()
                or any(item.casefold() in name.casefold() for item in (cfg.host, cfg.serial, code))):
            raise PrinterSetupError("invalid_label")
        key = _identity(cfg.serial)
        self._validate(None, cfg.host, cfg.serial, name)
        self.folder.mkdir(mode=0o700, exist_ok=True)
        app = self._open(self.folder / (key + ".sqlite3"))
        try:
            if app.store.printer_profile():
                raise PrinterSetupError("duplicate")
            app.printer_name = name
            app.store.save_printer_label(name)
            try:
                app.printer_setup.register(cfg.host, cfg.serial, code, form.get("camera") == "on")
            except PrinterSetupError as exc:
                if exc.code == "start_failed":
                    self._publish(app)
                raise
            self._publish(app)
            return key
        finally:
            if self.get(key) is not app:
                self._stop(app)

    def manage(self, app, path, form):
        """Called only by the same-origin local dashboard after host and origin checks."""
        with self._ops:
            key = app.printer_id
            if self.get(key) is not app:
                raise PrinterSetupError("not_registered")
            if path == "/printer/add":
                return self._add(form), "프린터를 추가했습니다. 연결 상태를 확인하세요."
            setup = app.printer_setup
            if not setup or not setup.supported:
                raise PrinterSetupError("unsupported")
            if path == "/printer/register":
                cfg = _config(form.get("host"), form.get("serial"))
                if key != "main" or len(self._devices) > 1:
                    current = _profile(app)
                    if not current or cfg.serial != current["serial"]:
                        raise PrinterSetupError("identity")
                self._validate(key, cfg.host, cfg.serial)
                setup.register(cfg.host, cfg.serial, form.get("access_code"), form.get("camera") == "on")
                return key, "연결 정보를 저장했습니다."
            if path == "/printer/retry":
                setup.retry()
                return key, "프린터 연결을 다시 시작했습니다."
            if path != "/printer/remove" or (key == "main" and len(self._devices) > 1):
                raise PrinterSetupError("identity")
            try:
                setup.remove()
            finally:
                if key != "main" and not app.store.printer_profile():
                    self._devices = {k: v for k, v in self._devices.items() if k != key}
                    self._stop(app)
            return "main", "등록을 해제했습니다. 작업 기록은 보관됩니다."

    def close(self):
        with self._ops:
            devices, self._devices = self._devices, {"main": self.primary}
            for key, app in devices.items():
                if key != "main":
                    self._stop(app)
