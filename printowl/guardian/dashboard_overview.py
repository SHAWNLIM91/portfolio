"""Read-only summary of last reported telemetry and current alerts."""

from html import escape

from print_guardian import number, timestamp


_UNKNOWN = "Unknown"
_JOB_STATE = {
    "IDLE": ("대기", "neutral"),
    "PRINTING": ("출력 중", "ok"),
    "PAUSED": ("일시정지", "warn"),
    "COMPLETED": ("완료", "ok"),
    "FAILED": ("실패", "bad"),
    "CANCELED": ("취소", "neutral"),
}
_ADVISORY = {
    "microsd_read_write_error": ("microSD 읽기·쓰기 오류", "bad"),
    "temperature_sustained_while_paused": ("일시정지 중 고온 지속", "warn"),
    "prolonged_pause": ("장시간 일시정지", "warn"),
}
_CAMERA = {
    "MONITORING": ("감시 중", "ok"),
    "MONITORING_UNAVAILABLE": ("감시 불가", "warn"),
    "STANDBY": ("대기", "neutral"),
}
_LAN_CONNECTION = {
    "connecting": ("연결 중", "neutral"),
    "awaiting_report": ("보고 대기", "neutral"),
    "receiving": ("연결됨", "ok"),
    "retry_wait": ("재연결 대기", "warn"),
    "blocked": ("연결 차단", "bad"),
    "not_configured": ("미설정", "neutral"),
    "stopped": ("중지됨", "neutral"),
}
_LOCAL_CONNECTION = {
    "connected": ("연결됨", "ok"),
    "disconnected": ("연결 끊김", "bad"),
    "unavailable": ("접근 불가", "bad"),
}


def _time(value):
    stamp = timestamp(value)
    if stamp is None:
        return _UNKNOWN
    try:
        local = stamp.astimezone()
    except (OSError, OverflowError):
        local = stamp
    return (f'<time datetime="{escape(stamp.isoformat())}" title="{escape(local.isoformat())}">'
            f'{local:%m/%d %H:%M:%S}</time>')


def _measurement(value, unit=""):
    value = number(value)
    if value is None:
        return _UNKNOWN
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{value}{unit}"


def _pill(label, tone):
    return f'<span class="status-pill tone-{tone}"><span class="pill-dot" aria-hidden="true"></span>{escape(label)}</span>'


def _stat(label, value):
    return f'<div class="job-stat"><dt>{label}</dt><dd>{value}</dd></div>'


def _progress_value(value):
    value = number(value)
    if value is None or not 0 <= value <= 100:
        return ('<span class="progress-number">—</span><span class="progress-unit">Unknown</span>',
                '<div class="progress-track" aria-hidden="true"></div>')
    label = _measurement(value)
    return (f'<span class="progress-number">{label}</span><span class="progress-unit">%</span>',
            f'<progress class="progress-track" aria-label="출력 진행률" max="100" value="{label}">{label}%</progress>')


def _hero(state, status, job, fresh):
    link = state.get("link") or {}
    received_at = status.get("last_received_at")
    attempt = (state.get("control") or {}).get("attempt") or {}
    if state.get("empty"):
        label, tone = ("프린터 미연결", "neutral") if link.get("state") == "not_configured" else ("수신 대기", "neutral")
    elif not fresh:
        label, tone = "최근 상태 미확인", "warn"
    elif state.get("source") == "mock" and attempt.get("verification") == "paused_observed":
        label, tone = "일시정지 관측", "warn"
    else:
        label, tone = _JOB_STATE.get(status.get("current_job_state"), (_UNKNOWN, "neutral"))
    layers = f'{_measurement(job.get("layer"))} / {_measurement(job.get("total_layers"))}'
    if job.get("layer") is None and job.get("total_layers") is None:
        layers = _UNKNOWN
    stats = [_stat("레이어", layers)]
    values = (link.get("values") or {}) if link.get("last_report_at") == received_at else {}
    remaining = values.get("remaining_min") or {}
    # Link and harness snapshots are taken separately. Do not show a reading from
    # a different job, or one newer than the reported state shown here.
    remaining_at = timestamp(remaining.get("updated_at"))
    observed_at = timestamp(received_at)
    if (observed_at and remaining_at and remaining_at <= observed_at
            and values.get("job_id") == state.get("job_id")
            and job.get("state") in ("PRINTING", "PAUSED")):
        stats.append(_stat("남은 시간 · 보고값", _measurement(remaining.get("value"), "분")))
    stats.append(_stat("마지막 상태 수신", _time(received_at)))
    progress, track = _progress_value(job.get("progress_pct"))
    caption = "마지막 관측값" if not fresh and job.get("progress_pct") is not None else ""
    progress_at = (values.get("progress_pct") or {}).get("updated_at")
    progress_stamp = timestamp(progress_at)
    if fresh and progress_stamp and observed_at and progress_stamp < observed_at:
        caption = f'진행률 수신 {_time(progress_at)}'
    caption_html = f'<p class="progress-caption">{caption}</p>' if caption else ""
    return (f'<section class="panel job-hero"><div class="job-hero-top">'
            f'<h2 class="panel-title">출력 진행률</h2>{_pill(label, tone)}</div>'
            f'<div class="progress-line">{progress}</div>{track}{caption_html}'
            f'<dl class="job-stats">{"".join(stats)}</dl></section>')


def _alert_content(state, status, vision, fresh):
    link = state.get("link") or {}
    if link.get("error"):
        error = link["error"]
        return error.get("reason") or "LAN 수신 문제", error.get("check") or "", "bad"
    if (state.get("operating_state") == "CONNECTION_LOST"
            or status.get("local_access") in ("unavailable", "disconnected") or link.get("freshness") == "stale"):
        detail = "새 상태를 받으면 진행률이 갱신됩니다." if state.get("source") == "live-lan" else "표시값은 마지막 관측 기준입니다."
        return "상태 수신이 끊겼습니다", detail, "bad"
    if state.get("empty"):
        if state.get("source") == "live-lan":
            if not link.get("configured"):
                return "프린터 미연결", "P1S 연결을 설정하면 진행률을 받을 수 있습니다.", "neutral"
            return "첫 상태 보고 대기 중", "P1S의 상태가 수신되면 진행률이 표시됩니다.", "neutral"
        return "Live 입력 없음", "정규화된 상태를 수신하면 진행률이 표시됩니다.", "neutral"
    advisories = status.get("advisories") or []
    for kind, (title, tone) in _ADVISORY.items():
        advisory = next((entry for entry in advisories if entry.get("type") == kind), None)
        if advisory:
            if advisory.get("origin") == "last_observation":
                title += " · 마지막 관측"
            return title, advisory.get("next_step") or "", tone
    if any(status.get("observed_error_codes") or []):
        suffix = "" if fresh else " · 마지막 관측"
        return "프린터 오류 보고" + suffix, "장비 상태에서 오류 코드를 확인하세요.", "bad"
    if status.get("preflight") == "hold":
        return "출력 전 microSD 확인", status.get("preflight_guidance") or "", "warn"
    if status.get("current_job_state") == "FAILED":
        return "출력 실패", "장비에서 작업 상태와 오류를 확인하세요.", "bad"
    if not fresh:
        return "최근 상태 미확인", "수신 시각과 관측값을 확인하세요.", "warn"
    auto = state.get("auto_vision") or {}
    alert = auto.get("alert")
    if alert and alert.get("reviewed_normal") and auto.get("state") != "unavailable" and not auto.get("suspect_streak"):
        return "사용자가 정상으로 확인함", "이 경고의 반복 알림을 종료했습니다.", "ok"
    if alert and not alert.get("reviewed_normal"):
        return alert["title"], alert["detail"], "bad"
    if auto.get("state") == "unavailable":
        return "자동 Vision 판독 지연", auto.get("error") or "다음 프레임을 기다립니다.", "warn"
    if auto.get("suspect_streak") == 1:
        return {"bed_lift": "들뜸 단일 의심", "displaced": "이탈 단일 의심"}.get(auto.get("finding"), "풀린 필라멘트 단일 의심"), "로컬 모델이 첫 의심 프레임을 판독했습니다. 다음 프레임을 확인합니다.", "warn"
    if auto.get("state") in {"analyzing", "monitoring"}:
        observation = auto.get("observation")
        detail = "최근 모델 소견 · " + observation if observation else "로컬 모델이 새 카메라 프레임을 확인합니다."
        return "자동 Vision 감시 중", detail, "ok"
    if vision.get("level") == "anomaly":
        return "필라멘트 형상 이상 의심", "서로 다른 프레임에서 반복 감지됐습니다. 출력물을 확인하세요.", "bad"
    if vision.get("level") == "warning":
        return "필라멘트 형상 점검", "프레임 한 장에서 풀린 필라멘트가 의심됩니다.", "warn"
    if (state.get("camera_link") or {}).get("fresh"):
        return "카메라 영상 수신 중", "최신 프레임을 수동으로 판독할 수 있습니다.", "neutral"
    if vision.get("monitoring_state") == "MONITORING_UNAVAILABLE":
        return "카메라 감시 불가", vision.get("monitoring_reason") or "", "warn"
    if vision.get("needs_user_check"):
        return "카메라 영상 확인", "일부 프레임의 화질이 낮아 점검이 필요합니다.", "warn"
    if state.get("source") == "live-lan":
        return "카메라 상태 미확인", "P1S LAN에서 장비 상태를 수신 중입니다.", "neutral"
    if vision.get("monitoring_state") == "STANDBY":
        return "영상 분석 대기", vision.get("monitoring_reason") or "", "neutral"
    if vision.get("monitoring_state") == "MONITORING" and status.get("observed_error_codes") == []:
        return "새로 보고된 경고 없음", "최근 프레임과 장비 보고 기준입니다.", "ok"
    return "추가 상태 확인", "현재 보고로 확인할 수 있는 항목은 장비 상태에 표시됩니다.", "neutral"


def _alert(state, status, vision, fresh):
    title, detail, tone = _alert_content(state, status, vision, fresh)
    icon = {"ok": "✓", "warn": "!", "bad": "!", "neutral": "·"}[tone]
    return (f'<section class="panel alert-card tone-{tone}">'
            f'<div class="panel-heading"><h2 class="panel-title">알림</h2></div>'
            f'<div class="alert-body"><span class="alert-icon" aria-hidden="true">{icon}</span>'
            f'<div><p class="alert-title">{escape(title)}</p>'
            f'<p class="alert-detail">{escape(detail)}</p></div></div></section>')


def _metric(label, value, detail, tone="neutral"):
    return (f'<section class="panel metric-card tone-{tone}"><h2 class="metric-label">{label}</h2>'
            f'<p class="metric-value">{escape(value)}</p><p class="panel-subtitle">{detail}</p></section>')


def _temperature(label, field, job, fresh, link):
    value = job.get(field)
    target = job.get(field.removesuffix("_c") + "_target_c")
    if value is None:
        detail = "실측값 미수신"
    elif not fresh:
        detail = "마지막 관측값"
    elif target is None:
        detail = "설정 온도 미확인"
    else:
        detail = f'목표 {_measurement(target, " °C")}'
    if fresh and value is not None and link:
        values = link.get("values") or {}
        field_at = timestamp((values.get(field) or {}).get("updated_at"))
        report_at = timestamp(link.get("last_report_at"))
        if field_at and report_at and field_at < report_at:
            detail += f' · 수신 {_time(field_at.isoformat())}'
    return _metric(label, _measurement(value, " °C"), detail)


def _metrics(state, status, job, vision, fresh):
    link = state.get("link") or {}
    if state.get("source") == "live-lan":
        connection, link_tone = _LAN_CONNECTION.get(link.get("state"), (_UNKNOWN, "neutral"))
    else:
        connection, link_tone = _LOCAL_CONNECTION.get(status.get("local_access"), (_UNKNOWN, "neutral"))
    source = {"mock": "모의", "replay": "재생", "live": "정규화 입력", "live-lan": "P1S LAN"}.get(state.get("source"), _UNKNOWN)
    if status.get("last_received_at"):
        source += " · 최근 상태 수신" if fresh else " · 최근 상태 미확인"
    if not fresh and link_tone == "ok":
        link_tone = "warn"
    camera, camera_tone = _CAMERA.get(vision.get("monitoring_state"), (_UNKNOWN, "neutral"))
    camera_detail = vision.get("monitoring_reason") or "영상 분석 상태 미확인"
    if vision.get("monitoring_state") == "MONITORING":
        camera_detail = "유효한 프레임 %d장" % (vision.get("counted_frames") or 0)
    camera_link = state.get("camera_link")
    if camera_link:
        camera = "영상 수신 중" if camera_link["fresh"] else camera_link["status_label"]
        camera_tone = "ok" if camera_link["fresh"] else "warn"
        camera_detail = "별도 P1S 카메라 채널 · Vision 수동 테스트"
    readings = link if link.get("last_report_at") == status.get("last_received_at") else {}
    return ('<div class="dashboard-support">' + _temperature("노즐 온도", "nozzle_c", job, fresh, readings)
            + _temperature("베드 온도", "bed_c", job, fresh, readings)
            + _metric("로컬 연결", connection, source, link_tone)
            + _metric("카메라", camera, escape(camera_detail), camera_tone) + '</div>')


def render_overview(state):
    """Render the compact dashboard summary without changing printer state."""
    status = state.get("status") or {}
    job = status.get("last_observed_job") or {}
    vision = state.get("vision") or {}
    link = state.get("link")
    fresh = status.get("freshness") == "fresh" and (link is None or link.get("freshness") == "fresh")
    return ('<div class="dashboard-primary">' + _hero(state, status, job, fresh)
            + _alert(state, status, vision, fresh) + '</div>' + _metrics(state, status, job, vision, fresh))


def overview_alert(state, fresh):
    """Use the same alert priority in the dashboard and compact print view."""
    return _alert_content(state, state.get("status") or {}, state.get("vision") or {}, fresh)
