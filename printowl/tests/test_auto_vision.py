"""Automatic read-only Vision monitoring with scripted frames and a fake model.

Offline only: no printer, camera, NAS, Keychain or Ollama. ``step()`` is driven
directly with a fake monotonic clock, so every result is deterministic. Nothing
here is real-device or real-model evidence.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import threading
import unittest

from guardian.auto_vision import ALERT_DETAIL, ALERT_TITLE, ERRORS, AutoVision, VisionSample, alert_id


AT = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
JOB = "live-lan:task:777"
OTHER_JOB = "live-lan:task:778"


def jpeg(tag):
    return b"\xff\xd8" + tag.encode() + b"\xff\xd9"


def sample(tag, seconds=0, job=JOB):
    data = jpeg(tag)
    return VisionSample(job, hashlib.sha256(data).hexdigest(), (AT + timedelta(seconds=seconds)).isoformat(), data)


class Clock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value


class FakeModel:
    """Returns scripted findings per JPEG tag; the default is normal/ok."""

    def __init__(self):
        self.findings = {}
        self.calls = []
        self.during = None  # callable run inside the inference (to change the world mid-flight)

    def __call__(self, data):
        self.calls.append(data)
        if self.during:
            self.during()
        script = self.findings.get(data, ("normal", "ok"))
        if isinstance(script, BaseException):
            raise script
        if not isinstance(script, tuple):
            return script  # a dict or a malformed value, returned as the model produced it
        finding, quality = script
        return {"model": "fake", "frame_id": hashlib.sha256(data).hexdigest(), "finding": finding,
                "quality": quality, "observation": "검은 플레이트 위 주황색 출력물", "error": None,
                "elapsed_ms": 1}


class AutoVisionCase(unittest.TestCase):
    def setUp(self):
        self.current = None
        self.alerts = []
        self.model = FakeModel()
        self.mono = Clock()
        self.worker = AutoVision(self.observe, self.record, analyze=self.model, interval=10.0, window=120.0,
                                 monotonic=self.mono, clock=lambda: AT)

    def observe(self):
        if isinstance(self.current, BaseException):
            raise self.current
        return self.current

    def record(self, job_key, alert):
        self.alerts.append((job_key, alert))

    def loose(self, *tags):
        for tag in tags:
            self.model.findings[jpeg(tag)] = ("loose_filament", "ok")

    def feed(self, item, advance=10.0):
        """Make ``item`` the latest eligible sample, advance the clock and run one step."""
        self.current = item
        self.mono.value += advance
        return self.worker.step()


class DetectionTests(AutoVisionCase):
    def test_single_detection_is_only_a_suspicion(self):
        self.loose("a")
        self.assertTrue(self.feed(sample("a")))
        snap = self.worker.snapshot()
        self.assertEqual(snap["state"], "monitoring")
        self.assertEqual(snap["suspect_streak"], 1)
        self.assertIsNone(snap["alert"])
        self.assertEqual(self.alerts, [])
        self.assertEqual(snap["observation"], "검은 플레이트 위 주황색 출력물")
        self.assertEqual(snap["job_key"], JOB)

    def test_two_consecutive_distinct_detections_raise_one_alert(self):
        self.loose("a", "b", "c")
        first, second = sample("a", 0), sample("b", 10)
        self.feed(first)
        self.feed(second)
        self.assertEqual(len(self.alerts), 1)
        job_key, alert = self.alerts[0]
        self.assertEqual(job_key, JOB)
        self.assertEqual(alert, {"id": alert_id(JOB), "title": ALERT_TITLE, "detail": ALERT_DETAIL,
                                 "frame_ids": [first.frame_id, second.frame_id], "received_at": second.received_at})
        self.assertEqual(self.worker.snapshot()["alert"], alert)
        # Further suspicious frames of the same job never create a second alert.
        self.feed(sample("c", 20))
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.worker.snapshot()["counts"]["alerts"], 1)

    def test_alert_is_evidence_metadata_only(self):
        self.loose("a", "b")
        self.feed(sample("a"))
        self.feed(sample("b", 5))
        text = json.dumps(self.alerts[0][1]) + json.dumps(self.worker.snapshot())
        self.assertNotIn("\\u00ff\\u00d8", text)
        self.assertNotIn("주황색", json.dumps(self.alerts[0][1]))  # model text never enters the alert
        self.assertRegex(alert_id(JOB), r"^vision-loose-[0-9a-f]{24}$")
        self.assertEqual(alert_id(JOB), alert_id(JOB))
        self.assertNotEqual(alert_id(JOB), alert_id(OTHER_JOB))
        self.assertNotIn("777", alert_id(JOB))

    def test_duplicate_frame_is_not_analyzed_or_counted_twice(self):
        self.loose("a")
        self.feed(sample("a"))
        self.assertFalse(self.feed(sample("a")))
        self.assertFalse(self.feed(sample("a", 30)))  # same JPEG, later receipt: still the same frame
        self.assertEqual(len(self.model.calls), 1)
        snap = self.worker.snapshot()
        self.assertEqual(snap["suspect_streak"], 1)
        self.assertEqual(snap["counts"]["duplicates_skipped"], 2)
        self.assertEqual(self.alerts, [])

    def test_rate_limit_holds_new_frames_until_the_interval(self):
        self.feed(sample("a"))
        self.assertFalse(self.feed(sample("b", 1), advance=3.0))
        self.assertEqual(len(self.model.calls), 1)
        self.assertEqual(self.worker.snapshot()["counts"]["rate_limited"], 1)
        self.assertTrue(self.feed(sample("b", 1), advance=7.0))
        self.assertEqual(len(self.model.calls), 2)

    def test_non_loose_results_reset_the_streak(self):
        for finding, quality in (("normal", "ok"), ("unknown", "unknown"), ("unreadable", "low"),
                                 ("loose_filament", "low"), ("loose_filament", "unknown")):
            with self.subTest(finding=finding, quality=quality):
                self.setUp()
                self.loose("a", "c")
                self.model.findings[jpeg("b")] = (finding, quality)
                self.feed(sample("a", 0))
                self.feed(sample("b", 10))
                self.assertEqual(self.worker.snapshot()["suspect_streak"], 0)
                self.feed(sample("c", 20))
                self.assertEqual(self.alerts, [])

    def test_detections_too_far_apart_do_not_combine(self):
        self.loose("a", "b", "c")
        self.feed(sample("a", 0))
        self.feed(sample("b", 121))
        self.assertEqual(self.alerts, [])
        self.assertEqual(self.worker.snapshot()["suspect_streak"], 1)
        self.feed(sample("c", 200))  # within 120 s of b
        self.assertEqual(len(self.alerts), 1)

    def test_out_of_order_receipt_does_not_combine(self):
        self.loose("a", "b")
        self.feed(sample("a", 30))
        self.feed(sample("b", 20))
        self.assertEqual(self.alerts, [])


class BreakAndJobTests(AutoVisionCase):
    def test_connectivity_break_resets_streak_and_hides_nothing_new(self):
        self.loose("a", "b")
        self.feed(sample("a", 0))
        self.feed(None)  # no fresh camera/status or not printing
        snap = self.worker.snapshot()
        self.assertEqual(snap["state"], "waiting")
        self.assertEqual(snap["suspect_streak"], 0)
        self.assertIsNone(snap["observation"])
        self.assertIsNone(snap["job_key"])
        self.feed(sample("b", 10))
        self.assertEqual(self.alerts, [])

    def test_observe_failure_is_unavailable_with_a_fixed_message(self):
        self.loose("a", "b")
        self.feed(sample("a"))
        self.feed(RuntimeError("camera 192.168.0.50 TLS detail"))
        snap = self.worker.snapshot()
        self.assertEqual(snap["state"], "unavailable")
        self.assertEqual(snap["error"], ERRORS["observe_failed"])
        self.assertEqual(snap["suspect_streak"], 0)
        self.assertNotIn("192.168", json.dumps(snap))

    def test_invalid_samples_are_not_analyzed(self):
        good = sample("a")
        for bad in (VisionSample(JOB, "A" * 64, good.received_at, good.jpeg),
                    VisionSample(JOB, hashlib.sha256(b"other").hexdigest(), good.received_at, good.jpeg),
                    VisionSample(JOB, good.frame_id, "yesterday", good.jpeg),
                    VisionSample("", good.frame_id, good.received_at, good.jpeg),
                    {"job_key": JOB}):
            self.assertFalse(self.feed(bad))
            self.assertEqual(self.worker.snapshot()["state"], "unavailable")
            self.assertEqual(self.worker.snapshot()["error"], ERRORS["invalid_sample"])
        self.assertEqual(self.model.calls, [])

    def test_job_change_clears_alert_and_streak(self):
        self.loose("a", "b", "c", "d")
        self.feed(sample("a", 0))
        self.feed(sample("b", 10))
        self.assertIsNotNone(self.worker.snapshot()["alert"])
        self.feed(sample("c", 20, job=OTHER_JOB))
        snap = self.worker.snapshot()
        self.assertIsNone(snap["alert"])
        self.assertEqual(snap["job_key"], OTHER_JOB)
        self.assertEqual(snap["suspect_streak"], 1)  # c alone, nothing carried from the old job
        self.feed(sample("d", 30, job=OTHER_JOB))
        self.assertEqual([job for job, _ in self.alerts], [JOB, OTHER_JOB])

    def test_alert_hidden_during_a_break_and_shown_again_for_the_same_job(self):
        self.loose("a", "b", "c")
        self.feed(sample("a", 0))
        self.feed(sample("b", 10))
        self.feed(None)
        self.assertIsNone(self.worker.snapshot()["alert"])
        self.feed(sample("c", 300))
        snap = self.worker.snapshot()
        self.assertEqual(snap["alert"]["id"], alert_id(JOB))
        self.assertEqual(len(self.alerts), 1)  # one alert per job runtime

    def test_job_swap_during_inference_discards_the_result(self):
        self.loose("a", "b")
        self.feed(sample("a", 0))
        self.model.during = lambda: setattr(self, "current", sample("x", 11, job=OTHER_JOB))
        self.feed(sample("b", 10))
        self.assertEqual(self.alerts, [])
        snap = self.worker.snapshot()
        self.assertEqual(snap["job_key"], OTHER_JOB)
        self.assertEqual(snap["suspect_streak"], 0)
        self.assertEqual(snap["counts"]["discarded_after_change"], 1)

    def test_camera_loss_during_inference_discards_the_result(self):
        self.loose("a", "b")
        self.feed(sample("a", 0))
        self.model.during = lambda: setattr(self, "current", None)
        self.feed(sample("b", 10))
        self.assertEqual(self.alerts, [])
        self.assertEqual(self.worker.snapshot()["state"], "waiting")

    def test_newer_frame_of_same_job_after_inference_still_counts(self):
        self.loose("a", "b")
        self.feed(sample("a", 0))
        self.model.during = lambda: setattr(self, "current", sample("newer", 12))
        self.feed(sample("b", 10))
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.alerts[0][1]["frame_ids"], [sample("a").frame_id, sample("b").frame_id])


class ModelFailureTests(AutoVisionCase):
    def test_bad_model_outputs_reset_and_report_fixed_errors(self):
        good = jpeg("b")
        frame = hashlib.sha256(good).hexdigest()
        cases = [
            (RuntimeError("ollama at 127.0.0.1 failed"), "model_failed"),
            ({"frame_id": frame, "finding": "unknown", "quality": "unknown", "observation": "",
              "error": "로컬 Vision 응답 시간 초과"}, "model_failed"),
            ({"frame_id": frame, "finding": "loose_filament", "quality": "ok", "observation": "x",
              "error": None, "extra": 1, }, None),  # extra keys are ignored, values valid
            ({"frame_id": "0" * 64, "finding": "loose_filament", "quality": "ok", "observation": "x",
              "error": None}, "invalid_result"),
            ({"frame_id": frame, "finding": "pause_now", "quality": "ok", "observation": "x", "error": None},
             "invalid_result"),
            ({"frame_id": frame, "finding": "loose_filament", "quality": "ok", "observation": "",
              "error": None}, "invalid_result"),
            ("not a dict", "invalid_result"),
        ]
        for script, error in cases:
            with self.subTest(error=error, script=str(script)[:40]):
                self.setUp()
                self.loose("a")
                self.model.findings[good] = script
                self.feed(sample("a", 0))
                self.feed(sample("b", 10))
                snap = self.worker.snapshot()
                if error is None:
                    self.assertEqual(len(self.alerts), 1)
                    continue
                self.assertEqual(snap["state"], "unavailable")
                self.assertEqual(snap["error"], ERRORS[error])
                self.assertEqual(snap["suspect_streak"], 0)
                self.assertIsNone(snap["observation"])
                self.assertEqual(self.alerts, [])
                self.assertNotIn("127.0.0.1", json.dumps(snap))

    def test_monitoring_recovers_after_a_model_error(self):
        self.model.findings[jpeg("a")] = RuntimeError("boom")
        self.feed(sample("a", 0))
        self.assertEqual(self.worker.snapshot()["state"], "unavailable")
        self.feed(sample("b", 10))
        snap = self.worker.snapshot()
        self.assertEqual(snap["state"], "monitoring")
        self.assertIsNone(snap["error"])

    def test_record_failure_is_retried_on_the_next_suspicion(self):
        self.loose("a", "b", "c")
        calls = []

        def failing(job_key, alert):
            calls.append(alert["frame_ids"])
            if len(calls) == 1:
                raise OSError("database is locked")
            self.alerts.append((job_key, alert))

        self.worker._record_alert = failing
        self.feed(sample("a", 0))
        self.feed(sample("b", 10))
        snap = self.worker.snapshot()
        self.assertIsNone(snap["alert"])
        self.assertEqual(snap["error"], ERRORS["record_failed"])
        self.feed(sample("c", 20))
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.alerts[0][1]["frame_ids"], [sample("b").frame_id, sample("c").frame_id])


class StopAndThreadTests(AutoVisionCase):
    def test_stop_during_inference_prevents_alert_write(self):
        self.loose("a", "b")
        self.feed(sample("a", 0))
        self.model.during = lambda: self.worker.stop()
        self.feed(sample("b", 10))
        self.assertEqual(self.alerts, [])
        self.assertFalse(self.worker.step())  # closed: no further iterations
        self.assertEqual(self.worker.snapshot()["state"], "waiting")

    def test_stop_waits_for_an_alert_write_in_progress(self):
        self.loose("a", "b")
        writing, release = threading.Event(), threading.Event()
        order = []

        def slow_record(job_key, alert):
            writing.set()
            release.wait(5)
            order.append("recorded")

        self.worker._record_alert = slow_record
        self.feed(sample("a", 0))
        self.current = sample("b", 10)
        self.mono.value += 10
        worker = threading.Thread(target=self.worker.step)
        worker.start()
        self.assertTrue(writing.wait(5))
        stopper = threading.Thread(target=lambda: (self.worker.stop(), order.append("stopped")))
        stopper.start()
        release.set()
        worker.join(5)
        stopper.join(5)
        self.assertEqual(order, ["recorded", "stopped"])

    def test_only_one_inference_in_flight(self):
        inside, release = threading.Event(), threading.Event()

        def slow(data):
            inside.set()
            release.wait(5)
            return {"frame_id": hashlib.sha256(data).hexdigest(), "finding": "normal", "quality": "ok",
                    "observation": "정상", "error": None}

        self.worker._analyze = slow
        self.current = sample("a")
        thread = threading.Thread(target=self.worker.step)
        thread.start()
        self.assertTrue(inside.wait(5))
        self.assertEqual(self.worker.snapshot()["state"], "analyzing")
        self.mono.value += 100
        self.current = sample("b", 5)
        self.assertFalse(self.worker.step())  # busy: no second model job
        release.set()
        thread.join(5)
        self.assertEqual(self.worker.snapshot()["counts"]["analyzed"], 1)

    def test_thread_start_and_stop(self):
        done = threading.Event()

        def analyze(data):
            done.set()
            return {"frame_id": hashlib.sha256(data).hexdigest(), "finding": "normal", "quality": "ok",
                    "observation": "정상", "error": None}

        worker = AutoVision(lambda: sample("t"), self.record, analyze=analyze, interval=0.05)
        worker.start()
        self.assertTrue(done.wait(5))
        self.assertTrue(worker.snapshot()["running"])
        self.assertTrue(worker.stop())
        self.assertFalse(worker.snapshot()["running"])
        worker.start()  # a stopped worker stays stopped
        self.assertFalse(worker.snapshot()["running"])

    def test_snapshot_is_passive_and_json_compatible(self):
        calls = []
        worker = AutoVision(lambda: calls.append(1), self.record, analyze=self.model)
        snap = worker.snapshot()
        self.assertEqual(calls, [])
        self.assertEqual(self.model.calls, [])
        json.dumps(snap)
        self.assertEqual(snap["state"], "waiting")
        for key in ("observation", "received_at", "alert", "job_key"):
            self.assertIsNone(snap[key])

    def test_sample_repr_hides_jpeg(self):
        self.assertNotIn("\\xff", repr(sample("a")))

    def test_invalid_configuration(self):
        with self.assertRaises(ValueError):
            AutoVision(self.observe, self.record, interval=0)


if __name__ == "__main__":
    unittest.main()


class GeometryTests(AutoVisionCase):
    def test_matching_geometry_required(self):
        for finding in ("displaced", "bed_lift"):
            self.setUp()
            self.loose("a")
            self.feed(sample("a"))
            self.model.findings[jpeg("b")] = (finding, "ok")
            self.model.findings[jpeg("c")] = (finding, "ok")
            self.feed(sample("b", 10))
            self.assertFalse(self.alerts)
            self.feed(sample("c", 20))
            self.assertEqual(self.alerts[0][1]["finding"], finding)

    def test_previous_view_never_crosses_interruptions(self):
        compared = []
        def pair(jpg, old):
            compared.append((jpg, old))
            return self.model(jpg)
        self.worker.compare = pair
        self.feed(sample("a"))
        self.feed(sample("b", 10))
        self.feed(None)
        self.feed(sample("c", 20))
        self.feed(sample("d", 30, OTHER_JOB))
        self.assertEqual(compared, [(jpeg("b"), jpeg("a"))])
