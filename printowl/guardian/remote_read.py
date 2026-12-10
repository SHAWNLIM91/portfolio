"""Owner-only print monitoring over HTTPS Tailscale Serve."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from guardian.mobile_live import FRAME_ID, MEASUREMENTS
from guardian.p1s_camera import MAX_JPEG_BYTES


DEFAULT_PORT = 8770
_DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME = re.compile(rf"{_DNS_LABEL}\.{_DNS_LABEL}\.ts\.net(?::8443)?")
_FRAME_QUERY = re.compile(r"/api/v1/frame\.jpg\?frame=([0-9a-f]{64})")
_VIEW_PATH = re.compile(r"/api/v1/views/(dashboard|preflight|jobs|materials|maintenance)")
_VIEW_TONES = ("ok", "warn", "bad", "neutral")
_VIEW_CARD_LIMIT = 30
_VIEW_ROW_LIMIT = 30
_VIEW_NOTE_LIMIT = 8
_VIEW_LABEL_LENGTH = 120
_PRINT_TEXT = ("source", "scenario", "job_name", "job_state", "status_received_at", "connection_state")
_CAMERA_TEXT = ("state", "status_label", "received_at")
_VISION_ALERT_TEXT = ("id", "title", "detail", "received_at")


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _text(value, limit=600):
    return value if isinstance(value, str) and len(value) <= limit and value.isprintable() else None


def _number(value):
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def _texts(source, fields):
    return {key: _text(source.get(key)) for key in fields}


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

    vision = _mapping(envelope.get("vision"))
    alert = _mapping(vision.get("alert"))
    return {
        "version": 1,
        "print": view,
        "vision": {
            "state": _text(vision.get("state")),
            "alert": _texts(alert, _VISION_ALERT_TEXT) if alert else None,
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
    return {"version": 1, "section": section, "cards": cards}


def make_remote_server(*, owner, hostname, snapshot, frame, port=DEFAULT_PORT, views=None):
    """Bind to localhost. Serve authenticates the viewer and replaces identity headers."""
    if (not isinstance(owner, str) or not 1 <= len(owner) <= 254
            or not owner.isascii() or not owner.isprintable() or " " in owner or "," in owner):
        raise ValueError("a single Tailscale login is required")
    if not isinstance(hostname, str) or _HOSTNAME.fullmatch(hostname) is None:
        raise ValueError("the Tailscale Serve DNS name or its :8443 authority is required")
    origin = f"https://{hostname}"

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
                self.send_header("Allow", "GET")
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
            match = _FRAME_QUERY.fullmatch(self.path)
            if match:
                self._get_frame(match.group(1))
                return
            # BaseHTTPRequestHandler normalizes leading slashes in self.path.
            match = _VIEW_PATH.fullmatch(self.requestline.split()[1])
            if views is not None and match:
                section = match.group(1)
                self._send_json(lambda: _project_view(views(section), section))
                return
            self._reply(404)

        def _deny_method(self):
            self._reply(405 if self._allowed() else 403)

        do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_CONNECT = do_TRACE = _deny_method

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
  byID('vision').classList.toggle('alert', Boolean(alert));
  byID('vision-title').textContent = alert?.title || '자동 비전 감시';
  const states = { monitoring: '카메라 프레임 감시 중', waiting: '감시할 출력 대기 중', analyzing: '프레임 판독 중',
    unavailable: '비전 감시 연결 확인 필요', disabled: '자동 감시 꺼짐' };
  byID('vision-detail').textContent = alert?.detail || (vision.observation ? `모델 소견 · ${vision.observation}` :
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

poll();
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
