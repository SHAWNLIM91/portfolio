"""Owner-only print monitoring and records over HTTPS Tailscale Serve."""

from __future__ import annotations

from datetime import date
import hashlib
import json
import math
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from guardian.fleet import split_path
from guardian import __version__
from guardian.job_months import valid_month
from guardian.mobile_live import FRAME_ID, MEASUREMENTS
from guardian.p1s_camera import MAX_JPEG_BYTES
from guardian.remote_dashboard import _CSP, _PAGE
from guardian import inventory, supplies, web_app, web_push
from guardian.native_push import RegistrationLimitError, TestRateLimitError
from guardian.store import (
    MAINTENANCE_FIELDS, MAINTENANCE_KINDS, SPOOL_FIELDS, HourBaselineConflict, MaintenanceConflict, RegistrationRequestConflict,
    SpoolRequestConflict,
)


DEFAULT_PORT = 8770
_APNS_STATUS_PATH = "/api/v1/apns/status"
_APNS_REGISTER_PATH = "/api/v1/apns/register"
_APNS_UNREGISTER_PATH = "/api/v1/apns/unregister"
_APNS_TEST_PATH = "/api/v1/apns/test"
_APNS_RECEIPT_PATH = "/api/v1/apns/receipt"
_APNS_WRITES = {_APNS_REGISTER_PATH, _APNS_UNREGISTER_PATH, _APNS_TEST_PATH, _APNS_RECEIPT_PATH}
_NTFY_STATUS_PATH = "/api/v1/ntfy/status"
_NTFY_TEST_PATH = "/api/v1/ntfy/test"
_NTFY_SETUP_PATH = "/setup/ntfy"
_PAUSE_BLOCKERS = ("not_printing", "reviewed_normal", "awaiting_deadline", "insufficient_sends", "pause_disabled",
                   "control_unverified", "job_interrupted", "already_decided")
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
_SUPPLY_PATH = "/api/v1/supplies"
_SPOOL_PATH = "/api/v1/spools"
_HOURS_PATH = "/api/v1/maintenance/hours"
_MAINTENANCE_PATH = "/api/v1/maintenance/records"
_MAINTENANCE_EDIT_PATH = "/api/v1/maintenance/records/edit"
_FAILURE_PATH = "/api/v1/vision/failure"
_VISION_NORMAL_PATH = "/api/v1/vision/normal"
_WRITE_LIMIT = 16 * 1024
_JSON_CONTENT = re.compile(r"application/json(?:\s*;\s*charset=utf-8)?", re.IGNORECASE)
_REQUEST_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_VISION_INCIDENT_ID = re.compile(r"vision-loose-[0-9a-f]{24}")


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _text(value, limit=600):
    return value if isinstance(value, str) and len(value) <= limit and value.isprintable() else None


def _number(value):
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def _positive_sqlite_int(value):
    return type(value) is int and 0 < value < 2 ** 63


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
    if (not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id)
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


def _hours(value):
    if type(value) not in (int, float):
        raise ValueError("hours must be numeric")
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("hours must be nonnegative and finite")
    return value or 0.0


def _hours_request(data):
    if set(data) != {"hours", "as_of", "source", "expected_id"}:
        raise ValueError("invalid hour baseline request")
    hours = _hours(data["hours"])
    as_of, source, expected_id = data["as_of"], data["source"], data["expected_id"]
    if (not isinstance(as_of, str) or date.fromisoformat(as_of).isoformat() != as_of
            or not isinstance(source, str) or not _text(source.strip(), _VIEW_LABEL_LENGTH)
            or (expected_id is not None and not _positive_sqlite_int(expected_id))):
        raise ValueError("invalid hour baseline date, source or revision")
    return hours, as_of, source.strip(), expected_id


def _maintenance_fields(fields, *, editing=False):
    if not isinstance(fields, dict) or not fields or fields.keys() - set(MAINTENANCE_FIELDS):
        raise ValueError("invalid maintenance fields")
    values = {}
    for key, raw in fields.items():
        if raw is None:
            if editing:
                values[key] = None
            continue
        if key == "hours_at":
            values[key] = _hours(raw)
            continue
        if not isinstance(raw, str):
            raise ValueError("invalid maintenance field")
        value = raw.strip()
        if not value:
            if editing:
                values[key] = None
            continue
        if _text(value, 600 if key == "note" else _VIEW_LABEL_LENGTH) is None:
            raise ValueError("invalid maintenance field")
        if key == "performed_on" and date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid maintenance date")
        if key == "performed_time" and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) is None:
            raise ValueError("invalid maintenance time")
        values[key] = value
    if ("part" in values and not values["part"]) or ("kind" in values and values["kind"] not in MAINTENANCE_KINDS):
        raise ValueError("invalid maintenance part or kind")
    return values


def _maintenance_request(data):
    if set(data) != {"request_id", "fields"}:
        raise ValueError("invalid maintenance request")
    request_id = data["request_id"]
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise ValueError("invalid maintenance request ID")
    values = _maintenance_fields(data["fields"])
    if not values.get("part") or not values.get("kind"):
        raise ValueError("maintenance part and kind are required")
    if not values.get("performed_on") and ("hours_at" not in values or values.get("performed_time")):
        raise ValueError("the maintenance date or usage hours are required")
    if "hours_at" not in values:
        values.pop("hours_source", None)
    return request_id, values


def _maintenance_edit_request(data):
    if (set(data) != {"maintenance_id", "expected_revision", "fields"}
            or not _positive_sqlite_int(data["maintenance_id"]) or not _positive_sqlite_int(data["expected_revision"])):
        raise ValueError("invalid maintenance edit request")
    return data["maintenance_id"], data["expected_revision"], _maintenance_fields(data["fields"], editing=True)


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
    if alert_view:
        for key in ("sent_reminders", "delivered_reminders"):
            count = alert.get(key)
            if type(count) is int and 0 <= count <= 6:
                alert_view[key] = count
        seconds = alert.get("remaining_seconds")
        if type(seconds) is int and 0 <= seconds <= 1800:
            alert_view["remaining_seconds"] = seconds
        if alert.get("example") in ("pending", "normal"):
            alert_view["example"] = alert["example"]
        if alert.get("pause_outcome") in ("blocked", "accepted", "failed", "unknown", "paused_observed"):
            alert_view["pause_outcome"] = alert["pause_outcome"]
        if _text(alert.get("notice"), 200):
            alert_view["notice"] = alert["notice"]
        blockers = alert.get("pause_blockers")
        if isinstance(blockers, (tuple, list)):
            alert_view["pause_blockers"] = [code for code in _PAUSE_BLOCKERS if code in blockers]
    return {
        "version": 1,
        "print": view,
        "vision": {
            "state": _text(vision.get("state")),
            **({"recording": _text(vision["recording"], 90)} if vision.get("recording") else {}),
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
                projected = {"label": label, "value": value}
                if _positive_sqlite_int(row.get("record_id")):
                    projected["record_id"] = row["record_id"]
                rows.append(projected)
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
    if section == "maintenance" and "baseline" in data:
        result["baseline"] = _project_hour_baseline(data["baseline"])
        usage = _mapping(data.get("usage_hours"))
        result["usage_hours"] = {key: _number(usage.get(key)) for key in ("total_hours", "observed_hours")} if usage else None
    if section == "maintenance" and isinstance(data.get("maintenance_records"), list):
        result["maintenance_records"] = [record for raw in data["maintenance_records"][:580]
                                         if (record := _project_maintenance_record(raw))]
    return result


def _project_hour_baseline(value):
    if not isinstance(value, dict) or not _positive_sqlite_int(value.get("id")):
        return None
    return {"id": value["id"], "hours": _number(value.get("hours")), "as_of": _text(value.get("as_of"), 10),
            "source": _text(value.get("source"), _VIEW_LABEL_LENGTH)}


def _project_maintenance_record(value):
    data = _mapping(value)
    if not _positive_sqlite_int(data.get("id")) or not _positive_sqlite_int(data.get("revision")):
        return None
    part, kind = (_text(data.get(key), _VIEW_LABEL_LENGTH) for key in ("part", "kind"))
    if not part or not kind:
        return None
    return {"id": data["id"], "revision": data["revision"], "part": part, "kind": kind,
            "performed_on": _text(data.get("performed_on"), 10) or None,
            "performed_time": _text(data.get("performed_time"), 5) or None,
            "hours_at": _number(data.get("hours_at")), "note": _text(data.get("note")),
            "hours_source": _text(data.get("hours_source"), _VIEW_LABEL_LENGTH),
            "related_incident_id": _text(data.get("related_incident_id"), _VIEW_LABEL_LENGTH)}


def make_remote_server(*, owner, hostname, snapshot, frame, port=DEFAULT_PORT, views=None, register_spool=None,
                       register_failure=None, mark_vision_normal=None, native_push=None, ntfy_push=None, web_push_service=None, save_hours=None,
                       register_maintenance=None, update_maintenance=None, fleet=None, evidence=None, supply_store=None):
    """Bind to localhost. Serve authenticates the viewer and replaces identity headers."""
    if (not isinstance(owner, str) or not 1 <= len(owner) <= 254
            or not owner.isascii() or not owner.isprintable() or " " in owner or "," in owner):
        raise ValueError("a single Tailscale login is required")
    if not isinstance(hostname, str) or _HOSTNAME.fullmatch(hostname) is None:
        raise ValueError("the Tailscale Serve DNS name or its :8443 authority is required")
    origin = f"https://{hostname}"
    write_paths = {path for path, callback in ((_SUPPLY_PATH, supply_store), (_SPOOL_PATH, register_spool),
                                                (_VISION_NORMAL_PATH, mark_vision_normal), (_FAILURE_PATH, register_failure),
                                                (_HOURS_PATH, save_hours),
                                                (_MAINTENANCE_PATH, register_maintenance),
                                                (_MAINTENANCE_EDIT_PATH, update_maintenance)) if callback is not None}
    capabilities = _REMOTE_CAPABILITIES + (("maintenance_hours",) if save_hours is not None else ())
    if register_maintenance is not None and update_maintenance is not None:
        capabilities += ("maintenance_edit",)
    if register_failure:
        capabilities += ("failure_cases",)
    if evidence:
        capabilities += ("vision_feedback",)
    if fleet:
        capabilities += ("multi_printer",)
    if web_push_service is not None:
        write_paths |= web_push.WRITE_PATHS
        capabilities += ("web_push",)
    if native_push is not None:
        write_paths |= _APNS_WRITES
    if ntfy_push is not None:
        write_paths.add(_NTFY_TEST_PATH)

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

        def _reply(self, status, body=b"", content_type="text/plain; charset=utf-8", *, csp=_CSP):
            self.send_response_only(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", csp)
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

        def _route(self):
            key, path = split_path(self.requestline.split()[1])
            self.target = None
            if key != "main":
                self.target = fleet.get(key) if fleet else None
                if self.target is None:
                    self._reply(404)
                    return None
            return path

        def _get_frame(self, frame_id):
            try:
                jpeg = (self.target.remote_frame if self.target else frame)(frame_id)
            except Exception:
                self._reply(503)
                return
            if (not isinstance(jpeg, bytes) or not 4 <= len(jpeg) <= MAX_JPEG_BYTES
                    or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")
                    or hashlib.sha256(jpeg).hexdigest() != frame_id):
                self._reply(404)
                return
            self._reply(200, jpeg, "image/jpeg")

        def _print_view(self):
            view = _project_snapshot(self.target.remote_snapshot() if self.target else snapshot())
            alert = view["vision"]["alert"]
            if web_push_service and alert and _VISION_INCIDENT_ID.fullmatch(alert.get("id") or ""):
                # Project browser receipts after the control decision. Push database
                # failures must never prevent a viewer from receiving printer data.
                try:
                    channel = web_push_service.for_printer(self.target.printer_id if self.target else "main")
                    if channel.has_subscriptions():
                        alert["web_sent"] = len(channel.sent_slots(alert["id"]))
                        alert["web_received"] = len(channel.delivered_slots(alert["id"]))
                except (OSError, sqlite3.Error, ValueError):
                    pass
            return view

        def do_GET(self):
            if not self._allowed():
                self._reply(403)
                return
            raw_path = self._route()
            if raw_path is None:
                return
            match = re.fullmatch(r"/api/v1/vision/evidence/(vision-loose-[a-f0-9]{24})\.jpg", raw_path)
            if match and evidence:
                try:
                    read = self.target.vision_evidence if self.target else evidence
                    jpeg = read(match.group(1))
                except Exception:
                    self._reply(503)
                    return
                if (isinstance(jpeg, bytes) and 4 < len(jpeg) <= MAX_JPEG_BYTES
                        and jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")):
                    self._reply(200, jpeg, "image/jpeg")
                else:
                    self._reply(404)
                return
            if raw_path == "/api/v1/printers" and fleet:
                self._send_json(fleet.directory)
                return
            if self.target is None and raw_path in web_app.ROUTES:
                self._reply(200, *web_app.asset(raw_path), csp=web_app.CSP)
                return
            if raw_path == "/api/v1/webpush/status" and self.target is None:
                self._send_json(lambda: web_push.status(web_push_service))
                return
            if raw_path == "/":
                self._reply(200, _PAGE, "text/html; charset=utf-8")
                return
            if supply_store is not None and raw_path in (_SUPPLY_PATH + "/materials", _SUPPLY_PATH + "/maintenance"):
                store = self.target.store if self.target else supply_store
                self._send_json(lambda: supplies.summary(store, raw_path.split("/")[-1]))
                return
            if raw_path == "/api/v1/print":
                self._send_json(self._print_view)
                return
            reader = self.target.remote_view if self.target else views
            if raw_path == "/api/v1/version":
                self._send_json(lambda: {"version": __version__, "capabilities": capabilities})
                return
            if raw_path == _APNS_STATUS_PATH:
                self._send_json(lambda: {"configured": native_push is not None})
                return
            if raw_path == _NTFY_STATUS_PATH:
                self._send_json(lambda: {"configured": ntfy_push is not None})
                return
            if raw_path == _NTFY_SETUP_PATH and ntfy_push is not None:
                self._reply(200, ntfy_push.topic.encode("ascii"))
                return
            match = _FRAME_QUERY.fullmatch(raw_path)
            if match:
                self._get_frame(match.group(1))
                return
            # BaseHTTPRequestHandler normalizes leading slashes in self.path.
            job_query = _JOB_QUERY.fullmatch(raw_path)
            if views is not None and job_query:
                month, month_page, page = job_query.groups()
                self._send_json(lambda: _project_view(reader("jobs", month=month, page=int(month_page or page or 1)), "jobs"))
                return
            match = _VIEW_PATH.fullmatch(raw_path)
            if views is not None and match:
                section = match.group(1)
                self._send_json(lambda: _project_view(reader(section), section))
                return
            self._reply(404)

        def _deny_method(self):
            self._reply(405 if self._allowed() else 403)

        def _write_json(self, photo=False):
            content_type = self.headers.get_all("Content-Type", [])
            lengths = self.headers.get_all("Content-Length", [])
            if (len(content_type) != 1 or _JSON_CONTENT.fullmatch(content_type[0]) is None
                    or self.headers.get_all("Content-Encoding") is not None):
                self._reply(415)
                return None
            if (len(lengths) != 1 or re.fullmatch(r"[0-9]{1,6}" if photo else r"[0-9]{1,5}", lengths[0]) is None
                    or self.headers.get_all("Transfer-Encoding") is not None):
                self._reply(400)
                return None
            length = int(lengths[0])
            from guardian.failure_cases import MAX_BODY
            if length > (MAX_BODY if photo else _WRITE_LIMIT):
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
            path = self._route()
            if path is None:
                return
            if path not in write_paths:
                self._reply(405)
                return
            if self.headers.get_all("Origin") != [origin]:
                self._reply(403)
                return
            data = self._write_json(path == _FAILURE_PATH)
            if data is None:
                return
            if path in web_push.WRITE_PATHS:
                if self.target is not None:
                    self._reply(404)
                    return
                code = web_push.action(web_push_service, path, data)
                if code == 200:
                    self._send_json(lambda: {"accepted": True})
                else:
                    self._reply(code)
            elif path == _SUPPLY_PATH:
                try:
                    saved = supplies.save(self.target.store if self.target else supply_store, data)
                except inventory.Changed:
                    self._reply(409)
                except (ValueError, TypeError, OverflowError):
                    self._reply(400)
                except Exception:
                    self._reply(503)
                else:
                    self._send_json(lambda: saved)
            elif path == _SPOOL_PATH:
                self._register_spool(data)
            elif path == _HOURS_PATH:
                self._save_hours(data)
            elif path == _MAINTENANCE_PATH:
                self._register_maintenance(data)
            elif path == _MAINTENANCE_EDIT_PATH:
                self._update_maintenance(data)
            elif path == _FAILURE_PATH:
                try:
                    save = self.target.register_failure if self.target else register_failure
                    receipt = save(data)
                except (ValueError, TypeError):
                    self._reply(400)
                except Exception:
                    self._reply(503)
                else:
                    if receipt is None:
                        self._reply(409)
                    else:
                        self._send_json(lambda: receipt)
            elif path == _VISION_NORMAL_PATH:
                self._mark_vision_normal(data)
            elif path == _NTFY_TEST_PATH:
                self._test_ntfy(data)
            else:
                self._apns_action(path, data)

        def _test_ntfy(self, data):
            if data:
                self._reply(400)
                return
            try:
                accepted = ntfy_push.test()
            except (OSError, sqlite3.Error):
                self._reply(503)
                return
            self._send_json(lambda: {"accepted": accepted})

        def _apns_action(self, path, data):
            if path == _APNS_RECEIPT_PATH:
                self._record_apns_receipt(data)
                return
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

        def _record_apns_receipt(self, data):
            receipt = data.get("receipt")
            if set(data) != {"receipt"} or not isinstance(receipt, str) or re.fullmatch(r"[a-f0-9]{64}", receipt) is None:
                self._reply(400)
                return
            try:
                accepted = native_push.record_receipt(receipt)
            except Exception:
                self._reply(503)
                return
            if accepted is not True:
                self._reply(404)
                return
            self._send_json(lambda: {"accepted": True})

        def _register_spool(self, data):
            try:
                request_id, values = _spool_request(data)
            except (ValueError, OverflowError):
                self._reply(400)
                return
            try:
                register = self.target.store.register_remote_spool if self.target else register_spool
                spool_id = register(request_id, values)
                if type(spool_id) is not int or spool_id <= 0:
                    raise ValueError("invalid registration result")
            except SpoolRequestConflict:
                self._reply(409)
                return
            except Exception:
                self._reply(503)
                return
            self._send_json(lambda: {"spool_id": spool_id})

        def _save_hours(self, data):
            try:
                hours, as_of, source, expected_id = _hours_request(data)
            except (ValueError, OverflowError):
                self._reply(400)
                return
            try:
                save = self.target.store.save_hour_baseline if self.target else save_hours
                baseline = _project_hour_baseline(save(hours, as_of, source, expected_id=expected_id))
                if baseline is None:
                    raise ValueError("invalid baseline result")
            except HourBaselineConflict:
                self._reply(409)
                return
            except Exception:
                self._reply(503)
                return
            self._send_json(lambda: {"baseline": baseline})

        def _register_maintenance(self, data):
            try:
                request_id, values = _maintenance_request(data)
            except (ValueError, OverflowError):
                self._reply(400)
                return
            try:
                register = self.target.store.register_remote_maintenance if self.target else register_maintenance
                maintenance_id = register(request_id, values)
                if type(maintenance_id) is not int or maintenance_id <= 0:
                    raise ValueError("invalid maintenance result")
            except RegistrationRequestConflict:
                self._reply(409)
                return
            except Exception:
                self._reply(503)
                return
            self._send_json(lambda: {"maintenance_id": maintenance_id})

        def _update_maintenance(self, data):
            try:
                maintenance_id, revision, values = _maintenance_edit_request(data)
            except (ValueError, OverflowError):
                self._reply(400)
                return
            try:
                update = self.target.store.update_maintenance if self.target else update_maintenance
                saved = update(maintenance_id, revision, values)
            except MaintenanceConflict:
                self._reply(409)
                return
            except ValueError:
                self._reply(400)
                return
            except Exception:
                self._reply(503)
                return
            if saved is None:
                self._reply(404)
                return
            self._send_json(lambda: {"maintenance_id": maintenance_id, "revision": saved})

        def _mark_vision_normal(self, data):
            incident_id = data.get("incident_id")
            if (set(data) != {"incident_id"} or not isinstance(incident_id, str)
                    or _VISION_INCIDENT_ID.fullmatch(incident_id) is None):
                self._reply(400)
                return
            try:
                review = self.target.mark_vision_normal if self.target else mark_vision_normal
                accepted = review(incident_id)
            except Exception:
                self._reply(503)
                return
            if accepted is not True:
                self._reply(409)
                return
            self._send_json(lambda: {"accepted": True})

        do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_CONNECT = do_TRACE = _deny_method

    return ThreadingHTTPServer(("127.0.0.1", port), RemoteHandler)
