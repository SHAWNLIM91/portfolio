"""Schedule opted-in iPhone alerts independently of connected viewers."""


def eligible_reminder(snapshot):
    current = snapshot()
    status = current.get("print", {})
    alert = current.get("vision", {}).get("alert") or {}
    slot = alert.get("reminder_number")
    incident = alert.get("id")
    if (status.get("source") == "live-lan" and status.get("job_state") == "PRINTING"
            and status.get("status_fresh") is True and status.get("camera", {}).get("fresh") is True
            and isinstance(incident, str) and alert.get("reviewed_normal") is False
            and type(slot) is int and 1 <= slot <= 6):
        return incident, slot
    return None


def send_current(service, snapshot, stopping):
    if stopping.is_set() or not service.has_subscriptions():
        return
    due = eligible_reminder(snapshot)
    if due:
        service.send_alert(*due, current=lambda: not stopping.is_set() and eligible_reminder(snapshot) == due)


def watch_push(service, snapshot, stopping):
    while not stopping.wait(5):
        try:
            send_current(service, snapshot, stopping)
        except Exception:  # Keep polling if the local store or transport is temporarily unavailable.
            if stopping.wait(5):
                break
