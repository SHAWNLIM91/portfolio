"""Offline checks for alert content, repeat slots and cancellation."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from guardian.ntfy_push import NtfyPush


class NtfyPushTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "ntfy.sqlite3"
        self.topic = "printowl-" + "a" * 32
        self.incident = "vision-loose-" + "b" * 24
        self.service = NtfyPush(self.topic, self.path)

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_only_generic_message_and_one_attempt_per_incident_slot(self, https):
        connection = https.return_value
        connection.getresponse.return_value.__enter__.return_value.status = 200
        self.assertEqual(self.service.sent_slots(self.incident), ())
        self.assertTrue(self.service.send_alert(self.incident, 1))
        self.assertEqual(self.service.sent_slots(self.incident), (1,))
        self.assertFalse(NtfyPush(self.topic, self.path).send_alert(self.incident, 1))
        self.assertEqual(NtfyPush(self.topic, self.path).sent_slots(self.incident), (1,))
        self.assertEqual(self.service.sent_slots("vision-loose-" + "c" * 24), ())
        https.assert_called_once_with("ntfy.sh", timeout=5)
        method, path, body = connection.request.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(path, "/" + self.topic)
        self.assertNotIn(self.incident.encode(), body)
        self.assertEqual(connection.request.call_args.kwargs["headers"]["Cache"], "no")
        self.assertNotIn("http", body.decode())

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_candidate_withdrawn_after_claim_never_sends(self, https):
        current = Mock(side_effect=[True, False])
        self.assertFalse(self.service.send_alert(self.incident, 2, current=current))
        self.assertEqual(self.service.sent_slots(self.incident), ())
        https.assert_not_called()

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_rate_limited_test_and_failed_delivery_are_distinct_from_accepted(self, https):
        response = https.return_value.getresponse.return_value.__enter__.return_value
        response.status = 503
        self.assertFalse(self.service.test())
        self.assertFalse(self.service.test())
        https.assert_called_once()

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_only_accepted_alerts_for_the_current_topic_count(self, https):
        newer = NtfyPush("printowl-" + "c" * 32, self.path)
        connection = https.return_value
        response = connection.getresponse.return_value.__enter__.return_value

        def pending():
            self.assertEqual(self.service.sent_slots(self.incident), ())
            return connection.getresponse.return_value

        connection.getresponse.side_effect = pending
        response.status = 503
        self.assertFalse(self.service.send_alert(self.incident, 1))
        self.assertEqual(self.service.sent_slots(self.incident), ())
        response.status = 200
        self.assertTrue(self.service.send_alert(self.incident, 2))
        connection.getresponse.side_effect = None
        self.assertTrue(self.service.test())
        self.assertTrue(newer.send_alert(self.incident, 3))
        self.assertEqual(self.service.sent_slots(self.incident), (2,))
        self.assertEqual(newer.sent_slots(self.incident), (3,))
        self.assertFalse(newer.send_alert(self.incident, 2))
        with self.assertRaises(ValueError):
            self.service.sent_slots("test")

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_legacy_attempts_stay_deduped_without_assuming_a_topic(self, https):
        path = self.path.with_name("legacy.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE attempts (incident TEXT, slot INTEGER, at INTEGER, "
                       "outcome TEXT NOT NULL, PRIMARY KEY (incident, slot))")
            db.execute("INSERT INTO attempts VALUES (?, ?, ?, 'accepted')", (self.incident, 1, 1000))
        upgraded = NtfyPush(self.topic, path, clock=lambda: 1001)
        self.assertFalse(upgraded.send_alert(self.incident, 1))
        self.assertEqual(upgraded.sent_slots(self.incident), ())
        https.assert_not_called()
        https.return_value.getresponse.return_value.__enter__.return_value.status = 200
        self.assertTrue(upgraded.send_alert(self.incident, 2))
        self.assertEqual(upgraded.sent_slots(self.incident), (2,))
        self.assertNotIn(self.topic.encode(), path.read_bytes())


if __name__ == "__main__":
    unittest.main()


class MonitorNotice(unittest.TestCase):
    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_recheck_and_one_text_per_gap(self, https):
        connection = https.return_value
        connection.getresponse.return_value.__enter__.return_value.status = 200
        with TemporaryDirectory() as folder:
            service = NtfyPush("printowl-" + "a"*32, Path(folder)/"attempts.sqlite3")
            token = "2"*64
            self.assertTrue(service.send_monitor(token, current=lambda: True))
            self.assertFalse(service.send_monitor(token, current=lambda: True))
            self.assertFalse(service.send_monitor("1"*64, current=lambda: False))
            self.assertEqual(connection.request.call_count, 1)
            text = connection.request.call_args.args[2].decode()
            self.assertIn("중단", text)
            self.assertNotIn(token, text)
