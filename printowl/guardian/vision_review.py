"""Notification cadence and validation for a confirmed, still-active Vision incident."""

import math

from print_guardian import timestamp


REMINDER_SECONDS = 5 * 60
REMINDER_COUNT = 6
PAUSE_AFTER_SECONDS = REMINDER_SECONDS * REMINDER_COUNT


def reminder_number(elapsed, *, active, reviewed_normal):
    if not active or reviewed_normal or not 0 <= elapsed < PAUSE_AFTER_SECONDS:
        return None
    return int(elapsed // REMINDER_SECONDS) + 1


def pause_blockers(elapsed, *, active, reviewed_normal, sent, enabled, verified):
    """Check the current incident before any fixed pause can be considered."""
    sent_slots = {slot for slot in sent if type(slot) is int}
    checks = (
        (active, "not_printing"),
        (not reviewed_normal, "reviewed_normal"),
        (elapsed >= PAUSE_AFTER_SECONDS, "awaiting_deadline"),
        (sent_slots == set(range(1, REMINDER_COUNT + 1)), "insufficient_sends"),
        (enabled, "pause_disabled"),
        (verified, "control_unverified"),
    )
    return [reason for passed, reason in checks if not passed]


def pause_ready(elapsed, *, active, reviewed_normal, sent, enabled, verified):
    """Use provider-accepted sends to evaluate a verified pause request."""
    return not pause_blockers(elapsed, active=active, reviewed_normal=reviewed_normal,
                              sent=sent, enabled=enabled, verified=verified)


def review_status(event, normal_event, auto, *, at, window, sent=(), delivered=(),
                  enabled=False, verified=False, continuous=True, outcome=None, example=None):
    reviewed = normal_event is not None
    created = timestamp(event.get("created_at"))
    evidence = timestamp(auto.get("received_at"))
    elapsed = (at - created).total_seconds() if created else -1
    active = (auto.get("state") in {"monitoring", "analyzing"}
              and auto.get("suspect_streak", 0) >= 2 and evidence is not None
              and 0 <= (at - evidence).total_seconds() <= window)
    sent_slots = {slot for slot in sent if type(slot) is int and 1 <= slot <= REMINDER_COUNT}
    receipts = {slot for slot in delivered if type(slot) is int and 1 <= slot <= REMINDER_COUNT}
    blockers = pause_blockers(elapsed, active=active, reviewed_normal=reviewed, sent=sent_slots,
                              enabled=enabled, verified=verified)
    if auto.get("finding") in ("bed_lift", "displaced") or event["detail"].get("finding"):
        if "pause_disabled" not in blockers:
            blockers.append("pause_disabled")
    if not continuous:
        blockers.append("job_interrupted")
    if outcome:
        blockers.append("already_decided")
    remaining = max(0, math.ceil(PAUSE_AFTER_SECONDS - elapsed)) if created else None
    return {
        **event["detail"],
        "reviewed_normal": reviewed,
        "remaining_seconds": remaining,
        "pause_outcome": outcome,
        "example": example,
        "reminder_number": reminder_number(elapsed, active=active, reviewed_normal=reviewed),
        "sent_reminders": len(sent_slots),
        "delivered_reminders": len(receipts),
        "pause_blockers": blockers,
        "pause_ready": not blockers,
    }


def review_notice(alert):
    """The same deadline and decision wording for all three clients."""
    if alert.get("reviewed_normal"):
        if alert.get("reference_failed"):
            return "정상 확인 완료 · 예시를 함께 읽지 못해 현재 사진만 판독합니다."
        if alert.get("example") == "normal":
            return "반복 알림 종료 · 이 사진을 다음 판독의 정상 예시로 저장했습니다."
        return "반복 알림 종료 · 저장된 정상 예시가 없습니다."
    outcome = alert.get("pause_outcome")
    if outcome:
        return {
            "accepted": "일시정지 요청 수락 · 장비의 새 상태를 기다립니다.",
            "paused_observed": "요청 후 같은 작업의 일시정지 상태를 확인했습니다.",
            "failed": "일시정지 요청 실패 · 프린터 상태를 직접 확인하세요.",
            "unknown": "일시정지 결과 미확인 · 프린터 상태를 직접 확인하세요.",
            "blocked": "30분 경과 · 자동 일시정지가 차단됐습니다. Studio 또는 Handy에서 확인하세요.",
        }[outcome]
    reasons = alert.get("pause_blockers", ())
    if "control_unverified" in reasons or "pause_disabled" in reasons:
        return "자동 일시정지 꺼짐 · 필요하면 Studio 또는 Handy에서 직접 멈추세요."
    if "not_printing" in reasons or "job_interrupted" in reasons:
        return "반복 증거 또는 같은 출력의 연속성 확인 필요 · 자동 일시정지 보류"
    return "30분 후에도 같은 출력과 이상이 지속되고 6회 발송을 마치면 일시정지를 요청합니다."
