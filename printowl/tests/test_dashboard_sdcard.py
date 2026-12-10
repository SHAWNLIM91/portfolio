"""Storage presentation distinguishes evidence from an ordinary LAN report."""

from datetime import datetime, timedelta, timezone
import unittest

from guardian.dashboard_sdcard import render_storage_card, storage_summary
from print_guardian import MICROSD_ERROR, evaluate


_RECEIPT = datetime(2026, 12, 9, 21, 23, 26, 620837, tzinfo=timezone.utc)


def _status(storage=None, codes=None, *, age=0):
    observed = {"received_at": _RECEIPT.isoformat(), "local_access": "connected"}
    if storage is not None:
        observed["storage"] = storage
    if codes is not None:
        observed["error_codes"] = codes
    return evaluate({"observations": [observed]}, "live", at=_RECEIPT + timedelta(seconds=age), max_age=30)


class StorageSummaryTests(unittest.TestCase):
    def test_lan_mount_report_does_not_supply_read_or_write_evidence(self):
        old_mount = _RECEIPT - timedelta(minutes=5)
        status = _status({"mounted": True})
        status["storage_field_received_at"] = {"mounted": old_mount.isoformat(), "error": None}
        card = storage_summary(status)
        rows = {row["label"]: row["value"] for row in card["rows"]}

        self.assertEqual(card["status"], "확인 필요")
        self.assertIn(old_mount.astimezone().strftime("%H:%M:%S"), rows["장착·인식"])
        self.assertIn(_RECEIPT.astimezone().strftime("%H:%M:%S"), rows["장비 상태 수신"])
        self.assertNotIn(".620837", rows["장비 상태 수신"])
        self.assertEqual(rows["읽기"], "확인 근거 없음")
        self.assertEqual(rows["쓰기"], "확인 근거 없음")
        self.assertEqual(rows["저장장치 오류 보고"], "오류 코드 수신 근거 없음")
        self.assertTrue(any("기존 파일" in note for note in card["notes"]))

    def test_error_hold_and_stale_last_observation_are_distinct(self):
        result = _status({"mounted": True}, [MICROSD_ERROR])
        card = storage_summary(result)
        self.assertEqual(card["status"], "출력 보류")
        self.assertEqual(card["tone"], "bad")
        self.assertIn("0x0500C010", render_storage_card(result))

        stale = storage_summary(_status({"mounted": True}, [MICROSD_ERROR], age=31))
        rows = {row["label"]: row["value"] for row in stale["rows"]}
        self.assertEqual(stale["status"], "확인 필요")
        self.assertIn("갱신 지연", rows["장비 상태 수신"])
        self.assertIn("마지막 관측", rows["저장장치 오류 보고"])

    def test_ready_requires_all_evidence_and_clear_error_report(self):
        verified = {"mounted": True, "readable": True, "writable": True}
        self.assertEqual(storage_summary(_status(verified))["status"], "확인 필요")
        card = storage_summary(_status(verified, []))
        self.assertEqual(card["status"], "진행 가능")
        self.assertEqual(card["tone"], "ok")
