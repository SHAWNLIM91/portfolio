"""Mobile projection of the dashboard state and the P1S camera snapshot.

``mobile_snapshot(state, camera=None)`` turns one ``App.state(...)`` result (harness
evaluation plus, for the LAN path, ``LiveLink.snapshot()``) and one camera snapshot
into a small JSON-compatible dictionary for the mobile GUI. It reads only, does no
I/O and sends nothing to the printer.

Rules kept here (FR-25, AT-22 scope):

* Status freshness and camera freshness are independent facts. Neither one makes
  the other fresh.
* While the LAN link reconnects (no new report yet), the status is not fresh. Last
  observed progress, layers and temperatures stay visible as last observations.
  The remaining time does not.
* File name and remaining time come only from LAN fields that belong to the job
  and the report that the harness evaluated (link ``last_report_at`` equals the
  evaluated ``last_received_at``), received between that job's first observation
  and that report. Remaining time is shown only for a current PRINTING or PAUSED
  job. Mock, replay and manual Live inputs never supply them.
* A current supply slot, target temperatures and print speed require a fresh
  active LAN job. A tray product ID describes the tray, not the slicer preset.
* The camera is fresh only while receiving, with a valid receipt time and a full
  lowercase SHA-256 frame reference.
* A missing value is ``None``; a reported ``0`` stays ``0``.
* The output is built from an allow-list. Raw topics, host, serial, TLS name,
  Access Code, error text and JPEG bytes are never copied.
"""

from __future__ import annotations

import math
import re

from print_guardian import JOB_STATES, timestamp
from guardian.live_link import LINK_STATES
from guardian.p1s_camera import STATES as CAMERA_STATES


SOURCES = frozenset({"mock", "replay", "live", "live-lan"})
REAL_SCENARIOS = frozenset({"live", "lan"})
SCENARIO_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
LOCAL_ACCESS = frozenset({"connected", "unavailable", "disconnected", "unknown"})
FRAME_ID = re.compile(r"[0-9a-f]{64}")  # used with fullmatch: no trailing newline accepted
ACTIVE_JOB_STATES = frozenset({"PRINTING", "PAUSED"})
JOB_NAME_LIMIT = 200
MEASUREMENTS = ("progress_pct", "layer", "total_layers", "nozzle_c", "nozzle_target_c", "bed_c", "bed_target_c")

CAMERA_NOT_CONFIGURED = "not_configured"
CAMERA_LABELS = dict(CAMERA_STATES, not_configured="카메라 수신 미설정", unknown="카메라 상태 확인 불가")
CAMERA_NOT_REAL_LABEL = "모의·재생 입력에는 실기 카메라를 표시하지 않음"


def _number(value):
    """A finite int/float; booleans, text and missing values are None. ``0`` stays ``0``."""
    if type(value) in (int, float) and math.isfinite(value):
        return value
    return None


def _time(value):
    parsed = timestamp(value)
    return parsed.isoformat() if parsed else None


def _text(value, limit=JOB_NAME_LIMIT):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and len(value) <= limit and value.isprintable() else None


def _mapping(value):
    return value if isinstance(value, dict) else {}


# ---- status --------------------------------------------------------------------

def _lan_entry(values, key, job_started, report_at):
    """A LAN display entry ``{"value", "updated_at"}`` received during the current job,
    no later than the report the harness evaluated."""
    entry = _mapping(values.get(key))
    updated = timestamp(entry.get("updated_at"))
    if updated is None or updated < job_started or updated > report_at:
        return None
    return entry.get("value")


def _lan_job_fields(state, status, link, job_state):
    """Project only fields attributable to the LAN job evaluated by the harness."""
    values = _mapping(link.get("values"))
    job_id = state.get("job_id")
    job = _mapping(state.get("job"))
    if not isinstance(job_id, str) or not job_id or values.get("job_id") != job_id or job.get("job_id") != job_id:
        return None, None, None, None
    # The link snapshot and the harness result may be taken at different instants. The LAN
    # values are used only when both describe the same last report.
    report_at = timestamp(link.get("last_report_at"))
    if report_at is None or report_at != timestamp(status.get("last_received_at")):
        return None, None, None, None
    # The stored job interval starts at the first observation of this job; a value received
    # before it belongs to an earlier job even when the report state still carries it.
    started = timestamp(job.get("first_observed_at"))
    if started is None:
        return None, None, None, None
    name = _text(_lan_entry(values, "file", started, report_at))
    if name is not None and job_id.startswith("lan-run:") and not job_id.startswith("lan-run:%s@" % name[:80]):
        name = None
    # Remaining time describes a running job only; a finished or idle job may still carry
    # the last value from while it ran. Fresh status is implied by a known job_state.
    remaining = None
    filament = None
    settings = None
    if job_state in ACTIVE_JOB_STATES:
        remaining = _number(_lan_entry(values, "remaining_min", started, report_at))
        if remaining is not None and remaining < 0:
            remaining = None
        # A P1S can reuse a work identifier across runs. Ignore values from
        # before a later active transition even if the store retains that ID.
        current_run = timestamp(values.get("print_settings_since"))
        if current_run is not None and current_run <= report_at:
            active_since = max(started, current_run)
            candidate = _mapping(values.get("filament"))
            selected = timestamp(candidate.get("received_at"))
            if selected is not None and active_since <= selected <= report_at:
                filament = {key: candidate.get(key) for key in (
                    "source", "ams_unit", "ams_slot", "material", "color_hex", "profile_id", "received_at",
                )}
            reported = {field: _number(_lan_entry(values, field, active_since, report_at)) for field in (
                "nozzle_target_c", "bed_target_c", "speed_mode", "speed_pct",
            )}
            if any(value is not None for value in reported.values()):
                settings = {"source": "p1s-report", **reported}
    return name, remaining, filament, settings


def _status(state, source):
    empty = bool(state.get("empty")) or not isinstance(state.get("status"), dict)
    status = {} if empty else state["status"]
    link = _mapping(state.get("link"))
    fresh = status.get("freshness") == "fresh"
    if source == "live-lan":
        # The harness result and the link snapshot must both show a received, current report.
        fresh = fresh and link.get("state") == "receiving" and link.get("freshness") == "fresh"
        connection = link.get("state") if link.get("state") in LINK_STATES else "unknown"
    else:
        connection = status.get("local_access") if status.get("local_access") in LOCAL_ACCESS else "unknown"
    job_state = status.get("current_job_state")
    job_state = job_state if fresh and job_state in JOB_STATES else "unknown"
    observed = _mapping(status.get("last_observed_job"))
    result = {
        "status_fresh": fresh,
        "status_received_at": _time(status.get("last_received_at")),
        "connection_state": connection,
        "job_state": job_state,
    }
    result.update({field: _number(observed.get(field)) for field in MEASUREMENTS})
    name, remaining, filament, settings = (
        _lan_job_fields(state, status, link, job_state) if source == "live-lan" and not empty
        else (None, None, None, None)
    )
    result["job_name"] = name
    result["remaining_min"] = remaining
    result["filament"] = filament
    result["print_settings"] = settings
    return result


# ---- camera --------------------------------------------------------------------

def _camera_snapshot(state, camera):
    if camera is not None:
        snapshot = getattr(camera, "snapshot", None)
        return snapshot() if callable(snapshot) else camera
    return state.get("camera_link")


def _not_configured(label=None):
    return {"fresh": False, "state": CAMERA_NOT_CONFIGURED,
            "status_label": label or CAMERA_LABELS[CAMERA_NOT_CONFIGURED], "received_at": None, "frame_id": None}


def _camera(state, camera, real):
    if not real:
        return _not_configured(CAMERA_NOT_REAL_LABEL)
    snapshot = _camera_snapshot(state, camera)
    if not isinstance(snapshot, dict):
        return _not_configured()
    status = snapshot.get("state") if snapshot.get("state") in CAMERA_STATES else "unknown"
    frame_id = snapshot.get("frame_id")
    received_at = _time(snapshot.get("received_at"))
    # Fresh needs a receiving camera, a valid receipt time and a full SHA-256 frame reference.
    fresh = (snapshot.get("fresh") is True and status == "receiving" and received_at is not None
             and isinstance(frame_id, str) and FRAME_ID.fullmatch(frame_id) is not None)
    if status == "receiving" and not fresh:
        status = "stale"
    return {
        "fresh": fresh,
        "state": status,
        "status_label": CAMERA_LABELS[status],
        "received_at": received_at,
        # Only a current frame may be referenced; an earlier frame is never shown as the scene now.
        "frame_id": frame_id if fresh else None,
    }


# ---- public API ------------------------------------------------------------------

def mobile_snapshot(state, camera=None):
    """Project one dashboard state and camera snapshot for the mobile GUI.

    ``state`` is an ``App.state(...)`` result. ``camera`` is a ``CameraLink``, its
    ``snapshot()`` dictionary, or None (then ``state["camera_link"]`` is used if present).
    """
    state = _mapping(state)
    source = state.get("source") if state.get("source") in SOURCES else None
    scenario = state.get("scenario")
    scenario = scenario if isinstance(scenario, str) and SCENARIO_PATTERN.match(scenario) else None
    real = source in {"live", "live-lan"} and scenario in REAL_SCENARIOS
    result = {"source": source, "scenario": scenario}
    result.update(_status(state, source))
    result["camera"] = _camera(state, camera, real)
    return {key: result[key] for key in (
        "source", "scenario", "job_name", "job_state", "status_fresh", "status_received_at", "connection_state",
        "progress_pct", "layer", "total_layers", "remaining_min",
        "nozzle_c", "nozzle_target_c", "bed_c", "bed_target_c", "camera", "filament", "print_settings",
    )}
