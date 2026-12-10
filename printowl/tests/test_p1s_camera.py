"""Offline P1S camera protocol tests using an in-memory TLS peer."""

from datetime import datetime, timezone
import hashlib
import json
import socket
import ssl
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from guardian import p1s_camera as camera
from guardian.p1s_lan import LanConfig, Secret


AT = datetime(2026, 12, 9, 6, tzinfo=timezone.utc)
SENTINEL = "dummy-code"


def structural_jpeg(content):
    # Synthetic headers for structural checks only. There is no decoder here.
    sof = b"\xff\xc0\x00\x0b\x08" + struct.pack(">HH", 720, 1280) + b"\x01\x01\x11\x00"
    scan = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + sof + scan + content + b"\xff\xd9"


def packet(data):
    return camera.HEADER.pack(len(data), 0, 1, 0) + data


class ScriptedSocket:
    def __init__(self, incoming, *, block_on_eof=False):
        self.incoming = incoming
        self.offset = 0
        self.requests = []
        self.waiting = threading.Event()
        self.closed = threading.Event()
        self.block_on_eof = block_on_eof

    def settimeout(self, timeout):
        self.timeout = timeout

    def recv(self, size):
        if self.offset == len(self.incoming) and self.block_on_eof:
            self.waiting.set()
            self.closed.wait(2)
            return b""
        part = self.incoming[self.offset:self.offset + min(size, 7)]
        self.offset += len(part)
        return part

    def sendall(self, payload):
        self.requests.append(payload)

    def shutdown(self, how):
        self.closed.set()

    def close(self):
        self.closed.set()


class CameraCodecTests(unittest.TestCase):
    def test_fixed_authentication_packet_and_code_bound(self):
        sock = ScriptedSocket(b"")
        camera.authenticate_camera(sock, Secret(SENTINEL))
        self.assertEqual(len(sock.requests), 1)
        self.assertEqual(len(sock.requests[0]), 80)
        request = camera.AUTH.unpack(sock.requests[0])
        self.assertEqual(request[:4], (0x40, 0x3000, 0, 0))
        self.assertEqual(request[4], b"bblp".ljust(32, b"\0"))
        self.assertEqual(request[5], SENTINEL.encode().ljust(32, b"\0"))
        for code in (Secret("x" * 33), Secret("한글")):
            with self.assertRaisesRegex(camera.CameraError, "code_format"):
                camera.authenticate_camera(sock, code)
        self.assertEqual(len(sock.requests), 1)

    def test_split_reads_and_local_received_at(self):
        image = structural_jpeg(b"synthetic")
        sock = ScriptedSocket(packet(image))
        frame = camera.read_camera_frame(sock, now=lambda: AT)
        self.assertEqual(frame.jpeg, image)
        self.assertEqual((frame.width, frame.height), (1280, 720))
        self.assertEqual(frame.frame_id, hashlib.sha256(image).hexdigest())
        self.assertEqual(frame.received_at, AT.isoformat())
        self.assertNotIn("synthetic", repr(frame))

    def test_rejects_bad_frames_before_passing_them_to_browser(self):
        oversized = ScriptedSocket(camera.HEADER.pack(camera.MAX_JPEG_BYTES + 1, 0, 1, 0))
        with self.assertRaisesRegex(camera.CameraError, "bad_frame"):
            camera.read_camera_frame(oversized)
        self.assertEqual(oversized.offset, camera.HEADER.size)

        fake_jpeg = ScriptedSocket(packet(b"\xff\xd8no JPEG segments\xff\xd9"))
        with self.assertRaisesRegex(camera.CameraError, "bad_frame"):
            camera.read_camera_frame(fake_jpeg)

        clock = iter((0, 0, 0, 0, 2.0))
        truncated = ScriptedSocket(packet(structural_jpeg(b"late")))
        with self.assertRaisesRegex(camera.CameraError, "frame_timeout"):
            camera.read_camera_frame(truncated, timeout=1.0, monotonic=lambda: next(clock))
        self.assertEqual(truncated.offset, camera.HEADER.size)

    def test_camera_connector_reuses_trust_and_hostname(self):
        config = LanConfig(host="192.168.10.2", serial="CAMERA01", tls_name="camera.example")
        raw = Mock()
        context = Mock()
        with patch.object(camera.socket, "create_connection", return_value=raw) as connect:
            with patch.object(camera, "build_tls_context", return_value=context) as trust:
                self.assertIs(camera.open_camera_socket(config), context.wrap_socket.return_value)
        trust.assert_called_once_with(config.ca_file)
        connect.assert_called_once_with((config.host, 6000), timeout=camera.CONNECT_TIMEOUT)
        context.wrap_socket.assert_called_once_with(raw, server_hostname="camera.example")


class CameraLinkTests(unittest.TestCase):
    def test_buffered_and_duplicate_frames_never_refresh_observations(self):
        buffered = structural_jpeg(b"cached scene")
        live = structural_jpeg(b"new scene")
        frames = packet(buffered) + packet(buffered) + packet(live) + packet(live)
        sock = ScriptedSocket(frames, block_on_eof=True)
        tick = [0]
        link = camera.CameraLink(None, Secret(SENTINEL), connector=lambda *a, **kw: sock,
                                 max_age=12, monotonic=lambda: tick[0], now=lambda: AT)
        self.addCleanup(link.stop)
        link.start()
        self.assertTrue(sock.waiting.wait(2))
        snapshot = link.snapshot()
        self.assertEqual(snapshot["state"], "receiving")
        self.assertEqual(snapshot["unique_frames"], 1)
        self.assertEqual(snapshot["duplicate_frames"], 2)
        self.assertEqual(snapshot["buffered_frames"], 1)
        self.assertEqual(link.latest_frame().jpeg, live)
        self.assertNotIn(SENTINEL, json.dumps(snapshot))
        self.assertNotIn("new scene", json.dumps(snapshot))

        tick[0] = 13
        self.assertEqual(link.snapshot()["state"], "stale")
        self.assertIsNone(link.latest_frame())
        self.assertEqual(link.latest_frame(fresh_only=False).received_at, AT.isoformat())
        link.stop()
        self.assertEqual(len(sock.requests), 1)
        self.assertTrue(sock.closed.is_set())
        self.assertEqual(link.snapshot()["state"], "stopped")

    def test_tls_certificate_failure_blocks_and_redacts_exception(self):
        connector = Mock(side_effect=ssl.SSLCertVerificationError(SENTINEL))
        link = camera.CameraLink(None, Secret(SENTINEL), connector=connector)
        self.addCleanup(link.stop)
        link.start()
        link._thread.join(1)
        self.assertFalse(link._thread.is_alive())
        connector.assert_called_once()
        snapshot = link.snapshot()
        self.assertEqual(snapshot["state"], "blocked")
        self.assertEqual(snapshot["error"]["code"], "tls_verify_failed")
        self.assertNotIn(SENTINEL, json.dumps(snapshot))

    def test_socket_timeout_is_a_frame_timeout_after_connecting(self):
        sock = Mock()
        sock.recv.side_effect = socket.timeout(SENTINEL)
        with self.assertRaisesRegex(camera.CameraError, "frame_timeout"):
            camera.read_camera_frame(sock)


if __name__ == "__main__":
    unittest.main()
