"""Mobile sections use the same storage evidence and saved local records."""

import unittest

from guardian.mobile_views import mobile_view, storage_status
from guardian.store import Store


class MobileViewTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.state = {"source": "live-lan", "scenario": "lan", "status": {
            "preflight": "unknown", "freshness": "fresh", "last_received_at": "2026-12-09T21:23:26+00:00",
            "storage_evidence": {"mounted": True, "readable": None, "writable": None},
        }, "link": {"values": {"sdcard": {"value": True, "updated_at": "2026-12-09T21:12:17+00:00"}}}}

    def view(self, section, weather=lambda: {"state": "unconfigured"}):
        return mobile_view(section, store=self.store, state=self.state, weather=weather)

    def test_preflight_does_not_convert_a_user_record_into_device_proof(self):
        self.store.add_maintenance(part="microSD", kind="점검", performed_on="2026-12-10", note="기존 파일을 열어 봄")
        self.assertEqual(storage_status(self.state)["storage_field_received_at"]["mounted"], "2026-12-09T21:12:17+00:00")
        result = self.view("preflight")
        self.assertEqual((result["version"], result["section"]), (1, "preflight"))
        storage, weather, history = result["cards"]
        self.assertEqual(storage["status"], "확인 필요")
        self.assertEqual(storage["rows"][1]["value"], "확인 근거 없음")
        self.assertEqual(storage["rows"][2]["value"], "확인 근거 없음")
        self.assertEqual(weather["status"], "지역 미등록")
        self.assertIn("기존 파일을 열어 봄", history["notes"])

    def test_maintenance_cards_keep_each_part_and_its_replacement_date(self):
        self.store.add_maintenance(part="특수 노즐", kind="교체", performed_on="2026-12-09", performed_time="21:10",
                                   hours_at="0", hours_source="장비 화면")
        cleaning = self.store.add_maintenance(part="특수 노즐", kind="청소", performed_on="2026-12-10", note="브러시 청소")
        self.store.add_maintenance(part="PTFE 튜브", kind="점검", performed_on="2026-12-10")
        cards = {card["title"]: card for card in self.view("maintenance")["cards"]}
        self.assertIn({"label": "최근 교체", "value": "2026-12-09 21:10"}, cards["특수 노즐"]["rows"])
        self.assertIn({"label": "교체 당시 사용시간", "value": "0시간 (장비 화면)"}, cards["특수 노즐"]["rows"])
        self.assertIn({"label": "2026-12-10", "value": "청소 · 브러시 청소", "record_id": cleaning}, cards["특수 노즐"]["rows"])
        self.assertIn({"label": "최근 교체", "value": "교체 기록 없음"}, cards["PTFE 튜브"]["rows"])

    def test_real_history_and_materials_are_projected_without_fake_jobs(self):
        self.store.add_spool(maker="Fixture", product="검은 PLA", material="PLA", remaining_g=0)
        self.store.add_maintenance(part="노즐·핫엔드", kind="점검", performed_on="2026-12-10", note="육안 확인")
        self.store.upsert_job("mock:fixture", source="mock", device_id="mock", job_id="fixture", scenario="mock",
                              last_state="PRINTING", progress_pct=41)
        self.assertEqual(self.view("materials")["cards"][0]["title"], "검은 PLA")
        self.assertIn({"label": "잔량", "value": "0 g"}, self.view("materials")["cards"][0]["rows"])
        self.assertEqual(len(self.view("maintenance")["cards"]), 2)
        self.assertIn("저장된 실기 작업이 없습니다.", self.view("jobs")["cards"][0]["notes"])
