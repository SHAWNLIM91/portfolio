"""Owner-only print monitoring and records over HTTPS Tailscale Serve."""

from __future__ import annotations

import base64
from datetime import date
import hashlib
import json
import math
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from guardian import __version__
from guardian.job_months import valid_month
from guardian.mobile_live import FRAME_ID, MEASUREMENTS
from guardian.p1s_camera import MAX_JPEG_BYTES
from guardian.native_push import RegistrationLimitError, TestRateLimitError
from guardian.store import SPOOL_FIELDS, SpoolRequestConflict


DEFAULT_PORT = 8770
_APNS_STATUS_PATH = "/api/v1/apns/status"
_APNS_REGISTER_PATH = "/api/v1/apns/register"
_APNS_UNREGISTER_PATH = "/api/v1/apns/unregister"
_APNS_TEST_PATH = "/api/v1/apns/test"
_APNS_WRITES = {_APNS_REGISTER_PATH, _APNS_UNREGISTER_PATH, _APNS_TEST_PATH}
_REMOTE_CAPABILITIES = ("job_months", "spool_registration", "part_maintenance", "active_filament",
                        "vision_review", "native_push")
_DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME = re.compile(rf"{_DNS_LABEL}\.{_DNS_LABEL}\.ts\.net(?::8443)?")
_FRAME_QUERY = re.compile(r"/api/v1/frame\.jpg\?frame=([0-9a-f]{64})")
_VIEW_PATH = re.compile(r"/api/v1/views/(dashboard|preflight|jobs|materials|maintenance)")
_JOB_QUERY = re.compile(r"/api/v1/views/jobs(?:\?month=(undated|[0-9]{4}-(?:0[1-9]|1[0-2]))(?:&page=([1-9][0-9]{0,4}))?|\?page=([1-9][0-9]{0,4}))")
_VIEW_TONES = ("ok", "warn", "bad", "neutral")
_VIEW_CARD_LIMIT = 30
_VIEW_ROW_LIMIT = 30
_VIEW_NOTE_LIMIT = 8
_VIEW_LABEL_LENGTH = 120
_PRINT_TEXT = ("source", "scenario", "job_name", "job_state", "status_received_at", "connection_state")
_CAMERA_TEXT = ("state", "status_label", "received_at")
_VISION_ALERT_TEXT = ("id", "title", "detail", "received_at")
_SPOOL_PATH = "/api/v1/spools"
_VISION_NORMAL_PATH = "/api/v1/vision/normal"
_WRITE_LIMIT = 16 * 1024
_JSON_CONTENT = re.compile(r"application/json(?:\s*;\s*charset=utf-8)?", re.IGNORECASE)
_SPOOL_REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_VISION_INCIDENT_ID = re.compile(r"vision-loose-[0-9a-f]{24}")


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _text(value, limit=600):
    return value if isinstance(value, str) and len(value) <= limit and value.isprintable() else None


def _number(value):
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _spool_request(data):
    if set(data) != {"request_id", "fields"}:
        raise ValueError("invalid registration request")
    request_id, fields = data["request_id"], data["fields"]
    if (not isinstance(request_id, str) or not _SPOOL_REQUEST_ID.fullmatch(request_id)
            or not isinstance(fields, dict) or fields.keys() - set(SPOOL_FIELDS)):
        raise ValueError("invalid registration request")
    values = {}
    for key, raw in fields.items():
        if raw is None:
            continue
        if key == "remaining_g":
            if type(raw) not in (int, float):
                raise ValueError("invalid spool weight")
            amount = float(raw)
            if not math.isfinite(amount) or amount < 0:
                raise ValueError("invalid spool weight")
            values[key] = amount or 0.0
            continue
        if not isinstance(raw, str):
            raise ValueError("invalid spool field")
        value = raw.strip()
        if not value:
            continue
        if _text(value, 600 if key == "note" else _VIEW_LABEL_LENGTH) is None:
            raise ValueError("invalid spool field")
        if key in {"opened_on", "last_dried_on"} and date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid spool date")
        values[key] = value
    if "remaining_g" not in values:
        values.pop("remaining_source", None)
    if not values:
        raise ValueError("no spool fields supplied")
    return request_id, values


def _texts(source, fields):
    return {key: _text(source.get(key)) for key in fields}


def _project_filament(filament):
    data = _mapping(filament)
    source = data.get("source")
    if source not in ("ams", "external", "none"):
        return None
    color = data.get("color_hex")
    return {"source": source, **_texts(data, ("material", "profile_id", "received_at")),
            "ams_unit": _number(data.get("ams_unit")), "ams_slot": _number(data.get("ams_slot")),
            "color_hex": color if isinstance(color, str) and re.fullmatch(r"[0-9a-fA-F]{6}", color) else None}


def _project_snapshot(envelope):
    """Keep device identity, credentials, and internal state off the remote API."""
    if not isinstance(envelope, dict) or not isinstance(envelope.get("print"), dict):
        raise ValueError("print status unavailable")
    current = envelope["print"]
    view = _texts(current, _PRINT_TEXT)
    view["status_fresh"] = current.get("status_fresh") is True
    view.update({key: _number(current.get(key)) for key in (*MEASUREMENTS, "remaining_min")})
    camera = _mapping(current.get("camera"))
    frame_id = _text(camera.get("frame_id"))
    camera_fresh = camera.get("fresh") is True and frame_id is not None and FRAME_ID.fullmatch(frame_id) is not None
    view["camera"] = dict(_texts(camera, _CAMERA_TEXT), fresh=camera_fresh, frame_id=frame_id if camera_fresh else None)
    if "filament" in current:
        view["filament"] = _project_filament(current.get("filament"))
    settings = _mapping(current.get("print_settings"))
    if "print_settings" in current:
        view["print_settings"] = ({"source": "p1s-report", **{key: _number(settings.get(key)) for key in
                                   ("nozzle_target_c", "bed_target_c", "speed_pct", "speed_mode")}}
                                  if settings.get("source") == "p1s-report" else None)

    vision = _mapping(envelope.get("vision"))
    alert = _mapping(vision.get("alert"))
    alert_view = _texts(alert, _VISION_ALERT_TEXT) if alert else None
    if alert_view and isinstance(alert.get("reviewed_normal"), bool):
        reminder = alert.get("reminder_number")
        alert_view.update(reviewed_normal=alert["reviewed_normal"],
                          reminder_number=reminder if type(reminder) is int and 1 <= reminder <= 6 else None,
                          pause_ready=alert.get("pause_ready") is True)
    return {
        "version": 1,
        "print": view,
        "vision": {
            "state": _text(vision.get("state")),
            "alert": alert_view,
            "observation": _text(vision.get("observation")),
            "received_at": _text(vision.get("received_at")),
        },
    }


def _project_view_card(card):
    if not isinstance(card, dict):
        return None
    title = _text(card.get("title"), _VIEW_LABEL_LENGTH)
    if not title:
        return None

    rows = []
    source_rows = card.get("rows")
    if isinstance(source_rows, list):
        for source_row in source_rows[:_VIEW_ROW_LIMIT]:
            row = _mapping(source_row)
            label = _text(row.get("label"), _VIEW_LABEL_LENGTH)
            value = _text(row.get("value"))
            if label and value:
                rows.append({"label": label, "value": value})
    source_notes = card.get("notes")
    notes = []
    if isinstance(source_notes, list):
        notes = [note for note in source_notes[:_VIEW_NOTE_LIMIT] if _text(note)]

    result = {"title": title, "rows": rows, "notes": notes}
    status = _text(card.get("status"), _VIEW_LABEL_LENGTH)
    if status:
        result["status"] = status
    tone = card.get("tone")
    if tone in _VIEW_TONES:
        result["tone"] = tone
    return result


def _project_view(envelope, section):
    data = _mapping(envelope)
    source_cards = data.get("cards")
    if data.get("section") != section or not isinstance(source_cards, list):
        raise ValueError("monitoring section unavailable")
    cards = []
    for source_card in source_cards[:_VIEW_CARD_LIMIT]:
        card = _project_view_card(source_card)
        if card is not None:
            cards.append(card)
    result = {"version": 1, "section": section, "cards": cards}
    if section == "jobs" and isinstance(data.get("months"), list):
        result["months"] = [entry["token"] for entry in data["months"][:600]
                            if isinstance(entry, dict) and valid_month(entry.get("token"))]
        result["selected_month"] = data["month"] if valid_month(data.get("month")) else None
        result["page"] = _number(data.get("page"))
        result["page_count"] = _number(data.get("page_count"))
    return result


def make_remote_server(*, owner, hostname, snapshot, frame, port=DEFAULT_PORT, views=None, register_spool=None,
                       mark_vision_normal=None, native_push=None):
    """Bind to localhost. Serve authenticates the viewer and replaces identity headers."""
    if (not isinstance(owner, str) or not 1 <= len(owner) <= 254
            or not owner.isascii() or not owner.isprintable() or " " in owner or "," in owner):
        raise ValueError("a single Tailscale login is required")
    if not isinstance(hostname, str) or _HOSTNAME.fullmatch(hostname) is None:
        raise ValueError("the Tailscale Serve DNS name or its :8443 authority is required")
    origin = f"https://{hostname}"
    write_paths = {path for path, callback in ((_SPOOL_PATH, register_spool),
                                                (_VISION_NORMAL_PATH, mark_vision_normal)) if callback is not None}
    if native_push is not None:
        write_paths |= _APNS_WRITES

    class RemoteHandler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *_args):
            # Request paths, viewer identities, and frame references remain private.
            pass

        def _allowed(self):
            return (
                self.client_address[0] == "127.0.0.1"
                and self.headers.get_all("Host") == [hostname]
                and self.headers.get_all("Tailscale-User-Login") == [owner]
                and self.headers.get_all("Origin") in (None, [origin])
                and self.headers.get_all("Sec-Fetch-Site") in (None, ["same-origin"], ["none"])
            )

        def _reply(self, status, body=b"", content_type="text/plain; charset=utf-8"):
            self.send_response_only(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", _CSP)
            if status == 405:
                self.send_header("Allow", "POST" if self.requestline.split()[1] in write_paths else "GET")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(self, project):
            try:
                body = json.dumps(project(), ensure_ascii=False, allow_nan=False).encode("utf-8")
            except Exception:
                self._reply(503)
                return
            self._reply(200, body, "application/json; charset=utf-8")

        def _get_frame(self, frame_id):
            try:
                jpeg = frame(frame_id)
            except Exception:
                self._reply(503)
                return
            if (not isinstance(jpeg, bytes) or not 4 <= len(jpeg) <= MAX_JPEG_BYTES
                    or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
                    or hashlib.sha256(jpeg).hexdigest() != frame_id):
                self._reply(404)
                return
            self._reply(200, jpeg, "image/jpeg")

        def do_GET(self):
            if not self._allowed():
                self._reply(403)
                return
            if self.path == "/":
                self._reply(200, _PAGE, "text/html; charset=utf-8")
                return
            if self.path == "/api/v1/print":
                self._send_json(lambda: _project_snapshot(snapshot()))
                return
            raw_path = self.requestline.split()[1]
            if raw_path == "/api/v1/version":
                self._send_json(lambda: {"version": __version__, "capabilities": _REMOTE_CAPABILITIES})
                return
            if raw_path == _APNS_STATUS_PATH:
                self._send_json(lambda: {"configured": native_push is not None})
                return
            match = _FRAME_QUERY.fullmatch(self.path)
            if match:
                self._get_frame(match.group(1))
                return
            # BaseHTTPRequestHandler normalizes leading slashes in self.path.
            job_query = _JOB_QUERY.fullmatch(raw_path)
            if views is not None and job_query:
                month, month_page, page = job_query.groups()
                self._send_json(lambda: _project_view(views("jobs", month=month, page=int(month_page or page or 1)), "jobs"))
                return
            match = _VIEW_PATH.fullmatch(raw_path)
            if views is not None and match:
                section = match.group(1)
                self._send_json(lambda: _project_view(views(section), section))
                return
            self._reply(404)

        def _deny_method(self):
            self._reply(405 if self._allowed() else 403)

        def _write_json(self):
            content_type = self.headers.get_all("Content-Type", [])
            lengths = self.headers.get_all("Content-Length", [])
            if (len(content_type) != 1 or _JSON_CONTENT.fullmatch(content_type[0]) is None
                    or self.headers.get_all("Content-Encoding") is not None):
                self._reply(415)
                return None
            if (len(lengths) != 1 or re.fullmatch(r"[0-9]{1,5}", lengths[0]) is None
                    or self.headers.get_all("Transfer-Encoding") is not None):
                self._reply(400)
                return None
            length = int(lengths[0])
            if length > _WRITE_LIMIT:
                self._reply(413)
                return None
            try:
                body = self.rfile.read(length)
                if len(body) != length:
                    raise ValueError("incomplete request")
                data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_json_object)
                if not isinstance(data, dict):
                    raise ValueError("expected object")
            except (OSError, ValueError, RecursionError):
                self._reply(400)
                return None
            return data

        def do_POST(self):
            if not self._allowed():
                self._reply(403)
                return
            path = self.requestline.split()[1]
            if path not in write_paths:
                self._reply(405)
                return
            if self.headers.get_all("Origin") != [origin]:
                self._reply(403)
                return
            data = self._write_json()
            if data is None:
                return
            if path == _SPOOL_PATH:
                self._register_spool(data)
            elif path == _VISION_NORMAL_PATH:
                self._mark_vision_normal(data)
            else:
                self._apns_action(path, data)

        def _apns_action(self, path, data):
            allowed = {"registration_id", "device_token"} if path == _APNS_REGISTER_PATH else {"registration_id"}
            if set(data) != allowed:
                self._reply(400)
                return
            device = data["registration_id"]
            try:
                if path == _APNS_REGISTER_PATH:
                    native_push.register(device, data["device_token"])
                elif path == _APNS_UNREGISTER_PATH:
                    native_push.unregister(device)
                elif native_push.test(device, delay=7) is not True:
                    self._reply(502)
                    return
            except ValueError:
                self._reply(400)
                return
            except RegistrationLimitError:
                self._reply(409)
                return
            except LookupError:
                self._reply(404)
                return
            except TestRateLimitError:
                self._reply(429)
                return
            except Exception:
                self._reply(503)
                return
            self._send_json(lambda: {"accepted": True})

        def _register_spool(self, data):
            try:
                request_id, values = _spool_request(data)
            except (ValueError, OverflowError):
                self._reply(400)
                return
            try:
                spool_id = register_spool(request_id, values)
                if type(spool_id) is not int or spool_id <= 0:
                    raise ValueError("invalid registration result")
            except SpoolRequestConflict:
                self._reply(409)
                return
            except Exception:
                self._reply(503)
                return
            self._send_json(lambda: {"spool_id": spool_id})

        def _mark_vision_normal(self, data):
            incident_id = data.get("incident_id")
            if (set(data) != {"incident_id"} or not isinstance(incident_id, str)
                    or _VISION_INCIDENT_ID.fullmatch(incident_id) is None):
                self._reply(400)
                return
            try:
                accepted = mark_vision_normal(incident_id)
            except Exception:
                self._reply(503)
                return
            if accepted is not True:
                self._reply(409)
                return
            self._send_json(lambda: {"accepted": True})

        do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_CONNECT = do_TRACE = _deny_method

    return ThreadingHTTPServer(("127.0.0.1", port), RemoteHandler)


_STYLE = """
:root { color-scheme: dark; font: 16px/1.5 system-ui, sans-serif; color: #fff; }
body { margin: 0; min-height: 100vh; background: radial-gradient(ellipse at top, #313136, #1c1c1e 75%); }
main { width: min(760px, calc(100% - 2.5rem)); margin: auto; padding: 2.5rem 0; }
header { display: flex; justify-content: space-between; align-items: center; gap: .6rem; margin: 0 0 1.25rem; }
h1, h2, p { margin: 0; }
h1 { font-size: 1.6rem; }
h2 { font-size: 1rem; overflow-wrap: anywhere; }
section { padding: 1.2rem; border-radius: 1rem; border: 1px solid #49494e; background: #28282a; margin-bottom: 1rem; }
#connection, #status, #camera-status { color: #cdcbd2; overflow-wrap: anywhere; }
#percentage { font-size: 2.5rem; font-weight: 700; margin-top: .25rem; }
progress { width: 100%; height: .65rem; display: block; margin: .25rem 0 .75rem; accent-color: #9c59ff; }
#camera { padding: 0; overflow: hidden; }
#camera h2, #camera-status { margin: .75rem 1.2rem; }
img { width: 100%; aspect-ratio: 16 / 9; object-fit: contain; display: block; background: #151517; }
img[hidden] { display: none; }
#vision p { margin-top: .4rem; }
#vision.alert { border-color: #be96ff; background: #322440; }
#weather-status, #weather-notes { color: #cdcbd2; margin-top: .4rem; }
#weather-status[data-tone="ok"] { color: #caa8ff; }
#weather-status[data-tone="warn"], #weather-status[data-tone="bad"] { color: #ffc789; }
#weather-readings { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: .25rem 1rem; margin: .65rem 0 0; }
#weather-readings dt { color: #cdcbd2; }
#weather-readings dd { margin: 0; overflow-wrap: anywhere; }
#weather-readings:empty, #weather-notes:empty { display: none; }
"""

_SCRIPT = """
const byID = id => document.getElementById(id);
const progress = byID('progress');
const frameHoldMs = 8000;
let image = byID('frame');
let frameId = null;
let frameURL = null;
let frameReceivedAt = null;
let frameShownAt = 0;
let frameExpiry = null;

function cancelFrameExpiry() {
  clearTimeout(frameExpiry);
  frameExpiry = null;
}

function releaseFrame() {
  cancelFrameExpiry();
  image.hidden = true;
  image.removeAttribute('src');
  if (frameURL) URL.revokeObjectURL(frameURL);
  frameURL = null;
  frameId = null;
  frameReceivedAt = null;
}

function showPendingFrame() {
  const remaining = frameHoldMs - (performance.now() - frameShownAt);
  if (!frameURL || remaining <= 0) {
    releaseFrame();
    byID('camera-status').textContent = '카메라 프레임 갱신 중';
    return;
  }
  byID('camera-status').textContent = `마지막 수신 ${receipt(frameReceivedAt)} · 새 프레임 대기 중`;
  if (frameExpiry === null) {
    frameExpiry = setTimeout(() => {
      frameExpiry = null;
      showPendingFrame();
    }, Math.ceil(remaining));
  }
}

function receipt(value) {
  const date = new Date(value);
  return value && !Number.isNaN(date.valueOf()) ? date.toLocaleTimeString('ko-KR') : '미수신';
}

function renderStatus(print) {
  const status = { PRINTING: '출력 중', PAUSED: '일시정지', COMPLETED: '완료',
    IDLE: '대기', FAILED: '출력 실패', CANCELED: '취소됨' };
  byID('job').textContent = print.job_name || 'Bambu Lab P1S';
  byID('percentage').textContent = Number.isFinite(print.progress_pct) ? `${print.progress_pct}%` : '—';
  if (Number.isFinite(print.progress_pct)) progress.value = print.progress_pct;
  else progress.removeAttribute('value');
  const parts = [print.status_fresh ? status[print.job_state] || '상태 확인 중' : '상태 갱신 지연'];
  if (print.status_fresh && Number.isFinite(print.remaining_min)) parts.push(`남은 시간 ${print.remaining_min}분`);
  if (Number.isFinite(print.layer) && Number.isFinite(print.total_layers)) parts.push(`레이어 ${print.layer} / ${print.total_layers}`);
  parts.push(`마지막 수신 ${receipt(print.status_received_at)}`);
  byID('status').textContent = parts.join(' · ');
}

function renderVision(vision) {
  const alert = vision.alert;
  const reviewedNormal = alert?.reviewed_normal === true;
  byID('vision').classList.toggle('alert', Boolean(alert) && !reviewedNormal);
  byID('vision-title').textContent = reviewedNormal ? '사용자가 정상으로 확인함' : alert?.title || '자동 비전 감시';
  const states = { monitoring: '카메라 프레임 감시 중', waiting: '감시할 출력 대기 중', analyzing: '프레임 판독 중',
    unavailable: '비전 감시 연결 확인 필요', disabled: '자동 감시 꺼짐' };
  byID('vision-detail').textContent = reviewedNormal ? '이 경고의 반복 알림을 종료했습니다.' : alert?.detail || (vision.observation ? `모델 소견 · ${vision.observation}` :
    states[vision.state] || '감시 상태 확인 중');
}

async function renderCamera(camera) {
  if (!camera.fresh || !camera.frame_id) {
    releaseFrame();
    byID('camera-status').textContent = camera.status_label || '카메라 프레임 미수신';
    return;
  }
  if (camera.frame_id !== frameId) {
    showPendingFrame();
    const response = await fetch(`/api/v1/frame.jpg?frame=${encodeURIComponent(camera.frame_id)}`,
      { cache: 'no-store', signal: AbortSignal.timeout(4000) });
    if (response.status === 401 || response.status === 403) {
      releaseFrame();
      byID('camera-status').textContent = '카메라 연결 끊김';
      return;
    }
    if (!response.ok) return;
    const nextURL = URL.createObjectURL(await response.blob());
    const nextImage = new Image();
    nextImage.id = image.id;
    nextImage.alt = image.alt;
    nextImage.src = nextURL;
    try {
      await nextImage.decode();
    } catch (error) {
      URL.revokeObjectURL(nextURL);
      throw error;
    }
    image.replaceWith(nextImage);
    image = nextImage;
    if (frameURL) URL.revokeObjectURL(frameURL);
    frameURL = nextURL;
    frameId = camera.frame_id;
    frameReceivedAt = camera.received_at;
    frameShownAt = performance.now();
  }
  cancelFrameExpiry();
  byID('camera-status').textContent = `마지막 수신 ${receipt(camera.received_at)}`;
}

async function poll() {
  try {
    const response = await fetch('/api/v1/print', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
    if (!response.ok) throw new Error('status unavailable');
    const data = await response.json();
    byID('connection').textContent = '원격 연결됨';
    renderStatus(data.print);
    renderVision(data.vision);
    try {
      await renderCamera(data.print.camera);
    } catch {
      showPendingFrame();
    }
  } catch {
    releaseFrame();
    byID('connection').textContent = '원격 연결 끊김';
    byID('status').textContent = '마지막으로 확인한 출력 정보';
    byID('camera-status').textContent = '카메라 연결 끊김';
    byID('vision-title').textContent = '자동 비전 감시';
    byID('vision').classList.remove('alert');
    byID('vision-detail').textContent = '자동 감시 상태 미수신';
  } finally {
    setTimeout(poll, 2000);
  }
}

function weatherElement(tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  return element;
}

async function pollWeather() {
  const status = byID('weather-status');
  const readings = byID('weather-readings');
  const notes = byID('weather-notes');
  try {
    const response = await fetch('/api/v1/views/preflight',
      { cache: 'no-store', signal: AbortSignal.timeout(6000) });
    if (!response.ok) throw new Error('weather unavailable');
    const data = await response.json();
    const card = data.cards.find(item => item.title === byID('weather-title').textContent);
    if (!card) throw new Error('weather card unavailable');
    status.textContent = card.status || '외기 정보 확인 중';
    status.dataset.tone = card.tone || 'neutral';
    readings.replaceChildren(...card.rows.flatMap(row =>
      [weatherElement('dt', row.label), weatherElement('dd', row.value)]));
    notes.replaceChildren(...card.notes.map(note => weatherElement('p', note)));
  } catch {
    status.textContent = '외기 정보 조회 불가';
    status.dataset.tone = 'bad';
    readings.replaceChildren();
    notes.replaceChildren();
  } finally {
    setTimeout(pollWeather, 60000);
  }
}

poll();
pollWeather();
"""

_PAGE = f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>printowl · 원격 모니터</title>
<style>{_STYLE}</style>
<main>
  <header><h1>printowl</h1><p id="connection" role="status">연결 확인 중</p></header>
  <section id="vision" aria-live="polite"><h2 id="vision-title">자동 비전 감시</h2><p id="vision-detail">감시 상태 확인 중</p></section>
  <section aria-label="출력 상태">
    <h2 id="job">Bambu Lab P1S</h2><p id="percentage">—</p>
    <progress id="progress" aria-label="출력 진행률" max="100"></progress><p id="status">상태 확인 중</p>
  </section>
  <section id="camera"><h2>P1S 카메라</h2><img id="frame" alt="P1S 카메라의 최신 프레임" hidden><p id="camera-status">카메라 확인 중</p></section>
  <section aria-labelledby="weather-title"><h2 id="weather-title">설치 지역 외기</h2><p id="weather-status" role="status">외기 정보 확인 중</p><dl id="weather-readings"></dl><div id="weather-notes"></div></section>
</main>
<script>{_SCRIPT}</script>
</html>
""".encode("utf-8")


def _csp_hash(value):
    return base64.b64encode(hashlib.sha256(value.encode("utf-8")).digest()).decode("ascii")


_CSP = (
    "default-src 'none'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; "
    f"style-src 'sha256-{_csp_hash(_STYLE)}'; script-src 'sha256-{_csp_hash(_SCRIPT)}'; "
    "connect-src 'self'; img-src blob:"
)
