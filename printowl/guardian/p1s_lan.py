"""Read-only LAN status reader for one explicitly configured Bambu Lab P1S.

What this module does (and only this):

* opens a TCP connection to the configured private IP on port 8883,
* verifies the printer certificate against a configured CA bundle and a
  configured TLS name (often the printer serial), independent of the IP,
* sends MQTT 3.1.1 ``CONNECT`` (user ``bblp`` + LAN Access Code) and one
  ``SUBSCRIBE`` to ``device/<serial>/report`` at QoS 0,
* keeps the session alive with ``PINGREQ`` and closes with ``DISCONNECT``.

It never builds a ``PUBLISH`` packet, so it cannot send a printer command or a
status request. TLS verification cannot be disabled. The Access Code lives in
a :class:`Secret` that hides itself from ``repr``/``str`` and is only written
into the CONNECT packet. Field names follow the community protocol notes
(OpenBambuAPI); P1S compatibility is a hypothesis until AT-01 passes.
"""

from __future__ import annotations

from datetime import datetime
import ipaddress
import json
import math
from pathlib import Path
import re
import secrets
import socket
import ssl
import struct


MQTT_PORT = 8883
MQTT_USERNAME = "bblp"
DEFAULT_CA_FILE = Path("/Applications/BambuStudio.app/Contents/Resources/cert/printer.cer")
KEEPALIVE_S = 60
MAX_PACKET = 1024 * 1024
SERIAL_PATTERN = re.compile(r"^[A-Za-z0-9]{6,32}$")
TLS_NAME_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")

# MQTT control packet types (high nibble of the first byte).
CONNECT, CONNACK, PUBLISH, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 8, 9, 12, 13, 14
OUTGOING_TYPES = frozenset({CONNECT, SUBSCRIBE, PINGREQ, DISCONNECT})  # never PUBLISH

# P1 ``gcode_state`` → normalized job state (print_guardian.JOB_STATES).
GCODE_STATES = {
    "IDLE": "IDLE", "RUNNING": "PRINTING", "PAUSE": "PAUSED", "FINISH": "COMPLETED", "FAILED": "FAILED",
}
ACTIVE_RAW_STATES = {"PREPARE", "RUNNING", "PAUSE", "SLICING"}
JOB_SCOPED_FIELDS = ("mc_percent", "layer_num", "total_layer_num", "mc_remaining_time")
TRACKED_FIELDS = (
    "gcode_state", "mc_percent", "layer_num", "total_layer_num", "mc_remaining_time",
    "nozzle_temper", "nozzle_target_temper", "bed_temper", "bed_target_temper",
    "wifi_signal", "print_error", "sdcard", "job_id", "task_id", "subtask_id", "subtask_name", "spd_lvl", "spd_mag",
)
SPEED_FIELDS = frozenset({"spd_lvl", "spd_mag"})
EXTERNAL_TRAY = 254
NO_LOADED_TRAY = 255


# ---------------------------------------------------------------------------
# Errors with fixed, user-facing reasons
# ---------------------------------------------------------------------------

ERRORS = {
    "ca_missing": ("신뢰 CA 파일을 찾지 못했습니다.",
                   "Bambu Studio 설치 위치의 printer.cer를 확인하거나 --ca-file로 PEM CA 묶음을 지정하세요."),
    "ca_invalid": ("신뢰 CA 파일을 PEM 인증서로 읽지 못했습니다.",
                   "PEM 형식의 CA 묶음인지 확인하세요. TLS 검증을 끄는 방법은 제공하지 않습니다."),
    "tcp_timeout": ("프린터의 8883 포트에 제한 시간 안에 연결하지 못했습니다.",
                    "프린터 전원, Mac과 같은 네트워크인지, 프린터 IP가 바뀌지 않았는지 확인하세요."),
    "tcp_refused": ("프린터가 8883 연결을 거부했습니다.",
                    "현재 펌웨어·접속 모드에서 LAN 접근이 열려 있는지 장비 설정을 확인하세요(설정은 이 앱이 바꾸지 않습니다)."),
    "tcp_unreachable": ("프린터 주소에 도달하지 못했습니다.",
                        "프린터 IP와 Mac의 네트워크 연결을 확인하세요."),
    "tls_verify_failed": ("프린터 인증서를 신뢰 CA 또는 TLS 이름으로 검증하지 못했습니다.",
                          "--tls-name이 인증서 이름(보통 장비 일련번호)과 같은지, CA 묶음이 이 펌웨어와 호환되는지 확인하세요."),
    "tls_failed": ("TLS 협상에 실패했습니다.",
                   "펌웨어가 제3자 LAN 접근을 허용하는지 확인하세요. 호환 CA가 없으면 이 경로는 차단됨으로 기록합니다."),
    "mqtt_auth_refused": ("프린터가 bblp 계정과 LAN Access Code를 거부했습니다.",
                          "장비 화면의 현재 Access Code를 확인하세요. 재시도는 자동으로 하지 않습니다."),
    "mqtt_refused": ("프린터가 MQTT 연결을 거부했습니다.",
                     "현재 펌웨어·접속 모드에서 제3자 MQTT 접근이 허용되는지 확인하세요."),
    "subscribe_refused": ("프린터가 보고 토픽 구독을 거부했습니다.",
                          "장비 일련번호(--printer-serial)가 맞는지 확인하세요."),
    "protocol_error": ("프린터 응답을 MQTT로 해석하지 못했습니다.",
                       "포트와 장비가 맞는지 확인하세요."),
    "connection_closed": ("프린터가 연결을 닫았습니다.",
                          "잠시 후 자동으로 다시 연결합니다. 반복되면 동시 접속 수와 네트워크를 확인하세요."),
    "no_response": ("프린터가 응답하지 않습니다.",
                    "연결 유지 확인에 응답이 없습니다. 네트워크와 프린터 전원을 확인하세요."),
}
FATAL_ERRORS = frozenset({"ca_missing", "ca_invalid", "tls_verify_failed", "mqtt_auth_refused", "mqtt_refused",
                          "subscribe_refused"})


class LinkError(Exception):
    """A classified connection failure. The message never contains secrets."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code

    @property
    def fatal(self):
        return self.code in FATAL_ERRORS

    @property
    def reason(self):
        return ERRORS[self.code][0]

    @property
    def check(self):
        return ERRORS[self.code][1]


def classify_exception(exc):
    """Map socket/TLS exceptions to a fixed error code (no exception text kept)."""
    if isinstance(exc, LinkError):
        return exc.code
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "tls_verify_failed"
    if isinstance(exc, ssl.SSLError):
        return "tls_failed"
    if isinstance(exc, socket.timeout):
        return "tcp_timeout"
    if isinstance(exc, ConnectionRefusedError):
        return "tcp_refused"
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "connection_closed"
    return "tcp_unreachable"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

class Secret:
    """Holds the LAN Access Code. ``repr``/``str`` never reveal it."""

    __slots__ = ("_value",)

    def __init__(self, value):
        if not isinstance(value, str):
            raise ValueError("access code must be text")
        value = value.strip()
        if not 1 <= len(value) <= 64 or not value.isprintable() or any(ch.isspace() for ch in value):
            raise ValueError("access code must be 1-64 printable characters without spaces")
        self._value = value

    def reveal(self):
        return self._value

    def __repr__(self):
        return "Secret(***)"

    __str__ = __repr__

    def __reduce__(self):  # refuse pickling into caches or logs
        raise TypeError("Secret cannot be serialized")


def mask(value, keep=4):
    """Show only the last ``keep`` characters of an identifier."""
    if not value:
        return None
    return "•" * max(len(value) - keep, 0) + value[-keep:]


class LanConfig:
    """Validated configuration for one printer. Holds no secret."""

    def __init__(self, *, host, serial, tls_name=None, ca_file=None, device_id="p1s-local", port=MQTT_PORT):
        try:
            address = ipaddress.ip_address(str(host).strip())
        except ValueError:
            raise ValueError("printer host must be an IP address") from None
        if not address.is_private or address.is_loopback or address.is_unspecified or address.is_multicast:
            raise ValueError("printer host must be a private LAN address")
        if not isinstance(serial, str) or not SERIAL_PATTERN.match(serial):
            raise ValueError("printer serial must be 6-32 letters or digits")
        tls_name = tls_name or serial
        if not TLS_NAME_PATTERN.match(tls_name):
            raise ValueError("TLS name must be a host-name style identifier")
        if not isinstance(device_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", device_id):
            raise ValueError("device id must be 1-64 letters, digits, '.', '_' or '-'")
        if port != MQTT_PORT:
            raise ValueError("the P1 LAN report path uses port 8883")
        self.host = str(address)
        self.serial = serial
        self.tls_name = tls_name
        self.ca_file = Path(ca_file) if ca_file else DEFAULT_CA_FILE
        self.device_id = device_id
        self.port = port

    @property
    def topic(self):
        return "device/%s/report" % self.serial

    def public(self):
        """Display-safe description."""
        return {"host": self.host, "port": self.port, "serial": mask(self.serial),
                "tls_name": mask(self.tls_name), "ca_file": str(self.ca_file), "device_id": self.device_id,
                "topic": "device/%s/report" % mask(self.serial), "username": MQTT_USERNAME}


def build_tls_context(ca_file):
    """A verifying client context. Hostname check and CERT_REQUIRED are fixed."""
    path = Path(ca_file)
    if not path.is_file():
        raise LinkError("ca_missing")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    try:
        context.load_verify_locations(cafile=str(path))
    except (ssl.SSLError, OSError, ValueError):
        raise LinkError("ca_invalid") from None
    return context


def open_tls_socket(config, *, timeout=10.0):
    """TCP to the IP, TLS verified against ``config.tls_name`` (not the IP)."""
    context = build_tls_context(config.ca_file)
    raw = None
    try:
        raw = socket.create_connection((config.host, config.port), timeout=timeout)
        return context.wrap_socket(raw, server_hostname=config.tls_name)
    except Exception as exc:  # noqa: BLE001 - classified below, text discarded
        if raw is not None:
            raw.close()
        raise LinkError(classify_exception(exc)) from None


# ---------------------------------------------------------------------------
# MQTT 3.1.1 codec (outgoing: CONNECT, SUBSCRIBE, PINGREQ, DISCONNECT only)
# ---------------------------------------------------------------------------

def _string(value):
    data = value.encode("utf-8")
    if len(data) > 0xFFFF:
        raise ValueError("MQTT string too long")
    return struct.pack("!H", len(data)) + data


def encode_remaining_length(length):
    if not 0 <= length <= 268_435_455:
        raise ValueError("remaining length out of range")
    out = bytearray()
    while True:
        byte, length = length % 128, length // 128
        out.append(byte | (0x80 if length else 0))
        if not length:
            return bytes(out)


def _packet(packet_type, flags, body):
    if packet_type not in OUTGOING_TYPES:
        raise ValueError("this client only sends CONNECT, SUBSCRIBE, PINGREQ and DISCONNECT")
    return bytes([(packet_type << 4) | flags]) + encode_remaining_length(len(body)) + body


def connect_packet(client_id, username, secret, keepalive=KEEPALIVE_S):
    flags = 0x80 | 0x40 | 0x02  # username, password, clean session
    body = _string("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive)
    body += _string(client_id) + _string(username) + _string(secret.reveal())
    return _packet(CONNECT, 0, body)


def subscribe_packet(packet_id, topic):
    if any(ch in topic for ch in "+#") or not topic:
        raise ValueError("subscribe to one concrete topic")
    return _packet(SUBSCRIBE, 0x02, struct.pack("!H", packet_id) + _string(topic) + bytes([0]))


def pingreq_packet():
    return _packet(PINGREQ, 0, b"")


def disconnect_packet():
    return _packet(DISCONNECT, 0, b"")


def split_packet(buffer):
    """Return ``(type, flags, body, consumed)`` or None when more bytes are needed."""
    if len(buffer) < 2:
        return None
    multiplier, length, index = 1, 0, 1
    while True:
        if index >= len(buffer):
            return None
        byte = buffer[index]
        length += (byte & 0x7F) * multiplier
        index += 1
        if not byte & 0x80:
            break
        multiplier *= 128
        if index > 4:
            raise LinkError("protocol_error")
    if length > MAX_PACKET:
        raise LinkError("protocol_error")
    if len(buffer) < index + length:
        return None
    return buffer[0] >> 4, buffer[0] & 0x0F, bytes(buffer[index:index + length]), index + length


def parse_publish(flags, body):
    """Return ``(topic, payload, retained)`` of a QoS 0 PUBLISH."""
    if (flags >> 1) & 0x03:
        raise LinkError("protocol_error")  # we subscribed at QoS 0; anything else is unexpected
    if len(body) < 2:
        raise LinkError("protocol_error")
    (size,) = struct.unpack("!H", body[:2])
    if len(body) < 2 + size:
        raise LinkError("protocol_error")
    try:
        topic = body[2:2 + size].decode("utf-8")
    except UnicodeDecodeError:
        raise LinkError("protocol_error") from None
    return topic, body[2 + size:], bool(flags & 0x01)


class MqttSession:
    """Drive one MQTT session over an already verified TLS socket.

    ``sock`` needs ``sendall``, ``recv``, ``settimeout`` and ``close``. The
    session records the type of every packet it sends in ``sent_types`` so
    tests can prove that no PUBLISH ever leaves the client.
    """

    def __init__(self, sock, *, clock, keepalive=KEEPALIVE_S, read_timeout=1.0, should_stop=None):
        self.sock = sock
        # Checked on every read timeout during CONNACK/SUBACK waits, so shutdown does not
        # have to wait out the full negotiation deadline.
        self.should_stop = should_stop or (lambda: False)
        self.clock = clock  # monotonic seconds
        self.keepalive = keepalive
        self.read_timeout = read_timeout
        self.buffer = bytearray()
        self.sent_types = []
        self.retained_ignored = 0
        self.topic = None
        self._last_sent = clock()
        self._ping_sent_at = None

    # ---- low level ----------------------------------------------------
    def _send(self, data):
        self.sent_types.append(data[0] >> 4)
        try:
            self.sock.sendall(data)
        except Exception as exc:  # noqa: BLE001
            raise LinkError(classify_exception(exc)) from None
        self._last_sent = self.clock()

    def _fill(self):
        """Read once. Returns False on a read timeout (no data yet)."""
        try:
            chunk = self.sock.recv(65536)
        except socket.timeout:
            return False
        except Exception as exc:  # noqa: BLE001
            raise LinkError(classify_exception(exc)) from None
        if not chunk:
            raise LinkError("connection_closed")
        self.buffer.extend(chunk)
        if len(self.buffer) > MAX_PACKET + 8:
            raise LinkError("protocol_error")
        return True

    def _next_packet(self, *, wait):
        while True:
            parsed = split_packet(self.buffer)
            if parsed is not None:
                del self.buffer[:parsed[3]]
                return parsed[:3]
            if not self._fill() and not wait:
                return None

    def _expect(self, packet_type, deadline_s=15.0):
        started = self.clock()
        while True:
            packet = self._next_packet(wait=False)
            if packet is not None:
                if packet[0] != packet_type:
                    raise LinkError("protocol_error")
                return packet
            if self.should_stop():
                raise LinkError("connection_closed")
            if self.clock() - started > deadline_s:
                raise LinkError("no_response")

    # ---- session ------------------------------------------------------
    def open(self, username, secret, topic, client_id=None):
        self.sock.settimeout(self.read_timeout)
        client_id = client_id or "printowl-ro-" + secrets.token_hex(4)
        self._send(connect_packet(client_id, username, secret, self.keepalive))
        _, _, body = self._expect(CONNACK)
        if len(body) != 2:
            raise LinkError("protocol_error")
        if body[1] in (4, 5):
            raise LinkError("mqtt_auth_refused")
        if body[1] != 0:
            raise LinkError("mqtt_refused")
        self._send(subscribe_packet(1, topic))
        _, _, body = self._expect(SUBACK)
        if len(body) < 3 or body[:2] != b"\x00\x01":
            raise LinkError("protocol_error")
        if body[2] == 0x80:
            raise LinkError("subscribe_refused")
        self.topic = topic

    def poll(self):
        """Read what is available and return the report payloads (bytes) received."""
        payloads = []
        packet = self._next_packet(wait=False)
        while packet is not None:
            packet_type, flags, body = packet
            if packet_type == PUBLISH:
                topic, payload, retained = parse_publish(flags, body)
                if topic == self.topic:
                    if retained:
                        # A retained message is a broker-stored copy of an earlier report: its
                        # receive time says nothing about the printer's current state.
                        self.retained_ignored += 1
                    else:
                        payloads.append(payload)
            elif packet_type == PINGRESP:
                self._ping_sent_at = None
            else:
                raise LinkError("protocol_error")
            # Drain complete packets already buffered without blocking on the socket again.
            parsed = split_packet(self.buffer)
            if parsed is None:
                break
            del self.buffer[:parsed[3]]
            packet = parsed[:3]
        self._keepalive()
        return payloads

    def _keepalive(self):
        now = self.clock()
        if self._ping_sent_at is not None and now - self._ping_sent_at > self.keepalive:
            raise LinkError("no_response")
        if self._ping_sent_at is None and now - self._last_sent >= self.keepalive / 2:
            self._send(pingreq_packet())
            self._ping_sent_at = now

    def close(self):
        try:
            self._send(disconnect_packet())
        except LinkError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Report → normalized observation
# ---------------------------------------------------------------------------

INVALID = object()  # validator result: the report carried this field with an unusable value
ID_FIELDS = ("task_id", "subtask_id", "job_id")
RAW_STATE_PATTERN = re.compile(r"^[A-Z][A-Z_]{1,31}$")


def _finite(value):
    """A finite number from an int, float or short numeric string; otherwise None.

    Never raises: huge integers (OverflowError), NaN/inf, booleans and
    non-numeric text are all rejected instead of crashing the reader thread.
    """
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str) and len(value) <= 32:
            number = float(value.strip())
        else:
            return None
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(number) or abs(number) > 2 ** 53:
        return None
    return int(number) if number.is_integer() else round(number, 2)


def _ranged(low, high, integer=False):
    def check(value):
        number = _finite(value)
        if number is None or not low <= number <= high or (integer and not isinstance(number, int)):
            return INVALID
        return number
    return check


def _raw_state(value):
    return value if isinstance(value, str) and RAW_STATE_PATTERN.match(value) else INVALID


def _rssi(value):
    if isinstance(value, str):
        match = re.fullmatch(r"\s*(-?\d{1,3})\s*(?:dBm)?\s*", value)
        number = int(match.group(1)) if match else None
    else:
        number = _finite(value)
    return number if isinstance(number, int) and -127 <= number <= 0 else INVALID


def _flag(value):
    return value if isinstance(value, bool) else INVALID


def _text(value, limit=200):
    """Printable text; ints are accepted as text. Empty or "0" means "no value" (None)."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value) if 0 <= value < 10 ** 20 else None
    if not isinstance(value, str):
        return INVALID
    value = value.strip()
    if not value or value == "0":
        return None
    if len(value) > limit or not value.isprintable():
        return INVALID
    return value


def _ident(value):
    return _text(value, limit=64)


def _tray_id(value):
    if type(value) is int and 0 <= value <= NO_LOADED_TRAY:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
        number = int(value)
        if number <= NO_LOADED_TRAY:
            return number
    return None


def _tray_metadata(tray):
    """Only product metadata reported for this tray. Never keep RFID/UUID or calibration values."""
    material = tray.get("tray_type")
    material = material.strip() if isinstance(material, str) else ""
    profile_id = tray.get("tray_info_idx")
    color = tray.get("tray_color")
    material = material if material != "0" and re.fullmatch(r"[A-Za-z0-9 +_.-]{1,40}", material) else None
    profile_id = _ident(profile_id) if isinstance(profile_id, str) else None
    if not isinstance(profile_id, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", profile_id):
        profile_id = None
    if isinstance(color, str) and re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", color) and color[6:] != "00":
        color = color[:6].upper()
    else:
        color = None
    observed = {"material": material, "profile_id": profile_id, "color_hex": color}
    return {key: observed[key] for key, field in (
        ("material", "tray_type"), ("profile_id", "tray_info_idx"), ("color_hex", "tray_color"),
    ) if field in tray}


def _ams_presence(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{1,16}", value):
        return int(value, 16)
    return None


# Every tracked report field and the validator that accepts it. A field whose value fails
# validation is dropped from that report; it never reaches the evaluator or the display.
FIELD_VALIDATORS = {
    "gcode_state": _raw_state,
    "mc_percent": _ranged(0, 100),
    "layer_num": _ranged(0, 100_000, integer=True),
    "total_layer_num": _ranged(0, 100_000, integer=True),
    "mc_remaining_time": _ranged(0, 60 * 24 * 60),
    "nozzle_temper": _ranged(-40, 500),
    "nozzle_target_temper": _ranged(0, 500),
    "bed_temper": _ranged(-40, 200),
    "bed_target_temper": _ranged(0, 200),
    "wifi_signal": _rssi,
    "print_error": _ranged(0, 0xFFFFFFFF, integer=True),
    "sdcard": _flag,
    "task_id": _ident,
    "subtask_id": _ident,
    "job_id": _ident,
    "subtask_name": _text,
    "spd_lvl": _ranged(1, 4, integer=True),
    "spd_mag": _ranged(1, 300, integer=True),
}
assert set(FIELD_VALIDATORS) == set(TRACKED_FIELDS)


class ReportState:
    """Merge partial ``print`` reports of one continuous MQTT session.

    P1 printers send changed fields only, so a field keeps its last reported
    value while the session is unbroken. A new session (``reset``) forgets
    everything: values from before a disconnect are never re-labelled as new.
    When the job identity changes, job-scoped fields from the previous job are
    dropped unless the same report carries them.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.fields = {}
        self.updated_at = {}
        self.job_id = None
        self.run_started_at = None
        self.last_raw_state = None
        self.rejected_fields = 0
        self.filament_trays = {}
        self.active_tray = None
        self.active_tray_at = None
        self.print_settings_since = None

    def _update_tray(self, index, tray):
        change = _tray_metadata(tray)
        previous = self.filament_trays.get(index, {})
        if any(key in change and (change[key] is None or change[key] != previous.get(key))
               for key in ("material", "profile_id")):
            previous = {}  # Do not carry the previous spool's colour across a change of identity.
        self.filament_trays[index] = {**previous, **change}

    def _update_filament(self, report, stamp):
        ams = report.get("ams")
        if isinstance(ams, dict):
            if "tray_now" in ams:
                self.active_tray = _tray_id(ams["tray_now"])
                self.active_tray_at = stamp
            units = ams.get("ams")
            if isinstance(units, list):
                for unit in units:
                    unit_id = _tray_id(unit.get("id")) if isinstance(unit, dict) else None
                    if unit_id is None or unit_id > 3 or not isinstance(unit.get("tray"), list):
                        continue
                    if not unit["tray"]:
                        for slot in range(4):
                            self.filament_trays.pop(4 * unit_id + slot, None)
                    for tray in unit["tray"]:
                        slot = _tray_id(tray.get("id")) if isinstance(tray, dict) else None
                        if slot is not None and slot <= 3:
                            self._update_tray(4 * unit_id + slot, tray)
            trays_present = _ams_presence(ams.get("tray_exist_bits"))
            units_present = _ams_presence(ams.get("ams_exist_bits"))
            for index in range(16):
                if (units == [] or (trays_present is not None and not trays_present & (1 << index))
                        or (units_present is not None and not units_present & (1 << (index // 4)))):
                    self.filament_trays.pop(index, None)
        if "vt_tray" in report:
            tray = report["vt_tray"]
            if isinstance(tray, list):
                tray = next((item for item in tray if isinstance(item, dict) and _tray_id(item.get("id")) == EXTERNAL_TRAY), None)
            if isinstance(tray, dict) and ("id" not in tray or _tray_id(tray["id"]) == EXTERNAL_TRAY):
                self._update_tray(EXTERNAL_TRAY, tray)
            else:
                self.filament_trays.pop(EXTERNAL_TRAY, None)

    def _filament(self):
        tray = self.active_tray
        if tray is None:
            return None
        if 0 <= tray < 16:
            source, unit, slot = "ams", tray // 4 + 1, tray % 4 + 1
        elif tray == EXTERNAL_TRAY:
            source, unit, slot = "external", None, None
        elif tray == NO_LOADED_TRAY:
            source, unit, slot = "none", None, None
        else:
            return None  # Do not infer a tray from another AMS generation's encoding.
        return {"source": source, "ams_unit": unit, "ams_slot": slot,
                "material": None, "color_hex": None, "profile_id": None,
                **self.filament_trays.get(tray, {}), "received_at": self.active_tray_at}

    def apply(self, report, received_at):
        """Merge one decoded report.

        Returns True if a recognized device status field produced a new observation.
        Tray or speed reports alone update display data without advancing the job heartbeat.
        """
        block = report.get("print") if isinstance(report, dict) else None
        if not isinstance(block, dict):
            return False
        is_status_report = block.get("command") in (None, "push_status")
        incoming = {}
        for key, validator in FIELD_VALIDATORS.items():
            if key in block and (is_status_report or key not in SPEED_FIELDS):
                value = validator(block[key])
                if value is INVALID:
                    self.rejected_fields += 1
                else:
                    incoming[key] = value
        stamp = received_at.isoformat()
        if not incoming.keys() - SPEED_FIELDS:
            if is_status_report:
                self._update_filament(block, stamp)
            for key, value in incoming.items():
                self.fields[key] = value
                self.updated_at[key] = stamp
            return False

        # Job boundary: a device job identifier that was known changes (or is cleared).
        boundary = any(key in incoming and self.fields.get(key) is not None and incoming[key] != self.fields[key]
                       for key in ID_FIELDS)
        merged = {**self.fields, **incoming}
        raw_state = merged.get("gcode_state")
        name = merged.get("subtask_name")
        previous_name = self.fields.get("subtask_name")
        # Without device ids, a new local run starts when an active state follows a known
        # idle/finished state, or when the file name changes. An unknown state does not split a run.
        new_run = raw_state in ACTIVE_RAW_STATES and (
            (self.last_raw_state is not None and self.last_raw_state not in ACTIVE_RAW_STATES)
            or (previous_name is not None and name != previous_name)
        )
        inferred_boundary = new_run and not any(incoming.get(key) for key in ID_FIELDS)
        if inferred_boundary:
            for key in ID_FIELDS:
                merged.pop(key, None)
                self.fields.pop(key, None)
                self.updated_at.pop(key, None)
        native = self._native_id(merged)
        if native:
            # Keep the key stable when ids are only being filled in for the same job.
            job_id = native if (boundary or self.job_id is None or self.job_id.startswith("lan-run:")) else self.job_id
        elif name:
            if boundary or new_run or self.run_started_at is None:
                self.run_started_at = stamp
            job_id = "lan-run:%s@%s" % (name[:80], self.run_started_at)
        else:
            job_id = None
        if boundary or inferred_boundary or (new_run and job_id != self.job_id):
            # Never carry progress of the previous job into the new one.
            for key in JOB_SCOPED_FIELDS:
                if key not in incoming:
                    self.fields.pop(key, None)
                    self.updated_at.pop(key, None)
        if boundary or new_run or self.print_settings_since is None:
            self.print_settings_since = stamp
            self.active_tray = None
            self.active_tray_at = None
            for key in SPEED_FIELDS - incoming.keys():
                self.fields.pop(key, None)
                self.updated_at.pop(key, None)
        if is_status_report:
            self._update_filament(block, stamp)
        for key, value in incoming.items():
            self.fields[key] = value
            self.updated_at[key] = stamp
        self.job_id = job_id
        self.last_raw_state = raw_state
        return True

    @staticmethod
    def _native_id(fields):
        parts = ["%s:%s" % (key.split("_")[0], fields[key]) for key in ID_FIELDS if fields.get(key)]
        return "/".join(parts) or None

    def observation(self, received_at):
        """A normalized observation (``guardian.live_input`` format) from validated fields."""
        f = self.fields
        job = {}
        if self.job_id:
            job["id"] = self.job_id
        if "gcode_state" in f:
            job["state"] = GCODE_STATES.get(f["gcode_state"], "unknown")
        for target, source in (("progress_pct", "mc_percent"), ("layer", "layer_num"),
                               ("total_layers", "total_layer_num"), ("nozzle_c", "nozzle_temper"),
                               ("nozzle_target_c", "nozzle_target_temper"), ("bed_c", "bed_temper"),
                               ("bed_target_c", "bed_target_temper")):
            if source in f:
                job[target] = f[source]
        row = {"received_at": received_at.isoformat(), "local_access": "connected", "job": job}
        if "wifi_signal" in f:
            row["wifi_rssi_dbm"] = f["wifi_signal"]
        if "sdcard" in f:
            row["storage"] = {"mounted": f["sdcard"]}
        if "print_error" in f:
            row["error_codes"] = [] if f["print_error"] == 0 else [f["print_error"]]
        return row

    def display(self):
        """Validated values plus their receive time, for the companion panel."""
        def entry(key):
            return {"value": self.fields[key], "updated_at": self.updated_at.get(key)} if key in self.fields else None
        return {
            "raw_state": entry("gcode_state"), "progress_pct": entry("mc_percent"), "layer": entry("layer_num"),
            "total_layers": entry("total_layer_num"), "remaining_min": entry("mc_remaining_time"),
            "nozzle_c": entry("nozzle_temper"), "nozzle_target_c": entry("nozzle_target_temper"),
            "bed_c": entry("bed_temper"), "bed_target_c": entry("bed_target_temper"),
            "speed_mode": entry("spd_lvl"), "speed_pct": entry("spd_mag"),
            "print_settings_since": self.print_settings_since, "filament": self._filament(),
            "wifi_rssi_dbm": entry("wifi_signal"), "sdcard": entry("sdcard"), "print_error": entry("print_error"),
            "file": entry("subtask_name"),
            "job_id": self.job_id,
            "job_id_source": ("장비 작업 식별값" if self.job_id and not self.job_id.startswith("lan-run:")
                              else "파일명+로컬 첫 관측 시각(장비 식별값 없음)" if self.job_id else None),
            "rejected_fields": self.rejected_fields,
        }


def decode_report(payload):
    """Decode a report payload into a dict, or None if it is not a JSON object."""
    if len(payload) > MAX_PACKET:
        return None
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def iso(moment):
    return moment.isoformat() if isinstance(moment, datetime) else None
