"""Background read-only P1S LAN link feeding the existing judgement path.

Flow per received report::

    MQTT report → ReportState (partial merge) → normalized observation
    → guardian.live_input.normalize_live_document (same boundary as manual Live)
    → guardian.harness.run (same path as mock/replay) → SQLite job/incident records

The link separates three facts that must not be merged (FR-25, AT-22):

* the TLS/MQTT session was established (``session_started_at``),
* a new status report was actually received (``last_report_at``), and
* the evaluated freshness of that report (``freshness``).

A session without a report never produces a ``connected`` observation, and a
dropped session appends a ``disconnected`` marker so the evaluator turns the
last values stale instead of presenting them as current. Evaluation runs in
this thread, so job and alert records are kept even when no page is open.
Auto-pause is always off and no control adapter exists here (알림 전용).
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import socket
import threading
import time

from guardian import inventory
from guardian import harness
from guardian.live_input import normalize_live_document
from guardian.p1s_lan import (
    MQTT_USERNAME, LinkError, MqttSession, ReportState, classify_exception, decode_report, open_tls_socket,
)


SOURCE = "live-lan"
SCENARIO = "lan"
TITLE = "Live · P1S LAN 직접 수신(읽기 전용)"
WINDOW = 240
LINK_STATES = {
    "not_configured": "미구성",
    "stopped": "중지됨",
    "connecting": "연결 시도 중",
    "awaiting_report": "MQTT 구독 완료 · 새 상태 보고 대기",
    "receiving": "상태 보고 수신 중",
    "retry_wait": "연결 끊김 · 재시도 대기",
    "blocked": "차단됨 · 설정 확인 필요",
}


# Temperature-hold alerts are withheld on the LAN path: P1 reports only changed fields, so the
# same cached nozzle/bed value is repeated in every observation and would look like a sustained
# measurement. Re-enable only after the device is shown to resend those fields (real repeats).
# Pause duration stays: it is bounded by an unbroken session and the evaluator's sample gaps.
LAN_RULES = {"pause_after": 30, "hot_nozzle": None, "hot_bed": None}
TEMPERATURE_HOLD_NOTE = "유보 · LAN 보고는 바뀐 값만 오므로 반복 기입된 온도를 실측 유지 근거로 쓰지 않음"


def utc_now():
    return datetime.now(timezone.utc)


def alert_line(result):
    """One line naming what the user should check now (FR-07), from a harness result.

    Observed facts and next steps come from the shared evaluator; nothing is inferred here.
    """
    status = result["status"]
    items = []
    if result["operating_state"] == "CONNECTION_LOST":
        items.append("연결 유실 · 마지막 수신 %s 값은 최신이 아님 → 프린터 전원과 네트워크를 확인하세요"
                     % (status["last_received_at"] or "Unknown"))
    for advisory in status["advisories"]:
        if advisory["type"] == "microsd_read_write_error":
            items.append("microSD 오류 %s 관측 → %s" % (advisory["code"], advisory["next_step"]))
        elif advisory["type"] == "prolonged_pause":
            items.append("장시간 일시정지 → %s" % advisory["next_step"])
        else:
            items.append(advisory["next_step"])
    if not items and status["current_job_state"] == "unknown":
        items.append("장비 상태 Unknown → Bambu Studio 장치 화면에서 현재 상태를 확인하세요")
    if not items:
        return "확인할 알림 없음 · 자동 제어 없음(알림 전용)"
    return " / ".join(items) + " · 재개·취소는 사용자가 결정"


class LiveLink:
    """One printer, one background reader thread, read-only."""

    def __init__(self, config, secret, store, *, connector=None, now=None, monotonic=None,
                 max_age=30, rules=None, eval_interval=5.0, window=WINDOW):
        self.config = config
        self._secret = secret  # never copied into snapshots, documents, logs or the store
        self.store = store
        self._connector = connector or open_tls_socket
        self._now = now or utc_now
        self._monotonic = monotonic or time.monotonic
        self.max_age = max_age
        self.rules = dict(rules or LAN_RULES)
        self.eval_interval = eval_interval
        self.window = window
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        # Serializes store writes with shutdown: once ``_store_closed`` is set under this
        # gate, the reader thread never touches the store again (serve() closes it next).
        self._store_gate = threading.Lock()
        self._store_closed = False
        self._active_sock = None
        self.report_state = ReportState()
        self._new_inventory_session = True
        self.state = "stopped"
        self.state_since = None
        self.error = None
        self.session_started_at = None
        self.last_report_at = None
        self._printing_since = None
        self.reports_total = 0
        self.reports_invalid = 0      # undecodable JSON or a report that failed normalization
        self.reports_ignored = 0      # print={} / no known valid field: no new observation time
        self.retained_ignored = 0     # retained broker copies: never fresh evidence
        self.internal_errors = 0      # unexpected handler/evaluator errors absorbed by the thread
        self.sessions = 0
        self.last_evaluated_at = None
        self.last_evaluation = None
        self._last_eval_mono = None
        self.observations = self._restore()

    # ---- persistence ----------------------------------------------------
    def _restore(self):
        """Reload the last saved observations. A restart is an interruption."""
        saved = self.store.latest_link_document(self.config.device_id)
        rows = list((saved or {}).get("observations") or [])
        if rows and "received_at" in rows[-1]:
            rows.append({"local_access": "unknown"})
        return rows[-self.window:]

    def _save(self):
        self.store.save_link_document(self.config.device_id, self.document())

    # ---- document and evaluation ---------------------------------------
    def document(self):
        with self._lock:
            observations = copy.deepcopy(self.observations)
        normalized = normalize_live_document({"device_id": self.config.device_id, "observations": observations})
        normalized.update({
            "source": SOURCE, "scenario": SCENARIO, "title": TITLE,
            # No camera path is implemented: monitoring stays Unknown, not "normal".
            "camera": {"available": None, "source": SOURCE, "frames": []},
        })
        return normalized

    def evaluate(self, at=None):
        """Run the shared harness on the current document and keep its records.

        Returns None without touching the store after ``stop`` closed the gate.
        """
        at = at or self._now()
        document = self.document()
        if not document["observations"]:
            return None
        with self._store_gate:
            if self._store_closed:
                return None
            result = harness.run(document, self.store, mode="live", at=at, max_age=self.max_age,
                                 auto_pause=False, rules=self.rules)
            self._save()
        with self._lock:
            self.last_evaluated_at = at.isoformat()
            self.last_evaluation = {"operating_state": result["operating_state"],
                                    "freshness": result["status"]["freshness"], "job_key": result["job_key"],
                                    "alert": alert_line(result)}
            self._last_eval_mono = self._monotonic()
        return result

    def _evaluation_due(self):
        return self._last_eval_mono is None or self._monotonic() - self._last_eval_mono >= self.eval_interval

    def _append(self, row):
        with self._lock:
            self.observations.append(row)
            del self.observations[:-self.window]

    def _mark_interrupted(self, access):
        """Record a link interruption once after the last received report."""
        with self._lock:
            if self.observations and "received_at" in self.observations[-1]:
                self.observations.append({"local_access": access})
                del self.observations[:-self.window]
                return True
        return False

    # ---- report handling --------------------------------------------------
    def handle_payload(self, payload, at=None):
        """Merge one report payload. Returns True if it produced a new observation."""
        at = at or self._now()
        report = decode_report(payload)
        with self._lock:
            if report is None:
                self.reports_invalid += 1
                return False
            before = (self.report_state.job_id, self.report_state.fields.get("gcode_state"))
            status = self.report_state.apply(report, at)
            if not status:
                block = report.get("print")
                if isinstance(block, dict):
                    self.reports_ignored += 1
                if (not isinstance(block, dict) or not ("ams" in block or "vt_tray" in block)
                        or before[1] not in {"RUNNING", "PAUSE"} or not before[0]
                        or self._new_inventory_session):
                    return False
                # A short-lived tray change matters even between two identical job heartbeats.
                row = self.report_state.observation(at)
                supply = self.report_state.display()["filament"]
            else:
                row = self.report_state.observation(at)
                try:
                    normalize_live_document({"observations": [row]})
                except ValueError:
                    self.reports_invalid += 1
                    return False
                self.observations.append(row)
                del self.observations[:-self.window]
                self.reports_total += 1
                current = (self.report_state.job_id, self.report_state.fields.get("gcode_state"))
                previous_report = self.last_report_at
                continuous = (current == before and self._printing_since is not None and self.state == "receiving"
                              and 0 < (at - datetime.fromisoformat(previous_report)).total_seconds() <= self.max_age)
                if current[1] != "RUNNING" or not current[0]:
                    self._printing_since = None
                elif (current != before or self._printing_since is None or self.state != "receiving"
                      or (at - datetime.fromisoformat(self.last_report_at)).total_seconds() > self.max_age):
                    self._printing_since = at
                self.last_report_at = at.isoformat()
                self._set_state("receiving")
                self.error = None
                changed = before != current
                supply = self.report_state.display()["filament"]
                label = self.report_state.fields.get("subtask_name")
                finish = report["print"].get("gcode_state") == "FINISH"
                first = self._new_inventory_session
                if row["job"].get("id") and row["job"].get("state") in inventory.OPEN | {"COMPLETED", "FAILED", "IDLE"}:
                    self._new_inventory_session = False
        if not status:
            with self._store_gate:
                if not self._store_closed:
                    inventory.observe(self.store, row["job"], row["received_at"], None, supply, feed_only=True)
            return False
        if continuous:
            with self._store_gate:
                if not self._store_closed:
                    self.store.record_printing_interval(previous_report, at.isoformat())
        if changed or self._evaluation_due():
            self._safe_evaluate(at)
        with self._store_gate:
            if not self._store_closed:
                inventory.observe(self.store, row["job"], row["received_at"], label, supply,
                                  explicit_finish=finish, new_session=first)
        return True

    def _safe_handle(self, payload):
        """Reader-thread wrapper: one bad report must never end the session or the thread."""
        try:
            self.handle_payload(payload)
        except Exception:  # noqa: BLE001 - counted, never re-raised; payload text is not logged
            with self._lock:
                self.internal_errors += 1

    def _safe_evaluate(self, at=None):
        try:
            return self.evaluate(at)
        except Exception:  # noqa: BLE001
            with self._lock:
                self.internal_errors += 1
            return None

    def _set_state(self, state):
        """Current connection state and when it began (caller holds ``_lock``)."""
        if state != self.state or self.state_since is None:
            self.state_since = self._now().isoformat()
        self.state = state

    # ---- session loop -----------------------------------------------------
    def run_session(self):
        """Connect, subscribe and read until the session ends. Returns the LinkError."""
        with self._lock:
            self._set_state("connecting")
        session = None
        established = False
        try:
            sock = self._connector(self.config)
            with self._lock:
                self._active_sock = sock
            if self._stop.is_set():
                raise LinkError("connection_closed")  # stop() arrived during TCP/TLS connect
            session = MqttSession(sock, clock=self._monotonic, should_stop=self._stop.is_set)
            session.open(MQTT_USERNAME, self._secret, self.config.topic)
            established = True
            with self._lock:
                self.report_state.reset()  # values from an earlier session are not current
                self._new_inventory_session = True
                self.sessions += 1
                self.session_started_at = self._now().isoformat()
                self._set_state("awaiting_report")
                self.error = None
            retained_seen = 0
            while not self._stop.is_set():
                for payload in session.poll():
                    self._safe_handle(payload)
                if session.retained_ignored != retained_seen:
                    with self._lock:
                        self.retained_ignored += session.retained_ignored - retained_seen
                    retained_seen = session.retained_ignored
                if self._evaluation_due():
                    self._safe_evaluate()
            raise LinkError("connection_closed")
        except Exception as exc:  # noqa: BLE001 - every failure is classified; text is dropped
            error = exc if isinstance(exc, LinkError) else LinkError(classify_exception(exc))
        finally:
            if session is not None:
                session.close()
            elif "sock" in locals() and sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            with self._lock:
                self._active_sock = None
        stopped = self._stop.is_set()
        with self._lock:
            if not stopped:
                self.error = {"code": error.code, "reason": error.reason, "check": error.check,
                              "fatal": error.fatal, "at": self._now().isoformat()}
            self._set_state("stopped" if stopped else ("blocked" if error.fatal else "retry_wait"))
        if self._mark_interrupted("disconnected" if established else "unavailable"):
            self._safe_evaluate()
        return error

    def _loop(self):
        backoff = 2.0
        while not self._stop.is_set():
            received_before = self.reports_total
            try:
                error = self.run_session()
            except Exception:  # noqa: BLE001 - last line of defence: keep the reader thread alive
                with self._lock:
                    self.internal_errors += 1
                    self._set_state("retry_wait")
                error = LinkError("connection_closed")
            if self._stop.is_set() or error.fatal:
                return  # bad CA, TLS name or Access Code: wait for the user, do not hammer the printer
            if self.reports_total > received_before:
                backoff = 2.0  # the last session delivered reports; reconnect promptly
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 60.0)

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="printowl-p1s-lan", daemon=True)
        self._thread.start()

    def stop(self, timeout=5.0):
        """Stop the reader and close the store gate. Returns True if the thread has ended.

        Order matters for shutdown (serve() closes the Store right after this):
        1. set the stop flag (the session loop and CONNACK/SUBACK waits check it every read timeout),
        2. shut down the active socket so a blocked read returns at once,
        3. join for up to ``timeout``,
        4. close the gate: an evaluation already writing finishes first, and none starts after.
        A thread still blocked in TCP/TLS connect (up to the connect timeout) may outlive the join,
        but it can no longer write to the store.
        """
        self._stop.set()
        with self._lock:
            sock = self._active_sock
        if sock is not None:
            for action in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
                try:
                    action()
                except (OSError, AttributeError):
                    pass
        if self._thread:
            self._thread.join(timeout)
        with self._store_gate:
            self._store_closed = True
        return not (self._thread and self._thread.is_alive())

    # ---- display ----------------------------------------------------------
    def layer_started(self, active):
        with self._lock:
            layer = self.report_state.fields.get("layer_num")
            return (active == (self.report_state.job_id, self._printing_since)
                    and type(layer) is int and layer > 0)

    def active_print(self):
        """Return the current job and start of its fresh, uninterrupted printing reports."""
        now = self._now()
        with self._lock:
            if self.state != "receiving" or self._printing_since is None:
                return None
            if not 0 <= (now - datetime.fromisoformat(self.last_report_at)).total_seconds() <= self.max_age:
                return None
            return self.report_state.job_id, self._printing_since

    def snapshot(self, at=None):
        """Display-safe status for the dashboard and ``/api/live-link``."""
        at = at or self._now()
        with self._lock:
            freshness = "unknown"
            age = None
            if self.last_report_at:
                age = (at - datetime.fromisoformat(self.last_report_at)).total_seconds()
                interrupted = bool(self.observations) and "received_at" not in self.observations[-1]
                fresh = self.state == "receiving" and not interrupted and 0 <= age <= self.max_age
                freshness = "fresh" if fresh else "stale"
            return {
                "configured": True,
                "config": self.config.public(),
                # Two independent facts, always reported separately (FR-25, AT-22):
                "connection": {"state": self.state, "label": LINK_STATES.get(self.state, self.state),
                               "since": self.state_since, "session_started_at": self.session_started_at},
                "last_report": {"received_at": self.last_report_at,
                                "age_s": round(age, 1) if age is not None else None, "freshness": freshness},
                "temperature_hold": TEMPERATURE_HOLD_NOTE,
                "state": self.state,
                "state_since": self.state_since,
                "state_label": LINK_STATES.get(self.state, self.state),
                "error": dict(self.error) if self.error else None,
                "session_started_at": self.session_started_at,
                "last_report_at": self.last_report_at,
                "report_age_s": round(age, 1) if age is not None else None,
                "freshness": freshness,
                "reports_total": self.reports_total,
                "reports_invalid": self.reports_invalid,
                "reports_ignored": self.reports_ignored,
                "retained_ignored": self.retained_ignored,
                "internal_errors": self.internal_errors,
                "sessions": self.sessions,
                "values": self.report_state.display(),
                "last_evaluated_at": self.last_evaluated_at,
                "last_evaluation": dict(self.last_evaluation) if self.last_evaluation else None,
                "camera": "미확인 · 카메라 수신 경로 미구현(AT-02 미검증)",
                "vision": "미확인 · 실기 영상 추론 없음",
                "control": "없음 · 읽기 전용(토픽 발행·장비 제어 없음)",
                "verification": "AT-01 실기 검증 전 · 이 수신이 프로젝트 경로의 통과 증거가 되려면 실기 절차 기록이 필요",
                "server_clock": at.isoformat(),
            }


def not_configured_snapshot():
    return {"configured": False, "state": "not_configured", "state_label": LINK_STATES["not_configured"],
            "error": None, "values": None}
