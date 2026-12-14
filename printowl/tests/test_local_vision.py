"""Offline checks for the local Vision transport and model response boundary."""

import base64
import hashlib
import json
from http import client
import unittest
from unittest.mock import MagicMock, patch

from guardian.local_vision import MODEL, analyze_frame


JPEG = b"\xff\xd8mock-frame\xff\xd9"
LOCAL_MODEL = {"details": {"format": "gguf"}, "capabilities": ["vision"]}


def reply(finding, quality, observation="출력판 위에 필라멘트가 보입니다."):
    return {"done": True, "done_reason": "stop", "message": {"content": json.dumps({
        "finding": finding, "quality": quality, "observation": observation,
    })}}


class TestLocalVision(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(client, "HTTPConnection")
        self.addCleanup(patcher.stop)
        self.http = patcher.start()
        self.responses = self.http.return_value.getresponse

    def respond(self, payload, status=200):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = status
        response.read.return_value = json.dumps(payload).encode()
        return response

    def test_only_the_checked_local_model_gets_an_in_memory_frame(self):
        self.responses.side_effect = [self.respond(LOCAL_MODEL), self.respond(reply("loose_filament", "ok"))]

        with patch("guardian.local_vision.platform", "darwin"):
            result = analyze_frame(JPEG)

        self.assertEqual(result["model"], MODEL)
        self.assertEqual(result["finding"], "loose_filament")
        self.assertEqual(result["frame_id"], hashlib.sha256(JPEG).hexdigest())
        self.assertIsNone(result["error"])
        self.http.assert_called_once_with("127.0.0.1", 11434, timeout=60)
        requests = self.http.return_value.request.call_args_list
        self.assertEqual([call.args[:2] for call in requests], [("POST", "/api/show"), ("POST", "/api/chat")])
        self.assertEqual(json.loads(requests[0].args[2]), {"model": MODEL})
        body = json.loads(requests[1].args[2])
        self.assertNotIn("tools", body)
        self.assertEqual(base64.b64decode(body["messages"][0]["images"][0]), JPEG)

    def test_reviewed_reference_is_first_and_never_replaces_current_frame(self):
        self.responses.side_effect = [self.respond(LOCAL_MODEL), self.respond(reply("loose_filament", "ok"))]
        previous = b"\xff\xd8previous\xff\xd9"
        result = analyze_frame(JPEG, reference=previous)
        body = json.loads(self.http.return_value.request.call_args_list[-1].args[2])
        self.assertEqual(list(map(base64.b64decode, body["messages"][0]["images"])), [previous, JPEG])
        self.assertEqual(result["finding"], "loose_filament")
        self.assertEqual(result["frame_id"], hashlib.sha256(JPEG).hexdigest())

    def test_windows_waits_longer_for_local_vision_and_honors_an_explicit_timeout(self):
        for options, expected in (({}, 180), ({"timeout": 75}, 75)):
            with self.subTest(options=options), patch("guardian.local_vision.platform", "win32"):
                self.http.reset_mock()
                self.responses.side_effect = [self.respond(LOCAL_MODEL), self.respond(reply("normal", "ok"))]
                self.assertEqual(analyze_frame(JPEG, **options)["finding"], "normal")
                self.http.assert_called_once_with("127.0.0.1", 11434, timeout=expected)

    def test_cloud_metadata_redirect_and_bad_frame_do_not_send_image(self):
        result = analyze_frame(b"not a JPEG")
        self.assertIsNotNone(result["error"])
        self.http.assert_not_called()
        for response in (self.respond({**LOCAL_MODEL, "remote_host": "https://example.com"}),
                         self.respond({}, status=307)):
            with self.subTest(status=response.status):
                self.http.reset_mock()
                self.responses.return_value = response
                result = analyze_frame(JPEG)
                self.assertEqual(result["finding"], "unknown")
                self.assertIsNotNone(result["error"])
                self.assertEqual(self.http.return_value.request.call_count, 1)
                self.assertEqual(self.http.return_value.request.call_args.args[1], "/api/show")

    def test_low_quality_cannot_turn_into_a_positive_or_normal_finding(self):
        for quality, expected in (("low", "unreadable"), ("unknown", "unknown")):
            with self.subTest(quality=quality):
                self.responses.side_effect = [self.respond(LOCAL_MODEL),
                                              self.respond(reply("loose_filament", quality))]
                result = analyze_frame(JPEG)
                self.assertEqual(result["finding"], expected)
                self.assertIsNone(result["error"])

    def test_incomplete_or_command_shaped_results_are_unknown(self):
        incomplete = reply("normal", "ok")
        incomplete["done_reason"] = "length"
        tool_output = reply("normal", "ok")
        tool_output["message"]["tool_calls"] = [{"function": {"name": "something"}}]
        for payload in (incomplete, tool_output, reply("forbidden", "ok")):
            with self.subTest(payload=payload):
                self.responses.side_effect = [self.respond(LOCAL_MODEL), self.respond(payload)]
                result = analyze_frame(JPEG)
                self.assertEqual(result["finding"], "unknown")
                self.assertEqual(result["observation"], "")
                self.assertIsNotNone(result["error"])


if __name__ == "__main__":
    unittest.main()
