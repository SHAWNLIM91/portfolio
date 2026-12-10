from datetime import datetime, timezone
import unittest

from guardian import harness
from guardian.store import Store


class JobObservationOrderTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)

    def test_older_observation_only_extends_the_first_observed_bound(self):
        latest = "2026-12-08T02:00:00+00:00"
        earlier = "2026-12-08T10:00:00+09:00"
        job = self.store.upsert_job(
            "live:job", source="live", device_id="dev", job_id="job", scenario="current",
            last_state="COMPLETED", progress_pct=100, layer=10, total_layers=10, observed_at=latest,
        )
        replayed = self.store.upsert_job(
            "live:job", source="live", device_id="old-device", job_id="old-id", scenario="previous",
            last_state="PRINTING", progress_pct=10, layer=1, total_layers=9, observed_at=earlier,
        )
        self.assertEqual(replayed, {**job, "first_observed_at": earlier})

    def test_equal_instant_without_timezone_and_missing_timestamps_do_not_overwrite(self):
        job = self.store.upsert_job(
            "live:job", source="live", last_state="PAUSED", observed_at="2026-12-08T02:00:00+00:00",
        )
        for observed_at in ("2026-12-08T11:00:00+09:00", "2026-12-08T03:00:00", None):
            with self.subTest(observed_at=observed_at):
                replayed = self.store.upsert_job(
                    "live:job", source="live", last_state="COMPLETED", observed_at=observed_at,
                )
                self.assertEqual(replayed, job)

    def test_newer_observation_updates_state_regardless_of_wall_clock_order(self):
        first = "2026-12-08T10:00:00+09:00"
        last = "2026-12-08T02:00:00+00:00"
        self.store.upsert_job(
            "live:job", source="live", last_state="PRINTING", observed_at=first,
        )
        result = self.store.upsert_job(
            "live:job", source="live", last_state="COMPLETED", observed_at=last,
        )
        self.assertEqual(result["first_observed_at"], first)
        self.assertEqual(result["last_observed_at"], last)
        self.assertEqual(result["last_state"], "COMPLETED")

    def test_interval_extension_never_overwrites_values(self):
        self.store.upsert_job("live:job", source="live", last_state="PRINTING", progress_pct=20, observed_at=None)
        job = self.store.extend_job_interval("live:job", "2026-12-08T01:00:00+00:00")
        self.assertEqual((job["last_state"], job["progress_pct"]), ("PRINTING", 20))   # latest time unknown: kept
        self.assertEqual(job["first_observed_at"], "2026-12-08T01:00:00+00:00")
        self.assertIsNone(job["last_observed_at"])
        for later_or_equal in ("2026-12-08T01:00:00+00:00", "2026-12-08T05:00:00+00:00", "bad", None):
            with self.subTest(observed_at=later_or_equal):
                self.assertEqual(self.store.extend_job_interval("live:job", later_or_equal), job)
        self.assertIsNone(self.store.extend_job_interval("live:missing", "2026-12-08T01:00:00+00:00"))


def _row(at, progress, state="PRINTING"):
    row = {"local_access": "connected", "job": {"id": "J1", "state": state, "progress_pct": progress}}
    row["received_at"] = at
    return row


class HarnessJobRecordTests(unittest.TestCase):
    """harness.run writes the latest snapshot first, then widens the interval (no skipped first state)."""

    AT = datetime(2026, 12, 9, 1, 0, 5, tzinfo=timezone.utc)

    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)

    def run_doc(self, rows):
        document = {"source": "live", "device_id": "dev", "observations": rows}
        return harness.run(document, self.store, mode="live", at=self.AT, max_age=30)

    def test_single_first_report_of_a_new_job_keeps_state_and_progress(self):
        at = "2026-12-09T01:00:00+00:00"
        job = self.run_doc([_row(at, 17)])["job"]
        self.assertEqual((job["last_state"], job["progress_pct"]), ("PRINTING", 17))
        self.assertEqual((job["first_observed_at"], job["last_observed_at"]), (at, at))
        again = self.run_doc([_row(at, 99, "PAUSED")])["job"]                   # same instant: not overwritten
        self.assertEqual((again["last_state"], again["progress_pct"]), ("PRINTING", 17))

    def test_window_with_earlier_samples_widens_the_interval_and_keeps_latest_values(self):
        rows = [_row("2026-12-09T00:59:40+00:00", 10), _row("2026-12-09T00:59:50+00:00", 12),
                _row("2026-12-09T01:00:00+00:00", 17)]
        job = self.run_doc(rows)["job"]
        self.assertEqual(job["progress_pct"], 17)
        self.assertEqual(job["first_observed_at"], "2026-12-09T00:59:40+00:00")
        self.assertEqual(job["last_observed_at"], "2026-12-09T01:00:00+00:00")

    def test_latest_sample_without_time_is_not_overwritten_by_the_earliest_bound(self):
        rows = [_row("2026-12-09T00:59:40+00:00", 10), _row(None, 20)]
        job = self.run_doc(rows)["job"]
        self.assertEqual((job["last_state"], job["progress_pct"]), ("PRINTING", 20))
        self.assertEqual(job["first_observed_at"], "2026-12-09T00:59:40+00:00")
