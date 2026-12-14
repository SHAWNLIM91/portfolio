"""AT-33. Synthetic P1S reports, simulated clock/transport, production scheduler and stores."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from guardian.live_link import LiveLink
from guardian.ntfy_push import NtfyPush
from guardian.p1s_camera import CameraFrame
from guardian.p1s_lan import LanConfig, Secret
from guardian.push_monitor import send_current
from guardian.server import App
from guardian.store import Store


class Cycle(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = Store(self.root / "test.sqlite3")
        self.addCleanup(self.db.close)
        self.now = datetime.now(timezone.utc) - timedelta(seconds=10)
        self.link = LiveLink(LanConfig(host="192.168.1.15", serial="P1SFAKE1"), Secret("fixture"), self.db)
        self.camera = Mock()
        self.camera.snapshot.side_effect = lambda: dict(state="receiving", fresh=True, frame_id=self.frame.frame_id,
                                                       received_at=self.frame.received_at)
        self.camera.latest_frame.side_effect = lambda: self.frame
        self.app = App(self.db, link=self.link, camera=self.camera)
        self.app.auto_vision._monotonic = Mock(side_effect=range(0, 600, 15))
        self.report("42", "RUNNING")
        self.now += timedelta(seconds=1)
        self.analyze("first")
        self.analyze("confirm")
        self.alert = self.read()
        self.id = self.alert["id"]
        self.photo = self.frame.jpeg
        self.adapter = Mock(job_conditional=True)
        self.adapter.verified_for.return_value = True
        self.adapter.pause_if_current.return_value = "accepted"

    def report(self, job, state):
        data = {"print": {"task_id": job, "gcode_state": state, "mc_percent": 31}}
        self.assertTrue(self.link.handle_payload(json.dumps(data).encode(), at=self.now))

    def analyze(self, tag, finding="loose_filament"):
        self.now += timedelta(seconds=1)
        jpeg = b"\xff\xd8" + tag.encode() + b"\xff\xd9"
        digest = hashlib.sha256(jpeg).hexdigest()
        self.frame = CameraFrame(jpeg, digest, self.now.isoformat(), 16, 16)
        result = dict(frame_id=digest, quality="ok", observation="모의 소견", finding=finding)
        with patch("guardian.server.analyze_frame", return_value=result) as inference:
            self.assertTrue(self.app.auto_vision.step())
        return inference

    def read(self):
        return self.app.remote_snapshot()["vision"]["alert"]

    def elapsed(self, seconds):
        created = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        self.db._conn.execute("UPDATE incident_events SET created_at=? WHERE incident_id=? AND kind='vision_live_alert'",
                              (created, self.id))

    def enable_verified_fixture(self):
        self.app.pause_enabled = True
        self.app.pause_adapter = self.adapter
        self.app.push_sends = lambda _: range(1, 7)
        self.elapsed(1800)

    def test_review_teaches_exact_trigger_not_later_frame(self):
        self.assertEqual(self.alert["example"], "pending")
        self.analyze("later")
        self.assertEqual(self.app.vision_evidence(self.id), self.photo)
        self.assertIsNone(self.app.vision_evidence("stale"))
        self.assertFalse(self.app.mark_vision_normal("stale"))
        self.assertIsNone(self.db.vision_example(self.app._printer_key()))
        self.elapsed(1799)
        self.assertTrue(self.app.mark_vision_normal(self.id))
        self.assertTrue(self.app.mark_vision_normal(self.id))
        self.assertEqual(self.read()["example"], "normal")
        self.assertIsNone(self.app.vision_evidence(self.id))
        self.assertIsNone(self.read()["reminder_number"])
        self.enable_verified_fixture()
        self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()
        self.now = datetime.now(timezone.utc)
        inference = self.analyze("new")
        inference.assert_called_once_with(self.frame.jpeg, reference=self.photo)
        self.analyze("new-confirm")
        self.assertNotEqual(self.read()["id"], self.id)
        self.assertFalse(self.app.mark_vision_normal(self.id))
        self.assertTrue(self.app.mark_vision_normal(self.read()["id"]))
        self.assertEqual(self.db._one("SELECT count(*) AS n FROM vision_examples")["n"], 1)
        reopened = Store(self.db.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.vision_example(self.app._printer_key()), self.frame.jpeg)
        self.assertIsNone(reopened.vision_example("different-device"))
        self.assertNotIn("new-confirm", json.dumps(self.app.remote_snapshot()))
        self.app.handle_post("/vision/forget", {})
        self.assertIsNone(reopened.vision_example(self.app._printer_key()))

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_six_accepted_alerts_then_one_conditional_request_and_later_observation(self, https):
        conn = https.return_value
        conn.getresponse.return_value.__enter__.return_value.status = 200
        service = NtfyPush("printowl-" + "a"*32, self.root / "ntfy.sqlite3")
        self.enable_verified_fixture()
        self.app.push_sends = service.sent_slots
        self.app.push_delivery = lambda _: ()
        for slot in range(6):
            self.elapsed(slot * 300)
            for _ in range(2):
                send_current(service, self.app.remote_snapshot, Event())
            self.assertEqual(self.read()["sent_reminders"], slot + 1)
        self.elapsed(1799)
        self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()
        self.elapsed(1800)
        send_current(service, self.app.remote_snapshot, Event())
        self.assertEqual(conn.request.call_count, 6)
        self.assertTrue(self.read()["pause_ready"])
        self.adapter.pause_if_current.assert_not_called()  # reads cannot send a command
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: self.app.check_vision_pause(), range(8)))
        self.adapter.pause_if_current.assert_called_once_with(self.link.config, expected_job_id="task:42")
        self.assertEqual(self.read()["pause_outcome"], "accepted")
        self.assertEqual(self.db.list_attempts()[0]["verification"], "unknown")
        self.now = datetime.now(timezone.utc)
        self.report("42", "PAUSE")
        self.app.check_vision_pause()
        self.assertEqual(self.db.list_attempts()[0]["verification"], "paused_observed")
        self.assertEqual(self.adapter.pause_if_current.call_count, 1)

    def test_default_unverified_block_is_durable(self):
        self.elapsed(1800)
        self.app.push_sends = lambda _: range(1, 7)
        self.app.check_vision_pause()
        self.assertEqual(self.read()["pause_outcome"], "blocked")
        self.assertEqual(self.db.list_attempts(), [])
        self.enable_verified_fixture()
        self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()

    def test_lost_ack_never_resends_or_verifies_another_job(self):
        self.enable_verified_fixture()
        self.adapter.pause_if_current.side_effect = TimeoutError()
        self.app.check_vision_pause()
        self.app.check_vision_pause()
        self.assertEqual(self.adapter.pause_if_current.call_count, 1)
        self.assertEqual(self.db.list_attempts()[0]["transport"], "unknown")
        self.now = datetime.now(timezone.utc)
        self.report("43", "PAUSE")
        self.app.check_vision_pause()
        self.assertEqual(self.db.list_attempts()[0]["verification"], "unknown")

    def test_job_change_after_claim(self):
        self.enable_verified_fixture()
        claim = self.db.claim_attempt
        def change(*args, **kwargs):
            result = claim(*args, **kwargs)
            self.now = datetime.now(timezone.utc)
            self.report("43", "RUNNING")
            return result
        with patch.object(self.db, "claim_attempt", side_effect=change):
            self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()

    def test_missing_sends(self):
        self.enable_verified_fixture()
        self.app.push_sends = lambda _: (1, 2, 3, 4, 5)
        self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()
        self.assertEqual(self.read()["pause_outcome"], "blocked")

    def test_manual_pause_and_resume_breaks_automatic_control(self):
        self.enable_verified_fixture()
        self.now += timedelta(seconds=1)
        self.report("42", "PAUSE")
        self.now += timedelta(seconds=1)
        self.report("42", "RUNNING")
        self.analyze("third")
        self.analyze("fourth")
        self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()

    def test_old_evidence_or_unscoped_adapter_cannot_pause(self):
        self.enable_verified_fixture()
        self.adapter.job_conditional = False
        self.assertFalse(self.read()["pause_ready"])
        self.adapter.job_conditional = True
        self.analyze("looks-clear", "normal")
        self.app.check_vision_pause()
        self.adapter.pause_if_current.assert_not_called()
        self.assertIsNone(self.read()["reminder_number"])
