import base64
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from guardian import failure_cases, local_vision
from guardian.server import App
from guardian.store import Store


class FailureTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.app = App(self.store, link=SimpleNamespace(config=SimpleNamespace(serial="demo")))
        self.key = self.app._printer_key()

    def test_examples(self):
        with patch.object(failure_cases, "decode", side_effect=lambda x: x), patch.object(failure_cases, "features", return_value=None), patch.object(failure_cases, "LIMIT", 2):
            self.assertEqual(self.app.register_failure({"photo": b"a"}), {"added": True, "count": 1})
            self.assertFalse(self.app.register_failure({"photo": b"a"})["added"])
            self.assertIsNone(self.store.failure_reference("other", b"x"))
            for photo in (b"b", b"c"):
                self.app.register_failure({"photo": photo})
            self.assertEqual(self.store.failure_count(self.key), 2)
            self.assertIn(self.store.failure_reference(self.key, b"x"), [b"b", b"c"])

    def test_uses_only_current_as_evidence(self):
        image = b"\xff\xd8image\xff\xd9"
        ref = b"\xff\xd8example\xff\xd9"
        msg = local_vision._image_message(image, None, failure=ref)
        self.assertEqual([base64.b64decode(x) for x in msg["images"]], [ref, image])
        with patch.object(self.store, "failure_reference", return_value=ref), patch("guardian.server.analyze_frame", side_effect=[{"error":"bad"}, {"finding":"normal"}]) as analyze:
            self.assertEqual(self.app._analyze_automatically(image)["finding"], "normal")
            self.assertEqual(analyze.call_args_list[0].kwargs["failure"], ref)
            analyze.assert_called_with(image)

    def test_reject_bad_photos(self):
        for photo in ("not an image", "/9j/2Q==", "x"*720900, None):
            with self.assertRaises(ValueError):
                self.app.register_failure({"photo": photo})
        self.assertEqual(self.store.failure_count(self.key), 0)

    def test_library(self):
        self.assertEqual(self.app.register_failure({"page": 0}), {"count": 0, "items": []})
        with patch.object(failure_cases, "decode", side_effect=lambda x: x), patch.object(failure_cases, "features", return_value=None):
            for n in range(5):
                self.app.register_failure({"photo": bytes([n])})
        self.assertEqual(self.store.failure_page("other", 0)["count"], 0)
        for page, expected in enumerate(([4,3,2,1], [0])):
            result = self.app.register_failure({"page": page})
            self.assertEqual(result["count"], 5)
            self.assertEqual([base64.b64decode(i["photo"])[0] for i in result["items"]], expected)
        for page in (True, -1, 75, "0"):
            with self.assertRaises(ValueError):
                self.app.register_failure({"page": page})

    def test_match(self):
        rows = [{"feature":bytes([0, 3])}, {"feature":bytes([128, 90])}]
        with patch.object(failure_cases, "features", return_value=bytes([124, 91])):
            self.assertIs(failure_cases.nearest(rows, b"today"), rows[1])
