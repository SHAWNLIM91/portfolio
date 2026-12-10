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
        self.app.auto_vision = AutoVision(self.app._vision_sample, self.store.record_live_vision_alert,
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


if __name__ == "__main__":
    unittest.main()
