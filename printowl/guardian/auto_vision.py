"""Read-only automatic Vision monitoring of the current P1S print (notification only).

One background worker periodically asks the parent for the latest eligible camera
frame, runs the existing local model on it and opens an alert when
a matching defect is seen on two consecutive, distinct, readable frames.

Flow per step::

    observe() → VisionSample (parent already checked: authenticated fresh report,
    the same physical P1S, PRINTING, current job identity, fresh CameraLink frame)
    → rate limit + distinct frame check → analyze(jpeg) (one job in flight)
    → observe() again: same job, channels still eligible
    → streak update → record_alert(job_key, alert) once per open incident

Rules (HARNESS Decide/Report, FR-04, FR-07):

* A single suspicious frame is only a warning (``suspect_streak`` = 1). Two
  consecutive distinct matching defects of quality ``ok`` findings of the same job whose
  receipt times are at most ``window`` seconds apart make one alert.
* The streak resets on: no eligible sample (no print, no fresh camera or status),
  a job change, a model error, low/unknown quality, ``unknown``, ``unreadable`` or
  ``normal``. Nothing accumulates across connectivity breaks or jobs.
* The alert stays visible while the same job keeps delivering eligible samples,
  is hidden while no eligible sample exists, and is forgotten when the job changes.
* User review closes the current incident and resets the streak for a new one.
* Nothing is sent to the printer: no pause, no command, no setting. A separate opt-in evidence callback
  can retain the confirming sample locally. Snapshots and alert metadata never include bytes.
* After ``stop()`` returns, ``record_alert`` is never called again.

Displayed texts are fixed. The model's own observation sentence is shown as
``observation`` and labelled as a model opinion by the UI; it never enters an alert.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import re
import threading
import time

from guardian.local_vision import FINDINGS, QUALITIES, analyze_frame
from print_guardian import timestamp


FRAME_ID = re.compile(r"[0-9a-f]{64}")
STATES = ("waiting", "monitoring", "analyzing", "unavailable")
DEFAULT_WINDOW = 120.0
DEFECTS = {"loose_filament": "풀린 필라멘트", "bed_lift": "모서리 들뜸", "displaced": "출력물 이탈"}
RECENT_FRAMES = 256
OBSERVATION_LIMIT = 240
JOB_KEY_LIMIT = 256

ALERT_TITLE = "풀린 필라멘트 반복 의심"
ALERT_DETAIL = ("같은 출력 작업의 연속된 서로 다른 카메라 프레임 2장에서 로컬 Vision 모델이 풀린 필라멘트를 "
                "판독했습니다. 모델 소견이며 자동 일시정지는 하지 않았습니다. 프린터를 직접 확인하고 "
                "재개·취소는 사용자가 결정하세요.")
ERRORS = {
    "observe_failed": "출력·카메라 상태를 확인하지 못해 자동 Vision 감시를 쉬고 있습니다.",
    "invalid_sample": "카메라 프레임이 감시 조건에 맞지 않아 판독하지 않았습니다.",
    "model_failed": "로컬 Vision 판독에 실패했습니다. 다음 새 프레임에서 다시 시도합니다.",
    "invalid_result": "로컬 Vision 응답을 판독할 수 없습니다. 다음 새 프레임에서 다시 시도합니다.",
    "record_failed": "이상 알림을 저장하지 못했습니다. 다음 이상 판독에서 다시 시도합니다.",
}


@dataclass(frozen=True)
class VisionSample:
    job_key: str
    frame_id: str
    received_at: str
    jpeg: bytes = field(repr=False)
    segment: str | None = None


def alert_id(job_key):
    """Stable opaque id: one loose-filament alert per job."""
    return "vision-loose-" + hashlib.sha256(("loose_filament\0" + job_key).encode("utf-8")).hexdigest()[:24]


def _valid_sample(sample):
    """The sample if it is well formed and its frame id is the SHA-256 of its JPEG, else None."""
    if not isinstance(sample, VisionSample):
        return None
    job_key, frame_id, jpeg = sample.job_key, sample.frame_id, sample.jpeg
    if (not isinstance(job_key, str) or not job_key or len(job_key) > JOB_KEY_LIMIT or not job_key.isprintable()
            or not isinstance(frame_id, str) or not FRAME_ID.fullmatch(frame_id)
            or timestamp(sample.received_at) is None
            or not isinstance(jpeg, bytes) or hashlib.sha256(jpeg).hexdigest() != frame_id):
        return None
    return sample


def _valid_result(result, frame_id):
    """``(finding, quality, observation)`` from an analyze_frame result, or None."""
    if not isinstance(result, dict) or result.get("error") is not None or result.get("frame_id") != frame_id:
        return None
    finding, quality, observation = result.get("finding"), result.get("quality"), result.get("observation")
    if finding not in FINDINGS or quality not in QUALITIES or not isinstance(observation, str):
        return None
    observation = " ".join(observation.split())
    if not 1 <= len(observation) <= OBSERVATION_LIMIT or not observation.isprintable():
        return None
    return finding, quality, observation


class AutoVision:
    """One read-only Vision worker. ``observe`` and ``record_alert`` come from the parent."""

    def __init__(self, observe, record_alert, *, analyze=analyze_frame, interval=10.0, window=DEFAULT_WINDOW,
                 monotonic=None, clock=None, record_evidence=None):
        if not interval > 0 or not window > 0:
            raise ValueError("interval and window must be positive")
        self._observe = observe
        self._record_alert = record_alert
        self._record_evidence = record_evidence
        self._review_generation = 0
        self._analyze = analyze
        self.report = self.compare = self._baseline = None
        self._finding = None
        self.interval = float(interval)
        self.window = float(window)
        self._monotonic = monotonic or time.monotonic
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()       # guards every field below
        self._gate = threading.Lock()       # serializes record_alert with stop()
        self._stop = threading.Event()
        self._closed = False
        self._thread = None
        self._busy = False                  # one model job in flight
        self._state = "waiting"
        self._error = None
        self._job_key = None
        self._segment = None
        self._observation = None
        self._received_at = None
        self._checked_at = None
        self._streak = []                   # [(frame_id, received_at datetime, received_at text)]
        self._alert = None                  # alert of the current job (kept while the job lasts)
        self._reviewed_incident = None
        self._alert_visible = False
        self.inflight = None
        self._last_inference = None
        self._priority = None
        self._recent = deque(maxlen=RECENT_FRAMES)
        self._counts = {"analyzed": 0, "duplicates_skipped": 0, "rate_limited": 0, "errors": 0,
                        "discarded_after_change": 0, "alerts": 0}

    # ---- thread ---------------------------------------------------------------------
    def start(self):
        with self._lock:
            if self._closed or (self._thread is not None and self._thread.is_alive()):
                return
            self._thread = threading.Thread(target=self._run, name="printowl-auto-vision", daemon=True)
            self._thread.start()

    def _run(self):
        poll = min(1.0, self.interval)
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:  # noqa: BLE001 - last line of defence; the worker keeps running
                with self._lock:
                    self._counts["errors"] += 1
            self._stop.wait(poll)

    def stop(self, timeout=5.0):
        """Stop the worker. After return no alert is recorded. Returns True if the thread ended.

        An inference already running finishes in the background (bounded by the model
        timeout) and its result is discarded.
        """
        self._stop.set()
        with self._gate:
            with self._lock:
                self._closed = True
                thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            self._state = "waiting"
            self._alert_visible = False
        return not (thread is not None and thread.is_alive())

    # ---- state helpers (caller holds _lock) ---------------------------------------
    def _reset_streak(self):
        self._streak = []
        self._finding = None

    def _switch_job(self, job_key):
        if job_key != self._job_key:
            self._baseline = None
            self._job_key = job_key
            self._reset_streak()
            self._alert = None
            self._reviewed_incident = None
            self._observation = None
            self._received_at = None
            self._recent.clear()

    def _switch_segment(self, segment):
        if segment != self._segment:
            self._baseline = None
            self._segment = segment
            self._reset_streak()
            self._observation = None
            self._received_at = None

    def _no_sample(self, state="waiting", error=None):
        self._priority = None
        self._reset_streak()
        self._baseline = None
        self._state = state
        self._error = ERRORS[error] if error else None
        self._observation = None
        self._received_at = None
        self._alert_visible = False
        if error:
            self._counts["errors"] += 1

    def resume_after_review(self, job_key, incident_id):
        """Allow a new incident only after collecting a new pair of frames."""
        with self._lock:
            if self._job_key == job_key:
                self._baseline = None
                self._review_generation += 1
                self._reviewed_incident = incident_id
                self._alert = None
                self._alert_visible = False
                self._reset_streak()

    def _sample(self):
        """``(sample, error_code)``. Never raises."""
        try:
            raw = self._observe()
        except Exception:  # noqa: BLE001
            return None, "observe_failed"
        if raw is None:
            return None, None
        sample = _valid_sample(raw)
        return (sample, None) if sample else (None, "invalid_sample")

    # ---- one iteration -------------------------------------------------------------
    def step(self):
        """Run one monitoring iteration. Returns True if a model inference ran."""
        with self._lock:
            if self._busy or self._closed:
                return False
            self._busy = True
        try:
            return self._step()
        finally:
            with self._lock:
                self.inflight = None
                self._busy = False

    def prioritize(self, sample, changed):
        with self._lock:
            self._priority = (sample.job_key, sample.segment, self._monotonic(), changed)

    def _step(self):
        sample, error = self._sample()
        now = self._monotonic()
        with self._lock:
            if self._stop.is_set():
                return False
            self._checked_at = self._clock().isoformat()
            if sample is None:
                self._no_sample("unavailable" if error else "waiting", error)
                return False
            if self.interval >= 300 and (sample.job_key, sample.segment) != (self._job_key, self._segment):
                self._last_inference = None
            self._switch_job(sample.job_key)
            self._switch_segment(sample.segment)
            self._alert_visible = self._alert is not None
            if sample.frame_id in self._recent:
                self._counts["duplicates_skipped"] += 1
                if self._state != "unavailable":
                    self._state = "monitoring"
                return False
            hint = self._priority
            urgent = hint and hint[:2] == (sample.job_key, sample.segment) and 0 <= now - hint[2] <= 10
            follow = self.interval >= 300 and (self._streak or self._error)
            interval = min(2, self.interval) if urgent else (10 if follow else self.interval)
            if self._last_inference is not None and now - self._last_inference < interval:
                self._counts["rate_limited"] += 1
                if self._state != "unavailable":
                    self._state = "monitoring"
                return False
            self._priority = None
            self._recent.append(sample.frame_id)
            self.inflight = (sample.job_key, sample.segment, now)
            self._last_inference = now
            self._state = "analyzing"
            job_key = sample.job_key
            generation = self._review_generation

            # Avoid doubling every CPU prompt. Compare periodically and on the
            # follow-up to a suspected displacement. Retain a stable footprint.
            compare_due = (urgent and hint[3]) or (self.interval < 300 and self._counts["analyzed"] % 3 == 1) or self._finding == "displaced"
            prior = self._baseline if compare_due else None
        started = time.monotonic()
        try:
            if self.compare and prior and 0 < (timestamp(sample.received_at) - timestamp(prior.received_at)).total_seconds() <= 600:
                result = self.compare(sample.jpeg, prior.jpeg)
            else:
                result = self._analyze(sample.jpeg)
        except Exception:  # noqa: BLE001 - model details are not shown
            result = None
        parsed = _valid_result(result, sample.frame_id)
        failure = None
        if parsed is None:
            model_error = result is None or (isinstance(result, dict) and result.get("error") is not None)
            failure = "model_failed" if model_error else "invalid_result"
        frame_id, received_text, segment = sample.frame_id, sample.received_at, sample.segment
        received = timestamp(received_text)
        del result

        # The print, camera and job may have changed while the model ran. The camera may
        # also have advanced to a newer frame, which is fine: only the job and channels must hold.
        current, error = self._sample()
        with self._lock:
            if self._stop.is_set():
                return True
            self._counts["analyzed"] += 1
            if self.report:
                changed = (generation != self._review_generation or current is None or
                           current.job_key != job_key or current.segment != segment)
                verdict = "discarded" if changed else (failure or parsed[0])
                if not changed and parsed and parsed[1] != "ok":
                    verdict = "unreadable"
                if self.interval >= 300 and verdict in ("unknown", "unreadable", "invalid_result", "model_failed"):
                    self._last_inference = self._monotonic() - self.interval + 30
                self.report(sample, verdict, parsed[2] if parsed else ERRORS[failure],
                            round(1000 * (time.monotonic()-started)))
            if generation != self._review_generation:
                self._counts["discarded_after_change"] += 1
                return True
            if current is None:
                self._counts["discarded_after_change"] += 1
                self._no_sample("unavailable" if error else "waiting", error)
                return True
            if current.job_key != job_key or current.segment != segment:
                self._counts["discarded_after_change"] += 1
                self._switch_job(current.job_key)
                self._switch_segment(current.segment)
                self._state = "monitoring"
                self._error = None
                self._alert_visible = self._alert is not None
                return True
            if parsed is None:
                self._reset_streak()
                self._state = "unavailable"
                self._error = ERRORS[failure]
                self._counts["errors"] += 1
                self._observation = None
                self._received_at = received_text
                return True
            finding, quality, observation = parsed
            self._state = "monitoring"
            self._error = None
            self._observation = observation
            self._received_at = received_text
            if (finding == "normal" and quality == "ok" and self.compare
                    and (not self._baseline or prior or
                         (received - timestamp(self._baseline.received_at)).total_seconds() > 600)):
                self._baseline = sample
            if finding in DEFECTS and quality == "ok":
                if self._finding != finding:
                    self._reset_streak()
                self._finding = finding
                previous = self._streak[-1] if self._streak else None
                if previous and previous[0] != frame_id and 0 < (received - previous[1]).total_seconds() <= self.window:
                    self._streak = [previous, (frame_id, received, received_text)]
                else:
                    self._streak = [(frame_id, received, received_text)]
            else:
                self._reset_streak()
            confirmed = len(self._streak) >= 2 and self._alert is None
            if not confirmed:
                return True
            alert = {"id": alert_id(job_key), "title": ALERT_TITLE, "detail": ALERT_DETAIL,
                     "frame_ids": [entry[0] for entry in self._streak], "received_at": self._streak[-1][2]}

            if finding != "loose_filament":
                alert.update(finding=finding, title=DEFECTS[finding] + " 반복 의심",
                             detail="서로 다른 두 장에서 같은 징후를 확인했습니다. 카메라와 출력물을 직접 확인하세요. 알림 전용입니다.")

        # Persist outside the state lock; the gate keeps stop() from finishing mid-write.
        with self._gate:
            if self._stop.is_set() or self._closed:
                return True
            try:
                metadata = dict(alert, frame_ids=list(alert["frame_ids"]))
                if self._record_evidence:
                    saved = self._record_evidence(job_key, metadata, sample)
                else:
                    saved = self._record_alert(job_key, metadata)
                if isinstance(saved, dict):
                    alert = saved
                recorded = saved is not False
            except Exception:  # noqa: BLE001
                recorded = False
        with self._lock:
            if self._job_key != job_key or alert["id"] == self._reviewed_incident:
                return True
            if recorded:
                self._alert = alert
                self._alert_visible = True
                self._counts["alerts"] += 1
            else:
                # Keep the last suspicious frame so the next readable suspicion retries the write.
                self._streak = self._streak[-1:]
                self._error = ERRORS["record_failed"]
                self._counts["errors"] += 1
        return True

    # ---- display -------------------------------------------------------------------
    def snapshot(self):
        """Passive JSON-compatible view. Never calls observe, the model or the store."""
        with self._lock:
            alert = self._alert if self._alert_visible else None
            return {
                "state": self._state,
                "observation": self._observation,
                "received_at": self._received_at,
                "alert": dict(alert, frame_ids=list(alert["frame_ids"])) if alert else None,
                "job_key": self._job_key if self._state != "waiting" or alert else None,
                "error": self._error,
                "finding": self._finding,
                "suspect_streak": len(self._streak),
                "running": self._thread is not None and self._thread.is_alive() and not self._closed,
                "checked_at": self._checked_at,
                "interval_s": self.interval,
                "window_s": self.window,
                "counts": dict(self._counts),
                "control": "없음 · 알림 전용(자동 일시정지 없음)",
            }
