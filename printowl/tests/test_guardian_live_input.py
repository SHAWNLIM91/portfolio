import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from guardian.server import make_server
from guardian.store import Store


class LiveInputTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.server = make_server(self.store, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.addCleanup(self.store.close)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def post_live(self, document, headers=None):
        form = urlencode({"document": json.dumps(document), "auto_pause": "on"}).encode()
        return urlopen(Request(self.base + "/live", data=form, headers=headers or {}), timeout=3)

    def test_live_input_drops_unrecognized_fields_and_cannot_select_mock_control(self):
        with self.post_live({
            "source": "mock",
            "camera": {"available": True},
            "post_command_observations": ["simulated result"],
            "observations": [{
                "local_access": "connected",
                "job": {"state": "PRINTING", "id": "job-1", "lan_access_code": "private-test-value"},
                "storage": {"mounted": True},
                "error_codes": ["0x0500C010"],
            }],
        }) as response:
            self.assertEqual(response.status, 200)
        saved = self.store.latest_live_document()["document"]
        self.assertEqual(saved["source"], "live")
        self.assertEqual(saved["observations"][0]["error_codes"], [83935248])
        self.assertNotIn("private-test-value", json.dumps(saved))
        self.assertNotIn("camera", saved)
        self.assertNotIn("post_command_observations", saved)

    def test_invalid_observations_do_not_replace_previous_live_input(self):
        with self.post_live({"observations": [{"job": {"state": "PAUSED"}}]}):
            saved = self.store.latest_live_document()
        with self.assertRaises(HTTPError) as failure:
            self.post_live({"observations": [42]})
        self.assertEqual(failure.exception.code, 400)
        failure.exception.close()
        self.assertEqual(self.store.latest_live_document(), saved)

    def test_live_write_rejects_requests_from_another_origin(self):
        with self.assertRaises(HTTPError) as failure:
            self.post_live({"observations": []}, {"Origin": "https://example.com"})
        self.assertEqual(failure.exception.code, 403)
        failure.exception.close()
        self.assertIsNone(self.store.latest_live_document())
