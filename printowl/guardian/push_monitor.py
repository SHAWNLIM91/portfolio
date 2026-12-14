"""Schedule opted-in iPhone alerts independently of connected viewers."""


import time

from guardian import service_due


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


def watch_push(service, snapshot, stopping, *, fleet=None):
    next_due = 0
    while not stopping.wait(5):
        check_service = time.monotonic() >= next_due
        if check_service:
            next_due = time.monotonic() + 60
        for app in (fleet.members() if fleet else (None,)):
            if stopping.is_set():
                return
            if app is not None and app.link:
                try:
                    app.check_vision_pause()
                except Exception:
                    pass  # Fail closed. A failed check must not prevent an alert.
            try:
                if service is not None:
                    send_current(service, app.remote_snapshot if app else snapshot, stopping)
                    if check_service and app is not None:
                        service_due.notify(app.store, app.printer_id, service, stopping)
            except Exception:  # A single unavailable printer must not starve the others.
                continue
