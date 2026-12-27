"""SQLite history store: spools, maintenance, hour baseline, jobs, incidents, pause attempts.

The store never holds credentials. Pause attempts are claimed with a unique
constraint so that one incident can hold at most one control attempt, even
across restarts or concurrent evaluations (HARNESS: 명령 허용과 중복 제어 방지).
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
import hashlib
import json
import sqlite3
import threading

from print_guardian import timestamp
from guardian import inventory, service_due, drybox, recording


SCHEMA = """
CREATE TABLE IF NOT EXISTS spools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    maker TEXT, product TEXT, material TEXT, color TEXT,
    opened_on TEXT, last_dried_on TEXT, storage TEXT,
    remaining_g REAL, remaining_source TEXT, note TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spool_registration_requests (
    request_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, spool_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS maintenance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part TEXT NOT NULL, kind TEXT NOT NULL, performed_on TEXT NOT NULL,
    performed_time TEXT,
    hours_at REAL, hours_source TEXT, note TEXT, related_incident_id TEXT,
    created_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS maintenance_registration_requests (
    request_id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, maintenance_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS microsd_checks (
    device_key TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('read', 'write')),
    result TEXT NOT NULL CHECK (result IN ('confirmed', 'failed', 'unknown')),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (device_key, operation)
);
CREATE TABLE IF NOT EXISTS hour_baseline (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hours REAL NOT NULL, as_of TEXT NOT NULL, source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    observed_seconds REAL NOT NULL DEFAULT 0, observed_until TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    job_key TEXT PRIMARY KEY,
    device_id TEXT, job_id TEXT, source TEXT NOT NULL, scenario TEXT,
    last_state TEXT, progress_pct REAL, layer REAL, total_layers REAL,
    first_observed_at TEXT, last_observed_at TEXT,
    spool_id INTEGER, result_note TEXT, user_check_note TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incident_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id TEXT NOT NULL, job_key TEXT, source TEXT NOT NULL,
    kind TEXT NOT NULL, observed_at TEXT, detail TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (incident_id, kind, detail)
);
CREATE TABLE IF NOT EXISTS vision_failures (
    device TEXT NOT NULL, digest TEXT NOT NULL, jpeg BLOB NOT NULL, feature BLOB,
    saved_at TEXT NOT NULL, PRIMARY KEY(device, digest)
);
CREATE TABLE IF NOT EXISTS vision_examples (
    device TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('pending','normal')),
    incident_id TEXT NOT NULL, frame_id TEXT NOT NULL, jpeg BLOB NOT NULL, saved_at TEXT NOT NULL,
    PRIMARY KEY (device, stage)
);
CREATE TABLE IF NOT EXISTS pause_attempts (
    device_id TEXT NOT NULL, job_id TEXT NOT NULL, incident_id TEXT NOT NULL,
    claimed_at TEXT NOT NULL, adapter TEXT NOT NULL,
    sent_at TEXT, transport TEXT, verification TEXT, verified_at TEXT,
    detail TEXT,
    PRIMARY KEY (device_id, job_id, incident_id)
);
CREATE TABLE IF NOT EXISTS live_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS link_documents (
    device_id TEXT PRIMARY KEY,
    document TEXT NOT NULL, saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS printer_label (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS printer_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    host TEXT NOT NULL,
    serial TEXT NOT NULL,
    camera_enabled INTEGER NOT NULL CHECK (camera_enabled IN (0, 1)),
    keychain_account TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS weather_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    label TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
    observation TEXT
);
CREATE TABLE IF NOT EXISTS job_weather (
    job_key TEXT PRIMARY KEY,
    observation TEXT NOT NULL, recorded_at TEXT NOT NULL
);
"""

SPOOL_FIELDS = (
    "maker", "product", "material", "color", "opened_on", "last_dried_on",
    "storage", "remaining_g", "remaining_source", "note",
)
MAINTENANCE_FIELDS = (
    "part", "kind", "performed_on", "performed_time", "hours_at", "hours_source", "note", "related_incident_id",
)
MAINTENANCE_PARTS = (
    "노즐", "핫엔드", "익스트루더", "카본 로드", "Z축 리드스크류", "벨트", "냉각팬",
    "PTFE 튜브", "필라멘트 커터", "노즐 와이퍼", "빌드 플레이트", "AMS", "microSD", "노즐·핫엔드", "기타",
)
MAINTENANCE_KINDS = ("점검", "청소", "교체", "조정", "고장 대응")
_NO_EXPECTATION = object()


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def maintenance_datetime(entry):
    return " ".join(value for value in (entry["performed_on"], entry["performed_time"]) if value) or "날짜 미확인"


def latest_replacement(entries):
    """Return the last dated replacement, retaining time only when its order is known."""
    replacement = next((entry for entry in entries if entry["kind"] == "교체"), None)
    if replacement is None or not replacement["performed_on"]:
        return replacement
    same_day = [entry for entry in entries if entry["kind"] == "교체" and entry["performed_on"] == replacement["performed_on"]]
    if len(same_day) > 1 and any(not entry["performed_time"] for entry in same_day):
        return dict(replacement, performed_time=None, hours_at=None, hours_source=None)
    return replacement


def _blank(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _number(value):
    text = _blank(value)
    if text is None:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if parsed == parsed and parsed not in (float("inf"), float("-inf")) else None


def _maintenance_values(fields):
    values = {name: _blank(fields.get(name)) for name in MAINTENANCE_FIELDS}
    values["hours_at"] = _number(fields.get("hours_at"))
    if values["hours_at"] is None:
        values["hours_source"] = None
    if not (values["part"] and values["kind"]):
        raise ValueError("part and kind are required")
    if values["hours_at"] is not None and values["hours_at"] < 0:
        raise ValueError("usage hours must be nonnegative")
    if not values["performed_on"] and (values["hours_at"] is None or values["performed_time"]):
        raise ValueError("the maintenance date or usage hours are required")
    if len(values["part"]) > 120 or not values["part"].isprintable():
        raise ValueError("part name must be printable and at most 120 characters")
    values["performed_on"] = date.fromisoformat(values["performed_on"]).isoformat() if values["performed_on"] else ""
    if values["performed_time"]:
        work_time = time.fromisoformat(values["performed_time"])
        if work_time.isoformat(timespec="minutes") != values["performed_time"]:
            raise ValueError("performed_time must use HH:MM")
    return values


class RegistrationRequestConflict(ValueError):
    """A previously saved registration ID was reused with different fields."""


class SpoolRequestConflict(RegistrationRequestConflict):
    """A spool registration ID was reused."""


class HourBaselineConflict(ValueError):
    """The active baseline changed since the editor read it."""


class MaintenanceConflict(ValueError):
    """The maintenance record changed since the editor read it."""


class Store:
    def __init__(self, path=":memory:"):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA + inventory.SCHEMA + service_due.SCHEMA + drybox.SCHEMA + recording.SCHEMA)
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(maintenance)")}
                if "performed_time" not in columns:
                    self._conn.execute("ALTER TABLE maintenance ADD COLUMN performed_time TEXT")
                if "revision" not in columns:
                    self._conn.execute("ALTER TABLE maintenance ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
                columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(hour_baseline)")}
                if "observed_seconds" not in columns:
                    self._conn.execute("ALTER TABLE hour_baseline ADD COLUMN observed_seconds REAL NOT NULL DEFAULT 0")
                    self._conn.execute("ALTER TABLE hour_baseline ADD COLUMN observed_until TEXT")

    def close(self):
        with self._lock:
            self._conn.close()

    def _rows(self, sql, params=()):
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def _one(self, sql, params=()):
        rows = self._rows(sql, params)
        return rows[0] if rows else None

    # ---- spools -------------------------------------------------------
    def add_spool(self, **fields):
        values = {name: _blank(fields.get(name)) for name in SPOOL_FIELDS}
        values["remaining_g"] = _number(fields.get("remaining_g"))
        if values["remaining_g"] is None:
            values["remaining_source"] = None
        stamp = now_iso()
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO spools (%s, created_at, updated_at) VALUES (%s, ?, ?)"
                % (", ".join(SPOOL_FIELDS), ", ".join("?" for _ in SPOOL_FIELDS)),
                [values[name] for name in SPOOL_FIELDS] + [stamp, stamp],
            )
            return cursor.lastrowid

    def register_remote_spool(self, request_id, fields):
        """Save validated input and its retry key in the same transaction."""
        payload = json.dumps(fields, ensure_ascii=False, sort_keys=True, allow_nan=False)
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            existing = self._one("SELECT payload_hash, spool_id FROM spool_registration_requests WHERE request_id = ?",
                                 (request_id,))
            if existing:
                if existing["payload_hash"] != payload_hash:
                    raise SpoolRequestConflict("registration request ID already used")
                return existing["spool_id"]
            spool_id = self.add_spool(**fields)
            self._conn.execute(
                "INSERT INTO spool_registration_requests (request_id, payload_hash, spool_id) VALUES (?, ?, ?)",
                (request_id, payload_hash, spool_id),
            )
            return spool_id

    def update_spool(self, spool_id, **fields):
        with self._lock:
            current = self.get_spool(spool_id)
            if current is None:
                return False
            values = {name: _blank(fields.get(name, current[name])) for name in SPOOL_FIELDS}
            values["remaining_g"] = _number(fields.get("remaining_g", current["remaining_g"]))
            if values["remaining_g"] is None:
                values["remaining_source"] = None
            self._conn.execute(
                "UPDATE spools SET %s, updated_at = ? WHERE id = ?"
                % ", ".join("%s = ?" % name for name in SPOOL_FIELDS),
                [values[name] for name in SPOOL_FIELDS] + [now_iso(), spool_id],
            )
            self._conn.execute("UPDATE supply_version SET revision=revision+1")
        return True

    def get_spool(self, spool_id):
        return self._one("SELECT * FROM spools WHERE id = ?", (spool_id,))

    def list_spools(self):
        return self._rows("SELECT * FROM spools ORDER BY id")

    # ---- maintenance ---------------------------------------------------
    def add_maintenance(self, **fields):
        values = _maintenance_values(fields)
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO maintenance (%s, created_at) VALUES (%s, ?)"
                % (", ".join(MAINTENANCE_FIELDS), ", ".join("?" for _ in MAINTENANCE_FIELDS)),
                [values[name] for name in MAINTENANCE_FIELDS] + [now_iso()],
            )
            return cursor.lastrowid

    def register_remote_maintenance(self, request_id, fields):
        """Append a maintenance record once, including across client retries."""
        payload = json.dumps(fields, ensure_ascii=False, sort_keys=True, allow_nan=False)
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            existing = self._one(
                "SELECT payload_hash, maintenance_id FROM maintenance_registration_requests WHERE request_id = ?",
                (request_id,),
            )
            if existing:
                if existing["payload_hash"] != payload_hash:
                    raise RegistrationRequestConflict("registration request ID already used")
                return existing["maintenance_id"]
            maintenance_id = self.add_maintenance(**fields)
            self._conn.execute(
                "INSERT INTO maintenance_registration_requests (request_id, payload_hash, maintenance_id) VALUES (?, ?, ?)",
                (request_id, payload_hash, maintenance_id),
            )
            return maintenance_id

    def update_maintenance(self, maintenance_id, expected_revision, fields):
        """Update an existing record without losing fields from another editor."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            current = self._one("SELECT * FROM maintenance WHERE id = ?", (maintenance_id,))
            if current is None:
                return None
            values = _maintenance_values({**current, **fields})
            if all(current[key] == value for key, value in values.items()):
                return current["revision"]
            if current["revision"] != expected_revision:
                raise MaintenanceConflict("maintenance revision changed")
            self._conn.execute(
                "UPDATE maintenance SET %s, revision = revision + 1 WHERE id = ?"
                % ", ".join("%s = ?" % key for key in MAINTENANCE_FIELDS),
                [values[key] for key in MAINTENANCE_FIELDS] + [maintenance_id],
            )
            return current["revision"] + 1

    def list_maintenance(self, part=None):
        order = " ORDER BY performed_on DESC, performed_time DESC, CASE WHEN performed_on = '' THEN hours_at END DESC, id DESC"
        if part:
            return self._rows("SELECT * FROM maintenance WHERE part = ?" + order, (part,))
        return self._rows("SELECT * FROM maintenance" + order)

    def maintenance_by_part(self):
        parts = {}
        for entry in self.list_maintenance():
            parts.setdefault(entry["part"], []).append(entry)
        return parts

    def save_microsd_checks(self, device_key, *, read=None, write=None):
        """Record user-entered results independently from equipment telemetry."""
        checks = [(operation, result) for operation, result in (("read", read), ("write", write)) if result]
        if not device_key or not checks or any(result not in {"confirmed", "failed", "unknown"} for _, result in checks):
            raise ValueError("invalid microSD verification")
        with self._lock, self._conn:
            stamp = now_iso()
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.executemany(
                "INSERT INTO microsd_checks (device_key, operation, result, recorded_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (device_key, operation) DO UPDATE SET"
                " result = excluded.result, recorded_at = excluded.recorded_at",
                [(device_key, operation, result, stamp) for operation, result in checks],
            )

    def microsd_checks(self, device_key):
        return self._rows("SELECT operation, result, recorded_at FROM microsd_checks WHERE device_key = ?", (device_key,))

    # ---- hour baseline ------------------------------------------------
    def set_hour_baseline(self, hours, as_of, source):
        return self.save_hour_baseline(hours, as_of, source)["id"]

    def save_hour_baseline(self, hours, as_of, source, *, expected_id=_NO_EXPECTATION):
        """Record a corrected total as a baseline and restart accumulation from this save."""
        parsed = _number(hours)
        as_of, source = _blank(as_of), _blank(source)
        if parsed is None or parsed < 0 or not as_of or not source:
            raise ValueError("hours, as_of and source are required")
        if date.fromisoformat(as_of).isoformat() != as_of or len(source) > 120 or not source.isprintable():
            raise ValueError("invalid baseline date or source")
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            current = self.hour_baseline()
            if expected_id is not _NO_EXPECTATION and expected_id != (current["id"] if current else None):
                if current and (parsed, as_of, source) == (current["hours"], current["as_of"], current["source"]):
                    return current
                raise HourBaselineConflict("hour baseline changed")
            cursor = self._conn.execute(
                "INSERT INTO hour_baseline (hours, as_of, source, created_at) VALUES (?, ?, ?, ?)",
                (parsed, as_of, source, datetime.now(timezone.utc).isoformat()),
            )
            return self._one("SELECT * FROM hour_baseline WHERE id = ?", (cursor.lastrowid,))

    def hour_baseline(self):
        return self._one("SELECT * FROM hour_baseline ORDER BY id DESC LIMIT 1")

    def record_printing_interval(self, start, end):
        """Persist only time observed after the current baseline, ignoring overlaps and repeats."""
        start, end = timestamp(start), timestamp(end)
        if start is None or end is None or start >= end:
            return
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            baseline = self.hour_baseline()
            if not baseline:
                return
            bounds = (start, timestamp(baseline["created_at"]), timestamp(baseline["observed_until"]))
            start = max(point for point in bounds if point is not None)
            if start >= end:
                return
            self._conn.execute(
                "UPDATE hour_baseline SET observed_seconds = observed_seconds + ?, observed_until = ? WHERE id = ?",
                ((end - start).total_seconds(), end.isoformat(), baseline["id"]),
            )

    # ---- jobs -------------------------------------------------------------
    def upsert_job(self, job_key, *, source, device_id=None, job_id=None, scenario=None,
                   last_state=None, progress_pct=None, layer=None, total_layers=None,
                   observed_at=None):
        stamp = now_iso()
        observed_time = timestamp(observed_at)
        if observed_time is None:
            observed_at = None
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            current = self._one("SELECT * FROM jobs WHERE job_key = ?", (job_key,))
            if current is None:
                self._conn.execute(
                    "INSERT INTO jobs (job_key, device_id, job_id, source, scenario, last_state, progress_pct,"
                    " layer, total_layers, first_observed_at, last_observed_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (job_key, device_id, job_id, source, scenario, last_state, progress_pct, layer,
                     total_layers, observed_at, observed_at, stamp),
                )
            elif observed_time is not None:
                first = current["first_observed_at"]
                first_time = timestamp(first)
                if first_time is None or observed_time < first_time:
                    first = observed_at
                last_time = timestamp(current["last_observed_at"])
                if last_time is None or observed_time > last_time:
                    self._conn.execute(
                        "UPDATE jobs SET device_id = ?, job_id = ?, scenario = ?, last_state = ?, progress_pct = ?,"
                        " layer = ?, total_layers = ?, first_observed_at = ?, last_observed_at = ?, updated_at = ?"
                        " WHERE job_key = ?",
                        (device_id, job_id, scenario, last_state, progress_pct, layer, total_layers,
                         first, observed_at, stamp, job_key),
                    )
                elif first != current["first_observed_at"]:
                    self._conn.execute(
                        "UPDATE jobs SET first_observed_at = ? WHERE job_key = ?", (first, job_key),
                    )
        return self.get_job(job_key)

    def extend_job_interval(self, job_key, observed_at):
        """Move ``first_observed_at`` earlier only. Never touches state, progress or the latest bound.

        Used after the latest snapshot was upserted, so an earlier same-job sample widens the
        observed interval without being able to overwrite the recorded latest values.
        """
        observed_time = timestamp(observed_at)
        if observed_time is None:
            return self.get_job(job_key)
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            current = self._one("SELECT * FROM jobs WHERE job_key = ?", (job_key,))
            if current is None:
                return None
            first_time = timestamp(current["first_observed_at"])
            if first_time is None or observed_time < first_time:
                self._conn.execute("UPDATE jobs SET first_observed_at = ? WHERE job_key = ?", (observed_at, job_key))
        return self.get_job(job_key)

    def annotate_job(self, job_key, *, spool_id=None, result_note=None, user_check_note=None, clear_spool=False):
        with self._lock:
            current = self._one("SELECT * FROM jobs WHERE job_key = ?", (job_key,))
            if current is None:
                return None
            spool = None if clear_spool else (int(spool_id) if _blank(spool_id) else current["spool_id"])
            if spool is not None and self.get_spool(spool) is None:
                raise ValueError("unknown spool")
            if spool != current["spool_id"] and self._one("SELECT id FROM material_runs WHERE job_key=?", (job_key,)):
                raise ValueError("필라멘트 탭에서 작업과 스풀을 연결하세요.")
            self._conn.execute(
                "UPDATE jobs SET spool_id = ?, result_note = ?, user_check_note = ?, updated_at = ? WHERE job_key = ?",
                (
                    spool,
                    _blank(result_note) if result_note is not None else current["result_note"],
                    _blank(user_check_note) if user_check_note is not None else current["user_check_note"],
                    now_iso(), job_key,
                ),
            )
        return self.get_job(job_key)

    def get_job(self, job_key):
        return self._one("SELECT * FROM jobs WHERE job_key = ?", (job_key,))

    def list_jobs(self):
        return self._rows("SELECT * FROM jobs ORDER BY updated_at DESC")

    # ---- incident events ----------------------------------------------
    def record_event(self, incident_id, kind, detail, *, source, job_key=None, observed_at=None):
        """Idempotent: the same (incident, kind, detail) is stored once."""
        text = json.dumps(detail, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO incident_events (incident_id, job_key, source, kind, observed_at, detail,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (incident_id, job_key, source, kind, observed_at, text, now_iso()),
            )

    def list_events(self, incident_id=None, job_key=None):
        if incident_id:
            rows = self._rows("SELECT * FROM incident_events WHERE incident_id = ? ORDER BY id", (incident_id,))
        elif job_key:
            rows = self._rows("SELECT * FROM incident_events WHERE job_key = ? ORDER BY id", (job_key,))
        else:
            rows = self._rows("SELECT * FROM incident_events ORDER BY id DESC LIMIT 200")
        for row in rows:
            row["detail"] = json.loads(row["detail"])
        return rows

    def record_live_vision_alert(self, job_key, alert):
        """Keep the first repeat alert for a live job across worker or app restarts."""
        detail = json.dumps(alert, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self._conn.execute(
                "INSERT INTO incident_events (incident_id, job_key, source, kind, observed_at, detail, created_at)"
                " SELECT ?, ?, 'live-lan', 'vision_live_alert', ?, ?, ?"
                " WHERE NOT EXISTS (SELECT 1 FROM incident_events WHERE incident_id = ? AND kind = 'vision_live_alert')",
                (alert["id"], job_key, alert["received_at"], detail, datetime.now(timezone.utc).isoformat(), alert["id"]),
            )

    def register_failure(self, device, encoded):
        from guardian import failure_cases
        if not device:
            raise ValueError("no printer")
        jpeg = failure_cases.decode(encoded)
        feature = failure_cases.features(jpeg)
        digest = hashlib.sha256(jpeg).hexdigest()
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.execute("INSERT OR IGNORE INTO vision_failures VALUES (?, ?, ?, ?, ?)",
                                     (device, digest, jpeg, feature, now_iso()))
            self._conn.execute("DELETE FROM vision_failures WHERE device=? AND rowid NOT IN "
                               "(SELECT rowid FROM vision_failures WHERE device=? ORDER BY rowid DESC LIMIT ?)",
                               (device, device, failure_cases.LIMIT))
            return {"added": bool(cur.rowcount), "count": self.failure_count(device)}

    def failure_page(self, device, page):
        import base64
        if type(page) is not int or not 0 <= page < 75:
            raise ValueError("invalid page")
        with self._lock:
            count = self.failure_count(device)
            rows = self._rows("SELECT saved_at, jpeg FROM vision_failures WHERE device=? "
                              "ORDER BY rowid DESC LIMIT 4 OFFSET ?", (device, page * 4))
        return {"count": count, "items": [
            {"saved": row["saved_at"], "photo": base64.b64encode(row["jpeg"]).decode("ascii")}
            for row in rows]}

    def failure_count(self, device):
        return self._one("SELECT count(*) AS n FROM vision_failures WHERE device=?", (device,))["n"]

    def failure_reference(self, device, jpeg):
        from guardian.failure_cases import nearest
        if not device:
            return None
        rows = self._rows("SELECT digest, feature FROM vision_failures WHERE device=? ORDER BY rowid DESC", (device,))
        selected = nearest(rows, jpeg)
        if selected:
            match = self._one("SELECT jpeg FROM vision_failures WHERE device=? AND digest=?",
                              (device, selected["digest"]))
            return match["jpeg"] if match else None
        return None

    def stage_vision_example(self, device, incident_id, frame_id, jpeg):
        """Only the second frame of a newly confirmed alert is a review candidate."""
        if (not device or not isinstance(jpeg, bytes) or not 4 < len(jpeg) <= 8 * 1024 * 1024
                or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
                or hashlib.sha256(jpeg).hexdigest() != frame_id):
            return False
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO vision_examples VALUES (?, 'pending', ?, ?, ?, ?)",
                (device, incident_id, frame_id, jpeg, now_iso()))
        return True

    def vision_example(self, device, *, pending=None):
        stage = "pending" if pending else "normal"
        row = self._one("SELECT incident_id, frame_id, jpeg FROM vision_examples WHERE device=? AND stage=?",
                        (device, stage))
        if not row or (pending and row["incident_id"] != pending):
            return None
        return row["jpeg"] if hashlib.sha256(row["jpeg"]).hexdigest() == row["frame_id"] else None

    def vision_example_stage(self, device, incident_id):
        row = self._one("SELECT stage FROM vision_examples WHERE device=? AND incident_id=?",
                        (device, incident_id))
        return row["stage"] if row else None

    def forget_example(self, device):
        with self._lock:
            self._conn.execute("DELETE FROM vision_examples WHERE device=? AND stage='normal'", (device,))

    def expire_pending_examples(self, cutoff):
        with self._lock:
            self._conn.execute("DELETE FROM vision_examples WHERE stage='pending' AND saved_at < ?", (cutoff,))

    def review_vision(self, device, event, at):
        """Commit the user's decision and the precise matching photo as one transaction."""
        incident = event["incident_id"]
        frames = event["detail"].get("frame_ids") or []
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            saved = False
            if frames and self.vision_example(device, pending=incident):
                saved = self._conn.execute(
                    "UPDATE OR REPLACE vision_examples SET stage='normal', saved_at=?"
                    " WHERE device=? AND stage='pending' AND incident_id=? AND frame_id=?",
                    (at, device, incident, frames[-1])).rowcount == 1
            self.record_event(incident, "vision_review_normal", {"decision": "normal", "example_saved": saved},
                              source="live-lan", job_key=event["job_key"], observed_at=at)

    # ---- pause attempts -----------------------------------------------
    def claim_attempt(self, device_id, job_id, incident_id, *, adapter, at):
        """Atomically claim the single control attempt of an incident.

        Returns (claimed, row). ``claimed`` is False when an attempt already
        exists, in which case the stored attempt is returned unchanged.
        """
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO pause_attempts (device_id, job_id, incident_id, claimed_at, adapter)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (device_id, job_id, incident_id, at, adapter),
                )
                claimed = True
            except sqlite3.IntegrityError:
                claimed = False
            return claimed, self.get_attempt(device_id, job_id, incident_id)

    def update_attempt(self, device_id, job_id, incident_id, **fields):
        allowed = {"sent_at", "transport", "verification", "verified_at", "detail"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if "detail" in updates and not isinstance(updates["detail"], str):
            updates["detail"] = json.dumps(updates["detail"], ensure_ascii=False, sort_keys=True)
        if not updates:
            return self.get_attempt(device_id, job_id, incident_id)
        with self._lock:
            self._conn.execute(
                "UPDATE pause_attempts SET %s WHERE device_id = ? AND job_id = ? AND incident_id = ?"
                % ", ".join("%s = ?" % key for key in updates),
                list(updates.values()) + [device_id, job_id, incident_id],
            )
        return self.get_attempt(device_id, job_id, incident_id)

    def get_attempt(self, device_id, job_id, incident_id):
        row = self._one(
            "SELECT * FROM pause_attempts WHERE device_id = ? AND job_id = ? AND incident_id = ?",
            (device_id, job_id, incident_id),
        )
        if row and row.get("detail"):
            row["detail"] = json.loads(row["detail"])
        return row

    def list_attempts(self):
        rows = self._rows("SELECT * FROM pause_attempts ORDER BY claimed_at DESC")
        for row in rows:
            if row.get("detail"):
                row["detail"] = json.loads(row["detail"])
        return rows

    # ---- live documents -----------------------------------------------
    def save_live_document(self, document):
        text = json.dumps(document, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO live_documents (document, received_at) VALUES (?, ?)", (text, now_iso()),
            )

    def latest_live_document(self):
        row = self._one("SELECT * FROM live_documents ORDER BY id DESC LIMIT 1")
        if row is None:
            return None
        return {"document": json.loads(row["document"]), "received_at": row["received_at"]}

    # ---- LAN link documents ---------------------------------------------
    # Normalized observations received over the read-only LAN link, kept apart
    # from manually posted Live documents so the two are never the same evidence.
    def save_link_document(self, device_id, document):
        text = json.dumps(document, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO link_documents (device_id, document, saved_at) VALUES (?, ?, ?)"
                " ON CONFLICT(device_id) DO UPDATE SET document = excluded.document, saved_at = excluded.saved_at",
                (device_id, text, now_iso()),
            )

    def latest_link_document(self, device_id):
        row = self._one("SELECT * FROM link_documents WHERE device_id = ?", (device_id,))
        return json.loads(row["document"]) if row else None

    def printer_label(self):
        row = self._one("SELECT name FROM printer_label WHERE id = 1")
        return row["name"] if row else None

    def save_printer_label(self, name):
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO printer_label (id, name) VALUES (1, ?)", (name,))

    def printer_profile(self):
        profile = self._one("SELECT host, serial, camera_enabled, keychain_account FROM printer_profile WHERE id = 1")
        if profile:
            profile["camera_enabled"] = bool(profile["camera_enabled"])
        return profile

    def save_printer_profile(self, profile):
        with self._lock:
            self._conn.execute(
                "INSERT INTO printer_profile (id, host, serial, camera_enabled, keychain_account)"
                " VALUES (1, :host, :serial, :camera_enabled, :keychain_account)"
                " ON CONFLICT(id) DO UPDATE SET host = excluded.host, serial = excluded.serial,"
                " camera_enabled = excluded.camera_enabled, keychain_account = excluded.keychain_account",
                profile,
            )

    def clear_printer_profile(self):
        with self._lock:
            self._conn.execute("DELETE FROM printer_profile WHERE id = 1")

    # ---- installation-area weather --------------------------------------
    def set_weather_location(self, label, latitude, longitude):
        label = _blank(label)
        lat, lon = _number(latitude), _number(longitude)
        if not label or len(label) > 100 or lat is None or lon is None:
            raise ValueError("a region label and coordinates are required")
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise ValueError("coordinates are out of range")
        lat, lon = round(lat, 3), round(lon, 3)
        with self._lock:
            self._conn.execute(
                "INSERT INTO weather_profile (id, label, latitude, longitude) VALUES (1, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET label = excluded.label, latitude = excluded.latitude,"
                " longitude = excluded.longitude, observation = NULL"
                " WHERE label != excluded.label OR latitude != excluded.latitude OR longitude != excluded.longitude",
                (label, lat, lon),
            )
        return {"label": label, "latitude": lat, "longitude": lon}

    def weather_location(self):
        return self._one("SELECT label, latitude, longitude FROM weather_profile WHERE id = 1")

    def clear_weather_location(self):
        with self._lock:
            self._conn.execute("DELETE FROM weather_profile WHERE id = 1")

    def cached_weather(self, location):
        row = self._one(
            "SELECT observation FROM weather_profile WHERE id = 1 AND label = :label"
            " AND latitude = :latitude AND longitude = :longitude", location,
        )
        return json.loads(row["observation"]) if row and row["observation"] else None

    def save_weather_observation(self, location, observation):
        text = json.dumps(observation, ensure_ascii=False, allow_nan=False)
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE weather_profile SET observation = :observation WHERE id = 1 AND label = :label"
                " AND latitude = :latitude AND longitude = :longitude", {**location, "observation": text},
            )
            return cursor.rowcount == 1

    def save_job_weather(self, job_key, observation):
        """Keep the first checked weather report with a known live job."""
        text = json.dumps(observation, ensure_ascii=False, allow_nan=False)
        with self._lock:
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO job_weather (job_key, observation, recorded_at)"
                " SELECT job_key, ?, ? FROM jobs"
                " WHERE job_key = ? AND source IN ('live', 'live-lan') AND job_id IS NOT NULL AND job_id != ''",
                (text, now_iso(), job_key),
            )
            return cursor.rowcount == 1

    def job_weather(self, job_key):
        row = self._one("SELECT observation FROM job_weather WHERE job_key = ?", (job_key,))
        return json.loads(row["observation"]) if row else None

    # ---- demo data ------------------------------------------------------
    def clear_mock_records(self):
        """Remove mock-sourced incidents, attempts and jobs. Replay and user records stay."""
        with self._lock:
            self._conn.execute("DELETE FROM incident_events WHERE source = 'mock'")
            self._conn.execute("DELETE FROM pause_attempts WHERE adapter = 'mock'")
            self._conn.execute("DELETE FROM jobs WHERE source = 'mock' AND spool_id IS NULL"
                               " AND result_note IS NULL AND user_check_note IS NULL")
