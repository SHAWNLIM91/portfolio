"""AT-34..37,39. Simulated LAN reports, local stores and push transport only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from guardian import inventory, service_due, supplies
from guardian.live_link import LiveLink
from guardian.mobile_views import care_cards, due_cards
from guardian.ntfy_push import NtfyPush
from guardian.p1s_lan import LanConfig, Secret
from guardian.remote_dashboard import _PAGE
from guardian.server import App, request_allowed
from guardian.store import Store


def feed(index="0", material="PLA"):
    return {"tray_now": index, "ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": material, "tray_color": "ABCDEFff"}]}]}


class Materials(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.spool = self.db.add_spool(maker="Bambu Lab", product="PLA Basic", material="PLA",
                                       remaining_g=100, color="#abcdef")
        self.now = datetime.now(timezone.utc) - timedelta(seconds=6)
        self.link = self.reader()

    def reader(self):
        return LiveLink(LanConfig(host="192.168.1.15", serial="P1SFAKE1"), Secret("fixture"), self.db)

    def send(self, state=None, task="42", **fields):
        self.now += timedelta(seconds=1)
        if state:
            fields.update(gcode_state=state, task_id=task)
        return self.link.handle_payload(json.dumps({"print": fields}).encode(), at=self.now)

    def view(self):
        return supplies.summary(self.db, "materials")

    def run_details(self):
        return self.view()["runs"][0]

    def usage(self, grams=12.345, basis="슬라이서 예상"):
        r = self.run_details()
        return dict(op="usage", id=r["id"], revision=r["revision"], spool=self.spool, grams=grams, basis=basis)

    def configure(self, channel="", **changes):
        fields = dict(op="slot", id=self.spool, revision=self.view()["revision"], channel=channel,
                      storage="밀봉", opened="2020-01-01", dried="")
        supplies.save(self.db, {**fields, **changes})

    def balance(self):
        return self.db.get_spool(self.spool)["remaining_g"]

    def test_estimate_debits_once_and_reused_job_is_new(self):
        self.send("FINISH")
        self.assertFalse(self.view()["runs"])
        self.send("RUNNING", ams=feed())
        self.assertEqual(self.db.list_jobs()[0]["spool_id"], self.spool)
        self.assertEqual(self.run_details()["assignment"], "재질·색상 일치")
        request = self.usage()
        supplies.save(self.db, request)
        self.send("PAUSE")
        self.send("RUNNING", mc_percent=100)
        self.assertEqual(self.balance(), 100)
        self.send("FINISH")
        self.send("FINISH")
        self.assertEqual(self.balance(), 87.655)
        self.assertIn("차감", self.run_details()["receipt"])
        with self.assertRaises(inventory.Changed):
            supplies.save(self.db, request)
        self.send("RUNNING", ams=feed())
        self.assertIsNone(self.run_details()["grams"])
        self.send("FINISH")
        self.assertEqual(self.balance(), 87.655)
        self.assertEqual(len(self.view()["runs"]), 2)

    def test_post_completion_racing_writes_and_correction(self):
        self.send("RUNNING")
        self.send("FINISH")
        supplies.save(self.db, self.usage(130))
        self.assertEqual(self.balance(), 100)
        self.assertIn("보류", self.run_details()["receipt"])
        stale = self.view()["revision"]
        request = self.usage(12, "저울 실측")

        def submit(_):
            try:
                return supplies.save(self.db, request)["saved"]
            except inventory.Changed:
                return False
        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(sum(executor.map(submit, range(4))), 1)
        self.assertEqual(self.balance(), 88)
        with self.assertRaises(inventory.Changed):
            self.configure(revision=stale, remaining=100)

    def test_wrong_job_missing_finish_and_failed_job(self):
        self.send("RUNNING")
        supplies.save(self.db, self.usage())
        self.send("FINISH", task="51")
        self.send("RUNNING", task="51")
        self.assertEqual(self.view()["runs"][1]["state"], "INTERRUPTED")
        supplies.save(self.db, self.usage())
        self.send("FAILED", task="51")
        self.send("FINISH", task="51")
        self.assertEqual(self.balance(), 100)
        self.assertFalse(self.run_details()["editable"])

    def test_reconnect_is_not_proof_of_same_run(self):
        self.send("RUNNING")
        supplies.save(self.db, self.usage())
        self.link = self.reader()
        self.send("FINISH")
        self.assertEqual(self.balance(), 100)
        self.assertEqual(self.run_details()["state"], "INTERRUPTED")

    def test_transient_slot_change_is_not_a_heartbeat(self):
        self.configure("1.1")
        self.send("RUNNING", ams=feed())
        self.assertEqual(self.run_details()["assignment"], "공급 위치")
        supplies.save(self.db, self.usage())
        previous = self.link.last_report_at
        self.assertFalse(self.send(ams={"tray_now": "1"}))
        self.assertFalse(self.send(ams={"tray_now": "0"}))
        self.assertEqual(previous, self.link.last_report_at)
        self.send("FINISH")
        self.assertEqual(self.balance(), 100)
        self.assertIn("공급 변경", self.run_details()["receipt"])
        self.assertIsNone(self.db.list_jobs()[0]["spool_id"])

    def test_ambiguous_and_conflicting_bindings(self):
        other = self.db.add_spool(material="PLA", color="ABCDEF")
        self.send("RUNNING", ams=feed())
        self.assertIsNone(self.run_details()["spool"])
        self.configure("1.1")
        with self.assertRaises(inventory.Changed):
            self.configure("1.1", id=other)
        self.send("RUNNING", ams=feed())
        with self.assertRaises(inventory.Changed):
            self.configure("external")
        self.send("FINISH")
        self.send("RUNNING", task="43", ams=feed(material="ASA"))
        self.assertIsNone(self.run_details()["spool"])

    def test_external_and_unsupported_feed(self):
        self.configure("external")
        self.send("RUNNING", ams={"tray_now": "254"})
        self.assertEqual(self.run_details()["spool"], self.spool)
        self.send("FINISH")
        self.send("RUNNING", task="56", ams={"tray_now": "255"})
        self.assertIsNone(self.run_details()["spool"])

    def test_invalid_forms(self):
        self.send("RUNNING")
        for bad in [0, -3, "NaN", True, 1.00001, "1e1000", {}, []]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                supplies.save(self.db, self.usage(bad))
        for change in [dict(basis="저울 실측"), dict(applied=True), dict(id=False), dict(spool=99)]:
            with self.assertRaises(ValueError):
                supplies.save(self.db, {**self.usage(), **change})
        for fields in [dict(rh=101), dict(channel="5.1"), dict(opened="2099-01-01"), dict(dried="2019-01-01")]:
            with self.assertRaises(ValueError):
                self.configure(**fields)
        self.assertEqual(self.balance(), 100)

    def test_care_evidence_and_date_rollover(self):
        self.configure(rh=19.5, dried="2020-01-03")
        s = self.view()["spools"][0]
        self.assertEqual(s["age"] - s["dry_age"], 2)
        self.assertIn("선택", s["verdict"])
        self.assertIn("50 °C", s["guide"])
        self.assertIn("19.5%", str(care_cards(self.db)))
        with patch("guardian.inventory.today", return_value=inventory.today() + timedelta(days=1)):
            self.assertIn("오늘", self.view()["spools"][0]["verdict"])
        self.configure(rh=20)
        self.assertIn("기준 초과", self.view()["spools"][0]["verdict"])

    def test_product_specific_only(self):
        row = dict(maker="Bambu Lab", material="PETG", product="PETG HF", opened_on="2026-12-10")
        on = date(2026, 12, 14)
        r = inventory.care(row, on=on)
        self.assertEqual(r["age"], 4)
        self.assertIn("건조 필요", r["verdict"])
        self.assertIn("65 °C", r["rule"]["guide"])
        self.assertIn("80 °C", inventory.product_rule(dict(row, product="ASA", material="ASA"))["guide"])
        for values in (dict(product="PETG"), dict(maker="other"), dict(material="PLA")):
            self.assertIsNone(inventory.product_rule(dict(row, **values)))

    def test_local_form_no_script_injection(self):
        self.db.add_spool(product="</script><script>fake()")
        app = App(self.db)
        view = app.render("lan", False, view="materials")
        self.assertNotIn("</script><script>fake()", view)
        self.assertIn("작업별 사용량", view)
        self.assertFalse(request_allowed("localhost", None, "/supplies"))
        self.send("RUNNING")
        result = app.handle_post("/supplies", {"payload": json.dumps(self.usage())})
        self.assertIn("view=materials", result)
        self.assertEqual(self.run_details()["grams"], 12.345)
        self.assertIn("Tailscale", _PAGE.decode())
        self.assertIn("network-hint", _PAGE.decode())


class Service(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.db.set_hour_baseline(650, "2026-01-02", "계기")
        self.db.add_maintenance(part="노즐", kind="교체", hours_at=620, performed_on="2026-01-01")

    def rule(self, every, unit):
        r = service_due.rules(self.db)[0]
        return dict(op="service", record=r["record"], version=r["version"], revision=r["revision"],
                    every=every, unit=unit)

    def test_calendar_and_hours_are_separate(self):
        request = self.rule(3, "days")
        supplies.save(self.db, request)
        self.assertFalse(service_due.rules(self.db, on=date(2026, 1, 3))[0]["due"])
        self.assertTrue(service_due.rules(self.db, on=date(2026, 1, 4))[0]["due"])
        with self.assertRaises(inventory.Changed):
            supplies.save(self.db, request)
        supplies.save(self.db, self.rule(31, "hours"))
        self.assertFalse(due_cards(self.db))
        self.db.set_hour_baseline(651, "2026-01-03", "계기")
        self.assertTrue(due_cards(self.db))
        self.db.add_maintenance(part="노즐", kind="청소", hours_at=651, performed_on="2026-01-03")
        self.assertTrue(due_cards(self.db))
        self.db.add_maintenance(part="노즐", kind="교체", hours_at=651, performed_on="2026-01-03")
        self.assertFalse(due_cards(self.db))

    @patch("guardian.ntfy_push.client.HTTPSConnection")
    def test_generic_notice_once_per_cycle(self, https):
        supplies.save(self.db, self.rule(30, "hours"))
        https.return_value.getresponse.return_value.__enter__.return_value.status = 200
        with TemporaryDirectory() as folder:
            path = Path(folder) / "attempts.sqlite3"
            for _ in range(2):
                sender = NtfyPush("printowl-" + "a"*32, path)
                service_due.notify(self.db, "main", sender, Event())
            https.return_value.request.assert_called_once()
            body = https.return_value.request.call_args.args[2].decode()
            self.assertIn("정비", body)
            self.assertNotIn("노즐", body)
            self.assertNotIn("650", body)
            supplies.save(self.db, self.rule(0, "hours"))
            self.assertFalse(due_cards(self.db))
