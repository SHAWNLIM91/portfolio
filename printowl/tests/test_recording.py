"""FR-43/AT-42, synthetic time, camera, provider and inference, no printer."""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from guardian import recording
from guardian.auto_vision import VisionSample
from guardian.push_monitor import notify_gap
from guardian.store import Store
from test_p1s_camera import structural_jpeg


class RecordingTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name).resolve()
        self.db = Store()
        self.addCleanup(self.db.close)
        self.app = Mock(store=self.db)
        self.app.auto_vision.interval = 300
        self.app.auto_vision.inflight = None
        self.since = datetime.now(timezone.utc)
        self.app.link.active_print.return_value = ("123", self.since)
        self.camera("first")
        self.rec = recording.Recorder(self.app, self.folder)
        self.addCleanup(self.rec.finish)
        space = patch("guardian.recording.shutil.disk_usage", return_value=SimpleNamespace(free=10**11))
        self.space = space.start()
        self.addCleanup(space.stop)

    def camera(self, name):
        data = structural_jpeg(name.encode())
        self.sample = VisionSample("live-lan:123", hashlib.sha256(data).hexdigest(),
                                   self.since.isoformat(), data, self.since.isoformat())
        self.app._vision_sample.return_value = self.sample

    def test_plays_between_appends_rotates_and_stops(self):
        self.rec.tick(0)
        folder = self.rec.folder
        video = self.rec.movie.path
        self.rec.tick(2)
        self.assertEqual(video.read_bytes().count(b"first"), 1)
        self.camera("second")
        self.rec.tick(4)
        content = video.read_bytes()
        self.assertEqual(content[:4], b"RIFF")
        self.assertEqual(int.from_bytes(content[4:8], "little"), len(content)-8)
        self.assertEqual(content.count(b"second"), 1)
        self.assertEqual(content[-40:-36], b"idx1")
        self.camera("third")
        self.rec.tick(301)
        self.assertEqual(len(list(folder.glob("*.avi"))), 2)
        self.app.link.active_print.return_value = None
        self.app.link.snapshot.return_value = {"freshness": "fresh"}
        self.rec.tick(302)
        self.assertIsNone(self.rec.movie)
        self.assertEqual(len(list(folder.glob("*.jpg"))), 2)
        self.assertIn("녹화 구간 종료", (folder/"timeline.csv").read_text(encoding="utf-8-sig"))
        self.rec.tick(500)
        self.assertIsNone(self.rec.gap)

    def test_no_camera_alert_once_and_recovery(self):
        self.rec.tick(0)
        self.app._vision_sample.return_value = None
        self.rec.tick(61)
        service = Mock()
        notify_gap(self.rec, service, Event())
        notify_gap(self.rec, service, Event())
        service.send_monitor.assert_called_once()
        service.send_alert.assert_not_called()
        self.camera("back")
        self.rec.tick(62)
        self.assertIsNone(self.rec.gap)
        self.assertFalse(service.send_monitor.call_args.kwargs["current"]())
        self.app.link.active_print.return_value = None
        self.app.link.snapshot.return_value = {"freshness": "stale"}
        self.rec.tick(63)
        self.rec.tick(124)
        self.assertIn("상태", self.rec.issue)

    def test_model_gap_does_not_stop_recording(self):
        self.rec.tick(0)
        self.camera("more")
        self.rec.report(self.sample, "model_failed", "실패", 180000)
        self.rec.tick(121)
        self.assertIn("AI", self.rec.issue)
        self.assertEqual(self.rec.movie.path.read_bytes().count(b"more"), 1)
        self.rec.report(self.sample, "normal", "=1+1", 78)
        self.rec.tick(122)
        self.assertIsNone(self.rec.issue)
        self.assertIn("2건", recording.job_notes(self.db, self.sample.job_key, None)[0])
        self.assertIn("특이 소견 없음 · =1+1", (self.rec.folder/"timeline.csv").read_text(encoding="utf-8-sig"))

    def test_low_space_does_not_delete_or_hide_inference(self):
        self.space.return_value.free = 100
        self.rec.tick(1)
        self.assertIn("저장", self.rec.issue)
        self.assertIsNone(self.rec.movie)
        self.rec.report(self.sample, "bed_lift", "시험", 59)
        self.rec.tick(3)
        self.assertIn("들뜸", str(recording.job_notes(self.db, self.sample.job_key, None)))

    def test_slow_completion_uses_completion_time(self):
        self.rec.tick(0)
        self.camera("current")
        self.rec.report(self.sample, "normal", "시험", 145000)
        self.rec.tick(145)
        self.camera("later")
        self.rec.tick(147)
        self.assertIsNone(self.rec.issue)
        self.assertGreater(self.rec.video_bytes, 0)

    def test_preheat_video_and_slow_flight(self):
        self.app.link.layer_started.return_value = False
        self.rec.tick(0)
        self.camera("warm")
        self.rec.tick(400)
        self.assertIsNone(self.rec.issue)
        self.assertIn("레이어", self.rec.qwen)
        self.assertGreater(self.rec.video_bytes, 0)
        self.app.link.layer_started.return_value = True
        self.app.auto_vision.inflight = (*self.rec.active, 401)
        self.camera("layer1")
        self.rec.tick(550)
        self.assertIsNone(self.rec.issue)
        self.camera("late")
        self.rec.tick(600)
        self.assertIn("지연", self.rec.issue)

    def test_length_mismatch(self):
        with patch("os.fstat", return_value=SimpleNamespace(st_size=0)):
            self.rec.tick(0)
        self.assertIn("저장", self.rec.issue)

    def test_hidden_plate(self):
        from guardian.local_vision import _finding
        import json
        content = json.dumps(dict(finding="normal", quality="ok",
            observation="3D 프린터 빌드 플레이트와 인쇄된 물체가 보이지 않습니다."))
        self.assertEqual(_finding(dict(done=True, message=dict(content=content)))["finding"], "unreadable")

    def test_recorder_rejects_unrelated_frame(self):
        self.app._vision_sample.return_value = VisionSample("other", self.sample.frame_id,
            self.sample.received_at, self.sample.jpeg, self.sample.segment)
        self.rec.tick(0)
        self.assertIsNone(self.rec.movie)
        self.assertFalse(list(self.rec.folder.glob("*.jpg")))
