"""Notification cadence and validation for a confirmed, still-active Vision incident."""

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


def review_status(event, normal_event, auto, *, at, window, sent=(), delivered=()):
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
                              enabled=False, verified=False)
    return {
        **event["detail"],
        "reviewed_normal": reviewed,
        "reminder_number": reminder_number(elapsed, active=active, reviewed_normal=reviewed),
        "sent_reminders": len(sent_slots),
        "delivered_reminders": len(receipts),
        "pause_blockers": blockers,
        "pause_ready": not blockers,
    }
