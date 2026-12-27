"""Windows primary P1S. Only fresh printing intervals may contribute video."""
from datetime import datetime, timezone, timedelta
import csv
import hashlib
from pathlib import Path
from queue import SimpleQueue, Empty
import re
import shutil
import time
from uuid import uuid4
from tempfile import TemporaryFile

from guardian.movie import Movie
from guardian.p1s_camera import CameraError, _jpeg_dimensions
from guardian.local_vision import MODEL
from print_guardian import timestamp

KST = timezone(timedelta(hours=9))
MIN_FREE = 5 * 1024**3
SCHEMA = """
CREATE TABLE IF NOT EXISTS print_audit (
    id INTEGER PRIMARY KEY, job_key TEXT NOT NULL, stamp TEXT NOT NULL,
    kind TEXT NOT NULL, note TEXT NOT NULL, frame TEXT, folder TEXT);
CREATE INDEX IF NOT EXISTS audit_job ON print_audit(job_key,id);
"""
LABEL = {"candidate": "재검사 후보", "scan": "보조 검사", "alert": "반복 확인", "delivery": "경고 발송", "normal": "특이 소견 없음", "loose_filament": "필라멘트 엉킴",
         "bed_lift": "들뜸", "displaced": "출력물 이탈", "unreadable": "판독 불가",
         "unknown": "판단 유보", "model_failed": "모델 오류", "invalid_result": "응답 오류",
         "discarded": "작업 또는 수신 상태 변경으로 제외"}


def job_notes(store, key, start):
    rows = store._rows("SELECT stamp,kind,note FROM print_audit WHERE job_key=? AND stamp>=? "
                       "AND kind NOT IN ('normal','scan') ORDER BY id DESC LIMIT 5", (key, start or ""))
    counts = store._one("SELECT count(*) AS n,sum(kind='normal') AS ok FROM print_audit "
                        "WHERE job_key=? AND stamp>=? AND frame IS NOT NULL AND kind NOT IN ('scan','candidate')", (key, start or ""))
    if not rows and not counts["n"]:
        return []
    return ["Vision 판독 %d건 · 특이 소견 없음 %d건" % (counts["n"], counts["ok"] or 0)] + [
        timestamp(r["stamp"]).astimezone(KST).strftime("%H:%M:%S ") + r["note"][:95] for r in rows]


class Recorder:
    def __init__(self, app, root):
        self.app = app
        self.root = Path(root)
        self.events = SimpleQueue()
        self.active = self.folder = self.movie = self.last = None
        self.gap = self.issue = None
        self.video_bytes = 0
        self.qwen = self.status = "출력 대기"
        self.sent = set()
        self.reported = set()
        self.disk_error = False

    @property
    def summary(self):
        return self.status + " · " + (self.issue or self.qwen)

    def report(self, sample, kind, observation, elapsed):
        self.events.put((sample.job_key, sample.segment, kind, observation, elapsed,
                         sample.frame_id, sample.received_at))

    def notice(self, key, kind, text):
        self.events.put((key, None, kind, text, 0, None, ""))

    def audit(self, key, kind, note, frame=None, captured="", elapsed=0):
        stamp = datetime.now(timezone.utc)
        folder = self.folder if self.active and self.active[0] == key else None
        store = self.app.store
        with store._lock:
            store._conn.execute("INSERT INTO print_audit(job_key,stamp,kind,note,frame,folder) VALUES(?,?,?,?,?,?)",
                                (key, stamp.isoformat(), kind, note, frame, folder.name if folder else None))
        if folder and self.log:
            # Prefix model text with a fixed label to prevent spreadsheet formulas.
            try:
                self.writer.writerow([stamp.astimezone(KST).isoformat(timespec="seconds"), kind,
                                      "기록 · " + note, captured, frame, elapsed, "OpenCV/Obico" if kind in ("scan", "candidate") else MODEL if frame else ""])
                self.log.flush()
            except OSError:
                self.disk_error = True

    def drain(self, now):
        while True:
            try:
                key, segment, kind, text, elapsed, frame, captured = self.events.get_nowait()
            except Empty:
                return
            if self.active == (key, segment) and kind in ("normal", "loose_filament", "bed_lift", "displaced"):
                self.last_ok = now
                self.problem = None
                self.qwen = "판독 완료"
            elif self.active == (key, segment) and kind in ("unknown", "unreadable", "invalid_result", "model_failed"):
                self.problem = "AI 판독 실패" if kind in ("invalid_result", "model_failed") else "AI 시야 확인 필요"
                self.qwen = self.problem
            self.audit(key, kind, LABEL[kind] + " · " + text, frame, captured, elapsed)

    def finish(self):
        for handle in (self.movie, getattr(self, "log", None)):
            if handle:
                try:
                    handle.close()
                except OSError:
                    pass
        self.active = self.movie = self.folder = self.log = self.last = None
        self.video_bytes = 0
        self.qwen = self.status = "출력 대기"
        self.disk_error = False

    def begin(self, active, now):
        self.reported.clear()
        self.active = active
        self.last_ok = self.last_camera = now
        self.monitoring = False
        self.problem = None
        self.photo_at = now
        self.log = None
        self.status = "카메라 대기"
        row = self.app.store._one("SELECT name FROM material_runs WHERE job_key=? ORDER BY id DESC LIMIT 1",
                                  (active[0],))
        name = re.sub(r"[^\w-]+", "_", (row or {}).get("name") or "P1S")[:42]
        label = datetime.now(KST).strftime("%Y%m%d_%H%M%S_") + name + "_" + uuid4().hex[:8]
        try:
            if not self.root.is_dir() or self.root.resolve() != self.root.absolute():
                raise OSError("missing or redirected storage")
            folder = self.root / label
            folder.mkdir()
            self.folder = folder
            self.log = (folder / "timeline.csv").open("x", encoding="utf-8-sig", newline="")
            self.writer = csv.writer(self.log)
            self.writer.writerow(["기록 시각 KST", "종류", "내용", "프레임 수신 시각", "SHA-256", "판독 ms", "모델"])
        except OSError:
            self.disk_error = True
        self.audit(active[0], "start", "감시 시작 · " + label)

    def write(self, sample, now):
        if shutil.disk_usage(self.folder).free < MIN_FREE:
            raise OSError("reserve")
        size = _jpeg_dimensions(sample.jpeg)
        if self.movie and (now - self.opened >= 300 or size != self.movie.dimensions or self.movie.size >= 256*1024**2):
            self.movie.close()
            self.movie = None
        if not self.movie:
            path = self.folder / (datetime.now(KST).strftime("%H%M%S_") + uuid4().hex[:6] + ".avi")
            self.movie = Movie(path, size)
            self.opened = now
        index = self.movie.append(sample.jpeg)
        self.video_bytes = self.movie.length
        if now >= self.photo_at:
            filename = datetime.now(KST).strftime("%H%M%S_") + sample.frame_id[:12] + ".jpg"
            with (self.folder / filename).open("xb") as photo:
                photo.write(sample.jpeg)
            self.photo_at = now + 60
        self.writer.writerow([datetime.now(KST).isoformat(timespec="seconds"), "frame",
                              self.movie.path.name + " #" + str(index), sample.received_at, sample.frame_id, "", ""])
        self.log.flush()

    def warning(self, reason, key):
        if reason == self.issue:
            return
        self.issue_key = key
        self.issue = reason
        self.gap = None
        if reason:
            token = hashlib.sha256((key + uuid4().hex).encode()).hexdigest()
            self.gap = (token, reason)
            self.sent.clear()
        self.audit(key, "gap" if reason else "recovered", reason or "감시 복구")
        if reason:
            self.app.store.record_event("monitor-" + token, "vision_monitor_gap", {"reason": reason},
                                        source="live-lan", job_key=key,
                                        observed_at=datetime.now(timezone.utc).isoformat())

    def tick(self, now):
        link = self.app.link
        live = link.active_print() if link else None
        current = ("live-lan:" + live[0], live[1].isoformat()) if live else None
        if self.active and current != self.active:
            key = self.active[0]
            self.drain(now)
            last = self.app.store._one("SELECT state FROM material_runs WHERE job_key=? ORDER BY id DESC LIMIT 1", (key,))
            self.audit(key, "stop", "녹화 구간 종료 · 마지막 보고 " + (last or {}).get("state", "미확인"))
            self.finish()
            self.gap = self.issue = None
            self.lost = (key, now)
        if not current:
            if getattr(self, "lost", None):
                key, since = self.lost
                if link and link.snapshot()["freshness"] == "fresh":
                    self.lost = self.gap = self.issue = None
                elif now - since >= 60:
                    self.warning("출력 상태 수신 중단", key)
            self.drain(now)
            return
        if not self.active:
            self.lost = self.gap = self.issue = None
            self.begin(current, now)
        ready = not self.app.scout or link.layer_started(live)
        if not ready:
            self.qwen = "첫 레이어 보고 대기"
            self.monitoring = False
        elif not self.monitoring:
            self.monitoring = True
            self.last_ok = now
            self.qwen = "판독 대기"
            self.problem = None
        self.drain(now)
        sample = self.app._vision_sample(recording=True)
        if sample and (sample.job_key, sample.segment) == current and sample.frame_id != self.last:
            self.last_camera = now
            self.last = sample.frame_id
            if not self.disk_error:
                try:
                    self.write(sample, now)
                except (CameraError, OSError, ValueError, RuntimeError):
                    self.disk_error = True
        flight = self.app.auto_vision.inflight
        busy = isinstance(flight, tuple) and flight[:2] == current
        delayed = False
        if ready and busy:
            age = now - flight[2]
            delayed = age > 190
            self.qwen = "응답 지연" if delayed else f"분석 중 {max(0, int(age))}초"
        elif ready and now - self.last_ok > self.app.auto_vision.interval + 20:
            delayed = True
            self.qwen = "유효 판독 지연"
        reason = ("영상 저장 중단 · 경로와 여유 공간 확인" if self.disk_error else
                  "카메라 새 프레임 없음" if now-self.last_camera >= 60 else
                  "보조 감시 오류" if self.app.scout and self.app.scout.status == "error" else
                  self.problem if ready and self.problem else
                  "AI 응답 지연" if delayed else None)
        self.status = "저장 중단" if self.disk_error else ("녹화 중" if self.movie else "카메라 대기")
        self.warning(reason, current[0])

    def run(self, stopping):
        try:
            # Check using the actual server identity even when the printer is idle.
            if self.root.resolve() != self.root.absolute():
                raise OSError("redirected")
            with TemporaryFile(dir=self.root) as probe:
                probe.write(b"printowl")
                probe.flush()
        except (OSError, RuntimeError):
            self.status = "녹화 폴더 쓰기 불가"
        try:
            while not stopping.wait(0.5):
                try:
                    self.tick(time.monotonic())
                except Exception:
                    self.status = "녹화·기록 확인 필요"
                    self.disk_error = True
                    if self.active:
                        try:
                            self.warning("영상 기록 오류", self.active[0])
                        except Exception:
                            pass
                    stopping.wait(2)
        finally:
            self.finish()
