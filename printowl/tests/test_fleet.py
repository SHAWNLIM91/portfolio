"""AT-32. Synthetic LAN reports, cameras and alert decisions, real per-printer SQLite stores."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from guardian.auto_vision import AutoVision
from guardian.fleet import PrinterFleet, prefix, split_path
from guardian.live_link import LiveLink
from guardian.p1s_camera import CameraFrame
from guardian.p1s_lan import LanConfig, Secret
from guardian.printer_setup import PrinterSetup, PrinterSetupError
from guardian.push_monitor import watch_push
from guardian.server import App
from guardian.store import Store


class SimulatedLink(LiveLink):
    # Parsing, state merging and persistence are real. No hardware or network.
    def start(self):
        self.running = True

    def stop(self):
        self.running = False


class SimulatedCamera:
    frame = None

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def latest_frame(self):
        return self.frame

    def snapshot(self):
        frame = self.frame
        return {"fresh": bool(frame), "state": "receiving" if frame else "stopped",
                "frame_id": frame.frame_id if frame else None, "received_at": frame.received_at if frame else None}


def fake_setup(store, **options):
    return PrinterSetup(store, link_factory=lambda cfg, code: SimulatedLink(cfg, code, store),
                        camera_factory=lambda *_: SimulatedCamera(), **options)


class FleetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Store(Path(tmp.name) / "main.sqlite3")
        self.addCleanup(self.db.close)
        self.config = LanConfig(host="192.168.3.11", serial="P1SMAIN01", ca_file="fixture.cer")
        self.primary = App(self.db, link=SimulatedLink(self.config, Secret("mock"), self.db),
                           camera=SimulatedCamera())
        self.items = {}
        self.vault = Mock(supported=True, put=self.items.__setitem__, get=self.items.get, delete=self.items.pop)
        self.fleet = PrinterFleet(self.primary, vault=self.vault, setup_factory=fake_setup)
        self.addCleanup(self.fleet.close)
        self.form = dict(name="작업실 2호", host="192.168.3.12", serial="P1SSECOND02",
                         access_code="fixture-only", camera="on")
        worker = patch.object(AutoVision, "start")
        self.worker = worker.start()
        self.addCleanup(worker.stop)

    def add(self, **updates):
        key, _ = self.fleet.manage(self.primary, "/printer/add", {**self.form, **updates})
        return self.fleet.get(key)

    def test_simultaneous_reports_and_camera_isolation(self):
        other = self.add()
        self.assertTrue(other.link.running and other.camera.running)
        self.assertEqual(other.link.config.ca_file, self.config.ca_file)
        self.worker.assert_called_once()
        apps = (self.primary, other)
        at = datetime.now(timezone.utc) - timedelta(seconds=4)

        def receive(app, progress):
            payload = {"print": {"task_id": "42", "gcode_state": "RUNNING", "mc_percent": progress}}
            self.assertTrue(app.link.handle_payload(json.dumps(payload).encode(), at))
            app.auto_vision._monotonic = Mock(side_effect=[0, 11])
            for index in (1, 2):
                jpeg = bytes((progress, index))
                digest = hashlib.sha256(jpeg).hexdigest()
                app.camera.frame = CameraFrame(jpeg, digest, (at + timedelta(seconds=index)).isoformat(), 16, 16)
                self.assertTrue(app.auto_vision.step())

        with patch("guardian.server.analyze_frame", side_effect=lambda jpeg: {
                "finding": "loose_filament", "quality": "ok", "frame_id": hashlib.sha256(jpeg).hexdigest(),
                "observation": "합성", "error": None}), ThreadPoolExecutor(2) as pool:
            list(pool.map(receive, apps, (17, 68)))
        roster = self.fleet.directory()
        self.assertEqual([p["progress_pct"] for p in roster["printers"]], [17, 68])
        self.assertEqual([p["alert"] for p in roster["printers"]], [True, True])
        for item in (self.form["host"], self.form["serial"], self.form["access_code"], self.config.host):
            self.assertNotIn(item, json.dumps(roster))
        a, b = (app.remote_snapshot()["vision"]["alert"]["id"] for app in apps)
        self.assertNotEqual(a, b)
        self.assertFalse(self.primary.mark_vision_normal(b))
        self.assertTrue(other.mark_vision_normal(b))
        self.assertEqual([p["alert"] for p in self.fleet.directory()["printers"]], [True, False])
        frame = other.camera.latest_frame()
        self.assertIsNone(self.primary.remote_frame(frame.frame_id))
        self.assertEqual(other.remote_frame(frame.frame_id), frame.jpeg)
        self.assertNotIn("vision_review_normal", {event["kind"] for event in self.db.list_events()})
        self.primary.link.state = "disconnected"
        self.assertEqual([p["progress_pct"] for p in self.fleet.directory()["printers"]], [None, 68])

    def test_restore_retry_remove_and_readd_preserve_history(self):
        second = self.add()
        third = self.add(name="후가공실", host="192.168.3.13", serial="P1SOTHER03", camera="off")
        self.assertIsNone(third.camera)
        self.db.set_hour_baseline(50, "2026-12-01", "fixture")
        second.store.set_hour_baseline(900, "2026-12-01", "fixture")
        key = second.printer_id
        old = second.link
        self.fleet.close()
        self.assertFalse(old.running)
        self.assertFalse(any(b"fixture-only" in p.read_bytes() for p in self.fleet.folder.glob("*.sqlite3")))
        (self.fleet.folder / ("p1s-" + "f" * 16 + ".sqlite3")).write_bytes(b"broken")
        self.fleet.restore()
        self.assertTrue(self.fleet.restore_error)
        self.assertEqual(len(self.fleet.members()), 3)
        new = self.fleet.get(key)
        self.assertTrue(new.link.running and new.camera.running)
        self.assertEqual(new.printer_name, self.form["name"])
        old = new.camera
        self.fleet.manage(new, "/printer/retry", {})
        self.assertFalse(old.running)
        self.fleet.manage(new, "/printer/remove", {})
        self.assertIsNone(self.fleet.get(key))
        self.assertEqual(len(self.items), 1)
        self.fleet.restore()
        self.assertIsNone(self.fleet.get(key))
        self.assertEqual(self.add().store.hour_baseline()["hours"], 900)
        self.assertEqual(self.db.hour_baseline()["hours"], 50)

    def test_failed_activation_is_retryable_without_reenrollment(self):
        with patch.object(SimulatedLink, "start", side_effect=OSError()), self.assertRaises(PrinterSetupError):
            self.add()
        app = self.fleet.members()[1]
        self.assertIsNone(app.link)
        self.fleet.manage(app, "/printer/retry", {})
        self.assertTrue(app.link.running)
        self.assertEqual(len(self.items), 1)

    def test_windows_storage_contract_without_using_os_credentials(self):
        from guardian.windows_vault import WindowsVault
        from guardian.mac_keychain import KeychainError
        vault = WindowsVault(Path(self.db.path).parent)
        vault.supported = True
        account = "printowl-p1s-" + "a" * 32
        with patch("guardian.windows_vault._crypt", side_effect=[b"sealed", b"test-value"]) as transform:
            vault.put(account, Secret("test-value"))
            transform.assert_called_once_with(b"test-value", True)
            self.assertEqual((vault.folder / (account + ".dpapi")).read_bytes(), b"sealed")
            self.assertEqual(vault.get(account).reveal(), "test-value")
            transform.assert_called_with(b"sealed", False)
            vault.delete(account)
            self.assertIsNone(vault.get(account))
            with self.assertRaises(KeychainError):
                vault.get("../" + account)

    def test_duplicate_names_addresses_and_retargeting_blocked(self):
        second = self.add()
        distinct = dict(host="192.168.3.13", serial="P1SOTHER03", name="프린터 3")
        for duplicate in ({"host": self.config.host}, {"serial": self.config.serial.lower()},
                          {"serial": self.form["serial"].lower()}, {"host": self.form["host"]},
                          {"name": self.form["name"]}, {"name": "P1S 1"}, {"name": "fixture-only"}):
            with self.subTest(field=next(iter(duplicate))), self.assertRaises(PrinterSetupError):
                self.add(**{**distinct, **duplicate})
        with self.assertRaises(PrinterSetupError):
            self.fleet.manage(second, "/printer/register", distinct)
        self.assertEqual(len(self.items), 1)
        self.assertEqual(len(self.fleet.members()), 2)

    def test_scoped_path_does_not_accept_unknown_devices(self):
        second = self.add()
        path = "/api/v1/views/jobs?month=2026-12&page=1"
        self.assertEqual(split_path(prefix(second.printer_id) + path), (second.printer_id, path))
        self.assertEqual(split_path(path), ("main", path))
        for bad in ("main", "..", "%2e%2e", "abc", "p1s-" + "1" * 17, ""):
            self.assertEqual(split_path("/p/" + bad + path), (None, None))

    def test_offline_reader_does_not_block_other_alerts(self):
        second = self.add()
        second.remote_snapshot = Mock(return_value={"print": {
            "source": "live-lan", "job_state": "PRINTING", "status_fresh": True, "camera": {"fresh": True}},
            "vision": {"alert": {"id": "mock-incident", "reviewed_normal": False, "reminder_number": 2}}})
        self.primary.remote_snapshot = Mock(side_effect=OSError())
        stopping = Mock()
        stopping.wait.side_effect = [False, True]
        stopping.is_set.return_value = False
        push = Mock()
        watch_push(push, self.primary.remote_snapshot, stopping, fleet=self.fleet)
        self.assertEqual(push.send_alert.call_args.args, ("mock-incident", 2))
        self.assertTrue(push.send_alert.call_args.kwargs["current"]())
        self.assertEqual(self.fleet.directory()["printers"][0]["state"], "unknown")
