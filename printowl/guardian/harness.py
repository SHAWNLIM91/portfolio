"""Observe → Analyze → Decide → Validate → Act → Verify → Report → Log.

``run`` evaluates one scenario document. The device status goes through the
existing ``print_guardian.evaluate`` (same path as the CLI's live/mock/replay).
Camera frames and vision findings come from the document: in the mock
environment the "vision model" is a table of pre-assigned findings, which the
output labels as such. Control is only possible through the mock adapter; no
real printer adapter exists in this codebase, so the validator blocks real
control with the reason "실기 제어 미검증".
"""

from __future__ import annotations

from datetime import datetime

from print_guardian import evaluate, timestamp


SUPPORTED_ANOMALIES = {"loose_filament"}
FINDING_LABELS = {
    "normal": "정상 범위",
    "loose_filament": "풀린 필라멘트(형상 이상) 의심",
    "unreadable": "판독 불가",
    None: "정보 부족",
}
MOCK_VISION_MODEL = "mock-vision (사전 지정 소견)"
PAUSED_STATES = ("PAUSE", "PAUSED")


class MockPauseAdapter:
    """Mock printer control. Never touches a real device."""

    name = "mock"
    scope = "모의 프린터"
    verified = True  # verified for the mock environment only

    def __init__(self, response="accepted"):
        if response not in ("accepted", "failed", "unknown"):
            raise ValueError("mock response must be accepted, failed or unknown")
        self.response = response
        self.calls = []

    def send_pause(self, device_id, job_id):
        self.calls.append((device_id, job_id))
        return self.response


class NoControlAdapter:
    """Placeholder for a real P1S: no verified pause interface is registered."""

    name = "none"
    scope = "실기 제어 미검증"
    verified = False

    def send_pause(self, device_id, job_id):
        raise RuntimeError("no verified control adapter; validator must block before this call")


def adapter_for(document):
    control = document.get("control") or {}
    if control.get("adapter") == "mock":
        return MockPauseAdapter(control.get("response", "accepted"))
    return NoControlAdapter()


def _latest_telemetry(observations):
    for row in reversed(observations):
        if "received_at" in row:
            return row
    return {}


def analyze_frames(document, *, job_id, printing, at, max_age):
    camera = document.get("camera") or {}
    available = camera.get("available")
    available = available if isinstance(available, bool) else None
    frames_out, distinct_anomaly, counted_total, low_quality = [], [], 0, False
    seen_ids, seen_times = set(), set()

    for frame in camera.get("frames") or []:
        frame_id = frame.get("frame_id")
        received = timestamp(frame.get("received_at"))
        age = (at - received).total_seconds() if (at and received) else None
        quality = frame.get("quality") if frame.get("quality") in ("ok", "low") else "unknown"
        finding_key = frame.get("mock_finding")
        finding_key = finding_key if finding_key in FINDING_LABELS else None
        reasons = []
        if not available:
            reasons.append("카메라 가용성 미확인")
        if frame.get("job_id") != job_id or not job_id:
            reasons.append("현재 작업과 불일치")
        if frame.get("duplicate_of") or frame_id in seen_ids or (received and received in seen_times):
            reasons.append("중복 프레임")
        if quality != "ok":
            reasons.append("품질 낮음 또는 미확인")
            low_quality = low_quality or quality == "low"
        if age is None:
            reasons.append("수신 시각 없음")
        elif not 0 <= age <= max_age:
            reasons.append("신선도 한계 초과")
        if not printing:
            reasons.append("출력 중 작업이 아님")
        if finding_key in (None, "unreadable"):
            reasons.append("모델 소견 없음 또는 판독 불가")
        counted = not reasons
        if frame_id:
            seen_ids.add(frame_id)
        if received:
            seen_times.add(received)
        if counted:
            counted_total += 1
            if finding_key in SUPPORTED_ANOMALIES:
                distinct_anomaly.append(frame_id)
        frames_out.append({
            "frame_id": frame_id,
            "job_id": frame.get("job_id"),
            "received_at": received.isoformat() if received else None,
            "captured_at": frame.get("captured_at"),
            "source": camera.get("source") or document.get("source") or "unknown",
            "quality": quality,
            "age_seconds": age,
            "finding": FINDING_LABELS[finding_key],
            "finding_key": finding_key,
            "model": MOCK_VISION_MODEL if finding_key is not None else None,
            "counted_as_evidence": counted,
            "excluded_because": reasons,
            "image": None,  # 모의·재생 프레임에는 이미지가 없다
        })

    if available is False:
        monitoring = "MONITORING_UNAVAILABLE"
        reason = "카메라를 사용할 수 없음"
    elif available is None:
        monitoring = "UNKNOWN"
        reason = "카메라 가용성 정보 없음"
    elif not printing:
        monitoring = "STANDBY"
        reason = "영상 분석은 출력 중인 작업에서만 시작"
    elif counted_total == 0:
        monitoring = "MONITORING_UNAVAILABLE"
        reason = "유효한 새 프레임 없음"
    else:
        monitoring = "MONITORING"
        reason = None

    level = None
    if monitoring == "MONITORING":
        if len(distinct_anomaly) >= 2:
            level = "anomaly"
        elif len(distinct_anomaly) == 1:
            level = "warning"
    return {
        "camera_available": available,
        "monitoring_state": monitoring,
        "monitoring_reason": reason,
        "vision_model": MOCK_VISION_MODEL if frames_out else None,
        "frames": frames_out,
        "counted_frames": counted_total,
        "anomaly_frames": distinct_anomaly,
        "level": level,
        "needs_user_check": low_quality,
    }


def _operating_state(status):
    freshness = status["freshness"]
    if freshness == "stale":
        return "CONNECTION_LOST"
    if freshness != "fresh":
        if status["local_access"] in ("disconnected", "unavailable"):
            return "CONNECTION_LOST"
        return "UNKNOWN"
    state = status["current_job_state"]
    if state in ("COMPLETED", "FAILED", "CANCELED"):
        return "COMPLETED"
    if state in ("IDLE", "PRINTING", "PAUSED"):
        return state
    return "UNKNOWN"


def validate(*, auto_pause, adapter, vision, job_id, status, existing_attempt):
    checks = [
        ("automation_enabled", "자동 일시정지가 사용자에 의해 활성화됨", bool(auto_pause),
         "활성화" if auto_pause else "비활성(알림 전용)"),
        ("adapter_verified", "현재 구성에서 검증된 제어 인터페이스", bool(adapter.verified),
         "%s · %s" % (adapter.name, adapter.scope)),
        ("anomaly_confirmed", "같은 작업의 반복된 새 프레임에서 이상 확인", vision["level"] == "anomaly",
         "근거 프레임 %d장" % len(vision["anomaly_frames"])),
        ("job_identified", "출력 작업 식별자 확보", bool(job_id), job_id or "Unknown"),
        ("fresh", "최신 장비 상태", status["freshness"] == "fresh", status["freshness"]),
        ("printing", "장비가 같은 작업의 출력 진행 중", status["current_job_state"] == "PRINTING",
         status["current_job_state"]),
        ("not_already_paused", "장비가 이미 정지 상태가 아님", status["current_job_state"] != "PAUSED",
         status["current_job_state"]),
        ("no_prior_attempt", "같은 사건의 기존 제어 시도 없음", existing_attempt is None,
         "선점 %s" % existing_attempt["claimed_at"] if existing_attempt else "없음"),
    ]
    rows = [{"check": key, "label": label, "passed": passed, "detail": detail}
            for key, label, passed, detail in checks]
    return {"checks": rows, "allowed": all(row["passed"] for row in rows),
            "blocked_by": [row["check"] for row in rows if not row["passed"]]}


def verify_pause(post_observations, *, job_id, sent_at):
    """Only a newly observed PAUSED state of the same job after sending counts."""
    for row in post_observations:
        observed = timestamp(row.get("received_at"))
        if observed is None or sent_at is None or observed <= sent_at:
            continue
        job = row.get("job") or {}
        if job.get("id") != job_id:
            return {"result": "unknown", "observed_at": observed.isoformat(),
                    "detail": "다른 작업의 상태가 수신됨; 검증 근거로 사용 불가"}
        if job.get("state") in PAUSED_STATES:
            return {"result": "paused_observed", "observed_at": observed.isoformat(),
                    "detail": "전송 이후 같은 작업의 일시정지 상태를 새로 관측"}
    return {"result": "unknown", "observed_at": None, "detail": "전송 이후 같은 작업의 새 일시정지 상태 미관측"}


def run(document, store, *, mode, at, max_age=30, auto_pause=False, adapter=None, rules=None):
    rules = rules or {}
    source = document.get("source") or mode
    device_id = document.get("device_id") or "p1s-unregistered"
    scenario = document.get("scenario") or mode
    adapter = adapter or adapter_for(document)
    observations = document.get("observations", [])

    status = evaluate(document, mode, at=at, max_age=max_age, **rules)
    telemetry = _latest_telemetry(observations)
    job = telemetry.get("job") or {}
    job_id = job.get("id") if isinstance(job.get("id"), str) and job.get("id") else None
    printing = status["current_job_state"] == "PRINTING"
    vision = analyze_frames(document, job_id=job_id, printing=printing, at=at, max_age=max_age)
    operating = _operating_state(status)

    job_key = "%s:%s" % (source, job_id or scenario)
    observed_at = status["last_received_at"]
    same_job_times = sorted(
        stamp for stamp in (timestamp(row.get("received_at")) for row in observations
                            if "received_at" in row and (row.get("job") or {}).get("id") == job_id)
        if stamp is not None
    )
    store.upsert_job(
        job_key, source=source, device_id=device_id, job_id=job_id, scenario=scenario,
        last_state=status["last_observed_job"]["state"],
        progress_pct=status["last_observed_job"]["progress_pct"],
        layer=status["last_observed_job"]["layer"],
        total_layers=status["last_observed_job"]["total_layers"], observed_at=observed_at,
    )
    if same_job_times and job_id:
        # Record the latest values first so a one-sample job keeps its observed state.
        # The earliest same-job sample only bounds the observed interval: it goes through a
        # bound-only update so it can never overwrite state/progress (even if the latest time is unknown).
        store.extend_job_interval(job_key, same_job_times[0].isoformat())

    for advisory in status["advisories"]:
        incident = "%s:storage:%s" % (job_key, advisory.get("code", advisory["type"]))
        store.record_event(incident, advisory["type"], advisory, source=source, job_key=job_key,
                           observed_at=observed_at)
    if operating == "CONNECTION_LOST":
        store.record_event("%s:connection" % job_key, "connection_lost",
                           {"last_received_at": observed_at, "local_access": status["local_access"]},
                           source=source, job_key=job_key, observed_at=observed_at)
    if vision["monitoring_state"] == "MONITORING_UNAVAILABLE":
        store.record_event("%s:monitoring" % job_key, "monitoring_unavailable",
                           {"reason": vision["monitoring_reason"]}, source=source, job_key=job_key,
                           observed_at=observed_at)

    incident_id = None
    if vision["level"]:
        incident_id = "%s:%s:loose_filament" % (device_id, job_id)
        kind = "anomaly_detected" if vision["level"] == "anomaly" else "warning"
        store.record_event(incident_id, kind, {
            "evidence_frames": vision["anomaly_frames"], "model": vision["vision_model"],
            "finding": FINDING_LABELS["loose_filament"],
            "note": "모델 소견이며 원인(노즐 막힘 등)은 사용자가 점검할 가설",
        }, source=source, job_key=job_key, observed_at=observed_at)
        if vision["level"] == "anomaly":
            operating = "ANOMALY_DETECTED"
        elif operating == "PRINTING":
            operating = "WARNING"

    existing = store.get_attempt(device_id, job_id or "", incident_id) if incident_id else None
    validation = validate(auto_pause=auto_pause, adapter=adapter, vision=vision, job_id=job_id,
                          status=status, existing_attempt=existing)
    control = {
        "adapter": adapter.name, "adapter_scope": adapter.scope, "validation": validation,
        "attempt": existing, "attempt_source": "stored" if existing else None,
        "control_path": "mock" if adapter.name == "mock" else "none",
    }
    if incident_id:
        store.record_event(incident_id, "validation", {
            "allowed": validation["allowed"], "blocked_by": validation["blocked_by"],
            "auto_pause": bool(auto_pause), "adapter": adapter.name,
        }, source=source, job_key=job_key, observed_at=observed_at)

    if validation["allowed"] and incident_id:
        claim_at = at.isoformat() if isinstance(at, datetime) else None
        claimed, attempt = store.claim_attempt(device_id, job_id, incident_id, adapter=adapter.name, at=claim_at)
        control["attempt_source"] = "claimed_now" if claimed else "stored"
        if claimed:
            store.record_event(incident_id, "attempt_claimed", {"claimed_at": claim_at, "adapter": adapter.name},
                               source=source, job_key=job_key, observed_at=claim_at)
            transport = adapter.send_pause(device_id, job_id)
            attempt = store.update_attempt(device_id, job_id, incident_id, sent_at=claim_at, transport=transport)
            store.record_event(incident_id, "command_%s" % transport, {
                "sent_at": claim_at, "action": "PAUSE", "adapter": adapter.name,
                "meaning": {"accepted": "통신 수락(실제 상태와 별개)", "failed": "명확한 전송 실패",
                            "unknown": "전송 결과 미확인; 자동 재전송 없음"}[transport],
            }, source=source, job_key=job_key, observed_at=claim_at)
            verification = verify_pause(document.get("post_command_observations") or [],
                                        job_id=job_id, sent_at=at)
            if transport == "failed" and verification["result"] != "paused_observed":
                verification = {"result": "failed", "observed_at": None, "detail": "전송 실패; 상태 확인 생략"}
            attempt = store.update_attempt(device_id, job_id, incident_id,
                                           verification=verification["result"],
                                           verified_at=verification["observed_at"],
                                           detail=verification)
            store.record_event(incident_id, "verification_%s" % verification["result"], verification,
                               source=source, job_key=job_key, observed_at=verification["observed_at"])
        control["attempt"] = attempt

    attempt = control["attempt"]
    if attempt:
        if attempt.get("verification") == "paused_observed":
            operating = "PAUSED"
        elif attempt.get("sent_at"):
            operating = "PAUSE_REQUESTED"

    return {
        "scenario": scenario, "title": document.get("title") or scenario, "source": source, "mode": mode,
        "device_id": device_id, "job_key": job_key, "job_id": job_id,
        "clock": at.isoformat() if isinstance(at, datetime) else None,
        "status": status, "vision": vision, "operating_state": operating,
        "incident_id": incident_id, "control": control,
        "events": store.list_events(job_key=job_key),
        "job": store.get_job(job_key),
        "real_device": False,
        "notes": [
            "이 결과는 %s 입력에 대한 판정이며 실기 수신·제어 성공을 뜻하지 않습니다." % source,
        ],
    }
