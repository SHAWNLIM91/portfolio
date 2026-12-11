"""FR-17 / AT-19: job history grouped by Asia/Seoul month on the Mac list and the iPhone projection."""

import unittest
from unittest.mock import Mock

from guardian.job_months import UNDATED, by_month, job_month, month_label, select_month
from guardian.mobile_views import mobile_view
from guardian.server import App
from guardian.store import Store


class JobMonthTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def add(self, key, *, source="live-lan", first=None, last=None):
        self.store.upsert_job(key, source=source, job_id=key, last_state="COMPLETED", observed_at=last or first)
        if first and last:
            self.store.extend_job_interval(key, first)

    def test_month_uses_start_then_end_in_seoul_time(self):
        # 2026-11-30 16:30 UTC is 2026-12-01 01:30 KST.
        self.assertEqual(job_month({"first_observed_at": "2026-11-30T16:30:00+00:00",
                                    "last_observed_at": "2027-01-02T00:00:00+00:00"}), "2026-12")
        self.assertEqual(job_month({"first_observed_at": None, "last_observed_at": "2026-10-31T15:00:00Z"}), "2026-11")
        self.assertEqual(job_month({"first_observed_at": "not a time", "last_observed_at": None}), UNDATED)
        self.assertEqual((month_label("2026-03"), month_label(UNDATED)), ("2026년 3월", "날짜 미확인"))

    def test_months_newest_first_with_year_and_undated_last(self):
        months, groups = by_month([
            {"job_key": "a", "first_observed_at": "2025-12-05T00:00:00+00:00"},
            {"job_key": "u", "first_observed_at": None, "last_observed_at": None},
            {"job_key": "b", "first_observed_at": "2026-12-01T00:00:00+00:00"},
            {"job_key": "c", "first_observed_at": "2026-12-09T00:00:00+00:00"},
        ])
        self.assertEqual([m["token"] for m in months], ["2026-12", "2025-12", UNDATED])
        self.assertEqual([j["job_key"] for j in groups["2026-12"]], ["c", "b"])
        self.assertEqual(months[0]["count"], 2)
        self.assertEqual(select_month(None, months), "2026-12")
        self.assertEqual(select_month("2025-12", months), "2025-12")
        self.assertEqual(select_month(UNDATED, months), UNDATED)
        self.assertEqual(select_month("2024-01", months), "2026-12")
        self.assertEqual(select_month("../../x", months), "2026-12")
        self.assertIsNone(select_month("2026-12", []))

    def test_iphone_filters_month_before_limit_and_keeps_rows(self):
        for day in range(1, 26):
            self.add("dec-%02d" % day, first="2026-12-%02dT01:00:00+00:00" % day)
        self.add("nov-old", first="2026-11-03T01:00:00+00:00", last="2026-11-03T03:00:00+00:00")
        self.add("undated-job")
        self.add("mock-job", source="mock", first="2026-10-01T01:00:00+00:00")
        def view(month=None, page=1):
            return mobile_view("jobs", store=self.store, state={}, weather=lambda: {}, month=month, page=page)

        latest = view()
        self.assertEqual(latest["month"], "2026-12")
        self.assertEqual([(m["token"], m["count"]) for m in latest["months"]],
                         [("2026-12", 25), ("2026-11", 1), (UNDATED, 1)])
        self.assertEqual((len(latest["cards"]), latest["page"], latest["page_count"]), (20, 1, 2))
        final_page = view("2026-12", 2)
        self.assertEqual((len(final_page["cards"]), final_page["page"], final_page["page_count"]), (5, 2, 2))
        self.assertEqual([r["label"] for r in latest["cards"][0]["rows"]], ["마지막 관측", "진행률", "출처", "필라멘트"])

        older = view("2026-11")
        self.assertEqual((older["month"], len(older["cards"]), older["cards"][0]["status"]), ("2026-11", 1, "출력 완료"))
        self.assertEqual(view(UNDATED)["month"], UNDATED)

    def test_iphone_empty_history_and_other_sections_unchanged(self):
        result = mobile_view("jobs", store=self.store, state={}, weather=lambda: {})
        self.assertEqual((result["month"], result["months"]), (None, []))
        self.assertIn("저장된 실기 작업이 없습니다.", result["cards"][0]["notes"])
        self.assertNotIn("months", mobile_view("materials", store=self.store, state={}, weather=lambda: {}))

    def test_desktop_tabs_link_months_and_keep_live_demo_split(self):
        self.add("live-dec", first="2026-12-02T01:00:00+00:00")
        self.add("live-2025", first="2025-12-02T01:00:00+00:00")
        self.add("live-undated")
        self.add("mock-dec", source="mock", first="2026-12-03T01:00:00+00:00")
        app = App(self.store, weather=Mock())

        html = app._jobs_list("lan", False)
        self.assertIn("aria-label='작업 월 선택'", html)
        self.assertIn("2026년 12월", html)
        self.assertIn("2025년 12월", html)
        self.assertIn("날짜 미확인", html)
        self.assertIn("month=2025-12", html)
        self.assertIn("month=undated", html)
        self.assertIn("live-dec", html)
        self.assertNotIn("live-2025", html)
        self.assertNotIn("mock-dec", html)
        self.assertIn("2026-12-02 10:00", html)

        self.assertIn("live-2025", app._jobs_list("lan", False, "2025-12"))
        self.assertIn("live-undated", app._jobs_list("lan", False, UNDATED))
        demo = app._jobs_list("mock-printing-normal", False)
        self.assertIn("mock-dec", demo)
        self.assertNotIn("live-dec", demo)


if __name__ == "__main__":
    unittest.main()
