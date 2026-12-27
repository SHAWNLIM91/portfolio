"""Private relay HTTP boundary, using in-memory HTTP requests and synthetic data."""

import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from guardian import __version__
from guardian.remote_read import make_remote_server
from guardian.server import App
from guardian.store import Store


HOST = "test-mac.private-tailnet.ts.net"
OWNER = "printer-owner@example.com"
SECRET = "private-test-sentinel"
JPEG = b"\xff\xd8synthetic-frame\xff\xd9"
FRAME = hashlib.sha256(JPEG).hexdigest()
RECEIPT = "2026-12-10T03:00:00+00:00"
SPOOL_PATH = "/api/v1/spools"
VISION_PATH = "/api/v1/vision/normal"
HOURS_PATH = "/api/v1/maintenance/hours"
MAINTENANCE_PATH = "/api/v1/maintenance/records"
MAINTENANCE_EDIT_PATH = "/api/v1/maintenance/records/edit"
REQUEST_ID = "b9657cf5-c756-4b0c-977b-23ca3ea9304c"
VISION_ID = "vision-loose-" + "a" * 24


class InMemoryConnection:
    def __init__(self, request):
        self.request = BytesIO(request)
        self.response = bytearray()

    def makefile(self, *_args):
        return self.request

    def settimeout(self, _timeout):
        pass

    def sendall(self, data):
        self.response.extend(data)


class RemoteReadTests(unittest.TestCase):
    def setUp(self):
        self.envelope = {
            "version": 9, "serial": SECRET, "root": {"settings": SECRET},
            "print": {"progress_pct": 0, "status_fresh": True, "status_received_at": RECEIPT,
                      "source": "live-lan", "scenario": "lan", "job_name": "grip", "job_state": "PRINTING",
                      "remaining_min": float("nan"), "host": SECRET, "job_id": SECRET, "password": SECRET,
                      "camera": {"fresh": True, "state": "receiving", "frame_id": FRAME,
                                 "received_at": RECEIPT, "camera_host": SECRET}},
            "vision": {"state": "monitoring", "observation": "풀린 필라멘트", "received_at": RECEIPT,
                       "job_key": SECRET, "error": SECRET, "alert": {"id": "alert-token", "title": "이상 징후",
                       "detail": "반복 감지", "received_at": RECEIPT, "frame_ids": [SECRET], "job_key": SECRET}},
        }
        self.snapshot = Mock(return_value=self.envelope)
        self.frame = Mock(side_effect=lambda frame_id: JPEG if frame_id == FRAME else None)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0)
        (address, self.handler), _ = server.call_args
        self.assertEqual(address, ("127.0.0.1", 0))

    def request(self, path, *, method="GET", owner=OWNER, host=HOST, headers=(), peer="127.0.0.1", body=b""):
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}"]
        if owner is not None:
            lines.append(f"Tailscale-User-Login: {owner}")
        lines.extend(headers)
        lines.extend(["", ""])
        sock = InMemoryConnection("\r\n".join(lines).encode("ascii") + body)
        self.handler(sock, (peer, 12345), None)
        head, _, body = bytes(sock.response).partition(b"\r\n\r\n")
        return int(head.split(b" ")[1]), head.lower(), body

    def test_failure_upload_scope(self):
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame,
                               register_failure=lambda data: {"count": 1, "added": True})
        self.handler = server.call_args.args[1]
        body = b'{"photo":"' + b'a'*24000 + b'"}'
        options = dict(method="POST", headers=[f"Content-Length: {len(body)}", "Content-Type: application/json",
                                               f"Origin: https://{HOST}"], body=body)
        path = "/api/v1/vision/failure"
        self.assertEqual(self.request(path, **options)[0], 200)
        self.assertEqual(self.request(path, owner=None, **options)[0], 403)
        options["headers"].pop()
        self.assertEqual(self.request(path, **options)[0], 403)

    def test_owner_supplies_api_and_conflict(self):
        store = Store()
        self.addCleanup(store.close)
        spool = store.add_spool(product="PLA Basic", material="PLA", remaining_g=900)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               supply_store=store)
        (_, self.handler), _ = server.call_args
        path = "/api/v1/supplies"
        self.assertEqual(self.request(path + "/materials", owner="other@example.com")[0], 403)
        status, _, body = self.request(path + "/materials")
        self.assertEqual(status, 200)
        snapshot = json.loads(body)
        payload = json.dumps(dict(op="slot", id=spool, revision=snapshot["revision"], channel="1.1",
                                  storage="box", opened="", dried="")).encode()
        headers = ["Content-Type: application/json", f"Content-Length: {len(payload)}"]
        self.assertEqual(self.request(path, method="POST", headers=headers, body=payload)[0], 403)
        headers.append("Origin: https://" + HOST)
        for expected in [200, 409]:
            self.assertEqual(self.request(path, method="POST", headers=headers, body=payload)[0], expected)
        self.assertEqual(json.loads(self.request(path + "/materials")[2])["spools"][0]["channel"], "1.1")
        self.assertEqual(json.loads(self.request(path + "/maintenance")[2])["spools"], [])
        self.assertEqual(self.request(path + "/jobs")[0], 404)

    def enable_views(self, views):
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               views=views)
        (_, self.handler), _ = server.call_args

    def enable_writes(self, *, register_spool=None, mark_vision_normal=None):
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               register_spool=register_spool, mark_vision_normal=mark_vision_normal)
        (_, self.handler), _ = server.call_args

    def test_printer_scoped_reads_and_writes_never_fall_back_to_primary(self):
        key = "p1s-" + "7" * 16
        base = "/p/" + key
        main = Store()
        extra = Store()
        self.addCleanup(main.close)
        self.addCleanup(extra.close)
        target = App(extra)
        target.remote_snapshot = Mock(return_value=self.envelope)
        target.remote_frame = Mock(return_value=JPEG)
        target.mark_vision_normal = Mock(return_value=True)
        fleet = Mock()
        fleet.get.side_effect = {key: target}.get
        fleet.directory.return_value = {"printers": [{"id": "main"}, {"id": key}]}
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame,
                               views=App(main).remote_view, register_spool=main.register_remote_spool,
                               save_hours=main.save_hour_baseline, mark_vision_normal=Mock(), fleet=fleet)
        (_, self.handler), _ = server.call_args
        self.assertEqual(self.request("/api/v1/printers", owner=None)[0], 403)
        self.assertEqual(self.request(base + "/api/v1/print", owner="other")[0], 403)
        fleet.get.assert_not_called()
        self.assertEqual(json.loads(self.request("/api/v1/printers")[2]), fleet.directory.return_value)
        self.assertEqual(self.request(base + "/api/v1/print")[0], 200)
        self.assertEqual(self.request(base + "/api/v1/frame.jpg?frame=" + FRAME)[2], JPEG)
        target.remote_frame.assert_called_once_with(FRAME)
        self.snapshot.assert_not_called()
        self.frame.assert_not_called()
        self.assertEqual(self.request(base + "/api/v1/views/jobs?month=2026-12")[0], 200)
        self.assertEqual(self.write(base + VISION_PATH, {"incident_id": VISION_ID})[0], 200)
        target.mark_vision_normal.assert_called_once_with(VISION_ID)
        request = {"request_id": REQUEST_ID, "fields": {"product": "PLA"}}
        self.assertEqual(self.write(base + SPOOL_PATH, request, origin=None)[0], 403)
        self.assertEqual(self.write(base + SPOOL_PATH, request)[0], 200)
        hours = {"hours": 81, "as_of": "2026-12-01", "source": "fixture", "expected_id": None}
        self.assertEqual(self.write(base + HOURS_PATH, hours)[0], 200)
        self.assertEqual(extra.hour_baseline()["hours"], 81)
        self.assertIsNone(main.hour_baseline())
        self.assertEqual(len(extra.list_spools()), 1)
        self.assertEqual(main.list_spools(), [])
        self.assertEqual(self.write(SPOOL_PATH, request)[0], 200)
        for invalid in ("/p/main", "/p/..", "/p/%2e%2e", "/p/p1s-" + "f" * 16, base + "/"):
            self.assertEqual(self.write(invalid + HOURS_PATH, hours)[0], 404)
            self.assertEqual(self.request(invalid + "/api/v1/print")[0], 404)
        self.assertIsNone(main.hour_baseline())
        self.assertEqual(self.write(base + "/printer/add", {})[0], 405)

    def test_only_authenticated_viewer_can_get_current_review_photo(self):
        evidence = Mock(return_value=JPEG)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, evidence=evidence)
        (_, self.handler), _ = server.call_args
        path = "/api/v1/vision/evidence/" + VISION_ID + ".jpg"
        self.assertEqual(self.request(path, owner=None)[0], 403)
        self.assertEqual(self.request(path, owner="different")[0], 403)
        self.assertEqual(self.request(path + "?other")[0], 404)
        evidence.assert_not_called()
        code, headers, photo = self.request(path)
        self.assertEqual((code, photo), (200, JPEG))
        self.assertIn(b"cache-control: no-store", headers)
        evidence.assert_called_once_with(VISION_ID)
        evidence.return_value = None
        self.assertEqual(self.request(path)[0], 404)

    def test_server_release_discovery_is_authenticated_and_separate_from_apns_setup(self):
        path = "/api/v1/version"
        self.assertEqual(self.request(path, owner="guest@example.com")[0], 403)
        self.assertEqual(self.request(path + "?extra=1")[0], 404)
        status, _, data = self.request(path)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {
            "version": __version__,
            "capabilities": ["job_months", "spool_registration", "part_maintenance", "active_filament",
                             "vision_review", "native_push"],
        })
        self.assertEqual(json.loads(self.request("/api/v1/apns/status")[2]), {"configured": False})

    def test_ntfy_setup_and_test_are_scoped_to_owner(self):
        test_path = "/api/v1/ntfy/test"
        setup_path = "/setup/ntfy"
        self.assertEqual(self.request(setup_path)[0], 404)
        self.assertEqual(self.request(test_path, method="POST")[0], 405)
        sender = Mock(topic="printowl-" + "a" * 32)
        sender.test.return_value = True
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame,
                               port=0, ntfy_push=sender)
        (_, self.handler), _ = server.call_args
        self.assertEqual(self.request(setup_path, owner="guest@example.com")[0], 403)
        status, head, setup = self.request(setup_path)
        self.assertEqual((status, setup), (200, sender.topic.encode()))
        self.assertIn(b"cache-control: no-store", head)
        body_headers = ("Content-Type: application/json", "Content-Length: 2")
        self.assertEqual(self.request(test_path, method="POST", headers=body_headers, body=b"{}")[0], 403)
        sender.test.assert_not_called()
        origin = f"Origin: https://{HOST}"
        status, _, result = self.request(test_path, method="POST", headers=(*body_headers, origin), body=b"{}")
        self.assertEqual((status, json.loads(result)), (200, {"accepted": True}))
        sender.test.assert_called_once_with()

    def test_native_push_routes_use_owner_origin_and_fixed_test_recipient(self):
        phone = REQUEST_ID
        device_token = "e" * 64
        push = Mock()
        push.test.return_value = True
        self.assertEqual(json.loads(self.request("/api/v1/apns/status")[2]), {"configured": False})
        self.assertEqual(self.write("/api/v1/apns/test", {"registration_id": phone})[0], 405)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               native_push=push)
        (_, self.handler), _ = server.call_args
        self.assertEqual(json.loads(self.request("/api/v1/apns/status")[2]), {"configured": True})
        self.assertEqual(self.request("/api/v1/apns/status", owner=None)[0], 403)
        self.assertEqual(self.request("/printowl.webmanifest")[0], 404)
        body = {"registration_id": phone, "device_token": device_token}
        self.assertEqual(self.write("/api/v1/apns/register", body, origin=None)[0], 403)
        self.assertEqual(self.write("/api/v1/apns/register/", body)[0], 405)
        self.assertEqual(json.loads(self.write("/api/v1/apns/register", body)[2]), {"accepted": True})
        push.register.assert_called_once_with(phone, device_token)
        self.assertEqual(self.write("/api/v1/apns/test", {"device_token": device_token})[0], 400)
        self.assertEqual(self.write("/api/v1/apns/test", {"registration_id": phone}, owner=None)[0], 403)
        self.assertEqual(json.loads(self.write("/api/v1/apns/test", {"registration_id": phone})[2]), {"accepted": True})
        push.test.assert_called_once_with(phone, delay=7)
        self.assertEqual(self.write("/api/v1/apns/unregister", {"registration_id": phone})[0], 200)
        push.unregister.assert_called_once_with(phone)

    def test_native_push_receipt_requires_exact_owner_origin_and_token(self):
        path = "/api/v1/apns/receipt"
        token = "a" * 64
        payload = {"receipt": token}
        self.assertEqual(self.write(path, payload)[0], 405)
        push = Mock()
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               native_push=push)
        (_, self.handler), _ = server.call_args
        self.assertEqual(self.write(path, payload, owner=None)[0], 403)
        self.assertEqual(self.write(path, payload, origin=None)[0], 403)
        self.assertEqual(self.write(path, payload, origin="https://unexpected.example")[0], 403)
        self.assertEqual(self.write(path + "?ignored=1", payload)[0], 405)
        for invalid in ({"receipt": token, "slot": 1}, {"receipt": token.upper()}, {"receipt": f"{token}:"}):
            self.assertEqual(self.write(path, invalid)[0], 400)
        push.record_receipt.assert_not_called()
        push.record_receipt.return_value = False
        self.assertEqual(self.write(path, payload)[0], 404)
        push.record_receipt.return_value = True
        status, _, body = self.write(path, payload)
        self.assertEqual((status, json.loads(body)), (200, {"accepted": True}))
        push.record_receipt.assert_called_with(token)

    def test_jobs_month_and_page_use_the_owner_only_projection(self):
        view = Mock(return_value={"section": "jobs", "cards": [], "month": "2026-11", "page": 2,
                                "page_count": 2, "months": [{"token": "2026-11", "secret": SECRET}, {"token": "bad"}]})
        self.enable_views(view)
        path = "/api/v1/views/jobs?month=2026-11&page=2"
        self.assertEqual(self.request(path, owner=None)[0], 403)
        self.assertEqual(self.request(path + "&page=3")[0], 404)
        self.assertEqual(self.request("/api/v1/views/jobs?month=2026-13")[0], 404)
        status, _, data = self.request(path)
        self.assertEqual(status, 200)
        view.assert_called_once_with("jobs", month="2026-11", page=2)
        self.assertEqual(json.loads(data), {"version": 1, "section": "jobs", "cards": [], "selected_month": "2026-11",
                                           "months": ["2026-11"], "page": 2, "page_count": 2})

    def test_output_additions_expose_only_named_fields(self):
        self.envelope["print"]["filament"] = {"source": "ams", "ams_unit": 1, "ams_slot": 4, "color_hex": "AC4F33",
                                                "material": "PETG", "printer_serial": SECRET}
        self.envelope["print"]["print_settings"] = {"source": "p1s-report", "speed_pct": 100, "preset": SECRET}
        self.envelope["vision"]["alert"].update(reviewed_normal=False, reminder_number=3, pause_ready=False,
                                                 sent_reminders=3, delivered_reminders=2, pause_blockers=["pause_disabled", SECRET,
                                                     "awaiting_deadline", "pause_disabled", {"key": SECRET}])
        status, _, data = self.request("/api/v1/print")
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET.encode(), data)
        result = json.loads(data)
        self.assertEqual(result["print"]["filament"]["ams_slot"], 4)
        self.assertEqual(result["print"]["print_settings"]["speed_pct"], 100)
        self.assertEqual(result["vision"]["alert"]["reminder_number"], 3)
        self.assertIs(result["vision"]["alert"]["pause_ready"], False)
        self.assertEqual(result["vision"]["alert"]["sent_reminders"], 3)
        self.assertEqual(result["vision"]["alert"]["delivered_reminders"], 2)
        self.assertEqual(result["vision"]["alert"]["pause_blockers"], ["awaiting_deadline", "pause_disabled"])
        self.envelope["vision"]["alert"].update(sent_reminders=7, delivered_reminders=True, pause_blockers=SECRET)
        malformed = json.loads(self.request("/api/v1/print")[2])["vision"]["alert"]
        self.assertNotIn("sent_reminders", malformed)
        self.assertNotIn("delivered_reminders", malformed)
        self.assertNotIn("pause_blockers", malformed)

    def write(self, path, payload=None, *, body=None, origin="https://" + HOST, content_type="application/json",
              headers=(), **options):
        if body is None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers = [f"Content-Length: {len(body)}", f"Content-Type: {content_type}", *headers]
        if origin is not None:
            request_headers.append("Origin: " + origin)
        return self.request(path, method="POST", headers=request_headers, body=body, **options)

    def test_write_routes_are_opt_in_and_require_owner_and_exact_origin(self):
        spool = {"request_id": REQUEST_ID, "fields": {"product": "PLA"}}
        self.assertEqual(self.write(SPOOL_PATH, spool)[0], 405)
        self.assertEqual(self.write(VISION_PATH, {"incident_id": VISION_ID})[0], 405)
        register = Mock(return_value=1)
        mark = Mock(return_value=True)
        self.enable_writes(register_spool=register, mark_vision_normal=mark)
        denied = [dict(owner=None), dict(owner="guest@example.com"), dict(host="127.0.0.1"),
                  dict(peer="100.64.0.1"), dict(origin=None), dict(origin="null"),
                  dict(origin="https://elsewhere.example"), dict(origin="https://" + HOST + ":8443"),
                  dict(headers=["Tailscale-User-Login: " + OWNER]), dict(headers=["Origin: https://" + HOST]),
                  dict(headers=["Sec-Fetch-Site: same-site"])]
        for path, payload in ((SPOOL_PATH, spool), (VISION_PATH, {"incident_id": VISION_ID})):
            for options in denied:
                with self.subTest(path=path, options=options):
                    self.assertEqual(self.write(path, payload, **options)[0], 403)
            for changed in (path + "?", path + "/", "/" + path, "https://" + HOST + path):
                self.assertEqual(self.write(changed, payload)[0], 405)
            self.assertEqual(self.request(path, method="PATCH")[0], 405)
        self.assertEqual(self.write("/api/pause", {"incident_id": VISION_ID})[0], 405)
        register.assert_not_called()
        mark.assert_not_called()

    def test_shared_hours_require_owner_origin_and_latest_revision(self):
        store = Store()
        self.addCleanup(store.close)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               views=App(store).remote_view, save_hours=store.save_hour_baseline)
        (_, self.handler), _ = server.call_args
        view = "/api/v1/views/maintenance"
        self.assertIsNone(json.loads(self.request(view)[2])["baseline"])
        self.assertIn("maintenance_hours", json.loads(self.request("/api/v1/version")[2])["capabilities"])
        form = {"hours": 100, "as_of": "2026-12-13", "source": "사용자 입력", "expected_id": None}
        for options in ({"owner": None}, {"origin": None}, {"origin": "https://example.com"}):
            self.assertEqual(self.write(HOURS_PATH, form, **options)[0], 403)
        for change in ({"hours": True}, {"hours": float("nan")}, {"hours": -1}, {"source": " "},
                       {"as_of": "2026-02-30"}, {"expected_id": True}):
            self.assertEqual(self.write(HOURS_PATH, dict(form, **change))[0], 400)
        status, _, data = self.write(HOURS_PATH, form)
        self.assertEqual(status, 200)
        saved = json.loads(data)["baseline"]
        self.assertEqual(set(saved), {"id", "hours", "as_of", "source"})
        self.assertEqual(self.write(HOURS_PATH, form)[0], 200)
        self.assertEqual(self.write(HOURS_PATH, dict(form, hours=101))[0], 409)
        self.assertEqual(self.write(HOURS_PATH, dict(form, hours=101, expected_id=saved["id"]))[0], 200)
        updated = json.loads(self.request(view)[2])
        self.assertEqual(updated["baseline"]["hours"], 101)
        self.assertEqual(updated["usage_hours"], {"total_hours": 101, "observed_hours": 0})

    def test_undated_replacement_can_be_saved_once_and_keeps_known_hours(self):
        store = Store()
        self.addCleanup(store.close)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               views=App(store).remote_view, register_maintenance=store.register_remote_maintenance)
        (_, self.handler), _ = server.call_args
        record = {"part": "노즐", "kind": "교체", "hours_at": 100, "hours_source": "사용자 입력", "note": "0.4 mm"}
        body = {"request_id": REQUEST_ID, "fields": record}
        self.assertEqual(self.write(MAINTENANCE_PATH, body, owner=None)[0], 403)
        for change in ({"hours_at": None}, {"performed_time": "14:00"}, {"hours_at": -5},
                       {"performed_on": "2026-04-31"}, {"kind": "잘못된 종류"}):
            self.assertEqual(self.write(MAINTENANCE_PATH, dict(body, fields=dict(record, **change)))[0], 400)
        status, _, data = self.write(MAINTENANCE_PATH, body)
        self.assertEqual(status, 200)
        self.assertEqual(self.write(MAINTENANCE_PATH, body)[2], data)
        self.assertEqual(self.write(MAINTENANCE_PATH, dict(body, fields=dict(record, hours_at=101)))[0], 409)
        entry, = store.list_maintenance()
        self.assertEqual((entry["performed_on"], entry["hours_at"]), ("", 100))
        cards = json.loads(self.request("/api/v1/views/maintenance")[2])["cards"]
        self.assertIn({"label": "최근 교체", "value": "날짜 미확인"}, cards[1]["rows"])
        self.assertIn({"label": "교체 당시 사용시간", "value": "100시간 (사용자 입력)"}, cards[1]["rows"])

    def test_existing_maintenance_edits_preserve_other_fields_and_reject_stale_versions(self):
        store = Store()
        self.addCleanup(store.close)
        record_id = store.add_maintenance(part="노즐", kind="교체", performed_on="2026-12-01", performed_time="13:15",
                                          hours_at=100, hours_source="사용자 입력", note="정품 노즐",
                                          related_incident_id="incident-01")
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               views=App(store).remote_view, register_maintenance=store.register_remote_maintenance,
                               update_maintenance=store.update_maintenance)
        (_, self.handler), _ = server.call_args
        view_path = "/api/v1/views/maintenance"
        before = json.loads(self.request(view_path)[2])
        record, = before["maintenance_records"]
        self.assertIn("maintenance_edit", json.loads(self.request("/api/v1/version")[2])["capabilities"])
        self.assertEqual((record["id"], record["revision"]), (record_id, 1))
        self.assertEqual(before["cards"][1]["rows"][-1]["record_id"], record_id)
        form = {"maintenance_id": record_id, "expected_revision": 1,
                "fields": {"performed_on": "2026-12-02", "performed_time": None, "hours_at": 101}}
        self.assertEqual(self.write(MAINTENANCE_EDIT_PATH, form, owner=None)[0], 403)
        self.assertEqual(self.write(MAINTENANCE_EDIT_PATH, form, origin=None)[0], 403)
        status, _, response = self.write(MAINTENANCE_EDIT_PATH, form)
        self.assertEqual((status, json.loads(response)), (200, {"maintenance_id": record_id, "revision": 2}))
        self.assertEqual(self.write(MAINTENANCE_EDIT_PATH, form)[2], response)
        self.assertEqual(self.write(MAINTENANCE_EDIT_PATH, dict(form, fields={"hours_at": 102}))[0], 409)
        self.assertEqual(self.write(MAINTENANCE_EDIT_PATH, dict(form, maintenance_id=99))[0], 404)
        self.assertEqual(self.write(MAINTENANCE_EDIT_PATH, dict(form, expected_revision=2,
                                                                fields={"performed_on": None, "hours_at": None}))[0], 400)
        after, = json.loads(self.request(view_path)[2])["maintenance_records"]
        self.assertEqual(after, dict(record, revision=2, performed_on="2026-12-02", performed_time=None, hours_at=101))

    def test_spool_writes_validate_http_framing_and_input_before_callback(self):
        register = Mock(return_value=1)
        self.enable_writes(register_spool=register)
        for options, expected in (
            (dict(content_type="text/plain"), 415), (dict(headers=["Content-Type: application/json"]), 415),
            (dict(headers=["Content-Encoding: gzip"]), 415), (dict(headers=["Transfer-Encoding: chunked"]), 400),
            (dict(headers=["Content-Length: 3"]), 400), (dict(body=b"{"), 400),
            (dict(body=b"\xff"), 400), (dict(body=b"x" * (16 * 1024 + 1)), 413),
            (dict(body=b'{"request_id": "x", "request_id": "y", "fields": {}}'), 400),
        ):
            with self.subTest(options=options.keys()):
                self.assertEqual(self.write(SPOOL_PATH, {"request_id": REQUEST_ID, "fields": {"maker": "A"}},
                                            **options)[0], expected)
        for fields in ({}, {"maker": " "}, {"maker": "A", "unknown": SECRET}, {"maker": ["A"]},
                       {"note": "bad\u0000content"}, {"color": "x" * 121}, {"opened_on": "2026-11-31"},
                       {"last_dried_on": "20261210"}, {"remaining_g": -0.1}, {"remaining_g": True},
                       {"remaining_g": float("nan")}, {"remaining_g": 10 ** 310}, {"remaining_g": "12"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.write(SPOOL_PATH, {"request_id": REQUEST_ID, "fields": fields})[0], 400)
        self.assertEqual(self.write(SPOOL_PATH, {"request_id": "invalid", "fields": {"maker": "A"}})[0], 400)
        register.assert_not_called()

    def test_owner_can_register_spool_and_retry_identically_after_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "app.sqlite"
            fields = {"maker": "  제조사  ", "product": "PLA", "opened_on": "2026-12-10", "remaining_g": 350,
                      "remaining_source": "저울", "storage": "밀봉", "note": "샘플"}
            request = {"request_id": REQUEST_ID, "fields": fields}
            store = Store(path)
            try:
                self.enable_writes(register_spool=store.register_remote_spool)
                status, headers, body = self.write(SPOOL_PATH, request)
                self.assertEqual(status, 200)
                self.assertIn(b"cache-control: no-store", headers)
                self.assertNotIn(b"access-control-allow-origin", headers)
                spool_id = json.loads(body)["spool_id"]
            finally:
                store.close()
            store = Store(path)
            try:
                self.enable_writes(register_spool=store.register_remote_spool)
                fields["maker"], fields["remaining_g"] = "제조사", 350.0
                self.assertEqual(self.write(SPOOL_PATH, request)[0::2], (200, body))
                fields["product"] = "다른 제품"
                self.assertEqual(self.write(SPOOL_PATH, request)[0::2], (409, b""))
                self.assertEqual(len(store.list_spools()), 1)
                saved = store.get_spool(spool_id)
                self.assertEqual((saved["maker"], saved["product"], saved["remaining_g"]), ("제조사", "PLA", 350.0))
            finally:
                store.close()

    def test_owner_can_review_only_a_well_formed_vision_incident(self):
        mark = Mock(side_effect=(True, False, RuntimeError(SECRET)))
        self.enable_writes(mark_vision_normal=mark)
        for invalid in ({}, {"incident_id": "not-model-id"}, {"incident_id": VISION_ID, "decision": "cancel"}):
            self.assertEqual(self.write(VISION_PATH, invalid)[0], 400)
        mark.assert_not_called()
        status, _, body = self.write(VISION_PATH, {"incident_id": VISION_ID})
        self.assertEqual((status, json.loads(body)), (200, {"accepted": True}))
        mark.assert_called_with(VISION_ID)
        self.assertEqual(self.write(VISION_PATH, {"incident_id": VISION_ID})[0::2], (409, b""))
        self.assertEqual(self.write(VISION_PATH, {"incident_id": VISION_ID})[0::2], (503, b""))

    def test_invalid_configuration_fails_before_binding(self):
        for owner, host in [(None, HOST), ("bad owner", HOST), ("first,second", HOST), (OWNER, "127.0.0.1"),
                            (OWNER, "http://" + HOST), (OWNER, HOST + ".evil.com"), (OWNER, HOST + ":443"),
                            (OWNER, HOST + ":8444")]:
            with self.subTest(owner=owner, host=host):
                with self.assertRaises(ValueError):
                    make_remote_server(owner=owner, hostname=host, snapshot=self.snapshot, frame=self.frame, port=0)

    def test_wrong_viewer_host_or_origin_cannot_call_read_callbacks(self):
        denied = [dict(owner=None), dict(owner="someone-else@example.com"), dict(owner=OWNER.upper()),
                  dict(host="127.0.0.1"), dict(peer="100.64.0.1"), dict(headers=["Host: " + HOST]),
                  dict(headers=["Tailscale-User-Login: " + OWNER]), dict(headers=["Origin: null"]),
                  dict(headers=["Origin: https://example.org"]), dict(headers=["Sec-Fetch-Site: cross-site"])]
        for args in denied:
            with self.subTest(args=args):
                self.assertEqual(self.request("/api/v1/print", **args)[0], 403)
                self.assertEqual(self.request(f"/api/v1/frame.jpg?frame={FRAME}", **args)[0], 403)
        self.snapshot.assert_not_called()
        self.frame.assert_not_called()

    def test_separate_https_port_requires_its_exact_host_and_origin(self):
        authority = HOST + ":8443"
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=authority, snapshot=self.snapshot, frame=self.frame, port=8770)
        (_, self.handler), _ = server.call_args
        self.assertEqual(self.request("/", host=authority)[0], 200)
        self.assertEqual(self.request("/", host=authority, headers=["Origin: https://" + authority])[0], 200)
        self.assertEqual(self.request("/", host=HOST)[0], 403)
        self.assertEqual(self.request("/", host=authority, headers=["Origin: https://" + HOST])[0], 403)

    def test_only_status_and_latest_frame_are_available_to_authorized_viewer(self):
        for path in ("/settings", "/api/settings", "/api/state?scenario=demo", "/api/mobile-live", "/api/pause",
                     "/api/v1/print?source=mock", f"/api/v1/frame.jpg?frame={FRAME}&frame={FRAME}",
                     "/api/v1/frame.jpg?frame=../config", f"https://{HOST}/api/v1/print"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)
        for method in ("POST", "PATCH", "PUT", "DELETE", "OPTIONS", "HEAD", "CONNECT", "TRACE"):
            with self.subTest(method=method):
                self.assertEqual(self.request("/api/v1/print", method=method)[0], 405)
                self.assertEqual(self.request("/api/v1/print", method=method, owner=None)[0], 403)
        self.snapshot.assert_not_called()
        self.frame.assert_not_called()

    def test_home_screen_shell_is_owner_only_and_has_no_dynamic_cache_entries(self):
        from guardian.web_app import ROUTES

        self.assertIn(b'href="/app/"', self.request("/")[2])
        for path, media_type in ROUTES.items():
            with self.subTest(path=path):
                self.assertEqual(self.request(path, owner=None)[0], 403)
                status, headers, body = self.request(path)
                self.assertEqual(status, 200)
                self.assertIn(media_type.encode(), headers)
                self.assertIn(b"worker-src 'self'", headers)
                self.assertNotIn(SECRET.encode(), body)
                self.assertTrue(body)
        for path in ("/app/../server.py", "/app/app.js?extra", "/app/%2e%2e/data", "/app/secret"):
            self.assertEqual(self.request(path)[0], 404)
        manifest = json.loads(self.request("/app/manifest.webmanifest")[2])
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/app/")
        self.assertEqual(manifest["scope"], "/app/")
        script = self.request("/app/sw.js")[2].decode()
        cached = json.loads(script.split("const shell = ")[1].split(";")[0])
        self.assertEqual(set(cached), set(ROUTES) - {"/app/sw.js"})
        self.assertTrue(all(path.startswith("/app/") for path in cached))
        self.snapshot.assert_not_called()
        self.frame.assert_not_called()

    def test_browser_push_requires_owner_and_origin_and_preserves_pause_evidence(self):
        root = "/api/v1/webpush/"
        self.assertFalse(json.loads(self.request(root + "status")[2])["configured"])
        self.assertEqual(self.write(root + "register", {})[0], 405)
        browser = Mock(public_key="sample")
        browser.registration_status.return_value = (None, None, None)
        channel = browser.for_printer.return_value
        channel.sent_slots.return_value = (1, 2)
        channel.delivered_slots.return_value = (1,)
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame,
                               port=0, web_push_service=browser)
        (_, self.handler), _ = server.call_args
        self.assertEqual(self.request(root + "status", owner=None)[0], 403)
        self.assertTrue(json.loads(self.request(root + "status")[2])["configured"])
        payload = {"registration_id": REQUEST_ID, "subscription": {}}
        for kwargs in ({"owner": None}, {"origin": None}, {"origin": "https://other.example"}):
            self.assertEqual(self.write(root + "register", payload, **kwargs)[0], 403)
        browser.register.assert_not_called()
        self.assertEqual(self.write(root + "register", payload)[0], 200)
        browser.register.assert_called_once_with(REQUEST_ID, {})
        self.envelope["vision"]["alert"].update(id=VISION_ID, sent_reminders=0, pause_ready=False, reviewed_normal=False)
        alert = json.loads(self.request("/api/v1/print")[2])["vision"]["alert"]
        self.assertEqual((alert["web_sent"], alert["web_received"]), (2, 1))
        self.assertEqual(alert["sent_reminders"], 0)
        self.assertFalse(alert["pause_ready"])
        channel.has_subscriptions.side_effect = OSError()
        self.assertEqual(self.request("/api/v1/print")[0], 200)

    def test_page_and_api_allow_same_origin_and_native_viewer(self):
        status, head, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"content-security-policy:", head)
        self.assertIn(b"cache-control: no-store", head)
        self.assertIn(b"/api/v1/print", body)
        self.assertIn(b"/api/v1/frame.jpg?frame=", body)
        self.assertIn(b"img-src blob:", head)
        self.assertIn(b"fetch(printerBase + '/api/v1/vision/evidence/", body)
        self.assertIn(b"photo.src = current.url", body)
        self.assertNotIn(b"photo.src = printerBase", body)
        for section in ("print", "dashboard", "preflight", "jobs", "materials", "maintenance", "settings"):
            self.assertIn(f'href="#{section}"'.encode(), body)
        self.assertIn(b"/api/v1/views/", body)
        self.assertIn(b"/api/v1/maintenance/hours", body)
        self.assertNotIn(OWNER.encode(), body)
        status, head, body = self.request("/api/v1/print", headers=["Origin: https://" + HOST, "Sec-Fetch-Site: same-origin"])
        self.assertEqual(status, 200)
        self.assertNotIn(b"access-control-allow-origin", head)
        self.assertIn(b"application/json", head)
        self.assertNotIn(SECRET.encode(), body)
        data = json.loads(body)
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["print"]["progress_pct"], 0)
        self.assertIsNone(data["print"]["remaining_min"])
        self.assertEqual(data["print"]["camera"]["frame_id"], FRAME)
        self.assertEqual(data["vision"]["observation"], "풀린 필라멘트")
        self.assertEqual(set(data["vision"]["alert"]), {"id", "title", "detail", "received_at"})

    def test_frame_route_rejects_superseded_data_and_snapshot_hides_stale_id(self):
        path = f"/api/v1/frame.jpg?frame={FRAME}"
        status, head, body = self.request(path)
        self.assertEqual(status, 200)
        self.assertIn(b"content-type: image/jpeg", head)
        self.assertEqual(body, JPEG)
        self.frame.side_effect = None
        self.frame.return_value = b"\xff\xd8different-frame\xff\xd9"
        self.assertEqual(self.request(path)[0], 404)
        self.frame.return_value = None
        self.envelope["print"]["camera"]["fresh"] = False
        self.assertEqual(self.request(path)[0], 404)
        _, _, body = self.request("/api/v1/print")
        self.assertIsNone(json.loads(body)["print"]["camera"]["frame_id"])

    def test_callback_failure_returns_an_empty_error(self):
        self.snapshot.side_effect = RuntimeError(SECRET)
        self.frame.side_effect = RuntimeError(SECRET)
        for path in ("/api/v1/print", f"/api/v1/frame.jpg?frame={FRAME}"):
            with self.subTest(path=path):
                status, _, body = self.request(path)
                self.assertEqual(status, 503)
                self.assertEqual(body, b"")

    def test_view_routes_are_optional_and_authenticate_before_callback(self):
        path = "/api/v1/views/dashboard"
        self.assertEqual(self.request(path)[0], 404)
        views = Mock()
        self.enable_views(views)
        for options in (dict(owner=None), dict(owner="guest@example.com"), dict(host="localhost"),
                        dict(headers=["Origin: https://elsewhere.example"])):
            with self.subTest(options=options):
                self.assertEqual(self.request(path, **options)[0], 403)
        for method in ("HEAD", "OPTIONS", "POST", "PATCH", "PUT", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(self.request(path, method=method)[0], 405)
        views.assert_not_called()

    def test_only_five_exact_view_paths_are_available(self):
        views = Mock(side_effect=lambda section: {"version": 1, "section": section, "cards": []})
        self.enable_views(views)
        path = "/api/v1/views/"
        for section in ("", "settings", "camera", "control", "dashboard/", "dashboard?raw=true", "dashboard?",
                        "%64ashboard", "Dashboard", "../jobs", "../print", "jobs/1"):
            with self.subTest(section=section):
                self.assertEqual(self.request(path + section)[0], 404)
        self.assertEqual(self.request("/" + path + "dashboard")[0], 404)
        views.assert_not_called()

        for section in ("dashboard", "preflight", "jobs", "materials", "maintenance"):
            with self.subTest(section=section):
                status, headers, body = self.request(path + section)
                self.assertEqual(status, 200)
                self.assertIn(b"application/json", headers)
                self.assertIn(b"cache-control: no-store", headers)
                self.assertNotIn(b"access-control-allow-origin", headers)
                self.assertEqual(json.loads(body), {"version": 1, "section": section, "cards": []})
                views.assert_called_with(section)
        self.snapshot.assert_not_called()
        self.frame.assert_not_called()

    def test_view_cards_project_only_bounded_display_fields(self):
        allowed_row = {"label": "진행률", "value": "5%", "serial": SECRET}
        allowed_card = {"title": "출력 요약", "status": "진행 중", "tone": "ok", "file_path": SECRET,
                        "rows": [allowed_row] * 31, "notes": ["프린터에서 수신"] * 9}
        malformed_card = {"title": "유효한 제목", "status": "\n" + SECRET, "tone": [SECRET],
                          "rows": [{"label": SECRET, "value": {"private": SECRET}}, {"label": "x" * 121, "value": SECRET},
                                   {"label": SECRET, "value": "x" * 601}], "notes": ["x" * 601, {"secret": SECRET}]}
        views = Mock(return_value={"section": "dashboard", "cards": [malformed_card] + [allowed_card] * 29 +
                                   [{"title": SECRET}], "version": 1, "secret": SECRET})
        self.enable_views(views)
        status, _, body = self.request("/api/v1/views/dashboard")
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET.encode(), body)
        self.assertIn("출력 요약".encode(), body)
        cards = json.loads(body)["cards"]
        self.assertEqual(len(cards), 30)
        self.assertEqual(cards[0], {"title": "유효한 제목", "rows": [], "notes": []})
        self.assertEqual(cards[1], {"title": "출력 요약", "status": "진행 중", "tone": "ok",
                                    "rows": [{"label": "진행률", "value": "5%"}] * 30,
                                    "notes": ["프린터에서 수신"] * 8})

    def test_invalid_or_failed_view_callback_does_not_expose_internal_errors(self):
        views = Mock(side_effect=[{"section": "settings", "cards": [{"title": SECRET}]},
                                  {"section": "dashboard", "cards": SECRET}, RuntimeError(SECRET)])
        self.enable_views(views)
        for _ in range(3):
            status, _, body = self.request("/api/v1/views/dashboard")
            self.assertEqual(status, 503)
            self.assertEqual(body, b"")


if __name__ == "__main__":
    unittest.main()
