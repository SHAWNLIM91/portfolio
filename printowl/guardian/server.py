"""Loopback-only Korean dashboard with an optional read-only printer link."""

from __future__ import annotations

from datetime import datetime, timezone
import errno
import html
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import sys
from pathlib import Path
import sqlite3

from guardian import inventory, supplies, supply_panel
from guardian.mobile_views import care_cards, due_cards
from threading import Event, Lock, Thread
import traceback
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from guardian import __version__, harness, vision_pause
from guardian import failure_panel, failure_cases
from guardian.auto_vision import AutoVision, VisionSample, alert_id
from guardian.dashboard_observation import (CAMERA_POLL_SCRIPT, OBSERVATION_CSS, camera_panel, local_time, render_weather,
                                            weather_metadata, weather_readings, weather_settings)
from guardian.dashboard_overview import overview_alert, render_overview
from guardian.dashboard_print import PRINT_CSS, print_camera, render_print_status
from guardian.dashboard_sdcard import render_manual_storage_card, render_storage_card
from guardian.dashboard_setup import PRINTER_SETUP_CSS, printer_diagnostics, printer_settings
from guardian.dashboard_style import CSS
from guardian.fleet import PrinterFleet, prefix, split_path
from guardian.live_input import normalize_live_document
from guardian.live_link import not_configured_snapshot
from guardian.local_vision import analyze_frame
from guardian.mobile_live import mobile_snapshot
from guardian.job_months import by_month, job_time, month_label, select_month
from guardian.mobile_views import mobile_view, storage_history, storage_status
from guardian.printer_setup import PrinterSetup, PrinterSetupError
from guardian.scenarios import CATALOGUE, load_scenario
from guardian.store import (
    MAINTENANCE_KINDS, MAINTENANCE_PARTS, HourBaselineConflict, Store, latest_replacement, maintenance_datetime,
)
from guardian.studio import StudioLauncher
from guardian.vision_review import review_status, review_notice
from guardian.weather import WeatherService
from print_guardian import evaluate, timestamp


APP_NAME = "printowl"
BRAND_ASSET = Path(__file__).resolve().parent / "fixtures" / "ui" / "pictogram.svg"
BRAND_IMAGE = "<img class='brand-owl' src='/assets/printowl.svg' width='36' height='36' alt=''>"
DEFAULT_SCENARIO = "lan"
LIVE_SCENARIOS = ("lan", "live")
LIVE_SOURCES = {"live-lan", "live"}
MAX_BODY = 512 * 1024
VIEWS = {
    "print": ("출력", "▣"),
    "dashboard": ("대시보드", "▦"),
    "preflight": ("출력 전 점검", "✓"),
    "jobs": ("작업 기록", "◷"),
    "materials": ("필라멘트", "◉"),
    "maintenance": ("정비", "◇"),
    "settings": ("설정", "⚙"),
}

ACCESS = {"connected": "연결됨", "unavailable": "접근 불가", "disconnected": "끊김", "unknown": "Unknown"}
FRESHNESS = {"fresh": "최신", "stale": "갱신 지연", "unknown": "Unknown"}
PREFLIGHT = {"ready": "진행 가능", "hold": "출력 보류", "unknown": "확인 필요"}
JOB_STATE = {"IDLE": "대기", "PRINTING": "출력 중", "PAUSED": "일시정지", "COMPLETED": "완료", "FAILED": "실패",
             "CANCELED": "취소", "unknown": "Unknown", None: "Unknown"}
OPERATING = {
    "IDLE": "대기", "PRE_CHECK": "출력 전 점검", "PRINTING": "출력 중", "WARNING": "경고(단일 관측)",
    "ANOMALY_DETECTED": "이상 확인", "PAUSE_REQUESTED": "일시정지 요청됨", "PAUSED": "일시정지",
    "COMPLETED": "종료", "CONNECTION_LOST": "연결 유실", "UNKNOWN": "Unknown",
}
MONITORING = {"MONITORING": "감시 중", "MONITORING_UNAVAILABLE": "감시 불가", "STANDBY": "분석 대기", "UNKNOWN": "Unknown"}
SOURCE = {"mock": "모의", "replay": "재생", "live": "Live(정규화 입력)", "live-lan": "Live(P1S LAN 읽기 전용 수신)"}
# POST paths that must carry a same-origin ``Origin`` header (not just "absent or equal").
SAME_ORIGIN_REQUIRED = {
    "/supplies",
    "/studio/open", "/camera/vision", "/weather/location", "/weather/clear", "/weather/record",
    "/vision/failure", "/vision/normal", "/vision/forget", "/printer/add", "/printer/register", "/printer/retry", "/printer/remove", "/microsd/checks",
}
TRANSPORT = {"accepted": "통신 수락", "failed": "전송 실패", "unknown": "전송 결과 미확인", None: "미전송"}
VERIFICATION = {"paused_observed": "일시정지 관측 · 검증 완료", "unknown": "결과 미확인", "failed": "실패", None: "—"}
EVENT_KIND = {
    "warning": "경고(단일 관측)", "anomaly_detected": "이상 확인", "validation": "검증기 판정",
    "attempt_claimed": "제어 시도 선점", "command_accepted": "명령 전송 · 통신 수락",
    "command_failed": "명령 전송 실패", "command_unknown": "명령 전송 결과 미확인",
    "verification_paused_observed": "상태 확인 · 일시정지 관측", "verification_unknown": "상태 확인 · 결과 미확인",
    "verification_failed": "상태 확인 · 실패", "microsd_read_write_error": "microSD 읽기·쓰기 오류",
    "prolonged_pause": "장시간 일시정지", "temperature_sustained_while_paused": "일시정지 중 고온 지속",
    "connection_lost": "연결 유실", "monitoring_unavailable": "감시 불가",
    "vision_monitor_gap": "출력 감시 중단",
    "vision_live_alert": "자동 Vision · 출력 이상 반복 의심",
}

# Updates only the LAN panel's text nodes (textContent, no HTML), so forms and typed input are never replaced.
LAN_POLL_SCRIPT = """<script>
(function () {
  var panel = document.getElementById('lan-panel');
  if (!panel || !window.fetch) { return; }
  function setText(key, text) {
    var nodes = panel.querySelectorAll('[data-k="' + key + '"]');
    for (var i = 0; i < nodes.length; i++) { nodes[i].textContent = text; }
  }
  function tick() {
    fetch('/api/live-link', {cache: 'no-store', credentials: 'same-origin'})
      .then(function (response) { if (!response.ok) { throw new Error('status'); } return response.json(); })
      .then(function (data) {
        var rows = data.rows || {};
        Object.keys(rows).forEach(function (key) { setText(key, rows[key]); });
        var badge = document.getElementById('lan-state');
        if (badge && rows.state_label) { badge.textContent = rows.state_label; }
        setText('poll', '3초마다 이 영역만 갱신 · 마지막 갱신 ' + (data.snapshot.server_clock || ''));
      })
      .catch(function () { setText('poll', '대시보드 서버 응답 없음 · 표시값은 마지막 갱신 기준'); });
  }
  setInterval(tick, 3000);
})();
</script>"""

PRINTER_POLL_SCRIPT = """<script>
(function () {
  const picker = document.getElementById('printer-picker');
  if (!picker) return;
  const states = {PRINTING:'출력 중', IDLE:'대기', PAUSED:'일시정지', COMPLETED:'완료', FAILED:'실패', CANCELED:'취소'};
  async function refresh() {
    try {
      if (document.hidden) return;
      const response = await fetch('/api/printers', {cache:'no-store', signal:AbortSignal.timeout(6000)});
      if (!response.ok) throw new Error();
      const {printers} = await response.json();
      for (const option of picker.options) {
        const p = printers.find(item => item.id === option.dataset.key);
        option.disabled = !p;
        if (!p) { option.textContent = '등록 해제됨'; continue; }
        const state = states[p.state] || '수신 대기';
        const pct = p.progress_pct == null ? '' : ' ' + p.progress_pct + '%';
        option.textContent = (p.alert ? '경고 · ' : '') + p.name + ' · ' + state + pct;
      }
    } catch {
      for (const option of picker.options) option.textContent = option.dataset.name + ' · 갱신 지연';
    } finally {
      setTimeout(refresh, 10000);
    }
  }
  refresh();
})();
</script>"""

# The live summary is a server-rendered, read-only fragment. Forms, links in the
# sidebar and expanded technical details stay mounted during refresh.
OVERVIEW_POLL_SCRIPT = """<script>
(function () {
  const fragment = document.getElementById('dashboard-live');
  if (!fragment || !fragment.dataset.refresh || !window.fetch) return;
  const feedback = document.getElementById('refresh-feedback');
  let lastHtml = fragment.innerHTML;
  let pending = false;
  async function tick() {
    if (pending || document.hidden) return;
    pending = true;
    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), 4500);
    try {
      const response = await fetch(fragment.dataset.refresh, {
        cache: 'no-store', credentials: 'same-origin', signal: timeout.signal,
      });
      if (!response.ok) throw new Error('dashboard response');
      const body = await response.text();
      if (body !== lastHtml) {
        const content = document.createElement('template');
        content.innerHTML = body;
        fragment.replaceChildren(content.content);
        lastHtml = body;
      }
      feedback.hidden = true;
    } catch (error) {
      feedback.hidden = false;
    } finally {
      clearTimeout(timer);
      pending = false;
    }
  }
  setInterval(tick, 5000);
  document.addEventListener('visibilitychange', tick);
})();
</script>"""


def view_url(scenario, auto_pause, view="dashboard", **extra):
    return "/?" + urlencode({"scenario": scenario, "auto_pause": "on" if auto_pause else "off",
                             "view": view, **extra})


def form_context(scenario, auto_pause):
    return ("<input type='hidden' name='scenario' value='%s'>"
            "<input type='hidden' name='auto_pause' value='%s'>") % (e(scenario), "on" if auto_pause else "off")


def e(value):
    return html.escape("Unknown" if value is None else str(value), quote=True)


def badge(text, kind="unk"):
    return '<span class="badge b-%s">%s</span>' % (kind, e(text))


def num(value, unit=""):
    if value is None:
        return "Unknown"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "%s%s" % (value, unit)


def tri(value):
    return {True: badge("확인됨", "ok"), False: badge("불가/미인식", "bad"), None: badge("Unknown", "unk")}[value]


def access_badge(state):
    return badge(ACCESS.get(state, "Unknown"), {"connected": "ok", "unavailable": "bad", "disconnected": "bad"}.get(state, "unk"))


def request_allowed(host, origin, path):
    """POST guard: loopback Host, and an Origin equal to it (required for SAME_ORIGIN_REQUIRED)."""
    if host is None:
        return False
    if origin is None:
        return path not in SAME_ORIGIN_REQUIRED
    return origin == "http://%s" % host


def _reported(entry, unit="", fmt=None):
    """Text for one reported LAN field: value plus its receive time, or Unknown."""
    if entry is None:
        return "Unknown · 이 연결에서 아직 보고되지 않음"
    value = entry.get("value")
    if value is None:
        return "Unknown · 해석할 수 없는 값"
    text = fmt(value) if fmt else "%s%s" % (num(value), unit)
    return "%s · 수신 %s" % (text, entry.get("updated_at") or "Unknown")


def link_rows(snapshot):
    """Pre-formatted panel text shared by the HTML render and ``/api/live-link`` polling."""
    if not snapshot.get("configured"):
        return {"state_label": snapshot["state_label"]}
    values = snapshot["values"] or {}
    error = snapshot.get("error")
    age = snapshot.get("report_age_s")
    evaluation = snapshot.get("last_evaluation") or {}

    def error_code_text(code):
        return "0 · 오류 없음 보고" if code == 0 else "0x%08X (%d)" % (int(code), int(code))

    def sdcard_text(value):
        return "장착 보고 · 읽기·쓰기 미확인" if value else "미장착 보고"

    return {
        "state_label": snapshot["state_label"],
        "connection_now": "%s · %s부터" % (snapshot["state_label"], snapshot.get("state_since") or "Unknown"),
        "alert": ("%s (판정 %s)" % (evaluation["alert"], snapshot.get("last_evaluated_at"))
                  if evaluation.get("alert") else "판정 전 · 새 상태 보고를 받으면 표시"),
        "temperature_hold": snapshot.get("temperature_hold", ""),
        "session_started_at": snapshot.get("session_started_at") or "없음",
        "last_report_at": snapshot.get("last_report_at") or "없음 · 새 상태 미수신",
        "freshness": "%s%s" % (FRESHNESS.get(snapshot["freshness"], "Unknown"),
                               " · %ss 전" % num(age) if age is not None else ""),
        "counts": "반영 보고 %d건 · 해석 불가 %d건 · 유효 필드 없음 %d건 · retained 제외 %d건 · 거부 필드 %d개 · 내부 오류 %d건 · 세션 %d회" % (
            snapshot["reports_total"], snapshot["reports_invalid"], snapshot.get("reports_ignored", 0),
            snapshot.get("retained_ignored", 0), values.get("rejected_fields", 0), snapshot.get("internal_errors", 0),
            snapshot["sessions"]),
        "raw_state": _reported(values.get("raw_state"), fmt=lambda v: "%s → %s" % (
            v, JOB_STATE.get({"RUNNING": "PRINTING", "PAUSE": "PAUSED", "FINISH": "COMPLETED"}.get(v, v), "Unknown"))),
        "job_id": "%s (%s)" % (values["job_id"], values["job_id_source"]) if values.get("job_id") else "Unknown",
        "file": _reported(values.get("file"), fmt=str),
        "progress": _reported(values.get("progress_pct"), "%"),
        "layer": "%s / %s" % (_reported(values.get("layer")), _reported(values.get("total_layers"))),
        "remaining": _reported(values.get("remaining_min"), "분"),
        "nozzle": "%s / 목표 %s" % (_reported(values.get("nozzle_c"), "°C"), _reported(values.get("nozzle_target_c"), "°C")),
        "bed": "%s / 목표 %s" % (_reported(values.get("bed_c"), "°C"), _reported(values.get("bed_target_c"), "°C")),
        "wifi": _reported(values.get("wifi_rssi_dbm"), " dBm"),
        "sdcard": _reported(values.get("sdcard"), fmt=sdcard_text),
        "print_error": _reported(values.get("print_error"), fmt=error_code_text),
        "error": ("%s 점검: %s (%s)" % (error["reason"], error["check"], error["at"]) if error else "없음"),
        "evaluation": ("%s · 운용 %s · 신선도 %s" % (
            snapshot.get("last_evaluated_at"), OPERATING.get(evaluation.get("operating_state"), "Unknown"),
            FRESHNESS.get(evaluation.get("freshness"), "Unknown")) if snapshot.get("last_evaluated_at") else "아직 없음"),
    }


class App:
    def __init__(self, store, *, max_age=30, rules=None, link=None, studio=None, camera=None, weather=None,
                 printer_setup=None, pause_enabled=False, pause_adapter=None):
        self.store = store
        self.fleet = None
        self.printer_id = "main"
        self.printer_name = "P1S 1"
        self.max_age = max_age
        self.rules = rules or {"pause_after": 30, "hot_nozzle": 80}
        self._static_connections = link, camera
        self.printer_setup = printer_setup
        self.studio = studio or StudioLauncher()
        self.weather = weather or WeatherService(store)
        self._vision_lock = Lock()
        self._vision_review_lock = Lock()
        self.pause_enabled = pause_enabled is True
        self.pause_adapter = pause_adapter
        self.next_example_cleanup = datetime.min.replace(tzinfo=timezone.utc)
        self._reference_failed = False
        self._compare_available = True
        self._vision_result = None
        self.push_sends = None
        self.push_delivery = None
        self.scout = self.recorder = None
        self.auto_vision = AutoVision(self._vision_sample, self._record_vision_alert, analyze=self._analyze_automatically,
                                      record_evidence=self._record_vision_alert)

    def _connections(self):
        return self.printer_setup.active() if self.printer_setup else self._static_connections

    def _vision_sample(self, *, recording=False):
        link, camera = self._connections()
        if not link or not camera:
            return None
        active = link.active_print()
        if not active:
            return None
        job_id, started_at = active
        if self.scout and not recording and not link.layer_started(active):
            return None
        frame = camera.latest_frame()
        received_at = timestamp(frame.received_at) if frame else None
        if (received_at is None or received_at < started_at or self._connections() != (link, camera)
                or link.active_print() != active):
            return None
        return VisionSample(f"live-lan:{job_id}", frame.frame_id, frame.received_at, frame.jpeg, started_at.isoformat())

    def register_failure(self, data):
        if isinstance(data, dict) and set(data) == {"page"}:
            key = self._printer_key()
            return self.store.failure_page(key, data["page"]) if key else None
        if not isinstance(data, dict) or set(data) != {"photo"}:
            raise ValueError("expected photo")
        key = self._printer_key()
        if not key:
            return None
        return self.store.register_failure(key, data["photo"])

    def _with_failure(self, jpeg, reference=None, earlier=None):
        failure = self.store.failure_reference(self._printer_key(), jpeg)
        if failure:
            result = analyze_frame(jpeg, failure=failure, reference=reference, earlier=earlier)
            if not result.get("error"):
                return result
        return None

    def _analyze_automatically(self, jpeg, earlier=None):
        with self._vision_lock:
            reference = self.store.vision_example(self._printer_key())
            example_result = self._with_failure(jpeg, reference, earlier if not reference and self._compare_available else None)
            if example_result:
                self._reference_failed = False
                return example_result
            if reference:
                result = analyze_frame(jpeg, reference=reference)
                self._reference_failed = bool(result.get("error"))
                if not self._reference_failed:
                    return result
                # Older local models may reject more than one image.
            elif earlier is not None and self._compare_available:
                result = analyze_frame(jpeg, earlier=earlier)
                if not result.get("error"):
                    return result
                # Don't repeatedly block the CPU for an unsupported image pair.
                self._compare_available = False
            return analyze_frame(jpeg)

    def vision_evidence(self, incident_id):
        with self._vision_review_lock:
            alert = self.remote_snapshot()["vision"]["alert"]
            if not alert or alert["id"] != incident_id or alert.get("reviewed_normal") is not False:
                return None
            return self.store.vision_example(self._printer_key(), pending=incident_id)

    def check_vision_pause(self):
        vision_pause.tick(self)

    @staticmethod
    def _latest_vision_review(events):
        incident = next((entry for entry in reversed(events) if entry["kind"] == "vision_live_alert"), None)
        normal = next((entry for entry in reversed(events) if incident and entry["incident_id"] == incident["incident_id"]
                       and entry["kind"] == "vision_review_normal"), None)
        return incident, normal

    def _record_vision_alert(self, job_key, alert, sample=None):
        with self._vision_review_lock:
            incident, normal = self._latest_vision_review(self.store.list_events(job_key=job_key))
            if incident and not normal:
                return incident["detail"]
            if self.printer_id != "main":
                alert["id"] = alert_id(f"{self.printer_id}:{job_key}")
            if normal:
                reviewed_at = timestamp(normal["observed_at"] or normal["created_at"])
                if timestamp(alert["received_at"]) <= reviewed_at:
                    return False
                alert["id"] = alert_id(f'{job_key}:{incident["incident_id"]}')
            device = self._printer_key()
            if sample:
                active = self.link.active_print() if self.link else None
                if (not active or f"live-lan:{active[0]}" != job_key or active[1].isoformat() != sample.segment
                        or sample.frame_id != alert["frame_ids"][-1]):
                    return False
                alert["segment"] = sample.segment
            self.store.record_live_vision_alert(job_key, alert)
            if self.recorder:
                self.recorder.notice(job_key, "alert", alert["title"])
            if sample:
                self.store.stage_vision_example(device, alert["id"], sample.frame_id, sample.jpeg)
            return alert

    def mark_vision_normal(self, incident_id):
        with self._vision_review_lock:
            state = self._lan_state(read_only=True)
            status = state.get("status", {})
            if (status.get("freshness") != "fresh" or status.get("current_job_state") != "PRINTING"
                    or not state.get("job_key")):
                return False
            incident, normal = self._latest_vision_review(state["events"])
            if not incident or incident["incident_id"] != incident_id:
                return False
            if not normal:
                self.store.review_vision(self._printer_key(), incident, datetime.now(timezone.utc).isoformat())
                self._reference_failed = False
                self.auto_vision.resume_after_review(state["job_key"], incident_id)
            return True

    def remote_snapshot(self):
        state = self._lan_state(read_only=True)
        auto = state.get("auto_vision", {})
        alert = auto.get("alert")
        return {"version": 1, "print": mobile_snapshot(state), "vision": {
            "state": auto.get("state", "waiting"),
            "recording": self.recorder.summary if self.recorder else None, "observation": auto.get("observation"),
            "received_at": auto.get("received_at"),
            "alert": {key: alert.get(key) for key in ("id", "title", "detail", "received_at", "reviewed_normal",
                                                     "reminder_number", "pause_ready", "sent_reminders", "delivered_reminders",
                                                     "pause_blockers", "pause_outcome", "remaining_seconds",
                                                     "example", "reference_failed", "notice")} if alert else None,
        }}

    @staticmethod
    def _vision_notification_slots(get_slots, incident_id):
        if get_slots is not None:
            try:
                return get_slots(incident_id)
            except (OSError, sqlite3.Error):
                pass
        return ()

    def remote_view(self, section, month=None, page=1):
        state = self._lan_state(read_only=True) if section in {"dashboard", "preflight", "jobs"} else None
        device_key = self._printer_key() if section == "preflight" else None
        checks = self.store.microsd_checks(device_key) if device_key else None
        return mobile_view(section, store=self.store, state=state, weather=self.weather.snapshot, month=month, page=page,
                           microsd_checks=checks)

    def _microsd_device_key(self):
        return self._printer_key()

    def _printer_key(self):
        link = self.link
        return sha256(link.config.serial.upper().encode("ascii")).hexdigest() if link else None

    def remote_frame(self, frame_id):
        camera = self.camera
        frame = camera.latest_frame() if camera else None
        return frame.jpeg if frame and frame.frame_id == frame_id else None

    @property
    def link(self):
        return self._connections()[0]

    @property
    def camera(self):
        return self._connections()[1]

    def link_snapshot(self):
        link = self.link
        return link.snapshot() if link else not_configured_snapshot()

    def camera_status(self):
        camera = self.camera
        snapshot = camera.snapshot() if camera else {"status_label": "카메라 수신 미설정", "fresh": False}
        snapshot["receipt"] = ("Mac 수신 " + local_time(snapshot["received_at"])) if snapshot.get("received_at") else ""
        snapshot["detail"] = (snapshot.get("error") or {}).get("reason") or (
            "P1S 인증 카메라 · 최신 프레임을 표시합니다." if camera
            else "프린터 등록에서 카메라 수신을 켜면 이곳에 영상이 표시됩니다.")
        busy = self._vision_lock.locked()
        result = self._vision_result
        message = "로컬 모델로 프레임 분석 중…" if busy else result[1] if result and result[0] is camera else ""
        if self.recorder:
            snapshot["detail"] += " · " + self.recorder.summary
        snapshot["vision"] = {"busy": busy, "message": message}
        return snapshot

    def _analyze_camera(self, camera, frame):
        try:
            result = self._with_failure(frame.jpeg) or analyze_frame(frame.jpeg)
            stamp = local_time(frame.received_at)
            title = {"bed_lift": "들뜸 의심", "displaced": "이탈 의심", "normal": "특이 징후 없음", "loose_filament": "풀린 필라멘트 의심",
                     "unreadable": "판독 불가", "unknown": "판단 유보"}[result["finding"]]
            description = result["error"] or result["observation"]
            self._vision_result = camera, f"{stamp} 수신 프레임 · {title} · {description}"
        except Exception:  # keep the experimental result and camera channel independent
            self._vision_result = camera, "로컬 Vision 테스트 결과를 표시할 수 없습니다."
        finally:
            self._vision_lock.release()

    @staticmethod
    def _weather_job(state):
        if state["empty"] or state["source"] not in {"live", "live-lan"} or state["status"]["freshness"] != "fresh":
            return None
        return state["job"] if state.get("job_id") else None

    # ---- state ----------------------------------------------------------
    def state(self, scenario, auto_pause):
        if scenario not in CATALOGUE:
            scenario = DEFAULT_SCENARIO
        if scenario == "lan":
            return self._lan_state()
        document, mode, at = load_scenario(scenario, self.store)
        if document is None:
            result = {"scenario": scenario, "title": CATALOGUE[scenario]["title"], "source": "live", "mode": "live",
                    "empty": True, "auto_pause": auto_pause}
        else:
            result = harness.run(document, self.store, mode=mode, at=at, max_age=self.max_age,
                                 auto_pause=auto_pause, rules=self.rules)
            result["auto_pause"] = auto_pause
            result["empty"] = False
            result["live_received_at"] = document.get("live_received_at")
        camera = self.camera
        if scenario == "live" and camera:
            result["camera_link"] = camera.snapshot()
        return result

    def _lan_state(self, *, read_only=False, checking_claim=None):
        """Evaluate the LAN link document. Auto-pause is forced off: this path is notification-only."""
        link, camera = self._connections()
        base = {"scenario": "lan", "title": CATALOGUE["lan"]["title"], "source": "live-lan", "mode": "live",
                "auto_pause": False, "link": link.snapshot() if link else not_configured_snapshot()}
        if camera:
            base["camera_link"] = camera.snapshot()
        document = link.document() if link else None
        if not document or not document["observations"]:
            base["empty"] = True
            return base
        # The link's rules withhold temperature-hold alerts (cached repeats are not sustained measurements).
        at = datetime.now(timezone.utc)
        if read_only:
            status = evaluate(document, "live", at=at, max_age=self.max_age, **link.rules)
            job_id = (next((row.get("job", {}) for row in reversed(document["observations"]) if "received_at" in row), {})
                      .get("id"))
            job_key = f"live-lan:{job_id}" if job_id else None
            result = {"status": status, "job_id": job_id, "job_key": job_key,
                      "job": self.store.get_job(job_key) if job_key else None,
                      "events": self.store.list_events(job_key=job_key) if job_key else []}
        else:
            result = harness.run(document, self.store, mode="live", at=at,
                                 max_age=self.max_age, auto_pause=False, rules=link.rules)
        result.update(base)
        result["empty"] = False
        result["live_received_at"] = None
        auto = self.auto_vision.snapshot()
        if (result["status"]["current_job_state"] == "PRINTING" and result["status"]["freshness"] == "fresh"
                and base.get("camera_link", {}).get("fresh")):
            if auto["job_key"] == result["job_key"] or auto["job_key"] is None:
                incident, normal = self._latest_vision_review(result["events"])
                alert = None
                if incident:
                    sent = self._vision_notification_slots(self.push_sends, incident["incident_id"])
                    delivered = self._vision_notification_slots(self.push_delivery, incident["incident_id"])
                    key, identity = self._printer_key(), incident["incident_id"]
                    active = link.active_print()
                    continuous = bool(active and active[0] == result["job_id"]
                                      and not active[0].startswith("lan-run:")
                                      and active[1].isoformat() == incident["detail"].get("segment"))
                    outcome = (None if checking_claim == identity else
                               vision_pause.outcome(self.store, key, result["job_id"], incident, result["events"]))
                    alert = review_status(incident, normal, auto, at=at, window=self.auto_vision.window,
                                          sent=sent, delivered=delivered, enabled=self.pause_enabled and not incident["detail"].get("finding"),
                                          verified=vision_pause.verified_for(self.pause_adapter, link),
                                          continuous=continuous, outcome=outcome,
                                          example=self.store.vision_example_stage(key, identity))
                    alert["reference_failed"] = self._reference_failed
                    alert["notice"] = review_notice(alert)
                result["auto_vision"] = dict(auto, alert=alert or auto["alert"])
        result["notes"] = ["P1S LAN 보고와 로컬 카메라를 사용하는 알림 전용 모드입니다."]
        return result

    # ---- rendering -----------------------------------------------------
    def render(self, scenario, auto_pause, message=None, message_level="ok", view="dashboard", month=None):
        view = view if view in VIEWS else "dashboard"
        scenario = scenario if scenario in CATALOGUE else DEFAULT_SCENARIO
        auto_pause = auto_pause and scenario.startswith("mock-")
        state = self.state(scenario, auto_pause) if view in {"dashboard", "jobs", "preflight", "print"} else None
        title = VIEWS[view][0]
        page_css = CSS + OBSERVATION_CSS + {"print": PRINT_CSS, "settings": PRINTER_SETUP_CSS}.get(view, "")
        identity = ("<div class='topbar-context print-identity'>" + BRAND_IMAGE + "<strong>printowl</strong><span>Bambu Lab P1S</span></div>"
                    if view == "print" else "<div class='topbar-context'>Bambu Lab P1S</div>")
        members = self.fleet.members() if self.fleet else ()
        if len(members) > 1:
            options = []
            for printer in members:
                selected = " selected" if self is printer else ""
                url = prefix(printer.printer_id) + view_url("lan", False, view)
                name = e(printer.printer_name)
                options.append(f"<option value='{e(url)}' data-key='{printer.printer_id}' "
                               f"data-name='{name}'{selected}>{name}</option>")
            identity = ("<select id='printer-picker' aria-label='프린터 선택' style='max-width:min(100%,22rem)' "
                        "onchange='location.assign(this.value)'>" + "".join(options) + "</select>")
        parts = [
            "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>"
            "<title>%s · %s</title><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<style>%s</style></head><body%s><a class='skip-link' href='#main'>본문으로 건너뛰기</a>"
            "<div class='app-shell'>" % (e(title), e(APP_NAME), page_css, " class='print-view'" if view == "print" else ""),
            self._sidebar(scenario, auto_pause, view),
            "<div class='workspace'><header class='topbar'>" + identity + "<div class='topbar-actions'>",
            self._source_control(scenario, auto_pause, view),
            self._studio_button(scenario, auto_pause, view),
            "</div></header><main class='content' id='main'><div class='page-heading'>"
            "<h1 class='page-title'>%s</h1></div>" % e(title),
        ]
        if message:
            level, role = ("banner-error", "alert") if message_level == "warn" else ("banner-success", "status")
            parts.append("<p class='banner %s' role='%s'>%s</p>" % (level, role, e(message)))
        if view in ("materials", "maintenance"):
            parts.append(supply_panel.local_panel(self.store, view, form_context(scenario, auto_pause)))
        if view in ("dashboard", "preflight"):
            cards = due_cards(self.store)
            if view == "preflight":
                cards.extend(care_cards(self.store))
            for card in cards:
                info = [f'{r["label"]} {r["value"]}' for r in card["rows"]]
                parts.append("<section class='card'><h2>%s</h2><p>%s</p></section>" % (
                    e(card["title"]), e(" · ".join(info + card["notes"]))))
        if view == "dashboard":
            parts.append(self._dashboard(state))
        elif view == "print":
            parts.append(self._print_view(state, auto_pause))
        elif view == "preflight":
            parts.append(self._preflight_view(state, auto_pause))
        elif view == "jobs":
            parts.append("<div class='view-grid'>")
            if not state["empty"]:
                parts.append(self._job_record(state, scenario, auto_pause))
                parts.append(self._events(state))
            parts.extend([self._jobs_list(scenario, auto_pause, month), "</div>"])
        elif view == "materials":
            parts.append("<div class='view-grid'>%s%s</div>" % (self._spools(scenario, auto_pause), self._environment()))
        elif view == "maintenance":
            parts.append("<div class='view-grid'>%s%s</div>" % (
                self._maintenance(scenario, auto_pause), self._hours(scenario, auto_pause)))
        else:
            parts.append(self._settings(scenario, auto_pause))
        parts.append("</main></div></div>")
        if len(members) > 1:
            parts.append(PRINTER_POLL_SCRIPT)
        if view == "settings" or view in {"dashboard", "print", "preflight"} and self._poll_status(scenario):
            parts.append(OVERVIEW_POLL_SCRIPT)
        if view == "dashboard" and scenario == "lan" and self.link:
            parts.append(LAN_POLL_SCRIPT)
        if view in {"dashboard", "print"} and (self.camera or self.printer_setup) and scenario in LIVE_SCENARIOS:
            parts.append(CAMERA_POLL_SCRIPT)
        parts.append("</body></html>")
        return "".join(parts)

    def _sidebar(self, scenario, auto_pause, view):
        links = "".join(
            "<li data-view='%s'><a class='nav-link' href='%s'%s><span class='nav-icon' aria-hidden='true'>%s</span>%s</a></li>"
            % (name, e(view_url(scenario, auto_pause, name)), " aria-current='page'" if name == view else "", e(icon), e(title))
            for name, (title, icon) in VIEWS.items()
        )
        return ("<aside class='sidebar'><a class='brand' href='%s'>"
                "%s<strong>%s</strong></a>"
                "<nav class='side-nav' aria-label='주 메뉴'><ul>%s</ul></nav></aside>") % (
                    e(view_url(scenario, auto_pause)), BRAND_IMAGE, e(APP_NAME), links)

    def _source_control(self, scenario, auto_pause, view):
        options = ["<optgroup label='실시간·정규화 입력'>"]
        ordered = list(LIVE_SCENARIOS)
        # An explicit test session can switch between fixtures without reopening Settings.
        if scenario not in LIVE_SCENARIOS:
            ordered.extend(key for key in CATALOGUE if key not in LIVE_SCENARIOS)
        group = CATALOGUE[ordered[0]]["group"]
        for key in ordered:
            meta = CATALOGUE[key]
            if group != meta["group"]:
                group = meta["group"]
                options.append("</optgroup><optgroup label='%s'>" % e(group))
            label = {"lan": "P1S 직접 수신", "live": "정규화 입력"}.get(key, meta["title"]) if view == "print" else meta["title"]
            options.append("<option value='%s'%s>%s</option>" % (
                e(key), " selected" if key == scenario else "", e(label)))
        options.append("</optgroup>")
        return ("<form class='source-control' method='get' action='/'>"
                "<input type='hidden' name='view' value='%s'><input type='hidden' name='auto_pause' value='%s'>"
                "<label for='source-scenario'>데이터</label><select name='scenario' id='source-scenario'>%s</select>"
                "<button type='submit'>전환</button></form>") % (e(view), "on" if auto_pause else "off", "".join(options))

    def _studio_button(self, scenario, auto_pause, view):
        # The form carries navigation context only.
        return ("<form method='post' action='/studio/open'>"
                "<input type='hidden' name='scenario' value='%s'><input type='hidden' name='auto_pause' value='%s'>"
                "<input type='hidden' name='view' value='%s'><button type='submit'>Bambu Studio 열기</button></form>") % (
                    e(scenario), "on" if auto_pause else "off", e(view))

    def _poll_status(self, scenario):
        return scenario == "live" or (scenario == "lan" and (self.link or self.printer_setup))

    def _dashboard(self, state):
        scenario = state["scenario"]
        refresh = self._poll_status(scenario)
        details = []
        if scenario == "lan":
            details.append(self._lan_panel(state["link"]))
        elif scenario != "live":
            details.append("<p class='note'>실기 연결 없음 · 선택한 데이터의 관측만 표시합니다.</p>")
        if state["empty"]:
            details.append(self._lan_empty(state["link"]) if scenario == "lan" else self._live_empty())
        else:
            details.extend([
                self._overview(state), self._connection(state), self._job(state), self._preflight(state),
                self._monitoring(state), self._issues(state), self._control(state),
            ])
        camera = ""
        if scenario in {"live", "lan"}:
            snapshot = self.camera_status()
            camera = camera_panel(snapshot, snapshot["vision"], form_context(scenario, False))
        setup_link = self._setup_link(state)
        return ("<div id='dashboard-live'%s>%s</div>%s"
                "<p class='banner' role='status' id='refresh-feedback' hidden>화면 갱신 지연 · 마지막 화면을 표시 중입니다.</p>"
                "<details class='details-panel' id='diagnostics'><summary>연결 및 판정 상세</summary>"
                "<div class='detail-stack'>%s</div></details>%s") % (
                    " data-refresh='/ui/overview?scenario=%s'" % e(scenario) if refresh else "",
                    render_overview(state), setup_link, "".join(details), camera)

    def _preflight_view(self, state, auto_pause):
        scenario = state["scenario"]
        context = form_context(scenario, auto_pause)
        weather = render_weather(self.weather.snapshot(), view_url(scenario, auto_pause, "settings") + "#weather-location",
                                 context, self._weather_job(state))
        storage = self._preflight(state)
        if scenario == "lan" and self._poll_status(scenario):
            storage = ("<div id='dashboard-live' data-refresh='/ui/storage'>" + storage + "</div>"
                       "<p class='banner' role='status' id='refresh-feedback' hidden>장비 관측 화면 갱신 지연</p>")
        device_key = self._printer_key() if scenario == "lan" else None
        checks = render_manual_storage_card(self.store.microsd_checks(device_key), device_key, context) if device_key else ""
        record = storage_history(self.store)
        rows = "".join("<dt>%s</dt><dd>%s</dd>" % (e(row["label"]), e(row["value"])) for row in record["rows"])
        notes = "".join("<p class='note'>%s</p>" % e(note) for note in record["notes"])
        log = ("<section><h2>%s</h2>%s%s<p><a href='%s'>정비 기록 열기</a></p></section>" % (
            e(record["title"]), "<dl class='kv'>" + rows + "</dl>" if rows else "", notes,
            e(view_url(scenario, auto_pause, "maintenance") + "#maintenance-records")))
        return "<div class='view-grid'>" + storage + checks + weather + log + "</div>"

    @staticmethod
    def _vision_card(state):
        alert = (state.get("auto_vision") or {}).get("alert")
        if not alert or "notice" not in alert:
            return ""
        html = f"<section class='panel'><h2>Vision 확인</h2><p>{e(alert['notice'])}</p>"
        if not alert["reviewed_normal"]:
            seconds = alert["remaining_seconds"]
            label = f" · 30분까지 {seconds // 60:02}:{seconds % 60:02}" if seconds else ""
            html += f"<p>알림 발송 {alert['sent_reminders']}/6{label}</p>"
            identity = e(alert["id"])
            if alert["example"] == "pending":
                html += (f"<img src='/vision/evidence.jpg?incident={identity}' alt='경고 판독 사진' style='width:100%'>"
                         "<p>정상 확인 시 이 사진을 로컬 판독의 정상 예시로 저장합니다.</p>")
            html += (f"<form method='post' action='/vision/normal' onsubmit=\"return confirm('정상으로 확인할까요?')\">"
                     f"<input type='hidden' name='incident_id' value='{identity}'><button>정상으로 표시</button></form>")
        return html + "</section>"

    def _print_view(self, state, auto_pause):
        scenario = state["scenario"]
        live = scenario in {"live", "lan"}
        camera = self.camera_status()
        data = mobile_snapshot(state, camera if camera.get("state") else None)
        alert = overview_alert(state, data["status_fresh"])
        refresh = self._poll_status(scenario)
        refresh_attr = f" data-refresh='/ui/print-status?scenario={scenario}'" if refresh else ""
        context = form_context(scenario, auto_pause) + "<input type='hidden' name='view' value='print'>"
        camera_html = print_camera(data["camera"], camera["vision"], context, live=live)
        if scenario == "lan":
            camera_html = camera_html.replace("</section>", failure_panel.LOCAL + "</section>", 1)
        return ("<p class='note'>비전이 엉킴을 놓칠 수 있습니다. 카메라로도 확인하세요.</p><div class='print-grid'>"
                f"{camera_html}"
                f"<div id='dashboard-live' class='print-summary'{refresh_attr}>{self._vision_card(state)}{render_print_status(data, alert)}</div></div>"
                f"{self._setup_link(state)}"
                "<p class='banner' role='status' id='refresh-feedback' hidden>출력 상태 갱신 지연 · 마지막 화면을 표시합니다.</p>")

    def _setup_link(self, state):
        if state["scenario"] == "lan" and not state["link"]["configured"] and self.printer_setup:
            url = view_url("lan", False, "settings") + "#printer-connection"
            return f"<p class='note'><a href='{e(url)}'>프린터 등록과 연결 상태</a></p>"
        return ""

    def printer_diagnostics(self):
        setup = self.printer_setup
        return printer_diagnostics(self.link_snapshot(), self.camera_status(),
                                   profile=setup.saved() if setup else None, setup_error=setup.error() if setup else None)

    def _settings(self, scenario, auto_pause):
        api = "/api/state?" + urlencode({"scenario": scenario, "auto_pause": "on" if auto_pause else "off"})
        context = form_context(scenario, auto_pause)
        weather = weather_settings(self.store.weather_location(), context)
        setup = self.printer_setup
        printer = printer_settings(setup.saved() if setup else None, bool(setup and setup.supported), context,
                                   cli_override=not setup and bool(self.link), windows=sys.platform == "win32")
        if self.store.vision_example(self._printer_key()):
            printer += ("<section class='wide'><h2>Vision 정상 예시</h2>"
                        "<p>이 프린터에서 정상으로 확인한 최근 사진 한 장을 로컬 판독에 사용합니다.</p>"
                        "<form method='post' action='/vision/forget'><button class='sec'>정상 예시 삭제</button>"
                        "</form></section>")
        if self.fleet and self.fleet.can_add():
            printer += printer_settings(None, True, context, adding=True, windows=sys.platform == "win32")
        if self.fleet and self.fleet.restore_error:
            printer += "<p role='alert'>일부 프린터를 복구하지 못했습니다. 등록 정보와 중복 주소를 확인하세요.</p>"
        diagnostics = ("<section class='printer-diagnostics' id='printer-diagnostics'><h2>연결 진단</h2>"
                       "<div class='printer-diagnostic-grid' id='dashboard-live' data-refresh='/ui/printer-diagnostics'>"
                       + self.printer_diagnostics() + "</div>"
                       "<p class='note' role='status' id='refresh-feedback' hidden>진단 상태 갱신 지연</p></section>")
        return ("<div class='view-grid'>%s</div>%s<div class='view-grid'>%s<section class='wide'><h2>데이터 확인</h2>"
                "<p><a href='%s'>현재 상태 JSON 보기</a></p></section>%s</div>%s") % (
                    printer, diagnostics, weather, e(api), self._live_form(), self._test_tools(scenario, auto_pause))

    def _test_tools(self, scenario, auto_pause):
        examples = "".join("<li><a href='%s'>%s</a></li>" % (
            e(view_url(name, False, "print")), e(meta["title"]))
            for name, meta in CATALOGUE.items() if name not in LIVE_SCENARIOS)
        toggle = ""
        if scenario.startswith("mock-"):
            toggle = ("<p class='note'>현재 %s</p><a class='button secondary' href='%s'>%s</a>") % (
                "모의 자동 일시정지 켜짐" if auto_pause else "알림 전용",
                e(view_url(scenario, not auto_pause, "settings")) + "#test-tools",
                "모의 자동 일시정지 끄기" if auto_pause else "모의 자동 일시정지 켜기")
        opened = " open" if scenario not in LIVE_SCENARIOS else ""
        return (f"<details class='details-panel' id='test-tools'{opened}><summary>테스트 도구</summary>"
                f"<div class='detail-stack'><ul>{examples}</ul>{toggle}"
                "<form method='post' action='/mock/reset' onsubmit=\"return confirm('모의 사건과 제어 시도 기록을 지울까요?')\">"
                f"{form_context(scenario, auto_pause)}<button class='sec' type='submit'>모의 기록 초기화</button></form>"
                "</div></details>")

    def _lan_panel(self, snap):
        if not snap.get("configured"):
            if self.printer_setup and self.printer_setup.supported:
                setup_url = view_url("lan", False, "settings") + "#printer-connection"
                return ("<section class='wide' id='lan-panel'><h2>P1S LAN 실시간 동반 화면 %s</h2>"
                        "<p><a href='%s'>프린터 정보 등록</a>에서 상태 수신을 설정합니다.</p></section>") % (
                            badge("미구성", "unk"), e(setup_url))
            return ("<section class='wide' id='lan-panel'><h2>P1S LAN 실시간 동반 화면 %s</h2>"
                    "<p>LAN 수신이 구성되지 않았습니다. 서버를 <code>python3 -B -m guardian serve --printer-host &lt;프린터 IP&gt; "
                    "--printer-serial &lt;일련번호&gt;</code>로 실행하면 시작할 때 LAN Access Code를 터미널에서 묻습니다. "
                    "자세한 방법은 README의 실기 연결 구성을 보세요.</p></section>") % badge("미구성", "unk")
        rows = link_rows(snap)
        cfg = snap["config"]
        kind = {"receiving": "ok", "awaiting_report": "warn", "connecting": "info", "blocked": "bad",
                "retry_wait": "bad"}.get(snap["state"], "unk")
        items = [
            ("현재 확인할 알림·점검", "alert"),
            ("현재 연결 상태", "connection_now"), ("마지막 상태 보고 수신(Mac 시각)", "last_report_at"),
            ("보고 신선도", "freshness"), ("MQTT 세션 수립(인증·구독 완료)", "session_started_at"), ("수신 통계", "counts"),
            ("장비 상태(원문 → 정규화)", "raw_state"), ("작업 식별값", "job_id"), ("파일", "file"),
            ("진행률", "progress"), ("레이어 / 전체", "layer"), ("잔여 시간(장비 보고)", "remaining"),
            ("노즐 실측 / 목표", "nozzle"), ("베드 실측 / 목표", "bed"), ("Wi-Fi 신호", "wifi"),
            ("microSD", "sdcard"), ("장비 오류 코드(print_error)", "print_error"),
            ("일시정지 중 온도 유지 판정", "temperature_hold"), ("연결 오류와 점검", "error"),
            ("마지막 자동 판정(화면 없이도 기록)", "evaluation"),
        ]
        body = "".join("<dt>%s</dt><dd data-k='%s'>%s</dd>" % (e(label), key, e(rows.get(key))) for label, key in items)
        return ("<section class='wide' id='lan-panel'><h2>P1S LAN 실시간 동반 화면 <span id='lan-state'>%s</span></h2>"
                "<p class='note'>대상 %s:%s · TLS 이름 %s · CA <code>%s</code> · 토픽 <code>%s</code>(구독만) · 계정 %s</p>"
                "<dl class='kv'>%s<dt>카메라 / Vision</dt><dd>%s / %s</dd><dt>제어</dt><dd>%s</dd>"
                "<dt>실기 검증</dt><dd>%s</dd><dt>화면 갱신</dt><dd data-k='poll'>3초마다 이 영역만 갱신</dd></dl>"
                "<p class='note'>장비가 보고한 값만 표시합니다. P1은 바뀐 항목만 보내므로, 연결 뒤 아직 보고되지 않은 항목은 Unknown입니다. "
                "Bambu Studio의 장치 탭을 열면 Studio가 받은 전체 상태가 같은 보고 토픽으로 들어올 수 있습니다(커뮤니티 근거, 미검증). "
                "연결이 끊기면 다시 연결해도 새 보고가 올 때까지 이전 값을 최신으로 표시하지 않습니다. 아래 판정 섹션은 새로고침할 때 갱신됩니다.</p></section>") % (
            badge(snap["state_label"], kind), e(cfg["host"]), e(cfg["port"]), e(cfg["tls_name"]), e(cfg["ca_file"]),
            e(cfg["topic"]), e(cfg["username"]), body,
            e("P1S 카메라 패널에서 수신 상태 확인" if self.camera else snap["camera"]),
            e("최신 프레임 수동 테스트" if self.camera else snap["vision"]), e(snap["control"]),
            e(snap["verification"]))

    def _lan_empty(self, snap):
        title = CATALOGUE["lan"]["title"]
        if not snap.get("configured"):
            return "<section class='wide'><h2>%s %s</h2><p>LAN 수신을 구성하면 이곳에 판정이 표시됩니다.</p></section>" % (
                e(title), badge("미구성", "unk"))
        return ("<section class='wide'><h2>%s %s</h2><p>아직 이 장비에서 받은 상태 보고가 없습니다. 연결 성공만으로는 상태를 "
                "표시하지 않습니다. 위 링크 상태와 점검 안내를 확인하세요.</p></section>") % (e(title), badge("새 상태 미수신", "warn"))

    def _overview(self, s):
        st = s["status"]
        op = s["operating_state"]
        op_kind = {"PRINTING": "ok", "IDLE": "ok", "WARNING": "warn", "ANOMALY_DETECTED": "bad", "PAUSE_REQUESTED": "warn",
                   "PAUSED": "warn", "CONNECTION_LOST": "bad", "UNKNOWN": "unk", "COMPLETED": "info"}.get(op, "unk")
        extra = ""
        if s.get("live_received_at"):
            extra = "<p class='note'>정규화 문서 수신(서버 저장) 시각: %s · 이 문서를 만든 읽기 경로의 검증은 별도입니다.</p>" % e(s["live_received_at"])
        return ("<section class='wide'><h2>개요 %s %s</h2><dl class='kv'>"
                "<dt>시나리오</dt><dd>%s</dd><dt>장비 식별자</dt><dd>%s</dd><dt>평가 시각(모드의 시계)</dt><dd>%s</dd>"
                "<dt>운용 상태</dt><dd>%s <code>%s</code></dd><dt>감시 가용성</dt><dd>%s <code>%s</code></dd>"
                "<dt>출력 전 microSD</dt><dd>%s</dd><dt>실기 수신·제어</dt><dd>%s</dd></dl>%s<p class='note'>%s</p></section>") % (
            badge(SOURCE.get(s["source"], s["source"]), "info"),
            badge("실기 읽기 전용 · 제어 없음", "info") if s["source"] == "live-lan" else badge("실기 아님", "unk"),
            e(s["title"]), e(s["device_id"]), e(s["clock"] or "기록에 시각 없음 → 경과 시간 Unknown"),
            badge(OPERATING.get(op, op), op_kind), e(op),
            badge(MONITORING.get(s["vision"]["monitoring_state"], "Unknown"),
                  {"MONITORING": "ok", "MONITORING_UNAVAILABLE": "bad", "STANDBY": "info"}.get(s["vision"]["monitoring_state"], "unk")),
            e(s["vision"]["monitoring_state"]),
            badge(PREFLIGHT[st["preflight"]], {"ready": "ok", "hold": "bad", "unknown": "warn"}[st["preflight"]]),
            badge("LAN 보고 수신(AT-01 미검증) · 제어 없음", "info") if s["source"] == "live-lan" else badge("미검증", "unk"),
            extra, e(s["notes"][0]))

    def _connection(self, s):
        st = s["status"]
        return ("<section><h2>연결과 신선도</h2><table>"
                "<tr><th>원격 앱 접근(관측 지점 기준)</th><td>%s</td></tr><tr><th>로컬 접근</th><td>%s</td></tr>"
                "<tr><th>마지막 수신 시각</th><td>%s</td></tr><tr><th>신선도(한계 %ss)</th><td>%s</td></tr>"
                "<tr><th>Wi-Fi RSSI</th><td>%s</td></tr><tr><th>프린터 전원</th><td>%s</td></tr></table>"
                "<p class='note'>원격과 로컬은 독립 관측입니다. 인증 성공·재접속만으로 새 상태를 확정하지 않으며, 새 상태가 없으면 마지막 수신 시각을 유지합니다.</p></section>") % (
            access_badge(st["cloud_access"]), access_badge(st["local_access"]),
            e(st["last_received_at"] or "Unknown (기록에 시각 없음)"), e(self.max_age),
            badge(FRESHNESS[st["freshness"]], {"fresh": "ok", "stale": "warn"}.get(st["freshness"], "unk")),
            e(num(st["wifi_rssi_dbm"], " dBm")), badge("직접 근거 없음 · 미확인", "unk"))

    def _job(self, s):
        st = s["status"]
        last = st["last_observed_job"]
        cur = st["current_job_state"]
        return ("<section><h2>출력 상태</h2><table>"
                "<tr><th>작업 식별자</th><td>%s</td></tr><tr><th>현재 상태(최신 관측)</th><td>%s</td></tr>"
                "<tr><th>마지막 관측 상태</th><td>%s</td></tr><tr><th>진행률 / 레이어</th><td>%s · %s / %s</td></tr>"
                "<tr><th>노즐 실측 / 목표</th><td>%s / %s</td></tr><tr><th>베드 실측 / 목표</th><td>%s / %s</td></tr>"
                "<tr><th>잔여 시간</th><td>Unknown (미제공)</td></tr><tr><th>관측 오류 코드</th><td>%s</td></tr></table>"
                "<p class='note'>목표 온도와 실측 온도는 구분하며, 히터 통전 여부는 추정하지 않습니다.</p></section>") % (
            e(s["job_id"] or "Unknown"), badge(JOB_STATE.get(cur), "ok" if cur == "PRINTING" else "unk" if cur == "unknown" else "warn"),
            e(JOB_STATE.get(last["state"])), e(num(last["progress_pct"], "%")), e(num(last["layer"])), e(num(last["total_layers"])),
            e(num(last["nozzle_c"], "°C")), e(num(last["nozzle_target_c"], "°C")),
            e(num(last["bed_c"], "°C")), e(num(last["bed_target_c"], "°C")),
            e(", ".join("0x%08X (%d)" % (c, c) for c in st["observed_error_codes"]) if st["observed_error_codes"] else
              ("없음(확인됨)" if st["observed_error_codes"] == [] else "Unknown (미확인)")))

    def _preflight(self, s):
        return render_storage_card(storage_status(s))

    def _monitoring(self, s):
        v = s["vision"]
        rows = []
        for f in v["frames"]:
            rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                e(f["frame_id"]), e(f["received_at"]), e(f["quality"]), e(f["finding"]),
                badge("증거로 계산", "ok") if f["counted_as_evidence"] else badge("제외", "unk"),
                e(", ".join(f["excluded_because"]) or "—")))
        table = ("<table><tr><th>프레임</th><th>수신 시각</th><th>품질</th><th>모델 소견</th><th>증거</th><th>제외 사유</th></tr>%s</table>"
                 % "".join(rows)) if rows else "<p class='note'>프레임 없음</p>"
        cam = v["camera_available"]
        source = s["source"]
        camera_label = {"mock": "사용 가능(모의)", "replay": "재생 영상 있음"}.get(source, "사용 가능 보고")
        frame_note = " · 프레임 설명 데이터" if source not in LIVE_SOURCES else ""
        return ("<section class='wide'><h2>출력 중 감시: 카메라·AI %s</h2><dl class='kv'>"
                "<dt>카메라 가용성</dt><dd>%s</dd><dt>영상 출처</dt><dd>%s%s</dd>"
                "<dt>비전 모델</dt><dd>%s</dd><dt>유효 새 프레임 / 이상 근거 프레임</dt><dd>%s / %s</dd><dt>사유</dt><dd>%s</dd></dl>%s"
                "<p class='note'>모델 소견은 영상에 보이는 징후입니다. 노즐 내부 막힘 같은 원인은 사용자가 점검할 가설로만 표시합니다. 중복·저품질·오래된 프레임은 새 증거로 계산하지 않습니다.%s</p></section>") % (
            badge(MONITORING.get(v["monitoring_state"], "Unknown"),
                  {"MONITORING": "ok", "MONITORING_UNAVAILABLE": "bad", "STANDBY": "info"}.get(v["monitoring_state"], "unk")),
            {True: badge(camera_label, "ok"), False: badge("사용 불가", "bad"), None: badge("Unknown", "unk")}[cam],
            e(SOURCE.get(source, source)), frame_note, e(v["vision_model"] or "미사용"),
            e(v["counted_frames"]), e(len(v["anomaly_frames"])), e(v["monitoring_reason"] or "—"), table,
            " 저품질 프레임이 있어 사용자 확인 대상입니다." if v["needs_user_check"] else "")

    def _issues(self, s):
        st = s["status"]
        v = s["vision"]
        items = []
        for a in st["advisories"]:
            if a["type"] == "microsd_read_write_error":
                items.append("<tr><td>%s</td><td>오류 코드 <code>%s</code> 수신 (%s)</td><td>%s</td><td>%s</td></tr>" % (
                    badge("관측 사실", "info"), e(a["code"]),
                    e("현재 관측" if a["origin"] == "current_observation" else "마지막 관측"),
                    e(" / ".join(a["possible_causes"]) + " · 물리 고장·원격 실패와의 인과관계 미확정"), e(a["next_step"])))
            else:
                items.append("<tr><td>%s</td><td>%s</td><td>—</td><td>%s</td></tr>" % (
                    badge("규칙 판정", "info"), e(EVENT_KIND.get(a["type"], a["type"])), e(a["next_step"])))
        if v["level"]:
            items.append("<tr><td>%s</td><td>%s · 근거 프레임 %s</td><td>필라멘트 풀림·엉킴, 압출 이상(노즐 막힘은 영상으로 확정 불가)</td><td>장비 화면·카메라로 출력물과 노즐 주변을 확인하세요. 재개·취소는 사용자가 결정합니다.</td></tr>" % (
                badge(f"AI 소견 · {SOURCE.get(s['source'], s['source'])}", "warn"),
                e("이상 확인(반복 프레임)" if v["level"] == "anomaly" else "경고(단일 관측)"), e(", ".join(v["anomaly_frames"]))))
        if v["monitoring_state"] == "MONITORING_UNAVAILABLE":
            items.append("<tr><td>%s</td><td>감시 불가 · %s</td><td>카메라·분석 경로 장애</td><td>자동 제어 차단. 카메라 연결을 확인하세요.</td></tr>" % (
                badge("관측 장애", "bad"), e(v["monitoring_reason"])))
        if s["operating_state"] == "CONNECTION_LOST":
            items.append("<tr><td>%s</td><td>연결 유실 · 마지막 수신 %s</td><td>네트워크, NAS 경로, 프린터 전원(미확인)</td><td>자동 제어 차단. 재연결 후 새 상태와 현재 작업을 확인합니다.</td></tr>" % (
                badge("관측 장애", "bad"), e(st["last_received_at"])))
        p = st["pause"]
        if st["last_observed_job"]["state"] == "PAUSED":
            items.append("<tr><td>%s</td><td>장비 일시정지 · 지속 %s</td><td>—</td><td>일시정지 원인을 현장에서 확인하세요. 한 시점의 온도로 히터 동작을 확정하지 않습니다.</td></tr>" % (
                badge("관측 사실", "info"), e("%ss 관측" % num(p["observed_seconds"]) if p["observed_seconds"] is not None else "Unknown")))
        body = ("<table><tr><th>구분</th><th>관측 / 소견</th><th>원인 후보(가설)</th><th>다음 확인</th></tr>%s</table>" % "".join(items)
                if items else "<p class='note'>표시할 이상·장애 없음</p>")
        return "<section class='wide'><h2>이상·장애: 관측 사실 / 원인 후보 / 다음 확인</h2>%s</section>" % body

    def _control(self, s):
        c = s["control"]
        val = c["validation"]
        checks = "".join("<li class='%s'>%s — <span class='note'>%s</span></li>" % (
            "" if row["passed"] else "fail", e(row["label"]), e(row["detail"])) for row in val["checks"])
        a = c["attempt"]
        if a:
            detail = a.get("detail") or {}
            attempt = ("<table><tr><th>사건 ID</th><td><code>%s</code></td></tr><tr><th>선점 시각</th><td>%s (%s)</td></tr>"
                       "<tr><th>전송</th><td>%s · 고정 동작 <code>PAUSE</code> · 어댑터 %s</td></tr>"
                       "<tr><th>실제 상태 확인</th><td>%s · %s · 관측 %s</td></tr></table>") % (
                e(a["incident_id"]), e(a["claimed_at"]), e("이번 평가에서 선점" if c["attempt_source"] == "claimed_now" else "저장된 기록"),
                badge(TRANSPORT.get(a.get("transport")), {"accepted": "info", "failed": "bad"}.get(a.get("transport"), "unk")),
                e(a["adapter"]),
                badge(VERIFICATION.get(a.get("verification")), {"paused_observed": "ok", "failed": "bad"}.get(a.get("verification"), "warn")),
                e(detail.get("detail", "—")), e(a.get("verified_at") or "없음"))
        else:
            attempt = "<p class='note'>제어 시도 없음 · 알림만 유지</p>"
        return ("<section class='wide'><h2>조치(하네스): 검증 → 선점 → 전송 → 실제 상태 확인 %s</h2>"
                "<h3>결정론적 검증</h3><ul class='checks'>%s</ul><p class='note'>판정: <strong>%s</strong>%s</p>"
                "<h3>제어 시도 기록(사건당 최대 1회)</h3>%s"
                "<p class='note'>AI는 소견만 제시합니다. 실행기는 고정 동작 PAUSE만 허용하고, 통신 수락과 실제 상태 전환을 따로 기록합니다. 결과 미확인 시 자동 재전송하지 않습니다. 현재 등록된 어댑터는 <strong>%s</strong>이며 실기 어댑터는 없습니다. 실기 일시정지는 사용자 승인 후 감독되는 정상 출력에서만 검증합니다.</p></section>") % (
            badge("모의 제어" if c["control_path"] == "mock" else "제어 경로 없음", "info" if c["control_path"] == "mock" else "unk"),
            checks, "허용" if val["allowed"] else "차단(알림 전용 유지)",
            "" if val["allowed"] else " · 사유: " + e(", ".join(val["blocked_by"])), attempt, e(c["adapter_scope"]))

    def _events(self, s):
        rows = []
        for ev in s["events"]:
            d = ev["detail"]
            summary = d.get("detail") or d.get("meaning") or d.get("reason") or d.get("next_step") or ""
            if ev["kind"] == "validation":
                summary = ("허용" if d["allowed"] else "차단: " + ", ".join(d["blocked_by"])) + " · 자동 일시정지 %s" % ("켜짐" if d["auto_pause"] else "꺼짐")
            if ev["kind"] in ("anomaly_detected", "warning"):
                summary = "근거 프레임 %s · %s · %s" % (", ".join(d["evidence_frames"]), d["model"], d["note"])
            rows.append("<tr><td>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                e(ev["observed_at"] or "—"), e(ev["incident_id"]), e(EVENT_KIND.get(ev["kind"], ev["kind"])), e(summary),
                badge(SOURCE.get(ev["source"], ev["source"]), "info")))
        table = ("<table><tr><th>관측 시각</th><th>사건 ID</th><th>종류</th><th>내용</th><th>출처</th></tr>%s</table>" % "".join(rows)
                 if rows else "<p class='note'>이 작업의 저장된 사건 없음</p>")
        return ("<section class='wide'><h2>사건 타임라인(저장됨 · 재시작 후 유지)</h2>%s"
                "<p class='note'>같은 (사건, 종류, 내용)은 한 번만 저장됩니다. 사용자 점검 메모는 아래 작업 기록에 모델 소견과 분리해 남깁니다.</p></section>") % table

    def _job_record(self, s, scenario, auto_pause):
        job = s["job"]
        weather = self.store.job_weather(job["job_key"])
        weather_html = ""
        if weather:
            weather_html = ("<h3>점검에 사용한 외기 모델값</h3><p>%s · %s</p>%s%s" % (
                e(weather["location"]["label"]), e(weather["source"]), weather_readings(weather), weather_metadata(weather)))
        spools = self.store.list_spools()
        options = "<option value=''>— 선택 안 함 —</option>" + "".join(
            "<option value='%d' %s>#%d %s %s %s</option>" % (
                sp["id"], "selected" if job.get("spool_id") == sp["id"] else "", sp["id"],
                e(sp["maker"] or ""), e(sp["product"] or ""), e(sp["material"] or "")) for sp in spools)
        run = self.store._one("SELECT * FROM material_runs WHERE job_key=? ORDER BY id DESC LIMIT 1", (job["job_key"],))
        selector = "<label>스풀 연결<select name='spool_id'>%s</select></label>" % options
        linked = self.store.get_spool(job["spool_id"]) if job.get("spool_id") else None
        duration = "Unknown"
        if job.get("first_observed_at") and job.get("last_observed_at") and job["first_observed_at"] != job["last_observed_at"]:
            try:
                a = datetime.fromisoformat(job["first_observed_at"]); b = datetime.fromisoformat(job["last_observed_at"])
                duration = "관측 구간 %ss (시작·종료 시각 자체는 미확인)" % int((b - a).total_seconds())
            except ValueError:
                pass
        return ("<section class='wide'><h2>출력 후 기록: 작업 <code>%s</code></h2><dl class='kv'>"
                "<dt>작업 ID</dt><dd>%s</dd><dt>마지막 상태</dt><dd>%s · 진행 %s · 레이어 %s/%s</dd>"
                "<dt>관측 구간</dt><dd>%s ~ %s · %s</dd><dt>사용 스풀</dt><dd>%s</dd>"
                "<dt>결과 메모(사용자)</dt><dd>%s</dd><dt>점검 메모(사용자, 모델 소견과 분리)</dt><dd>%s</dd><dt>관련 사건 수</dt><dd>%d</dd></dl>"
                "<form class='inline' method='post' action='/jobs/annotate'><input type='hidden' name='job_key' value='%s'>"
                "<input type='hidden' name='scenario' value='%s'><input type='hidden' name='auto_pause' value='%s'>"
                "%s"
                "<label>결과 메모<input name='result_note' value='%s' placeholder='예: 출력 완료, 표면 양호'></label>"
                "<label>점검 메모<input name='user_check_note' value='%s' placeholder='예: 노즐 주변 필라멘트 엉킴 확인'></label>"
                "<div><button type='submit'>기록 저장</button></div></form>"
                "<p class='note'>실시간 출력의 스풀과 사용량은 필라멘트 탭에서 관리합니다. 결과가 화면에서 확인되지 않으면 Unknown으로 둡니다.</p>%s</section>") % (
            e(job["job_key"]), e(job["job_id"] or "Unknown"), e(JOB_STATE.get(job["last_state"])), e(num(job["progress_pct"], "%")),
            e(num(job["layer"])), e(num(job["total_layers"])), e(job["first_observed_at"] or "Unknown"), e(job["last_observed_at"] or "Unknown"),
            e(duration),
            e("#%d %s %s %s" % (linked["id"], linked["maker"] or "", linked["product"] or "", linked["material"] or "")) if linked else "연결 안 됨",
            e(job["result_note"] or "—"), e(job["user_check_note"] or "—"), len(s["events"]),
            e(job["job_key"]), e(scenario), "on" if auto_pause else "off", e(inventory.receipt(run, linked)) if run else selector, e(job["result_note"] or ""),
            e(job["user_check_note"] or ""), weather_html)

    def _environment(self):
        return ("<section><h2>환경 %s</h2><table><tr><th>외기 모델값</th><td>출력 전 점검 메뉴에서 조회</td></tr>"
                "<tr><th>실내 온습도</th><td>Unknown · 수동 입력 없음</td></tr><tr><th>보관함 온습도</th><td>Unknown · 수동 입력 없음</td></tr>"
                "<tr><th>AMS</th><td>Unknown · 미지원</td></tr></table>"
                "<p class='note'>외부 기상, 실내, 보관함은 서로 다른 데이터이며 서로 대체하지 않습니다.</p></section>") % badge("Unknown", "unk")

    def _hours(self, scenario, auto_pause):
        base = self.store.hour_baseline()
        observed = base["observed_seconds"] / 3600 if base else 0
        total = base["hours"] + observed if base else None
        current = ("<p><strong>%.2f시간</strong> · 기준값 %s시간 · 기준일 %s · 출처 %s</p><p>기준 저장 후 관측 %.2f시간</p>"
                   % (total, e(num(base["hours"])), e(base["as_of"]), e(base["source"]), observed)
                   if base else "<p>기록된 누적시간 기준값이 없습니다.</p>")
        return ("<section><h2>장비 사용시간</h2>%s"
                "<form class='inline' method='post' action='/hours'><input type='hidden' name='scenario' value='%s'><input type='hidden' name='auto_pause' value='%s'>"
                "<input type='hidden' name='expected_id' value='%s'>"
                "<label>현재 누적시간<input name='hours' type='number' step='any' min='0' value='%s' required></label>"
                "<label>기준일<input name='as_of' type='date' value='%s' required></label>"
                "<label>출처<input name='source' value='%s' maxlength='120' required></label><div><button type='submit'>%s</button></div></form>"
                "<p class='note'>저장한 현재 누적시간에 이후 연속으로 확인된 출력 시간만 더합니다.</p></section>") % (
                    current, e(scenario), "on" if auto_pause else "off", base["id"] if base else "",
                    f"{total:.2f}" if base else "", e(base["as_of"]) if base else "", e(base["source"]) if base else "사용자 입력",
                    "현재 누적시간 수정" if base else "현재 누적시간 등록")

    def _spools(self, scenario, auto_pause):
        rows = "".join("<tr><td>#%d</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            sp["id"], e(sp["maker"] or "정보 부족"), e(sp["product"] or "정보 부족"), e(sp["material"] or "정보 부족"), e(sp["color"] or "정보 부족"),
            e(sp["opened_on"] or "정보 부족"), e(sp["last_dried_on"] or "정보 부족"), e(sp["storage"] or "정보 부족"),
            e("%s g (%s)" % (num(sp["remaining_g"]), sp["remaining_source"] or "출처 없음") if sp["remaining_g"] is not None else "정보 부족"))
            for sp in self.store.list_spools())
        table = ("<table><tr><th>ID</th><th>제조사</th><th>제품</th><th>재질</th><th>색상</th><th>개봉일</th><th>마지막 건조</th><th>보관</th><th>잔량</th></tr>%s</table>" % rows
                 if rows else "<p class='note'>등록된 스풀 없음</p>")
        hidden = "<input type='hidden' name='scenario' value='%s'><input type='hidden' name='auto_pause' value='%s'>" % (e(scenario), "on" if auto_pause else "off")
        return ("<section class='wide'><h2>필라멘트 스풀</h2>%s<h3>스풀 등록</h3><form class='inline' method='post' action='/spools'>%s"
                "<label>제조사<input name='maker'></label><label>제품<input name='product'></label>"
                "<label>재질<input name='material' placeholder='예: PLA'></label><label>색상<input name='color'></label>"
                "<label>개봉일<input name='opened_on' type='date'></label><label>마지막 건조<input name='last_dried_on' type='date'></label>"
                "<label>보관 방식<input name='storage' placeholder='예: 밀봉과 제습제'></label>"
                "<label>잔량(g)<input name='remaining_g' type='number' step='1' min='0'></label>"
                "<label>잔량 출처<input name='remaining_source' placeholder='예: 저울'></label>"
                "<label>메모<input name='note'></label><div><button type='submit'>스풀 등록</button></div></form>"
                "<p class='note'>입력하지 않은 항목은 정보 부족으로 표시합니다. 스풀과 사용량을 연결하면 완료 확인 후 한 번 차감합니다.</p></section>") % (table, hidden)

    def _maintenance(self, scenario, auto_pause):
        history = self.store.maintenance_by_part()
        groups = []
        for part, entries in history.items():
            replacement = latest_replacement(entries)
            last_change = "최근 교체 " + maintenance_datetime(replacement) if replacement else "교체 기록 없음"
            rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                e(maintenance_datetime(entry)), e(entry["kind"]),
                e("%s h (%s)" % (num(entry["hours_at"]), entry["hours_source"] or "출처 없음")
                  if entry["hours_at"] is not None else "미기록"),
                e(entry["related_incident_id"] or "—"), e(entry["note"] or "—")) for entry in entries)
            groups.append(("<details open><summary>%s · %s</summary><div class='table-scroll'>"
                           "<table><thead><tr><th>작업 일시</th><th>유형</th><th>당시 누적시간</th><th>관련 사건</th><th>메모</th>"
                           "</tr></thead><tbody>%s</tbody></table></div></details>") % (e(part), e(last_change), rows))
        part_names = dict.fromkeys((*MAINTENANCE_PARTS, *history))
        parts = "".join("<option value='%s'></option>" % e(part) for part in part_names)
        kinds = "".join("<option>%s</option>" % e(k) for k in MAINTENANCE_KINDS)
        hidden = "<input type='hidden' name='scenario' value='%s'><input type='hidden' name='auto_pause' value='%s'>" % (e(scenario), "on" if auto_pause else "off")
        return ("<section class='wide' id='maintenance-records'><h2>부품별 정비 이력</h2>%s<h3>정비 기록 추가</h3>"
                "<form class='inline' method='post' action='/maintenance'>%s"
                "<label>부품명<input name='part' list='maintenance-parts' maxlength='120' placeholder='기존 부품 선택 또는 새 이름 입력' required>"
                "<datalist id='maintenance-parts'>%s</datalist></label><label>유형<select name='kind'>%s</select></label>"
                "<label>작업일<input name='performed_on' type='date'></label><label>작업 시각<input name='performed_time' type='time'></label>"
                "<label>당시 누적시간<input name='hours_at' type='number' step='0.1' min='0'></label>"
                "<label>시간 출처<input name='hours_source'></label><label>관련 사건 ID<input name='related_incident_id'></label>"
                "<label>조치 내용<input name='note'></label><div><button type='submit'>정비 기록 저장</button></div></form>"
                "<p class='note'>작업 날짜를 모르면 당시 누적시간을 입력하세요.</p></section>") % (
                    "".join(groups) or "<p class='note'>정비 기록 없음</p>", hidden, parts, kinds)

    def _jobs_list(self, scenario, auto_pause=False, month=None):
        live = scenario in LIVE_SCENARIOS
        months, groups = by_month(j for j in self.store.list_jobs() if (j["source"] in LIVE_SOURCES) == live)
        selected = select_month(month, months)
        tabs = "".join("<a href='%s'%s>%s <span class='note'>(%d)</span></a> " % (
            e(view_url(scenario, auto_pause, "jobs", month=m["token"])),
            " aria-current='page'" if m["token"] == selected else "", e(m["label"]), m["count"]) for m in months)
        rows = "".join("<tr><td>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            e(job_time(j).strftime("%Y-%m-%d %H:%M") if job_time(j) else "날짜 미확인"),
            e(j["job_key"]), badge(SOURCE.get(j["source"], j["source"]), "info"), e(j["job_id"] or "Unknown"), e(JOB_STATE.get(j["last_state"])),
            e(j["last_observed_at"] or "Unknown"), e("#%s" % j["spool_id"] if j["spool_id"] else "—"), e(j["result_note"] or "—"))
            for j in groups.get(selected, []))
        return ("<section class='wide'><h2>작업 기록 목록</h2>%s%s</section>" % (
            "<nav class='month-tabs' aria-label='작업 월 선택'>%s</nav>" % tabs if tabs else "",
            "<h3>%s</h3><table><tr><th>작업 시각(KST)</th><th>작업 키</th><th>출처</th><th>작업 ID</th><th>마지막 상태</th><th>마지막 관측</th><th>스풀</th><th>결과 메모</th></tr>%s</table>"
            "<p class='note'>작업 시각은 저장된 시작 관측, 없으면 마지막 관측 기준입니다(Asia/Seoul).</p>" % (e(month_label(selected)), rows)
            if rows else "<p class='note'>기록 없음</p>"))

    def _live_empty(self):
        return ("<section class='wide'><h2>Live 입력 없음</h2><p>정규화 관측 문서가 아직 없습니다. "
                "<a href='%s'>설정에서 정규화 JSON 입력</a></p></section>") % e(view_url("live", False, "settings"))

    def _live_form(self):
        separation = ("<p class='note'><strong>LAN 직접 수신이 구성돼 있습니다.</strong> 여기에 넣는 수동 JSON은 별도의 'Live · 정규화 입력' "
                      "기록으로만 평가되며, LAN 수신 화면·작업 기록의 접속 근거로 쓰이지 않습니다.</p>") if self.link else ""
        return ("<section class='wide'><h2>Live 정규화 입력(경계 재사용)</h2>" + separation +
                "<p class='note'>CLI <code>live</code> 모드와 같은 형식입니다. 자격 증명·원시 응답은 넣지 마세요. 입력 문서가 보고한 접속 상태는 그 문서의 주장으로만 표시되며, 이 서버는 NAS·P1S 연결을 시도하거나 성공으로 표시하지 않습니다.</p>"
                "<form class='inline' method='post' action='/live' style='grid-template-columns:1fr'>"
                "<label>정규화 상태 JSON<textarea name='document' rows='8' required></textarea></label>"
                "<div><button type='submit'>정규화 문서 평가</button> "
                "<a href='%s'>Live 화면으로</a></div></form></section>") % e(view_url("live", False))

    # ---- form handlers ----------------------------------------------------
    def handle_post(self, path, form):
        scenario = form.get("scenario", DEFAULT_SCENARIO)
        scenario = scenario if scenario in CATALOGUE else DEFAULT_SCENARIO
        auto = form.get("auto_pause", "off") == "on"
        if path == "/supplies":
            tab = "materials"
            try:
                data = json.loads(form.get("payload", ""))
                if isinstance(data, dict) and data.get("op") == "service":
                    tab = "maintenance"
                supplies.save(self.store, data)
            except (TypeError, ValueError, RecursionError):
                return view_url(scenario, auto, tab, msg="저장할 수 없습니다. 최신 값과 공급 위치를 확인하세요.", msg_level="warn")
            return view_url(scenario, auto, tab, msg="저장했습니다.")
        if path == "/vision/normal":
            if self.mark_vision_normal(form.get("incident_id")):
                return view_url("lan", False, "print", msg="정상 확인을 저장하고 이 사건의 알림을 종료했습니다.")
            return view_url("lan", False, "print", msg="작업 또는 경고가 바뀌었습니다.", msg_level="warn")
        if path == "/vision/forget":
            with self._vision_review_lock:
                self.store.forget_example(self._printer_key())
                self._reference_failed = False
            return view_url("lan", False, "settings", msg="저장된 정상 예시를 삭제했습니다.")
        if path == "/microsd/checks":
            device_key = self._printer_key()
            if scenario != "lan" or not device_key or form.get("device_key") != device_key:
                return view_url("lan", False, "preflight", msg="등록된 프린터의 점검 화면을 다시 열어 주세요.", msg_level="warn")
            read, write = form.get("read"), form.get("write")
            if not read and not write:
                return view_url("lan", False, "preflight", msg="읽기 또는 쓰기 확인 결과를 선택해 주세요.", msg_level="warn") + "#microsd-checks"
            self.store.save_microsd_checks(device_key, read=read, write=write)
            return view_url("lan", False, "preflight", msg="microSD 확인 결과를 기록했습니다.") + "#microsd-checks"
        elif path == "/spools":
            self.store.add_spool(**{k: form.get(k) for k in ("maker", "product", "material", "color", "opened_on",
                                                             "last_dried_on", "storage", "remaining_g", "remaining_source", "note")})
            view, message = "materials", "스풀을 등록했습니다."
        elif path == "/maintenance":
            self.store.add_maintenance(**{k: form.get(k) for k in ("part", "kind", "performed_on", "performed_time", "hours_at", "hours_source",
                                                                   "note", "related_incident_id")})
            view, message = "maintenance", "정비 기록을 저장했습니다."
        elif path == "/hours":
            expected = form.get("expected_id")
            try:
                self.store.save_hour_baseline(form.get("hours"), form.get("as_of"), form.get("source"),
                                              expected_id=int(expected) if expected else None)
            except HourBaselineConflict:
                return view_url(scenario, auto, "maintenance", msg="다른 화면에서 사용시간을 수정했습니다. 최신 값을 확인해 주세요.",
                                msg_level="warn")
            view, message = "maintenance", "현재 누적 사용시간을 저장했습니다."
        elif path == "/jobs/annotate":
            self.store.annotate_job(form.get("job_key"), spool_id=form.get("spool_id") or None,
                                    result_note=form.get("result_note", ""), user_check_note=form.get("user_check_note", ""),
                                    clear_spool="spool_id" in form and not form.get("spool_id"))
            view, message = "jobs", "작업 기록을 저장했습니다."
        elif path == "/weather/location":
            self.store.set_weather_location(form.get("label"), form.get("latitude"), form.get("longitude"))
            view, message = "preflight", "외기 지역을 저장했습니다."
        elif path == "/weather/clear":
            self.store.clear_weather_location()
            view, message = "settings", "외기 지역 등록을 해제했습니다."
        elif path == "/weather/record":
            weather = self.weather.snapshot()
            job = self._weather_job(self.state(scenario, False))
            if not job or job["job_key"] != form.get("job_key") or weather["state"] != "fresh":
                return view_url(scenario, auto, "preflight", msg="현재 작업과 최신 외기 값을 다시 확인해 주세요.", msg_level="warn")
            if weather["observation"]["fetched_at"] != form.get("fetched_at"):
                return view_url(scenario, auto, "preflight", msg="외기 값이 갱신됐습니다. 새 값을 확인해 주세요.", msg_level="warn")
            saved = self.store.save_job_weather(job["job_key"], weather["observation"])
            view, message = "jobs", "외기 모델값을 작업 기록에 추가했습니다." if saved else "이 작업의 외기 값이 이미 기록돼 있습니다."
        elif path in {"/printer/register", "/printer/retry", "/printer/remove"}:
            setup = self.printer_setup
            try:
                if not setup or not setup.supported:
                    raise PrinterSetupError("unsupported")
                if path == "/printer/register":
                    setup.register(form.get("host", ""), form.get("serial", ""), form.get("access_code", ""),
                                   form.get("camera") == "on")
                    message = "연결 정보를 저장했습니다."
                elif path == "/printer/retry":
                    setup.retry()
                    message = "프린터 연결을 다시 시작했습니다."
                else:
                    setup.remove()
                    message = "프린터 등록을 해제했습니다."
            except PrinterSetupError as error:
                return (view_url("lan", False, "settings", msg=str(error), msg_level="warn")
                        + "#printer-connection")
            return view_url("lan", False, "settings", msg=message) + "#printer-connection"
        elif path == "/camera/vision":
            if scenario not in {"live", "lan"}:
                return None
            view = "print" if form.get("view") == "print" else "dashboard"
            camera = self.camera
            frame = camera.latest_frame() if camera else None
            if frame is None:
                return view_url(scenario, False, view, msg="최신 카메라 프레임을 기다린 뒤 다시 테스트하세요.", msg_level="warn")
            if self._vision_lock.acquire(blocking=False):
                try:
                    Thread(target=self._analyze_camera, args=(camera, frame), daemon=True).start()
                except RuntimeError:
                    self._vision_lock.release()
                    return view_url(scenario, False, view, msg="Vision 테스트를 시작하지 못했습니다.", msg_level="warn")
            return view_url(scenario, False, view) + "#camera-panel"
        elif path == "/live":
            document = normalize_live_document(json.loads(form.get("document", "")))
            self.store.save_live_document(document)
            view, scenario, auto = "dashboard", "live", False
            message = "정규화 문서를 저장하고 평가했습니다. 수신 경로 자체의 검증은 별도입니다."
        elif path == "/mock/reset":
            self.store.clear_mock_records()
            view, message = "settings", "모의 출처의 사건·제어 시도 기록을 삭제했습니다."
        elif path == "/studio/open":
            # Fixed action: no path, command or argument from the form reaches the launcher.
            result = self.studio.open_app()
            view = form.get("view", "dashboard")
            query = {"msg": result.message}
            if not result.ok:
                query["msg_level"] = "warn"
            return view_url(scenario, auto, view if view in VIEWS else "dashboard", **query)
        else:
            return None
        return view_url(scenario, auto, view, msg=message)


class Handler(BaseHTTPRequestHandler):
    app = None  # set by make_server
    scope = ""

    def _route(self):
        key, path = split_path(self.requestline.split()[1])
        primary = type(self).app
        self.app = primary if key == "main" else primary.fleet.get(key) if primary.fleet else None
        if self.app is None or not path or not path.startswith("/") or path.startswith("//"):
            self._send(HTTPStatus.NOT_FOUND, "<p>등록되지 않은 프린터입니다. <a href='/'>첫 프린터 열기</a></p>")
            return None
        self.scope = prefix(key)
        return urlsplit(path)

    server_version = "PrintGuardianMVP/0.1"

    def log_message(self, fmt, *args):  # quiet by default; no request bodies are logged
        pass

    def _local_host(self):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "").lower()
        addresses = {"127.0.0.1", "localhost", "[::1]"}
        accepted = {f"{address}:{port}" for address in addresses}
        if port == 80:
            accepted.update(addresses)
        return host if host in accepted else None

    def _send(self, status, body, content_type="text/html; charset=utf-8", headers=None):
        if self.scope and content_type.startswith("text/html"):
            # Scope links, form targets and live camera requests. Picker option values
            # deliberately remain absolute so users can return to the primary.
            body = re.sub(r"""((?:href|action|src|data-refresh)=['"]|fetch\(['"]|\.src = ['"])/(?!/)""",
                          r"\1" + self.scope + "/", body)
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        if self._local_host() is None:
            self._send(HTTPStatus.FORBIDDEN, "<p>로컬 대시보드 주소로 접근하세요.</p>")
            return
        url = self._route()
        if url is None:
            return
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        scenario = query.get("scenario", DEFAULT_SCENARIO)
        auto = query.get("auto_pause", "off") == "on"
        try:
            if url.path == "/":
                self._send(HTTPStatus.OK, self.app.render(scenario, auto, query.get("msg"),
                                                          "warn" if query.get("msg_level") == "warn" else "ok",
                                                          view=query.get("view", "dashboard"), month=query.get("month")))
            elif url.path == "/assets/printowl.svg":
                self._send(HTTPStatus.OK, BRAND_ASSET.read_bytes(), "image/svg+xml",
                           {"Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff"})
            elif url.path == "/ui/overview" and scenario in {"live", "lan"}:
                self._send(HTTPStatus.OK, render_overview(self.app.state(scenario, False)))
            elif url.path == "/ui/print-status" and scenario in {"live", "lan"}:
                state = self.app.state(scenario, False)
                data = mobile_snapshot(state)
                self._send(HTTPStatus.OK, self.app._vision_card(state) + render_print_status(data, overview_alert(state, data["status_fresh"])))
            elif url.path == "/ui/printer-diagnostics":
                self._send(HTTPStatus.OK, self.app.printer_diagnostics())
            elif url.path == "/ui/storage":
                self._send(HTTPStatus.OK, self.app._preflight(self.app._lan_state(read_only=True)))
            elif url.path == "/api/printers" and self.app.fleet:
                self._send(HTTPStatus.OK, json.dumps(self.app.fleet.directory()), "application/json; charset=utf-8")
            elif url.path == "/api/live-link":
                snapshot = self.app.link_snapshot()
                # Current connection state and last report receipt are separate top-level facts.
                self._send(HTTPStatus.OK, json.dumps({"connection": snapshot.get("connection"),
                                                      "last_report": snapshot.get("last_report"),
                                                      "snapshot": snapshot, "rows": link_rows(snapshot)},
                                                     ensure_ascii=False, indent=2, default=str),
                           "application/json; charset=utf-8")
            elif url.path == "/vision/evidence.jpg":
                jpeg = self.app.vision_evidence(query.get("incident"))
                self._send(HTTPStatus.OK if jpeg else HTTPStatus.NOT_FOUND, jpeg or b"", "image/jpeg",
                           {"Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff"})
            elif url.path == "/api/camera":
                self._send(HTTPStatus.OK, json.dumps(self.app.camera_status(), ensure_ascii=False),
                           "application/json; charset=utf-8", {"Cross-Origin-Resource-Policy": "same-origin"})
            elif url.path == "/camera/frame.jpg":
                camera = self.app.camera
                frame = camera.latest_frame() if camera else None
                if frame is None or query.get("frame") != frame.frame_id:
                    self._send(HTTPStatus.NOT_FOUND, "")
                else:
                    self._send(HTTPStatus.OK, frame.jpeg, "image/jpeg",
                               {"Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff"})
            elif url.path == "/api/state":
                state = self.app.state(scenario, auto)
                self._send(HTTPStatus.OK, json.dumps(state, ensure_ascii=False, indent=2, default=str),
                           "application/json; charset=utf-8")
            elif url.path == "/api/scenarios":
                body = [{"name": name, "title": meta["title"], "source": meta["source"], "group": meta["group"]}
                        for name, meta in CATALOGUE.items()]
                self._send(HTTPStatus.OK, json.dumps(body, ensure_ascii=False, indent=2), "application/json; charset=utf-8")
            elif url.path == "/healthz":
                self._send(HTTPStatus.OK, json.dumps({"ok": True, "release": __version__, "real_device": False,
                                                      "lan_link": self.app.link_snapshot()["state"],
                                                      "scout": self.app.scout.status if self.app.scout else "off",
                                                      "video": self.app.recorder.status if self.app.recorder else "off",
                                                      "video_bytes": self.app.recorder.video_bytes if self.app.recorder else 0,
                                                      "issue": self.app.recorder.issue if self.app.recorder else None,
                                                      "qwen": self.app.recorder.qwen
                                                      if self.app.recorder else "off"}),
                           "application/json; charset=utf-8")
            else:
                self._send(HTTPStatus.NOT_FOUND, "<p>없는 경로입니다. <a href='/'>대시보드</a></p>")
        except Exception:  # noqa: BLE001 - surface the failure without leaking input bodies
            traceback.print_exc()
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, "<p>처리 중 오류가 발생했습니다. 서버 로그를 확인하세요.</p>")

    def do_POST(self):
        host = self._local_host()
        origin = self.headers.get("Origin")
        url = self._route()
        if url is None:
            return
        if not request_allowed(host, origin, url.path):
            self._send(HTTPStatus.FORBIDDEN, "<p>다른 주소에서 보낸 저장 요청은 처리할 수 없습니다.</p>")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self._send(HTTPStatus.BAD_REQUEST, "<p>잘못된 요청 길이입니다.</p>")
            return
        if url.path == "/vision/failure":
            if (not 0 < length <= failure_cases.MAX_BODY or self.headers.get_all("Transfer-Encoding")
                    or len(self.headers.get_all("Content-Length", [])) != 1
                    or self.headers.get_content_type() != "application/json"):
                self._send(400, "")
                return
            try:
                receipt = self.app.register_failure(json.loads(self.rfile.read(length)))
            except (ValueError, TypeError, RecursionError):
                self._send(400, "")
            except sqlite3.Error:
                self._send(503, "")
            else:
                self._send(200 if receipt else 409, json.dumps(receipt), "application/json")
            return
        if length > MAX_BODY:
            self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "<p>입력이 너무 큽니다.</p>")
            return
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        form = {k: v[-1] for k, v in parse_qs(raw, keep_blank_values=True).items()}
        try:
            if self.app.fleet and url.path in {"/printer/add", "/printer/register", "/printer/retry", "/printer/remove"}:
                level = "ok"
                try:
                    key, message = self.app.fleet.manage(self.app, url.path, form)
                except (PrinterSetupError, sqlite3.Error, OSError) as exc:
                    key = self.app.printer_id if self.app.fleet.get(self.app.printer_id) else "main"
                    message = str(exc) if isinstance(exc, PrinterSetupError) else "프린터 정보를 저장할 수 없습니다."
                    level = "warn"
                location = prefix(key) + view_url("lan", False, "settings", msg=message, msg_level=level)
            else:
                location = self.app.handle_post(url.path, form)
                if location:
                    location = self.scope + location
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            self._send(HTTPStatus.BAD_REQUEST, "<p>입력을 처리할 수 없습니다: %s</p><p><a href='/'>대시보드</a></p>"
                       % e(exc.__class__.__name__))
            return
        if location is None:
            self._send(HTTPStatus.NOT_FOUND, "<p>없는 경로입니다.</p>")
            return
        self._send(HTTPStatus.SEE_OTHER, "", headers={"Location": location})


def make_server(store, host="127.0.0.1", port=8765, **options):
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("the dashboard only binds to loopback")

    class BoundHandler(Handler):
        app = App(store, **options)

    return ThreadingHTTPServer((host, port), BoundHandler)


def serve(db_path, host="127.0.0.1", port=8765, *, lan_config=None, secret=None, open_browser=False, camera_enabled=False,
          remote_config=None, on_ready=None, on_notice=None):
    """Run the dashboard. With ``lan_config`` and ``secret`` a read-only LAN link runs alongside."""
    from guardian.live_link import LiveLink  # local import keeps the offline dashboard import light
    from guardian.p1s_camera import CameraLink

    store = Store(db_path)
    link = camera = server = setup = remote = remote_thread = app = push_thread = None
    fleet = native_push = ntfy_push = push_service = web_push_service = None
    push_stopping = Event()
    receiver = movie_thread = scout_thread = None
    try:
        link = LiveLink(lan_config, secret, store) if lan_config is not None else None
        if camera_enabled and link:
            camera = CameraLink(lan_config, secret)
        setup = PrinterSetup(store) if lan_config is None else None
        server = make_server(store, host, port, link=link, camera=camera, printer_setup=setup)
        app = server.RequestHandlerClass.app
        fleet = PrinterFleet(app)
        if remote_config:
            from guardian.remote_read import make_remote_server
            from guardian.push_monitor import watch_push
            from guardian.native_push import NativePush
            from guardian.ntfy_push import NtfyPush
            from guardian.web_push import WebPush

            if str(db_path) != ":memory:":
                try:
                    database = Path(db_path).resolve()
                    native_push = NativePush.from_config(database.with_suffix(".apns.json"), database.with_suffix(".apns"))
                except (OSError, ValueError, RuntimeError, sqlite3.Error):
                    if on_notice:
                        on_notice("잠금 화면 알림을 시작할 수 없습니다. 서버의 APNs 설정을 확인해 주세요.")
                    else:
                        print("잠금 화면 알림을 시작할 수 없습니다.", flush=True)
                try:
                    ntfy_push = NtfyPush.from_config(database.with_suffix(".ntfy.json"), database.with_suffix(".ntfy.sqlite3"))
                except (OSError, ValueError, sqlite3.Error):
                    if on_notice:
                        on_notice("ntfy 설정을 확인하세요.")
                    else:
                        print("ntfy 설정을 확인하세요.", flush=True)

                try:
                    web_push_service = WebPush.open(database.with_suffix(".webpush"))
                except (ImportError, OSError, ValueError, RuntimeError, sqlite3.Error):
                    if on_notice:
                        on_notice("웹 푸시를 시작할 수 없습니다. 서버의 알림 구성을 확인하세요.")

            try:
                remote = make_remote_server(snapshot=app.remote_snapshot, frame=app.remote_frame, views=app.remote_view,
                                            register_spool=app.store.register_remote_spool, supply_store=app.store,
                                            save_hours=app.store.save_hour_baseline,
                                            register_maintenance=app.store.register_remote_maintenance,
                                            update_maintenance=app.store.update_maintenance,
                                            register_failure=app.register_failure,
                                            mark_vision_normal=app.mark_vision_normal, evidence=app.vision_evidence,
                                            native_push=native_push, ntfy_push=ntfy_push, web_push_service=web_push_service,
                                            fleet=fleet, **remote_config)
            except (OSError, ValueError) as error:
                if isinstance(error, OSError) and error.errno == errno.EADDRINUSE:
                    message = "원격 연결 포트가 이미 사용 중입니다. Mac 대시보드는 열 수 있습니다."
                else:
                    message = "원격 연결을 시작할 수 없습니다. 원격 설정을 확인해 주세요."
                if on_notice:
                    on_notice(message)
                else:
                    print(message, flush=True)
            if remote:
                remote_thread = Thread(target=remote.serve_forever, daemon=True, name="printowl-remote-monitor")
                remote_thread.start()
                push_service = ntfy_push if ntfy_push is not None else native_push
                if ntfy_push is None and native_push is not None:
                    app.push_delivery = native_push.delivered_slots
                if push_service is not None:
                    app.push_sends = push_service.sent_slots

        if setup:
            setup.start_saved()
        address = "http://%s:%d/" % (host, server.server_address[1])
        if link:
            cfg = lan_config.public()
            print("%s · 대시보드: %s · 저장소: %s · P1S LAN 읽기 전용 수신 %s:%s (TLS 이름 %s) · 제어 없음 · 화면: %s?scenario=lan"
                  % (APP_NAME, address, db_path, cfg["host"], cfg["port"], cfg["tls_name"], address), flush=True)
            link.start()
        else:
            status = "P1S 연결 상태 확인 중" if setup and setup.active()[0] else "프린터 미연결"
            print("%s · 대시보드: %s · 저장소: %s · %s" % (APP_NAME, address, db_path, status), flush=True)
        if camera:
            camera.start()
        if sys.platform == "win32" and camera:
            from guardian.recording import Recorder
            location = Path(__file__).resolve().parent.parent / "recording-path.txt"
            if location.with_name("obico.onnx").is_file():
                from guardian.fast_vision import Scout
                app.scout = Scout(app)
                app.auto_vision.interval = 300
                scout_thread = Thread(target=app.scout.run, args=(push_stopping,), daemon=True, name="printowl-scout")
            if location.is_file():
                app.recorder = Recorder(app, location.read_text(encoding="utf-8-sig").strip())
                app.auto_vision.report = app.recorder.report
                app.auto_vision.compare = app._analyze_automatically
                movie_thread = Thread(target=app.recorder.run, args=(push_stopping,), daemon=True, name="printowl-video")
                movie_thread.start()
        if scout_thread:
            scout_thread.start()
        app.auto_vision.start()
        fleet.restore()
        from guardian.push_monitor import watch_push
        push_thread = Thread(target=watch_push, args=(push_service, app.remote_snapshot, push_stopping),
                             kwargs={"fleet": fleet, "web_push": web_push_service if remote else None},
                             daemon=True, name="printowl-push")
        push_thread.start()
        if sys.platform == "win32" and lan_config is not None:
            from guardian import drybox
            receiver = Thread(target=drybox.run, args=(store, push_stopping), daemon=True, name="printowl-ble")
            receiver.start()
        if on_ready:
            on_ready(server.server_address[1])
        if open_browser:
            browser_url = address + ("?scenario=lan&view=print" if link else "")
            Thread(target=webbrowser.open, args=(browser_url,), daemon=True).start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        push_stopping.set()
        if scout_thread:
            scout_thread.join(timeout=4)
        if movie_thread:
            movie_thread.join(timeout=4)
        if receiver:
            receiver.join(timeout=4)
        if push_thread:
            push_thread.join(timeout=8)
        if remote_thread:
            remote.shutdown()
            remote_thread.join()
        if remote:
            remote.server_close()
        if fleet:
            fleet.close()
        if web_push_service:
            web_push_service.close()
        if native_push:
            native_push.close()
        if app:
            app.auto_vision.stop()
        if setup:
            setup.stop()
        if camera:
            camera.stop()
        if link:
            link.stop()
        if server is not None:
            server.server_close()
        store.close()
