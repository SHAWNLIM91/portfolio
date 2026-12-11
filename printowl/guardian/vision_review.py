"""Notification cadence and validation for a confirmed, still-active Vision incident."""

from print_guardian import timestamp


REMINDER_SECONDS = 5 * 60
REMINDER_COUNT = 6
PAUSE_AFTER_SECONDS = REMINDER_SECONDS * REMINDER_COUNT


def reminder_number(elapsed, *, active, reviewed_normal):
    if not active or reviewed_normal or not 0 <= elapsed < PAUSE_AFTER_SECONDS:
        return None
    return int(elapsed // REMINDER_SECONDS) + 1


def pause_ready(elapsed, *, active, reviewed_normal, acknowledged, enabled, verified):
    """Require confirmed delivery receipts before evaluating a verified pause request."""
    delivered = {slot for slot in acknowledged if type(slot) is int}
    return bool(active and not reviewed_normal and elapsed >= PAUSE_AFTER_SECONDS
                and enabled and verified and delivered == set(range(1, REMINDER_COUNT + 1)))


def review_status(event, normal_event, auto, *, at, window):
    reviewed = normal_event is not None
    created = timestamp(event.get("created_at"))
    evidence = timestamp(auto.get("received_at"))
    elapsed = (at - created).total_seconds() if created else -1
    active = (auto.get("state") in {"monitoring", "analyzing"}
              and auto.get("suspect_streak", 0) >= 2 and evidence is not None
              and 0 <= (at - evidence).total_seconds() <= window)
    return {
        **event["detail"],
        "reviewed_normal": reviewed,
        "reminder_number": reminder_number(elapsed, active=active, reviewed_normal=reviewed),
        # The deployed live adapter and background notification receipts are not configured.
        "pause_ready": pause_ready(elapsed, active=active, reviewed_normal=reviewed,
                                   acknowledged=(), enabled=False, verified=False),
    }
