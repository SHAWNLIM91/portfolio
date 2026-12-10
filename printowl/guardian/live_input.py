"""Keep only the normalized telemetry fields the read-only live mode uses."""

from __future__ import annotations

import math

from print_guardian import ACCESS_STATES, JOB_MEASUREMENTS, JOB_STATES, STORAGE_FIELDS, error_code, timestamp


def _mapping(value):
    if not isinstance(value, dict):
        raise ValueError("expected an object")
    return value


def _identifier(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 256 or not value.isprintable():
        raise ValueError("expected a short identifier")
    return value


def _measurement(value):
    if value is None:
        return None
    if type(value) not in (int, float) or (type(value) is int and value.bit_length() > 53):
        raise ValueError("expected a measurement")
    if not math.isfinite(value):
        raise ValueError("expected a finite measurement")
    return value


def _storage(value):
    storage = _mapping(value)
    result = {key: storage[key] for key in STORAGE_FIELDS if key in storage}
    if any(value is not None and type(value) is not bool for value in result.values()):
        raise ValueError("invalid storage state")
    return result


def _job(value):
    job = _mapping(value)
    result = {key: _measurement(job[key]) for key in JOB_MEASUREMENTS if key in job}
    if "id" in job:
        result["id"] = _identifier(job["id"])
    if "state" in job:
        state = job["state"]
        result["state"] = state if isinstance(state, str) and (state in JOB_STATES or state == "PAUSE") else "unknown"
    return result


def _observation(value):
    row = _mapping(value)
    result = {}
    for field in ("local_access", "cloud_access"):
        if field in row:
            state = row[field]
            result[field] = state if isinstance(state, str) and state in ACCESS_STATES else "unknown"
    if "received_at" in row:
        received_at = row["received_at"]
        observed = timestamp(received_at)
        if received_at is not None and observed is None:
            raise ValueError("invalid observation time")
        result["received_at"] = observed.isoformat() if observed else None
    if "wifi_rssi_dbm" in row:
        result["wifi_rssi_dbm"] = _measurement(row["wifi_rssi_dbm"])
    if row.get("job") is not None:
        result["job"] = _job(row["job"])
    if row.get("storage") is not None:
        result["storage"] = _storage(row["storage"])
    if row.get("error_codes") is not None:
        if not isinstance(row["error_codes"], list):
            raise ValueError("expected an error-code list")
        result["error_codes"] = [error_code(code) for code in row["error_codes"]]
    return result


def normalize_live_document(value):
    document = _mapping(value)
    if not isinstance(document.get("observations"), list):
        raise ValueError("expected an observation list")
    return {"source": "live", "device_id": _identifier(document.get("device_id")),
            "observations": [_observation(row) for row in document["observations"]]}
