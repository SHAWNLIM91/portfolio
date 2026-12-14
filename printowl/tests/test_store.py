"""Persistence checks for spools, maintenance, hour baseline, jobs and attempts (AT-10/11/15/17 P0 scope)."""

from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from guardian.store import Store, latest_replacement


class StoreTests(unittest.TestCase):
    def test_observed_hours_clip_to_baseline_and_ignore_repeated_intervals_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "store.sqlite3"
            store = Store(path)
            base = store.save_hour_baseline(100, "2026-12-13", "사용자 입력")
            at = datetime.fromisoformat(base["created_at"])
            prior = (at - timedelta(seconds=5)).isoformat()
            plus_ten = (at + timedelta(seconds=10)).isoformat()
            store.record_printing_interval(prior, plus_ten)
            store.close()

            reopened = Store(path)
            try:
                reopened.record_printing_interval(prior, plus_ten)
                reopened.record_printing_interval(at.isoformat(), (at + timedelta(seconds=25)).isoformat())
                self.assertEqual(reopened.hour_baseline()["observed_seconds"], 25)
                updated = reopened.save_hour_baseline(101, "2026-12-13", "사용자 입력", expected_id=base["id"])
                self.assertGreater(updated["id"], base["id"])
                self.assertEqual(updated["observed_seconds"], 0)
            finally:
                reopened.close()

    def test_microsd_checks_persist_independently_for_the_registered_device(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "store.sqlite3"
            store = Store(path)
            store.save_microsd_checks("first", read="confirmed", write="failed")
            store.save_microsd_checks("first", write="unknown")
            with self.assertRaises(ValueError):
                store.save_microsd_checks("first", read="failed", write="unsupported")
            store.close()

            reopened = Store(path)
            try:
                checks = {check["operation"]: check for check in reopened.microsd_checks("first")}
                self.assertEqual(checks["read"]["result"], "confirmed")
                self.assertEqual(checks["write"]["result"], "unknown")
                for check in checks.values():
                    self.assertTrue(check["recorded_at"].endswith("+00:00"))
                self.assertEqual(reopened.microsd_checks("another"), [])
            finally:
                reopened.close()

    def test_spool_and_maintenance_survive_restart_and_keep_missing_fields_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "store.sqlite3"
            store = Store(path)
            spool_id = store.add_spool(maker="Bambu Lab", product="PLA Basic", material="PLA", opened_on="2026-11-20",
                                       remaining_g="", remaining_source="scale")
            store.add_maintenance(part="노즐·핫엔드", kind="청소", performed_on="2026-12-01", hours_at="",
                                  hours_source="장비 화면", note="콜드 풀")
            store.set_hour_baseline("625", "2026-12-08", "개발자 확인(장비 화면)")
            store.close()

            reopened = Store(path)
            spool = reopened.get_spool(spool_id)
            self.assertEqual(spool["material"], "PLA")
            self.assertIsNone(spool["last_dried_on"])
            self.assertIsNone(spool["remaining_g"])
            self.assertIsNone(spool["remaining_source"])  # no quantity → no source either
            maintenance = reopened.list_maintenance()[0]
            self.assertEqual(maintenance["part"], "노즐·핫엔드")
            self.assertIsNone(maintenance["hours_at"])
            self.assertIsNone(maintenance["hours_source"])
            baseline = reopened.hour_baseline()
            self.assertEqual((baseline["hours"], baseline["as_of"], baseline["source"]),
                             (625.0, "2026-12-08", "개발자 확인(장비 화면)"))
            self.assertTrue(reopened.update_spool(spool_id, last_dried_on="2026-12-05"))
            self.assertEqual(reopened.get_spool(spool_id)["last_dried_on"], "2026-12-05")
            reopened.close()

    def test_required_fields_are_enforced(self):
        store = Store()
        with self.assertRaises(ValueError):
            store.add_maintenance(part="", kind="청소", performed_on="2026-12-01")
        with self.assertRaises(ValueError):
            store.set_hour_baseline("625", "", "source")
        with self.assertRaises(ValueError):
            store.set_hour_baseline("abc", "2026-12-08", "source")

    def test_maintenance_migrates_existing_date_only_records_and_keeps_part_histories(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "store.sqlite3"
            old = sqlite3.connect(path)
            old.executescript("""
                CREATE TABLE maintenance (
                    id INTEGER PRIMARY KEY, part TEXT NOT NULL, kind TEXT NOT NULL, performed_on TEXT NOT NULL,
                    hours_at REAL, hours_source TEXT, note TEXT, related_incident_id TEXT, created_at TEXT NOT NULL
                );
                INSERT INTO maintenance (part, kind, performed_on, note, created_at)
                VALUES ('커스텀 PTFE 가이드', '교체', '2026-12-09', '기존 기록', '2026-12-09T00:00:00+00:00');
            """)
            old.close()
            store = Store(path)
            store.add_maintenance(part="커스텀 PTFE 가이드", kind="교체", performed_on="2026-12-10", performed_time="17:20",
                                  hours_at="625", hours_source="장비 화면")
            store.add_maintenance(part="커스텀 PTFE 가이드", kind="청소", performed_on="2026-12-11")
            store.add_maintenance(part="노즐", kind="점검", performed_on="2026-12-11")
            store.close()

            reopened = Store(path)
            try:
                groups = reopened.maintenance_by_part()
                self.assertEqual(set(groups), {"커스텀 PTFE 가이드", "노즐"})
                guide = groups["커스텀 PTFE 가이드"]
                self.assertEqual((guide[-1]["note"], guide[-1]["performed_time"]), ("기존 기록", None))
                replacement = latest_replacement(guide)
                self.assertEqual((replacement["performed_on"], replacement["performed_time"], replacement["hours_at"]),
                                 ("2026-12-10", "17:20", 625.0))
                self.assertIsNone(latest_replacement(groups["노즐"]))
                reopened.add_maintenance(part="커스텀 PTFE 가이드", kind="교체", performed_on="2026-12-10")
                replacement = latest_replacement(reopened.list_maintenance(part="커스텀 PTFE 가이드"))
                self.assertEqual((replacement["performed_on"], replacement["performed_time"], replacement["hours_at"]),
                                 ("2026-12-10", None, None))
            finally:
                reopened.close()

    def test_job_upsert_keeps_user_annotations_and_links_spool(self):
        store = Store()
        store.upsert_job("mock:job-1", source="mock", job_id="job-1", last_state="PRINTING",
                         observed_at="2026-12-09T01:00:00+00:00")
        spool_id = store.add_spool(maker="X", material="PETG")
        store.annotate_job("mock:job-1", spool_id=spool_id, result_note="완료", user_check_note="노즐 주변 확인")
        store.upsert_job("mock:job-1", source="mock", job_id="job-1", last_state="PAUSED",
                         observed_at="2026-12-09T01:00:20+00:00")
        job = store.get_job("mock:job-1")
        self.assertEqual(job["last_state"], "PAUSED")
        self.assertEqual(job["spool_id"], spool_id)
        self.assertEqual(job["result_note"], "완료")
        self.assertEqual(job["first_observed_at"], "2026-12-09T01:00:00+00:00")
        self.assertEqual(job["last_observed_at"], "2026-12-09T01:00:20+00:00")
        with self.assertRaises(ValueError):
            store.annotate_job("mock:job-1", spool_id=999)

    def test_attempt_claim_is_atomic_and_single_per_incident(self):
        store = Store()
        results = []

        def claim():
            claimed, _ = store.claim_attempt("dev", "job", "incident", adapter="mock", at="2026-12-09T01:00:00+00:00")
            results.append(claimed)

        threads = [threading.Thread(target=claim) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results.count(True), 1)
        self.assertEqual(len(store.list_attempts()), 1)
        row = store.update_attempt("dev", "job", "incident", transport="unknown", detail={"note": "x"})
        self.assertEqual(row["transport"], "unknown")
        self.assertEqual(row["detail"], {"note": "x"})

    def test_events_are_idempotent_and_mock_reset_keeps_replay_and_user_data(self):
        store = Store()
        for _ in range(3):
            store.record_event("inc", "warning", {"a": 1}, source="mock", job_key="mock:j")
        store.record_event("inc", "warning", {"a": 2}, source="mock", job_key="mock:j")
        store.record_event("replay:x", "microsd_read_write_error", {"code": "0x0500C010"}, source="replay", job_key="replay:x")
        self.assertEqual(len(store.list_events(incident_id="inc")), 2)
        store.upsert_job("mock:j", source="mock", job_id="j")
        store.upsert_job("mock:k", source="mock", job_id="k")
        store.annotate_job("mock:k", result_note="사용자 메모")
        store.claim_attempt("dev", "j", "inc", adapter="mock", at="t")
        store.clear_mock_records()
        self.assertEqual(store.list_events(incident_id="inc"), [])
        self.assertEqual(len(store.list_events(incident_id="replay:x")), 1)
        self.assertEqual(store.list_attempts(), [])
        self.assertIsNone(store.get_job("mock:j"))
        self.assertEqual(store.get_job("mock:k")["result_note"], "사용자 메모")

    def test_live_document_round_trip_and_sqlite_rejects_nothing_sensitive_by_design(self):
        store = Store()
        self.assertIsNone(store.latest_live_document())
        store.save_live_document({"observations": [{"local_access": "connected"}]})
        latest = store.latest_live_document()
        self.assertEqual(latest["document"]["observations"][0]["local_access"], "connected")
        self.assertTrue(latest["received_at"])


if __name__ == "__main__":
    unittest.main()
