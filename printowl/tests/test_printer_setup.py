"""Saved P1S registration, Keychain vault contract and read-only client lifecycle.

Offline only: fake vault, fake store and fake readers. No Keychain item is written,
no printer, NAS or network is contacted. Nothing here is real-device evidence.
"""

import sys
import threading
import unittest
from unittest import mock

from guardian import mac_keychain
from guardian.mac_keychain import KeychainError, MacKeychain
from guardian.p1s_lan import LanConfig, Secret
from guardian.printer_setup import MESSAGES, PrinterSetup, PrinterSetupError, device_id_for


CODE = "sentinel-access-code-42"
NEW_CODE = "rotated-code-77"
SERIAL = "01P00A123456789"
OTHER_SERIAL = "01P00A999999999"
HOST = "192.168.0.50"


class FakeVault:
    def __init__(self, supported=True):
        self.supported = supported
        self.items = {}
        self.log = []
        self.fail = {}  # operation -> exception

    def _maybe_fail(self, op):
        if op in self.fail:
            raise self.fail[op]

    def get(self, account):
        self.log.append(("get", account))
        self._maybe_fail("get")
        return self.items.get(account)

    def put(self, account, secret):
        self.log.append(("put", account))
        self._maybe_fail("put")
        assert isinstance(secret, Secret)
        self.items[account] = secret

    def delete(self, account):
        self.log.append(("delete", account))
        self._maybe_fail("delete")
        self.items.pop(account, None)


class FakeStore:
    def __init__(self, log):
        self.profile = None
        self.log = log
        self.fail_save = self.fail_clear = self.fail_read = False

    def printer_profile(self):
        if self.fail_read:
            raise RuntimeError("disk I/O error at /private/path")
        return dict(self.profile) if self.profile else None

    def save_printer_profile(self, profile):
        self.log.append(("save", profile["keychain_account"]))
        if self.fail_save:
            raise RuntimeError("database is locked")
        assert set(profile) == {"host", "serial", "camera_enabled", "keychain_account"}
        self.profile = dict(profile)

    def clear_printer_profile(self):
        self.log.append(("clear", None))
        if self.fail_clear:
            raise RuntimeError("database is locked")
        self.profile = None


class Reader:
    """Fake LiveLink/CameraLink recording start/stop and the concurrent reader count."""

    running = {"link": 0, "camera": 0}
    peak = {"link": 0, "camera": 0}

    def __init__(self, kind, config, secret, log, fail_start=False):
        self.kind, self.config, self.secret, self.log = kind, config, secret, log
        self.fail_start = fail_start
        self.started = self.stopped = False

    def start(self):
        if self.fail_start:
            raise OSError("boom 192.168.0.50")
        self.started = True
        Reader.running[self.kind] += 1
        Reader.peak[self.kind] = max(Reader.peak[self.kind], Reader.running[self.kind])
        self.log.append(("start", self.kind))

    def stop(self):
        if self.started and not self.stopped:
            Reader.running[self.kind] -= 1
        self.stopped = True
        self.log.append(("stop", self.kind))
        return True


class SetupCase(unittest.TestCase):
    def setUp(self):
        Reader.running = {"link": 0, "camera": 0}
        Reader.peak = {"link": 0, "camera": 0}
        self.log = []
        self.vault = FakeVault()
        self.vault.log = self.log
        self.store = FakeStore(self.log)
        self.fail_link_start = False
        self.created = []
        self.setup = PrinterSetup(self.store, vault=self.vault, link_factory=self.make_link,
                                  camera_factory=self.make_camera)

    def make_link(self, config, secret):
        reader = Reader("link", config, secret, self.log, self.fail_link_start)
        self.created.append(reader)
        return reader

    def make_camera(self, config, secret):
        reader = Reader("camera", config, secret, self.log)
        self.created.append(reader)
        return reader

    def register(self, code=CODE, serial=SERIAL, host=HOST, camera=True):
        self.setup.register(host, serial, code, camera)

    def assertFixed(self, error, code):
        self.assertEqual(error.code, code)
        self.assertEqual(str(error), MESSAGES[code])
        self.assertIsNone(error.__cause__)
        # No underlying exception (which could carry OS or input detail) is shown in a traceback.
        self.assertTrue(error.__context__ is None or error.__suppress_context__)


class RegisterTests(SetupCase):
    def test_register_saves_secret_first_then_profile_then_starts_readers(self):
        self.register()
        account = self.store.profile["keychain_account"]
        self.assertRegex(account, r"^printowl-p1s-[0-9a-f]{32}$")
        self.assertEqual(self.log[:2], [("put", account), ("save", account)])
        self.assertEqual(self.vault.items[account].reveal(), CODE)
        self.assertEqual(self.setup.saved(), {"host": HOST, "serial": SERIAL, "camera_enabled": True})
        link, camera = self.setup.active()
        self.assertTrue(link.started and camera.started)
        self.assertEqual(link.config.device_id, device_id_for(SERIAL))
        self.assertEqual((link.config.host, link.config.serial), (HOST, SERIAL))
        self.assertIs(link.secret, camera.secret)
        self.assertIsNone(self.setup.error())
        self.assertTrue(self.setup.supported)

    def test_secret_stays_out_of_profile_views_and_repr(self):
        self.register()
        for text in (repr(self.setup.saved()), repr(self.store.profile), repr(self.setup.__dict__),
                     repr(self.setup.active()), str(self.setup.error())):
            self.assertNotIn(CODE, text)
        self.assertNotIn("keychain_account", self.setup.saved())

    def test_camera_disabled_starts_only_the_status_reader(self):
        self.register(camera=False)
        link, camera = self.setup.active()
        self.assertIsNotNone(link)
        self.assertIsNone(camera)

    def test_invalid_inputs_touch_neither_vault_nor_store(self):
        cases = [(("8.8.8.8", SERIAL, CODE, True), "invalid_host"),
                 (("printer.local", SERIAL, CODE, True), "invalid_host"),
                 ((HOST, "bad serial!", CODE, True), "invalid_serial"),
                 ((HOST, None, CODE, True), "invalid_serial"),
                 ((HOST, SERIAL, "has space", True), "invalid_code"),
                 ((HOST, SERIAL, "x" * 65, True), "invalid_code"),
                 ((HOST, SERIAL, CODE, "on"), "invalid_camera")]
        for args, code in cases:
            with self.subTest(code=code, args=args[:2]):
                with self.assertRaises(PrinterSetupError) as ctx:
                    self.setup.register(*args)
                self.assertFixed(ctx.exception, code)
        self.assertEqual(self.log, [])
        self.assertEqual(self.setup.active(), (None, None))

    def test_blank_code_requires_the_same_registered_serial(self):
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register(code="  ")
        self.assertFixed(ctx.exception, "code_required")
        self.register()
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register(code="", serial=OTHER_SERIAL)
        self.assertFixed(ctx.exception, "code_required")
        self.assertEqual(self.store.profile["serial"], SERIAL)

    def test_blank_code_reuses_the_existing_secret_for_the_same_serial(self):
        self.register()
        account = self.store.profile["keychain_account"]
        old_link, old_camera = self.setup.active()
        self.log.clear()
        self.register(code=None, host="192.168.0.77", camera=False)
        self.assertEqual(self.store.profile, {"host": "192.168.0.77", "serial": SERIAL, "camera_enabled": False,
                                              "keychain_account": account})
        self.assertNotIn("put", [op for op, _ in self.log])
        self.assertNotIn("delete", [op for op, _ in self.log])
        self.assertTrue(old_link.stopped and old_camera.stopped)
        link, camera = self.setup.active()
        self.assertEqual(link.secret.reveal(), CODE)
        self.assertEqual(link.config.host, "192.168.0.77")
        self.assertIsNone(camera)

    def test_blank_code_with_missing_keychain_item_keeps_current_registration(self):
        self.register()
        self.vault.items.clear()
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register(code="")
        self.assertFixed(ctx.exception, "keychain_missing")

    def test_rotation_uses_a_new_account_and_deletes_the_old_one_only_after_saving(self):
        self.register()
        old = self.store.profile["keychain_account"]
        self.log.clear()
        self.register(code=NEW_CODE)
        new = self.store.profile["keychain_account"]
        self.assertNotEqual(old, new)
        ops = [entry for entry in self.log if entry[0] in ("put", "save", "delete")]
        self.assertEqual(ops, [("put", new), ("save", new), ("delete", old)])
        self.assertEqual(set(self.vault.items), {new})
        self.assertEqual(self.setup.active()[0].secret.reveal(), NEW_CODE)

    def test_store_failure_removes_the_new_item_and_keeps_old_readers(self):
        self.register()
        old_profile, old_active = dict(self.store.profile), self.setup.active()
        self.store.fail_save = True
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register(code=NEW_CODE)
        self.assertFixed(ctx.exception, "store_failed")
        self.assertEqual(self.store.profile, old_profile)
        self.assertEqual(set(self.vault.items), {old_profile["keychain_account"]})
        self.assertEqual(self.setup.active(), old_active)
        self.assertFalse(old_active[0].stopped)

    def test_store_failure_with_failed_cleanup_says_an_item_was_left(self):
        self.store.fail_save = True
        self.vault.fail["delete"] = KeychainError("denied", -128)
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register()
        self.assertFixed(ctx.exception, "store_failed_secret_left")
        self.assertIsNone(self.store.profile)

    def test_keychain_write_failures_map_to_fixed_messages(self):
        for exc, code in ((KeychainError("denied", -128), "keychain_denied"),
                          (KeychainError("locked", -25308), "keychain_locked"),
                          (KeychainError("failed", -1), "keychain_failed"),
                          (RuntimeError("secret " + CODE), "keychain_failed")):
            with self.subTest(code=code):
                self.vault.fail["put"] = exc
                with self.assertRaises(PrinterSetupError) as ctx:
                    self.register()
                self.assertFixed(ctx.exception, code)
                self.assertNotIn(CODE, str(ctx.exception))
        self.assertIsNone(self.store.profile)

    def test_unsupported_vault_rejects_registration(self):
        self.vault.supported = False
        self.assertFalse(self.setup.supported)
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register()
        self.assertFixed(ctx.exception, "unsupported")
        self.assertIsNone(self.store.profile)

    def test_old_item_cleanup_failure_is_reported_but_connection_runs(self):
        self.register()
        self.vault.fail["delete"] = KeychainError("denied", -128)
        self.register(code=NEW_CODE)
        self.assertEqual(self.setup.error(), MESSAGES["old_secret_left"])
        self.assertTrue(self.setup.active()[0].started)

    def test_reader_start_failure_keeps_the_registration_for_retry(self):
        self.fail_link_start = True
        with self.assertRaises(PrinterSetupError) as ctx:
            self.register()
        self.assertFixed(ctx.exception, "start_failed")
        self.assertIsNotNone(self.store.profile)
        self.assertEqual(self.setup.active(), (None, None))
        self.assertEqual(self.setup.error(), MESSAGES["start_failed"])
        self.assertTrue(all(reader.stopped for reader in self.created))
        self.fail_link_start = False
        self.setup.retry()
        self.assertIsNone(self.setup.error())
        self.assertTrue(self.setup.active()[0].started)


class StartupAndRetryTests(SetupCase):
    def save(self, code=CODE):
        account = "printowl-p1s-" + "a" * 32
        if code is not None:
            self.vault.items[account] = Secret(code)
        self.store.profile = {"host": HOST, "serial": SERIAL, "camera_enabled": True, "keychain_account": account}
        return account

    def test_start_saved_without_registration(self):
        self.assertFalse(self.setup.start_saved())
        self.assertIsNone(self.setup.error())
        self.assertEqual(self.setup.active(), (None, None))
        self.assertIsNone(self.setup.saved())

    def test_start_saved_activates_saved_printer(self):
        self.save()
        self.assertTrue(self.setup.start_saved())
        link, camera = self.setup.active()
        self.assertEqual(link.secret.reveal(), CODE)
        self.assertTrue(camera.started)

    def test_expected_keychain_problems_never_raise_at_startup(self):
        cases = [(None, None, "keychain_missing"),
                 (CODE, KeychainError("locked", -25308), "keychain_locked"),
                 (CODE, KeychainError("denied", -128), "keychain_denied"),
                 (CODE, KeychainError("invalid"), "keychain_invalid"),
                 (CODE, OSError("dlopen failed"), "keychain_failed")]
        for code, failure, expected in cases:
            with self.subTest(expected=expected):
                self.vault.items.clear()
                self.vault.fail.pop("get", None)
                self.save(code)
                if failure:
                    self.vault.fail["get"] = failure
                self.assertFalse(self.setup.start_saved())
                self.assertEqual(self.setup.error(), MESSAGES[expected])
                self.assertEqual(self.setup.active(), (None, None))

    def test_unsupported_invalid_or_unreadable_profiles_are_reported(self):
        self.save()
        self.vault.supported = False
        self.assertFalse(self.setup.start_saved())
        self.assertEqual(self.setup.error(), MESSAGES["unsupported"])

        self.vault.supported = True
        self.store.profile["keychain_account"] = "../" + SERIAL
        self.assertFalse(self.setup.start_saved())
        self.assertEqual(self.setup.error(), MESSAGES["profile_invalid"])
        self.assertIsNone(self.setup.saved())

        self.store.fail_read = True
        self.assertFalse(self.setup.start_saved())
        self.assertEqual(self.setup.error(), MESSAGES["store_unreadable"])

    def test_unexpected_startup_failure_does_not_raise(self):
        self.save()
        self.setup._link_factory = mock.Mock(side_effect=RuntimeError("detail"))
        self.assertFalse(self.setup.start_saved())
        self.assertEqual(self.setup.error(), MESSAGES["start_failed"])

    def test_retry_swaps_readers_without_overlap(self):
        self.save()
        self.setup.start_saved()
        first_link, first_camera = self.setup.active()
        self.setup.retry()
        second_link, second_camera = self.setup.active()
        self.assertIsNot(first_link, second_link)
        self.assertTrue(first_link.stopped and first_camera.stopped)
        self.assertEqual(Reader.peak, {"link": 1, "camera": 1})
        self.assertEqual(Reader.running, {"link": 1, "camera": 1})
        stop_index = self.log.index(("stop", "link"))
        self.assertLess(stop_index, len(self.log) - 1 - self.log[::-1].index(("start", "link")))

    def test_retry_raises_fixed_errors(self):
        with self.assertRaises(PrinterSetupError) as ctx:
            self.setup.retry()
        self.assertFixed(ctx.exception, "not_registered")
        self.save(code=None)
        with self.assertRaises(PrinterSetupError) as ctx:
            self.setup.retry()
        self.assertFixed(ctx.exception, "keychain_missing")
        self.assertEqual(self.setup.error(), MESSAGES["keychain_missing"])

    def test_active_does_not_wait_for_a_slow_stop(self):
        self.save()
        self.setup.start_saved()
        link, _ = self.setup.active()
        release, entered = threading.Event(), threading.Event()
        original = link.stop

        def slow_stop():
            entered.set()
            release.wait(5)
            return original()

        link.stop = slow_stop
        worker = threading.Thread(target=self.setup.stop)
        worker.start()
        self.assertTrue(entered.wait(5))
        try:
            self.assertEqual(self.setup.active(), (None, None))  # answered while stop() is still running
        finally:
            release.set()
            worker.join(5)


class RemoveAndStopTests(SetupCase):
    def test_stop_keeps_registration_and_secret(self):
        self.register()
        link, camera = self.setup.active()
        self.setup.stop()
        self.assertTrue(link.stopped and camera.stopped)
        self.assertEqual(self.setup.active(), (None, None))
        self.assertIsNotNone(self.setup.saved())
        self.assertEqual(len(self.vault.items), 1)
        self.setup.retry()
        self.assertTrue(self.setup.active()[0].started)

    def test_remove_disconnects_clears_then_deletes_secret(self):
        self.register()
        account = self.store.profile["keychain_account"]
        link, camera = self.setup.active()
        self.log.clear()
        self.setup.remove()
        self.assertTrue(link.stopped and camera.stopped)
        self.assertEqual(self.log[-2:], [("clear", None), ("delete", account)])
        self.assertIsNone(self.setup.saved())
        self.assertEqual(self.vault.items, {})
        self.assertEqual(self.setup.active(), (None, None))
        self.assertIsNone(self.setup.error())

    def test_remove_reports_a_left_keychain_item(self):
        self.register()
        self.vault.fail["delete"] = KeychainError("locked", -25308)
        with self.assertRaises(PrinterSetupError) as ctx:
            self.setup.remove()
        self.assertFixed(ctx.exception, "secret_left")
        self.assertIsNone(self.store.profile)
        self.assertEqual(self.setup.active(), (None, None))
        self.assertEqual(self.setup.error(), MESSAGES["secret_left"])

    def test_remove_store_failure_keeps_secret_and_reports(self):
        self.register()
        self.store.fail_clear = True
        with self.assertRaises(PrinterSetupError) as ctx:
            self.setup.remove()
        self.assertFixed(ctx.exception, "remove_failed")
        self.assertEqual(len(self.vault.items), 1)       # pointer still exists, so the item is kept
        self.assertEqual(self.setup.active(), (None, None))

    def test_remove_without_registration_is_harmless(self):
        self.setup.remove()
        self.assertNotIn("delete", [op for op, _ in self.log])


class IdentityAndVaultTests(unittest.TestCase):
    def test_device_id_is_stable_per_serial_and_valid(self):
        self.assertEqual(device_id_for(SERIAL), device_id_for(SERIAL))
        self.assertNotEqual(device_id_for(SERIAL), device_id_for(OTHER_SERIAL))
        self.assertNotIn(SERIAL, device_id_for(SERIAL))
        LanConfig(host=HOST, serial=SERIAL, device_id=device_id_for(SERIAL))  # accepted id format

    def test_error_messages_are_fixed_korean_text(self):
        self.assertEqual(PrinterSetupError("no-such-code").code, "keychain_failed")
        for message in MESSAGES.values():
            self.assertNotIn(SERIAL, message)
            self.assertNotIn(HOST, message)

    def test_keychain_is_unsupported_off_macos_without_loading_anything(self):
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(mac_keychain, "_Native", side_effect=AssertionError("must not load")):
            vault = MacKeychain()
            self.assertFalse(vault.supported)
            with self.assertRaises(KeychainError) as ctx:
                vault.get("printowl-p1s-" + "0" * 32)
            self.assertEqual(ctx.exception.code, "unsupported")

    def test_keychain_rejects_non_opaque_accounts_before_any_native_call(self):
        with mock.patch.object(mac_keychain, "_Native", side_effect=AssertionError("must not load")):
            vault = MacKeychain()
            for account in (SERIAL, "", None, "printowl-p1s-XYZ"):
                with self.assertRaises(KeychainError) as ctx:
                    vault.delete(account)
                self.assertEqual(ctx.exception.code, "invalid")
            with self.assertRaises(KeychainError):
                vault.put("printowl-p1s-" + "0" * 32, CODE)  # plain text is refused; only Secret

    def test_native_load_failure_means_unsupported(self):
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(mac_keychain, "_Native", side_effect=OSError("no framework")):
            self.assertFalse(MacKeychain().supported)

    def test_keychain_error_message_carries_no_os_detail(self):
        error = KeychainError("denied", -128)
        self.assertEqual(str(error), "denied")
        self.assertEqual(error.status, -128)


if __name__ == "__main__":
    unittest.main()
