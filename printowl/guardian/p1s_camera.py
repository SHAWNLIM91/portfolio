"""Read-only P1S camera on a separate, authenticated TLS connection.

The P1 stream format follows the community OpenBambuAPI video notes. A frame
header has no capture time or sequence number. Timestamps here are local
receipt times. Bytes are kept in memory only.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import socket
import struct
import threading
import time

from guardian.p1s_lan import LinkError, MQTT_USERNAME, build_tls_context, classify_exception


CAMERA_PORT = 6000
SOURCE = "p1s-camera-lan"
MAX_JPEG_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 8_294_400
HEADER = struct.Struct("<4I")
AUTH = struct.Struct("<4I32s32s")
CONNECT_TIMEOUT = 6.0
FRAME_TIMEOUT = 12.0

STATES = {
    "stopped": "카메라 중지됨",
    "connecting": "카메라 연결 중",
    "awaiting_frame": "새 카메라 프레임 대기",
    "receiving": "카메라 수신 중",
    "stale": "카메라 프레임 갱신 지연",
    "retry_wait": "카메라 연결 끊김 · 재시도 대기",
    "blocked": "카메라 연결 차단",
}
ERRORS = {
    "ca_missing": "카메라 연결에 사용할 신뢰 CA 파일이 없습니다.",
    "ca_invalid": "카메라 연결의 신뢰 CA 파일을 읽을 수 없습니다.",
    "tcp_timeout": "카메라 포트(6000)가 제한 시간 내 응답하지 않았습니다.",
    "tcp_refused": "현재 장비에서 카메라 포트(6000) 연결을 거부했습니다.",
    "tcp_unreachable": "카메라 포트(6000)에 도달하지 못했습니다.",
    "tls_verify_failed": "카메라의 TLS 인증서 또는 인증서 이름 검증에 실패했습니다.",
    "tls_failed": "카메라의 TLS 연결을 수립하지 못했습니다.",
    "connection_closed": "카메라가 연결을 닫았습니다.",
    "frame_timeout": "제한 시간 안에 카메라 프레임을 수신하지 못했습니다.",
    "bad_frame": "카메라 응답이 지원되는 JPEG 형식과 다릅니다.",
    "code_format": "카메라 인증에 사용할 LAN Access Code 형식이 올바르지 않습니다.",
}
BLOCKED = frozenset({"ca_missing", "ca_invalid", "tls_verify_failed", "bad_frame", "code_format"})


class CameraError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CameraFrame:
    jpeg: bytes = field(repr=False)
    frame_id: str
    received_at: str
    width: int
    height: int


def open_camera_socket(config, *, timeout=CONNECT_TIMEOUT):
    """Connect only to the configured printer's camera and verify its TLS name."""
    context = build_tls_context(config.ca_file)
    raw = socket.create_connection((config.host, CAMERA_PORT), timeout=timeout)
    try:
        return context.wrap_socket(raw, server_hostname=config.tls_name)
    except (OSError, ValueError):
        raw.close()
        raise


def authenticate_camera(sock, access_code):
    """Send the fixed camera authentication request once for this session."""
    try:
        code = access_code.reveal().encode("ascii")
    except UnicodeEncodeError:
        raise CameraError("code_format") from None
    if not 1 <= len(code) <= 32:
        raise CameraError("code_format")
    sock.sendall(AUTH.pack(0x40, 0x3000, 0, 0, MQTT_USERNAME.encode("ascii"), code))


def _recv_exact(sock, size, deadline, monotonic):
    data = bytearray()
    while len(data) < size:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise CameraError("frame_timeout")
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(min(size - len(data), 64 * 1024))
        except socket.timeout:
            raise CameraError("frame_timeout") from None
        if not chunk:
            raise CameraError("connection_closed")
        data.extend(chunk)
    return bytes(data)


def _jpeg_dimensions(data):
    """Check JPEG markers and dimensions without running an image decoder."""
    if not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
        raise CameraError("bad_frame")
    offset = 2
    dimensions = None
    limit = len(data) - 2  # end marker is outside every metadata segment
    while offset + 3 < limit and data[offset] == 0xFF:
        offset += 1
        while offset < limit and data[offset] == 0xFF:
            offset += 1  # marker fill bytes
        if offset + 3 >= limit:
            break
        marker = data[offset]
        length = int.from_bytes(data[offset + 1:offset + 3], "big")
        end = offset + 1 + length
        if length < 2 or end > limit:
            break
        if marker in (0xC0, 0xC1, 0xC2) and length >= 11:
            height, width = struct.unpack_from(">HH", data, offset + 4)
            components = data[offset + 8]
            if (not 1 <= components <= 4 or length != 8 + 3 * components
                    or not 1 <= min(width, height) or max(width, height) > 4096
                    or width * height > MAX_PIXELS):
                break
            dimensions = (width, height)
        if marker == 0xDA:
            components = data[offset + 3] if length > 2 else 0
            if dimensions is not None and 1 <= components <= 4 and length == 6 + 2 * components and end < limit:
                return dimensions
            break
        offset = end
    raise CameraError("bad_frame")


def read_camera_frame(sock, *, timeout=FRAME_TIMEOUT, now=None, monotonic=time.monotonic):
    """Read a bounded JPEG even when TLS splits the header or image across reads."""
    deadline = monotonic() + timeout
    size, _, _, _ = HEADER.unpack(_recv_exact(sock, HEADER.size, deadline, monotonic))
    if not 4 <= size <= MAX_JPEG_BYTES:
        raise CameraError("bad_frame")
    jpeg = _recv_exact(sock, size, deadline, monotonic)
    received_at = (now() if now else datetime.now(timezone.utc)).isoformat()
    width, height = _jpeg_dimensions(jpeg)
    return CameraFrame(jpeg, hashlib.sha256(jpeg).hexdigest(), received_at, width, height)


class CameraLink:
    """Maintain one independent camera reader and the latest distinct JPEG."""

    def __init__(self, config, access_code, *, connector=open_camera_socket, max_age=12.0,
                 now=None, monotonic=time.monotonic):
        self.config = config
        self._access_code = access_code
        self._connector = connector
        self._now = now
        self._monotonic = monotonic
        self._max_age = max_age
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._active = None
        self._state = "stopped"
        self._error = None
        self._frame = None
        self._received_mono = None
        self._recent = deque(maxlen=128)
        self._unique_frames = 0
        self._duplicate_frames = 0
        self._buffered_frames = 0

    def start(self):
        with self._lock:
            if self._thread is None and not self._stop.is_set():
                self._thread = threading.Thread(target=self._run, daemon=True, name="p1s-camera")
                self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            active = self._active
            self._state = "stopped"
        if active is not None:
            try:
                active.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            active.close()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _fresh(self):
        return (self._state == "receiving" and self._received_mono is not None
                and self._monotonic() - self._received_mono <= self._max_age)

    def latest_frame(self, *, fresh_only=True):
        with self._lock:
            return None if fresh_only and not self._fresh() else self._frame

    def snapshot(self):
        with self._lock:
            frame, fresh = self._frame, self._fresh()
            state = "stale" if self._state == "receiving" and not fresh else self._state
            return {
                "state": state, "status_label": STATES[state], "source": SOURCE,
                "received_at": frame.received_at if frame else None,
                "frame_id": frame.frame_id if frame else None,
                "width": frame.width if frame else None, "height": frame.height if frame else None,
                "fresh": fresh, "unique_frames": self._unique_frames,
                "duplicate_frames": self._duplicate_frames, "buffered_frames": self._buffered_frames,
                "error": {"code": self._error, "reason": ERRORS[self._error]} if self._error else None,
            }

    def _transition(self, state, error=None):
        with self._lock:
            if not self._stop.is_set():
                self._state, self._error = state, error

    def _keep_frame(self, frame):
        with self._lock:
            if self._stop.is_set():
                return
            if frame.frame_id in self._recent:
                self._duplicate_frames += 1
                return
            self._recent.append(frame.frame_id)
            self._frame = frame
            self._received_mono = self._monotonic()
            self._unique_frames += 1
            self._state, self._error = "receiving", None

    def _run(self):
        delay = 1.0
        while not self._stop.is_set():
            self._transition("connecting")
            sock = None
            started_receiving = False
            try:
                sock = self._connector(self.config, timeout=CONNECT_TIMEOUT)
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._active = sock
                authenticate_camera(sock, self._access_code)
                self._transition("awaiting_frame")
                # The first JPEG can be cached before this session. Even a new
                # hash for that JPEG cannot establish that the scene is current.
                buffered = read_camera_frame(sock, now=self._now, monotonic=self._monotonic)
                with self._lock:
                    self._recent.append(buffered.frame_id)
                    self._buffered_frames += 1
                while not self._stop.is_set():
                    frame = read_camera_frame(sock, now=self._now, monotonic=self._monotonic)
                    self._keep_frame(frame)
                    started_receiving = True
            except (CameraError, LinkError, OSError) as exc:
                code = exc.code if isinstance(exc, CameraError) else classify_exception(exc)
                if code in BLOCKED:
                    self._transition("blocked", code)
                    return
                self._transition("retry_wait", code)
            finally:
                with self._lock:
                    self._active = None
                if sock is not None:
                    sock.close()
            if started_receiving:
                delay = 1.0
            self._stop.wait(delay)
            delay = min(delay * 2, 30.0)
