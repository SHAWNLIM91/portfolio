"""Synthetic LAN reports and camera frames through the actual App and SQLite store."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import unittest
from unittest.mock import patch

from guardian.auto_vision import AutoVision
from guardian.dashboard_overview import overview_alert
from guardian.live_link import LiveLink
from guardian.p1s_camera import CameraFrame
from guardian.p1s_lan import LanConfig, Secret
from guardian.server import App
from guardian.store import Store


class Camera:
    frame = None

    def latest_frame(self):
        return self.frame

    def snapshot(self):
        frame = self.latest_frame()
        return {"fresh": bool(frame), "state": "receiving" if frame else "stopped",
                "frame_id": frame.frame_id if frame else None, "received_at": frame.received_at if frame else None}


class VisionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.at = datetime.now(timezone.utc)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.link = LiveLink(LanConfig(host="192.168.0.50", serial="01P00A123456789"), Secret("12345678"),
                             self.store, now=lambda: self.at)
        self.camera = Camera()
        self.app = App(self.store, link=self.link, camera=self.camera)
        self.tick = 0
        self.app.auto_vision = AutoVision(self.app._vision_sample, self.app._record_vision_alert,
                                         analyze=self.app._analyze_automatically, monotonic=lambda: self.tick)

    def report(self, **fields):
        self.assertTrue(self.link.handle_payload(json.dumps({"print": fields}).encode(), self.at))

    def frame(self, label, offset=0):
        self.tick += 10
        jpeg = b"\xff\xd8" + label.encode() + b"\xff\xd9"
        self.camera.frame = CameraFrame(jpeg, hashlib.sha256(jpeg).hexdigest(),
                                        (self.at + timedelta(seconds=offset)).isoformat(), 16, 16)

    @staticmethod
    def classify(jpeg):
        return {"finding": "loose_filament", "quality": "ok", "observation": "테스트 프레임",
                "frame_id": hashlib.sha256(jpeg).hexdigest(), "error": None}

    def test_repeat_renders_records_and_remains_read_only_for_remote_clients(self):
        self.at -= timedelta(seconds=5)
        self.report(task_id="42", gcode_state="RUNNING", mc_percent=24, subtask_name="Synthetic")
        self.frame("before print", -1)
        self.assertIsNone(self.app._vision_sample())
        with patch("guardian.server.analyze_frame", side_effect=self.classify):
            self.frame("first", 1)
            self.assertTrue(self.app.auto_vision.step())
            self.assertIsNone(self.app.auto_vision.snapshot()["alert"])
            self.frame("second", 2)
            self.assertTrue(self.app.auto_vision.step())
        alert = self.app.auto_vision.snapshot()["alert"]
        self.assertEqual(len(alert["frame_ids"]), 2)
        state = self.app.state("lan", False)
        self.assertEqual(overview_alert(state, True)[0], alert["title"])
        self.store.record_live_vision_alert(state["job_key"], dict(alert, detail="Second write"))
        events = [event for event in self.store.list_events(job_key=state["job_key"]) if event["kind"] == "vision_live_alert"]
        self.assertEqual([event["detail"] for event in events], [alert])

        restarted = App(self.store, link=self.link, camera=self.camera)
        with patch("guardian.server.harness.run", side_effect=AssertionError("a GET must not write")):
            remote = restarted.remote_snapshot()
        self.assertEqual(remote["print"]["progress_pct"], 24)
        self.assertEqual(remote["vision"]["alert"]["id"], alert["id"])
        self.assertNotIn("frame_ids", remote["vision"]["alert"])
        self.assertNotIn("Synthetic", str(remote["vision"]))

        restarted.push_sends = lambda incident_id: (1, 2, 3, 4, 5, 6) if incident_id == alert["id"] else ()
        status = restarted.remote_snapshot()["vision"]["alert"]
        self.assertEqual(status["sent_reminders"], 6)
        self.assertEqual(status["delivered_reminders"], 0)
        self.assertNotIn("insufficient_sends", status["pause_blockers"])
        self.assertIn("control_unverified", status["pause_blockers"])
        self.assertFalse(status["pause_ready"])
        self.report(task_id="43", gcode_state="RUNNING", mc_percent=0)
        self.assertIsNone(restarted.remote_snapshot()["vision"]["alert"])
        self.assertEqual(self.store.list_attempts(), [])

    def test_quick_pause_and_resume_cannot_join_evidence_segments(self):
        self.at -= timedelta(seconds=10)
        self.report(task_id="42", gcode_state="RUNNING")
        with patch("guardian.server.analyze_frame", side_effect=self.classify):
            self.frame("first")
            self.assertTrue(self.app.auto_vision.step())
            self.at += timedelta(seconds=1)
            self.report(gcode_state="PAUSE")
            self.assertIsNone(self.app._vision_sample())
            self.at += timedelta(seconds=1)
            self.report(gcode_state="RUNNING")
            self.assertIsNone(self.app._vision_sample())
            self.frame("second")
            self.assertTrue(self.app.auto_vision.step())
        self.assertEqual(self.app.auto_vision.snapshot()["suspect_streak"], 1)
        self.assertIsNone(self.app.auto_vision.snapshot()["alert"])

    def test_normal_review_is_idempotent_and_new_evidence_opens_a_different_incident(self):
        self.at -= timedelta(seconds=4)
        self.report(task_id="42", gcode_state="RUNNING", mc_percent=24)
        with patch("guardian.server.analyze_frame", side_effect=self.classify):
            self.frame("first", 1)
            self.app.auto_vision.step()
            self.frame("second", 2)
            self.app.auto_vision.step()
            alert = self.app.remote_snapshot()["vision"]["alert"]
            first = alert["id"]
            self.assertEqual(alert["reminder_number"], 1)
            self.assertFalse(alert["pause_ready"])
            self.assertFalse(self.app.mark_vision_normal("not-current"))
            self.assertTrue(self.app.mark_vision_normal(first))
            self.assertTrue(self.app.mark_vision_normal(first))
            self.assertTrue(self.app.remote_snapshot()["vision"]["alert"]["reviewed_normal"])
            self.assertIsNone(self.app.remote_snapshot()["vision"]["alert"]["reminder_number"])
            self.at += timedelta(seconds=6)
            self.frame("third")
            self.app.auto_vision.step()
            self.assertEqual(self.app.remote_snapshot()["vision"]["alert"]["id"], first)
            self.frame("fourth", 1)
            self.app.auto_vision.step()
            second = self.app.remote_snapshot()["vision"]["alert"]
            self.assertNotEqual(second["id"], first)
            self.assertFalse(second["reviewed_normal"])
            self.assertFalse(self.app.mark_vision_normal(first))
            self.report(gcode_state="PAUSE")
            self.assertFalse(self.app.mark_vision_normal(second["id"]))

    def test_reminder_schedule_and_pause_conditions(self):
        from guardian.vision_review import pause_ready, reminder_number

        self.assertEqual([reminder_number(seconds, active=True, reviewed_normal=False)
                          for seconds in (0, 299, 300, 600, 900, 1200, 1500, 1799, 1800)],
                         [1, 1, 2, 3, 4, 5, 6, 6, None])
        self.assertIsNone(reminder_number(300, active=False, reviewed_normal=False))
        self.assertIsNone(reminder_number(300, active=True, reviewed_normal=True))
        allowed = dict(active=True, reviewed_normal=False, sent=tuple(range(1, 7)), enabled=True, verified=True)
        self.assertFalse(pause_ready(1799, **allowed))
        self.assertTrue(pause_ready(1800, **allowed))
        for key, value in (("active", False), ("reviewed_normal", True), ("verified", False), ("enabled", False),
                           ("sent", (1, 2, 3, 4, 5, 5))):
            with self.subTest(key=key):
                self.assertFalse(pause_ready(1800, **dict(allowed, **{key: value})))


if __name__ == "__main__":
    unittest.main()
