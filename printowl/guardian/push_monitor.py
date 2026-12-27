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


def send_current(service, snapshot, stopping, recorder=None):
    if stopping.is_set() or not service.has_subscriptions():
        return
    due = eligible_reminder(snapshot)
    if due:
        active = recorder.active if recorder else None
        accepted = service.send_alert(*due, current=lambda: not stopping.is_set() and eligible_reminder(snapshot) == due)
        if active and active == recorder.active:
            receipt = (due, type(service).__name__)
            if receipt not in recorder.reported:
                recorder.reported.add(receipt)
                recorder.notice(active[0], "delivery", f"{receipt[1]} {due[1]}차 " +
                                ("서비스 수락" if accepted else "수락 미확인"))


def notify_gap(recorder, target, stopping):
    gap = recorder.gap
    if not gap or stopping.is_set():
        return
    token, reason = gap
    channel = type(target).__name__
    if (token, channel) in recorder.sent or not target.has_subscriptions():
        return
    def current():
        return not stopping.is_set() and recorder.gap == gap
    if current():
        accepted = target.send_monitor(token, current=current, reason=reason)
        recorder.sent.add((token, channel))
        if current():
            recorder.notice(recorder.issue_key, "delivery", channel + (" 서비스 수락" if accepted else " 수락 미확인"))


def monitor_message(reason):
    if reason == "scout":
        return "보조 AI가 필라멘트 엉킴을 3회 연속 의심했습니다. 카메라를 확인하세요."
    if reason in ("AI 응답 지연", "AI 판독 실패", "AI 시야 확인 필요", "보조 감시 오류",
                  "카메라 새 프레임 없음", "출력 상태 수신 중단", "영상 기록 오류",
                  "영상 저장 중단 · 경로와 여유 공간 확인"):
        return reason + ". printowl에서 확인하세요."
    return "출력 감시 또는 영상 저장이 중단됐습니다. printowl에서 상태를 확인하세요."


def notify_scout(app, target, stopping):
    scout = getattr(app, "scout", None)
    notice = scout.caution if scout else None
    if not isinstance(notice, tuple):
        return
    token, job, at = notice
    channel = type(target).__name__
    receipt = (token, channel)
    def current():
        if stopping.is_set() or scout.caution != notice or time.monotonic()-at > 15:
            return False
        sample = app._vision_sample()
        return bool(sample and (sample.job_key, sample.segment) == job)
    if receipt not in app.recorder.reported and current() and target.has_subscriptions():
        accepted = target.send_monitor(token, current=current, reason="scout")
        app.recorder.reported.add(receipt)
        app.recorder.notice(job[0], "delivery", "보조 AI 주의 " + channel + (" 수락" if accepted else " 수락 미확인"))


def watch_push(service, snapshot, stopping, *, fleet=None, web_push=None):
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
            # Keep browser recipients independent of the configured PAUSE evidence channel.
            maintenance = service if callable(getattr(service, "send_maintenance", None)) else web_push
            for channel in (service, web_push):
                if channel is None or stopping.is_set():
                    continue
                try:
                    target = channel.for_printer(app.printer_id) if channel is web_push and app else channel
                    recorder = getattr(app, "recorder", None)
                    if recorder:
                        try:
                            notify_gap(recorder, target, stopping)
                            notify_scout(app, target, stopping)
                        except Exception:
                            pass
                    send_current(target, app.remote_snapshot if app else snapshot, stopping, recorder)
                    if check_service and app is not None and channel is maintenance:
                        service_due.notify(app.store, app.printer_id, target, stopping)
                except Exception:  # A failed provider or printer must not starve the others.
                    continue
