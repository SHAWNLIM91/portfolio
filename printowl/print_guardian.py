"""Read-only P1S storage and resilience checks for normalized observations."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import re
import sys


MICROSD_ERROR = 0x0500C010
ACCESS_STATES = {"connected", "unavailable", "disconnected"}
JOB_STATES = {"IDLE", "PRINTING", "PAUSED", "COMPLETED", "FAILED", "CANCELED"}
STORAGE_FIELDS = ("mounted", "readable", "writable")
PREFLIGHT_GUIDANCE = {
    "ready": "microSD 확인을 마쳤습니다. 출력 시작은 사용자가 결정합니다.",
    "hold": "새 출력을 보류하고 microSD 장착, 인식 및 저장장치 오류를 확인하세요.",
    "unknown": "새 출력 전 장비에서 카드 인식과 읽기·쓰기 상태를 직접 확인하세요.",
}
JOB_MEASUREMENTS = (
    "progress_pct", "layer", "total_layers", "nozzle_c", "bed_c",
    "nozzle_target_c", "bed_target_c",
)


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def number(value):
    if type(value) in (int, float) and math.isfinite(value):
        return value
    return None


def error_code(value):
    if type(value) is int:
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[0-9]{1,10}", text):
            parsed = int(text)
        elif re.fullmatch(r"(?:0x)?[0-9a-f]{4}[ -]?[0-9a-f]{4}", text, re.I):
            parsed = int(text.replace(" ", "").replace("-", ""), 16)
        else:
            return None
    else:
        return None
    return parsed if 0 <= parsed <= 0xFFFFFFFF else None


def storage_preflight(storage, storage_fault, codes_known, freshness):
    if freshness != "fresh":
        return "unknown"
    if storage_fault or False in storage.values():
        return "hold"
    if codes_known and all(value is True for value in storage.values()):
        return "ready"
    return "unknown"


def paused_samples(observations, job_id, max_age):
    """Return the uninterrupted suffix of pause samples for the same job."""
    if not isinstance(job_id, str) or not job_id:
        return []

    samples = []
    for observation in reversed(observations):
        if "received_at" not in observation:
            if observation.get("local_access") in ("unavailable", "disconnected", "unknown"):
                break
            continue
        sample_at = timestamp(observation.get("received_at"))
        job = observation.get("job") or {}
        if (
            sample_at is None or observation.get("local_access") != "connected"
            or job.get("state") not in ("PAUSE", "PAUSED") or job.get("id") != job_id
        ):
            break
        if samples:
            gap = (samples[-1][0] - sample_at).total_seconds()
            if not 0 < gap <= max_age:
                break
        samples.append((sample_at, job))
    return samples


def prolonged_pause(observations, job, freshness, max_age, pause_after, hot_nozzle, hot_bed):
    result = {"observed_seconds": None, "prolonged": None, "sustained_temperature": []}
    if freshness != "fresh" or job.get("state") not in ("PAUSE", "PAUSED"):
        return result

    samples = paused_samples(observations, job.get("id"), max_age)
    if len(samples) < 2:
        return result

    seconds = (samples[0][0] - samples[-1][0]).total_seconds()
    result["observed_seconds"] = seconds
    if pause_after is not None:
        result["prolonged"] = seconds >= pause_after
    if result["prolonged"]:
        for field, threshold in (("nozzle_c", hot_nozzle), ("bed_c", hot_bed)):
            values = [number(sample.get(field)) for _, sample in samples]
            if threshold is not None and all(value is not None and value >= threshold for value in values):
                result["sustained_temperature"].append(field)
    return result


def evaluate(document, mode, *, at, max_age, pause_after=None, hot_nozzle=None, hot_bed=None):
    """Evaluate evidence already obtained by the caller. No I/O or commands."""
    observations = document.get("observations", [])
    local = next((row["local_access"] for row in reversed(observations) if "local_access" in row), None)
    cloud = next((row["cloud_access"] for row in reversed(observations) if "cloud_access" in row), None)

    telemetry_index = next(
        (index for index in range(len(observations) - 1, -1, -1) if "received_at" in observations[index]), -1,
    )
    telemetry = observations[telemetry_index] if telemetry_index >= 0 else {}
    link_interrupted = any(
        row.get("local_access") in ("unavailable", "disconnected", "unknown")
        for row in observations[telemetry_index + 1:]
    )
    received_at = timestamp(telemetry.get("received_at"))
    earlier_receipts = (
        timestamp(row.get("received_at")) for row in observations[:max(telemetry_index, 0)]
    )
    previous_at = max((stamp for stamp in earlier_receipts if stamp is not None), default=None)
    time_advanced = not previous_at or (received_at is not None and received_at > previous_at)
    age = (at - received_at).total_seconds() if received_at and at else None
    freshness = "unknown"
    if age is not None and age >= 0:
        fresh = local == "connected" and not link_interrupted and time_advanced and age <= max_age
        freshness = "fresh" if fresh else "stale"
    elif received_at and local in ("disconnected", "unavailable"):
        freshness = "stale"

    job = telemetry.get("job") or {}
    state = job.get("state")
    state = "PAUSED" if state == "PAUSE" else state
    state = state if state in JOB_STATES else "unknown"
    observed_job = {"state": state}
    observed_job.update({field: number(job.get(field)) for field in JOB_MEASUREMENTS})

    storage = telemetry.get("storage") or {}
    evidence = {field: storage.get(field) if type(storage.get(field)) is bool else None
                for field in STORAGE_FIELDS}
    reported_codes = telemetry.get("error_codes")
    codes = [error_code(value) for value in reported_codes] if isinstance(reported_codes, list) else None
    storage_fault = MICROSD_ERROR in (codes or ())
    preflight = storage_preflight(evidence, storage_fault, codes is not None and None not in codes, freshness)

    result = {
        "mode": mode,
        "local_access": local if local in ACCESS_STATES else "unknown",
        "cloud_access": cloud if cloud in ACCESS_STATES else "unknown",
        "freshness": freshness,
        "last_received_at": received_at.isoformat() if received_at else None,
        "wifi_rssi_dbm": number(telemetry.get("wifi_rssi_dbm")),
        "current_job_state": state if freshness == "fresh" else "unknown",
        "last_observed_job": observed_job,
        "storage_evidence": evidence,
        "observed_error_codes": [code for code in codes if code is not None] if codes is not None else None,
        "preflight": preflight,
        "preflight_guidance": PREFLIGHT_GUIDANCE[preflight],
        "pause": prolonged_pause(observations, job, freshness, max_age, pause_after, hot_nozzle, hot_bed),
        "advisories": [],
    }
    reported_date = document.get("reported_date")
    if isinstance(reported_date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", reported_date):
        result["reported_date"] = date.fromisoformat(reported_date).isoformat()
    if storage_fault:
        result["advisories"].append({
            "type": "microsd_read_write_error",
            "code": "0x0500C010",
            "origin": "current_observation" if freshness == "fresh" else "last_observation",
            "possible_causes": ["microSD 매체 또는 파일 시스템 이상", "카드 인식 또는 슬롯 이상"],
            "next_step": "새 출력 전 프린터 화면에서 저장장치 인식과 오류를 확인하세요. "
                         "작업 종료 후 필요한 파일과 장애 증거를 보존하고 제조사 점검 절차를 따르세요.",
        })
    if result["pause"]["prolonged"]:
        result["advisories"].append({
            "type": "prolonged_pause",
            "next_step": "일시정지 원인과 장비 온도를 현장에서 확인하세요.",
        })
    if result["pause"]["sustained_temperature"]:
        result["advisories"].append({
            "type": "temperature_sustained_while_paused",
            "next_step": "일시정지 중 높은 실측 온도가 이어졌습니다. 히터 통전 여부는 미확인입니다.",
        })
    return result


def mock_document(scenario, at):
    row = {
        "received_at": at.isoformat(),
        "local_access": "connected",
        "cloud_access": "connected",
        "job": {"state": "IDLE"},
        "storage": dict.fromkeys(STORAGE_FIELDS, True),
        "error_codes": [],
    }
    if scenario == "microsd-error":
        row["cloud_access"] = "unavailable"
        row["job"] = {"state": "PAUSE", "nozzle_c": 90, "bed_c": 55}
        row["storage"] = dict.fromkeys(STORAGE_FIELDS)
        row["error_codes"] = [MICROSD_ERROR]
    return {"observations": [row]}


def positive(value):
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("a positive finite number is required")
    return parsed


def required_timestamp(value):
    parsed = timestamp(value)
    if parsed is None:
        raise argparse.ArgumentTypeError("an ISO 8601 timestamp with timezone is required")
    return parsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-age", type=positive, default=30, help="maximum age and pause-sample gap in seconds")
    parser.add_argument("--pause-after", type=positive, help="consecutive pause duration in seconds")
    parser.add_argument("--hot-nozzle", type=positive, help="measured nozzle temperature threshold in Celsius")
    parser.add_argument("--hot-bed", type=positive, help="measured bed temperature threshold in Celsius")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("live", help="read normalized observations from standard input")
    mock = modes.add_parser("mock", help="generate observations without a printer")
    mock.add_argument("scenario", choices=("ready", "microsd-error"))
    replay = modes.add_parser("replay", help="read a recorded fixture without a printer")
    replay.add_argument("path", type=Path)
    replay.add_argument("--at", type=required_timestamp, help="reference time in the recorded timeline, with TZ offset")
    args = parser.parse_args()
    at = datetime.now(timezone.utc)

    try:
        if args.mode == "live":
            document = json.load(sys.stdin)
        elif args.mode == "mock":
            document = mock_document(args.scenario, at)
        else:
            with args.path.open(encoding="utf-8") as fixture:
                document = json.load(fixture)
            at = args.at
        report = evaluate(
            document, args.mode, at=at, max_age=args.max_age, pause_after=args.pause_after,
            hot_nozzle=args.hot_nozzle, hot_bed=args.hot_bed,
        )
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError, OSError):
        parser.error("could not read normalized observations")

    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
