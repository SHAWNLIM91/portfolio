"""Compact, read-only print monitor layout for phones."""

from html import escape

from guardian.dashboard_observation import local_time


SOURCE_LABELS = {
    "mock": "모의 데이터",
    "replay": "재생 데이터",
    "live": "정규화 입력",
    "live-lan": "P1S 직접 수신",
}
JOB_LABELS = {
    "IDLE": "대기 중",
    "PRINTING": "출력 중",
    "PAUSED": "일시정지",
    "COMPLETED": "출력 완료",
    "FAILED": "출력 실패",
    "CANCELED": "출력 취소",
}


def _number(value):
    return "—" if value is None else f"{value:g}"


def _remaining(minutes):
    if minutes is None:
        return "—"
    hours, rest = divmod(int(minutes), 60)
    if hours:
        return f"{hours}시간 {rest}분"
    return f"{rest}분"


def _temperature(value, target):
    return (f"{_number(value)} °C" if value is not None else "—",
            f"목표 {_number(target)} °C" if target is not None else "목표값 미수신")


def _filament_summary(data):
    if data["source"] != "live-lan" or data["job_state"] not in {"PRINTING", "PAUSED"}:
        return ""
    filament = data.get("filament") or {}
    source = {
        "ams": f"AMS {filament.get('ams_unit')} · 슬롯 {filament.get('ams_slot')}",
        "external": "외부 스풀",
        "none": "로드된 공급원 없음",
    }.get(filament.get("source"), "공급원 미수신")
    details = [filament[key] for key in ("material", "profile_id") if filament.get(key)]
    if filament.get("color_hex"):
        details.append("#" + filament["color_hex"])
    settings = data.get("print_settings") or {}
    nozzle, bed, speed = (
        f"{_number(settings[key])}{unit}" if settings.get(key) is not None else "미수신"
        for key, unit in (("nozzle_target_c", " °C"), ("bed_target_c", " °C"), ("speed_pct", "%"))
    )
    receipt = local_time(filament.get("received_at")) if filament.get("received_at") else None
    source_detail = f" · {escape(' · '.join(details))}" if details else ""
    receipt_html = f"<p class='note'>공급원 수신 {escape(receipt)}</p>" if receipt else ""
    return (
        "<section class='panel print-filament'><h2>현재 필라멘트</h2>"
        f"<p>{escape(source)}{source_detail}</p>{receipt_html}"
        f"<p>노즐 목표 {nozzle} · 베드 목표 {bed} · 속도 {speed}</p>"
        "<p class='note'>장비 보고값 · 슬라이서 필라멘트 프리셋 미수신</p></section>"
    )


def render_print_status(data, alert):
    progress = data.get("progress_pct")
    progress_value = _number(progress)
    progress_unit = "<span>%</span>" if progress is not None else ""
    bar = (f"<progress class='print-bar' value='{progress_value}' max='100' aria-label='출력 진행률'></progress>"
           if progress is not None else "<div class='print-bar' aria-hidden='true'></div>")
    stamp = data.get("status_received_at")
    fresh = data["status_fresh"]
    source = SOURCE_LABELS.get(data["source"], "출처 미확인")
    job_state = JOB_LABELS.get(data["job_state"], "상태 확인 중")
    if not fresh:
        job_state = ("프린터 미연결" if data["connection_state"] == "not_configured"
                     else "마지막 관측" if stamp else "상태 수신 대기")
    job_name = escape(data.get("job_name") or "현재 출력")
    layer = _number(data.get("layer"))
    total_layers = _number(data.get("total_layers"))
    layers = f"{layer} / {total_layers}" if layer != "—" or total_layers != "—" else "—"
    receipt = f"상태 수신 {local_time(stamp)}" if stamp else "상태 보고 없음"
    nozzle, nozzle_target = _temperature(data.get("nozzle_c"), data.get("nozzle_target_c"))
    bed, bed_target = _temperature(data.get("bed_c"), data.get("bed_target_c"))
    alert_title, alert_detail, alert_tone = alert
    return (
        "<section class='panel print-progress'><div class='print-job-heading'>"
        f"<h2 title='{job_name}'>{job_name}</h2>"
        f"<span class='status-pill tone-{'ok' if fresh else 'neutral'}'>{job_state}</span></div>"
        "<div class='print-numbers'><div><p class='print-label'>출력 진행률</p>"
        f"<p class='print-percent'>{progress_value}{progress_unit}</p></div>"
        "<div class='print-remaining'><p class='print-label'>남은 시간</p>"
        f"<p>{_remaining(data.get('remaining_min'))}</p></div></div>{bar}"
        f"<div class='print-layer'><span>레이어 <strong>{layers}</strong></span><span>{receipt}</span></div>"
        f"<p class='print-provenance'>{source}</p></section>"
        f"<section class='panel print-alert tone-{escape(alert_tone)}'><h2>출력 알림</h2>"
        f"<p class='print-alert-title'>{escape(alert_title)}</p><p class='note'>{escape(alert_detail)}</p></section>"
        f"<dl class='print-temperatures' aria-label='장비 온도'>"
        f"<div><dt>노즐</dt><dd>{nozzle}</dd><dd class='note'>{nozzle_target}</dd></div>"
        f"<div><dt>베드</dt><dd>{bed}</dd><dd class='note'>{bed_target}</dd></div></dl>"
        f"{_filament_summary(data)}"
    )


def print_camera(camera, vision, context, *, live):
    frame = camera.get("frame_id") if live and camera.get("fresh") else None
    status = escape(camera.get("status_label") or ("카메라 수신 대기" if live else "영상 없음"))
    if not live:
        status = "영상 자료 없음"
    image = f"src='/camera/frame.jpg?frame={escape(frame)}' data-frame='{escape(frame)}'" if frame else "hidden"
    receipt = f"Mac 수신 {local_time(camera['received_at'])}" if camera.get("received_at") else ""
    button_state = "" if frame and not vision["busy"] else " disabled"
    vision_html = ""
    if live:
        vision_html = (
            "<form method='post' action='/camera/vision'>" + context
            + f"<button class='sec' type='submit' id='vision-start'{button_state}>최신 프레임 판독</button></form>"
        )
    result = f"<p class='note print-vision-result' id='vision-result' role='status'>{escape(vision['message'])}</p>" if live else ""
    return (
        "<section class='panel print-camera' id='camera-panel'>"
        "<div class='print-camera-heading'><h2>P1S 카메라</h2>"
        f"<span class='status-pill tone-{'ok' if frame else 'neutral'}' id='camera-status'>{status}</span></div>"
        f"<div class='print-camera-screen'><img id='camera-image' alt='P1S 내부 카메라 영상' {image}>"
        "<div class='print-camera-empty'><span aria-hidden='true'></span><p>카메라 영상 없음</p></div></div>"
        f"<div class='print-camera-footer'><p id='camera-receipt' class='print-camera-time'>{receipt}</p>"
        f"{vision_html}</div><span id='camera-source' hidden></span>{result}</section>"
    )


PRINT_CSS = """
.print-view .content { max-width: 1250px; }
.print-view .page-heading { margin-bottom: 14px; }
.print-grid { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 14px; align-items: start; }
.print-camera { grid-column: 1; grid-row: 1; padding: 0; overflow: hidden; }
.print-summary { grid-column: 2; grid-row: 1; min-width: 0; }
.print-camera-heading, .print-job-heading, .print-layer {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
}
.print-camera-heading { padding: 11px 15px; }
.print-camera-heading h2, .print-job-heading h2, .print-alert h2, .print-filament h2 {
    font-size: 15px; line-height: 1.35; font-weight: 720;
}
.print-camera-heading .status-pill, .print-job-heading .status-pill { flex-shrink: 0; font-size: 11px; min-height: 23px; }
.print-camera-screen {
    aspect-ratio: 16 / 9; display: grid; place-items: center; overflow: hidden;
    background: var(--surface-inset); color: var(--muted);
}
.print-camera-screen img { display: block; width: 100%; height: 100%; max-height: 100%; object-fit: contain; }
.print-camera-screen img:not([hidden]) + .print-camera-empty { display: none; }
.print-camera-empty { text-align: center; font-size: 13px; }
.print-camera-empty span {
    display: block; width: 34px; height: 23px; margin: 0 auto 8px; border: 1px solid currentColor;
    border-radius: 5px; position: relative;
}
.print-camera-empty span::before {
    content: ''; position: absolute; inset: 50% auto auto 50%; translate: -50% -50%;
    width: 9px; height: 9px; border: 1px solid currentColor; border-radius: 50%;
}
.print-camera-footer { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 7px 12px; }
.print-camera-footer:has(.print-camera-time:empty):not(:has(form)) { display: none; }
.print-camera-footer form { margin-left: auto; }
.print-camera-footer button { min-height: 34px; font-size: 12px; padding: 4px 8px; }
.print-camera-time { color: var(--muted); font-size: 11px; }
.print-camera-time:empty { display: none; }
.print-vision-result { margin: 0; padding: 3px 12px 10px; }
.print-vision-result:empty { display: none; }
.print-progress { padding: 15px; }
.print-job-heading h2 { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.print-numbers { display: flex; align-items: end; justify-content: space-between; gap: 8px; margin-block: 12px 10px; }
.print-label { color: var(--muted); font-size: 12px; font-weight: 650; }
.print-numbers .print-percent { font-size: clamp(38px, 7vw, 62px); font-weight: 760; letter-spacing: -.05em; line-height: 1; }
.print-percent span { padding-inline-start: 4px; font-size: .53em; font-weight: 680; }
.print-remaining { min-width: 0; text-align: right; }
.print-remaining p + p { font-size: clamp(16px, 4.5vw, 27px); margin-top: 3px; font-weight: 720; line-height: 1.2; }
.print-layer { align-items: baseline; flex-wrap: wrap; color: var(--muted); font-size: 12px; margin-top: 10px; }
.print-layer strong { color: var(--ink); margin-left: 3px; }
.print-provenance { font-size: 11px; color: var(--muted); margin-top: 8px; }
.print-temperatures { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-block: 10px; }
.print-temperatures > div { border: 1px solid var(--line); background: var(--surface); border-radius: 12px; padding: 10px 13px; }
.print-temperatures dt { color: var(--muted); font-size: 12px; font-weight: 650; }
.print-temperatures dd:not(.note) { font-weight: 710; font-size: 18px; line-height: 1.3; }
.print-temperatures .note { margin: 3px 0 0; }
.print-alert { margin-top: 10px; padding: 12px 15px; }
.print-alert-title { margin-top: 4px; font-weight: 720; }
.print-alert .note { margin-bottom: 0; }
.print-alert:is(.tone-warn, .tone-bad) { border-color: var(--tone-border); background: var(--tone-wash); }
.print-alert:is(.tone-warn, .tone-bad) .print-alert-title { color: var(--tone-ink); }
.print-view #refresh-feedback { margin-top: 10px; }
.print-identity .brand-owl, .print-identity strong { display: none; }
@media (max-width: 800px) {
    .print-view .app-shell { display: block; }
    .print-view .content { padding: 14px 12px calc(76px + env(safe-area-inset-bottom)); }
    .print-view .sidebar {
        position: fixed; inset: auto 0 0; z-index: 3; padding: 4px 8px env(safe-area-inset-bottom);
        border-top: 1px solid var(--line); border-right: 0; min-height: 0; width: 100%;
        background: var(--chrome);
    }
    .print-view .sidebar .brand, .print-view .topbar-actions form[action='/studio/open'],
    .print-view .side-nav li[data-view='materials'], .print-view .side-nav li[data-view='maintenance'] { display: none; }
    .print-view .side-nav ul { display: grid; grid-template-columns: repeat(5,minmax(0,1fr)); gap: 2px; }
    .print-view .side-nav .nav-link { display: flex; flex-direction: column; justify-content: center; gap: 0; white-space: nowrap; min-height: 47px; padding: 3px 1px; font-size: 11px; }
    .print-view .nav-icon { display: inline-block; height: auto; line-height: 1.1; width: auto; flex-basis: auto; }
    .print-view .topbar { padding: 8px 12px; gap: 8px; min-height: 52px; }
    .print-identity { display: flex; align-items: center; gap: 7px; }
    .print-identity .brand-owl { display: block; width: 25px; height: 25px; border-radius: 6px; }
    .print-identity strong { display: inline; font-size: 15px; font-weight: 760; }
    .print-identity span { display: none; }
    .print-view .topbar-actions { flex: 1 1 165px; }
    .print-view .source-control { flex: 1 1 auto; }
    .print-view .source-control select { flex: 1 1 auto; width: 1px; max-width: unset; }
    .print-view .page-title { font-size: 25px; }
    .print-grid { display: flex; flex-direction: column; gap: 10px; }
    .print-grid > * { width: 100%; }
    .print-camera-screen { max-height: min(52vw, 310px); }
    .print-camera-heading { padding-block: 8px; }
}
"""
