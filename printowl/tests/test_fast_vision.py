"""AT-43 simulated P1S samples. No printer commands or model downloads."""
from unittest import TestCase
from unittest.mock import Mock
from test_auto_vision import sample, AutoVision, Clock, FakeModel
from guardian.fast_vision import Scout


class ScoutTests(TestCase):
    def setUp(self):
        self.app = Mock()
        self.detector = Mock()
        self.detector.decode.return_value = (1, 2)
        self.detector.changed.return_value = False
        self.detector.score.return_value = .02
        self.scout = Scout(self.app, self.detector)

    def feed(self, n, frame):
        self.app._vision_sample.return_value = frame
        self.scout.step(n)

    def test_intervals_and_reset(self):
        for n in range(6):
            self.feed(n, sample(str(n), n))
        self.assertEqual(self.detector.decode.call_count, 4)
        self.assertEqual(self.detector.score.call_count, 2)
        self.assertEqual(self.detector.changed.call_count, 2)
        self.feed(10, sample("5", 5))
        self.assertEqual(self.detector.score.call_count, 2)
        self.feed(11, None)
        self.feed(12, sample("6", 12, "new"))
        self.assertEqual(self.detector.changed.call_count, 2)
        self.app.auto_vision.prioritize.assert_not_called()

    def test_candidate_only(self):
        self.detector.score.return_value = .15
        self.feed(0, sample("first"))
        self.app.auto_vision.prioritize.assert_called_once_with(sample("first"), False)
        self.app._record_vision_alert.assert_not_called()

    def test_job_changed_during_inference(self):
        self.app._vision_sample.side_effect = [sample("a"), sample("b", 1, "next")]
        self.detector.score.return_value = .9
        self.scout.step(0)
        self.app.auto_vision.prioritize.assert_not_called()

    def test_priority_and_periodic_checks(self):
        clock, model, alert = Clock(), FakeModel(), Mock()
        observe = Mock(return_value=sample("a"))
        auto = AutoVision(observe, alert, analyze=model, monotonic=clock)
        auto.step()
        observe.return_value = sample("b", 3)
        clock.value += 3
        auto.prioritize(sample("other", 3, "different"), True)
        auto.step()
        self.assertEqual(len(model.calls), 1)
        auto.prioritize(observe.return_value, False)
        auto.step()
        self.assertEqual(len(model.calls), 2)
        observe.return_value = sample("c", 14)
        clock.value += 11
        auto.step()
        self.assertEqual(len(model.calls), 3)
        alert.assert_not_called()

    def test_failure_isolated(self):
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        self.app._vision_sample.return_value = sample("bad")
        self.detector.decode.side_effect = ValueError()
        self.scout.run(stop)
        self.assertEqual(self.scout.status, "error")
        self.app.auto_vision.prioritize.assert_not_called()

    def test_caution_three_unique_then_clear(self):
        self.detector.score.return_value = .55
        for i, tag in enumerate(["a", "b", "a"]):
            self.feed(i*5, sample(tag, i*5))
        self.assertIsNone(self.scout.caution)
        self.feed(15, sample("c", 15))
        self.assertIsNotNone(self.scout.caution)
        self.detector.score.return_value = .01
        self.feed(20, sample("d", 20))
        self.assertIsNone(self.scout.caution)
        self.app._record_vision_alert.assert_not_called()

    def test_gate_and_alert_scope(self):
        from guardian.live_link import LiveLink
        from guardian.push_monitor import monitor_message
        from types import SimpleNamespace
        from threading import RLock
        state = SimpleNamespace(fields={}, job_id="main")
        link = SimpleNamespace(_lock=RLock(), report_state=state, _printing_since=100)
        for layer, want in [(None, False), (0, False), (1, True)]:
            state.fields["layer_num"] = layer
            self.assertEqual(LiveLink.layer_started(link, ("main", 100)), want)
        self.assertFalse(LiveLink.layer_started(link, ("old", 100)))
        self.assertNotIn("private", monitor_message("private"))
        self.assertIn("보조 AI", monitor_message("scout"))

    def test_periodic_300_and_urgent(self):
        clock, model = Clock(), FakeModel()
        observe = Mock(return_value=sample("a"))
        auto = AutoVision(observe, Mock(), analyze=model, monotonic=clock, interval=300)
        auto.step()
        observe.return_value = sample("b", 299)
        clock.value += 299
        auto.step()
        self.assertEqual(len(model.calls), 1)
        clock.value += 1
        auto.step()
        self.assertEqual(len(model.calls), 2)
        clock.value += 6
        observe.return_value = sample("c", 306)
        auto.prioritize(observe.return_value, True)
        auto.step()
        self.assertEqual(len(model.calls), 3)
