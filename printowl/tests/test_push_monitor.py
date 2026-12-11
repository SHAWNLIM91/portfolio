"""The scheduler revalidates current real-printer state before it sends a reminder."""

from threading import Event
import unittest
from unittest.mock import Mock

from guardian.push_monitor import send_current


class PushMonitorTests(unittest.TestCase):
    def test_sender_runs_without_viewers_and_revalidates_work(self):
        status = {"source": "live-lan", "job_state": "PRINTING", "status_fresh": True, "camera": {"fresh": True}}
        alert = {"id": "event", "reminder_number": 2, "reviewed_normal": False}
        snapshot = Mock(return_value={"print": status, "vision": {"alert": alert}})
        service = Mock()
        service.has_subscriptions.return_value = False
        stopping = Event()
        send_current(service, snapshot, stopping)
        snapshot.assert_not_called()
        service.has_subscriptions.return_value = True
        send_current(service, snapshot, stopping)
        call = service.send_alert.call_args
        self.assertEqual(call.args, ("event", 2))
        still_current = call.kwargs["current"]
        self.assertTrue(still_current())
        for target, key, value in ((alert, "reviewed_normal", True), (alert, "reminder_number", 3),
                                   (status, "job_state", "PAUSED"), (status, "status_fresh", False),
                                   (status["camera"], "fresh", False)):
            with self.subTest(key=key):
                old = target[key]
                target[key] = value
                self.assertFalse(still_current())
                target[key] = old
        stopping.set()
        self.assertFalse(still_current())
