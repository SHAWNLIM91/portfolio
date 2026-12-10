"""Private relay HTTP boundary, using in-memory HTTP requests and synthetic data."""

import hashlib
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

from guardian.remote_read import make_remote_server


HOST = "test-mac.private-tailnet.ts.net"
OWNER = "printer-owner@example.com"
SECRET = "private-test-sentinel"
JPEG = b"\xff\xd8synthetic-frame\xff\xd9"
FRAME = hashlib.sha256(JPEG).hexdigest()
RECEIPT = "2026-12-10T03:00:00+00:00"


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

    def request(self, path, *, method="GET", owner=OWNER, host=HOST, headers=(), peer="127.0.0.1"):
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}"]
        if owner is not None:
            lines.append(f"Tailscale-User-Login: {owner}")
        lines.extend(headers)
        lines.extend(["", ""])
        sock = InMemoryConnection("\r\n".join(lines).encode("ascii"))
        self.handler(sock, (peer, 12345), None)
        head, _, body = bytes(sock.response).partition(b"\r\n\r\n")
        return int(head.split(b" ")[1]), head.lower(), body

    def enable_views(self, views):
        with patch("guardian.remote_read.ThreadingHTTPServer") as server:
            make_remote_server(owner=OWNER, hostname=HOST, snapshot=self.snapshot, frame=self.frame, port=0,
                               views=views)
        (_, self.handler), _ = server.call_args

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

    def test_page_and_api_allow_same_origin_and_native_viewer(self):
        status, head, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"content-security-policy:", head)
        self.assertIn(b"cache-control: no-store", head)
        self.assertIn(b"/api/v1/print", body)
        self.assertIn(b"/api/v1/frame.jpg?frame=", body)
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
