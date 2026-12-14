"""Loopback printer registration and read-only connection diagnostics."""

from html import escape

from guardian.dashboard_observation import local_time


_STAGE = {
    "not_configured": ("프린터 미등록", "neutral"),
    "connecting": ("프린터 연결 중", "neutral"),
    "awaiting_report": ("인증 완료 · 첫 상태 보고 대기", "info"),
    "receiving": ("상태 보고 수신 중", "ok"),
    "retry_wait": ("연결 중단 · 다시 연결 대기", "warn"),
    "blocked": ("연결 차단", "bad"),
    "stopped": ("상태 수신 중지", "neutral"),
}
_FAILURE = {
    "tcp_timeout": "네트워크 연결 시간 초과",
    "tcp_refused": "프린터 포트에서 연결 거부",
    "tcp_unreachable": "프린터 네트워크에 도달할 수 없음",
    "ca_missing": "신뢰 인증서 없음",
    "ca_invalid": "신뢰 인증서를 읽을 수 없음",
    "tls_verify_failed": "프린터 인증서 검증 실패",
    "tls_failed": "보안 연결 실패",
    "mqtt_auth_refused": "LAN Access Code 인증 거부",
    "mqtt_refused": "프린터에서 상태 연결 거부",
    "subscribe_refused": "상태 보고 구독 거부",
    "frame_timeout": "카메라 프레임 수신 시간 초과",
    "bad_frame": "카메라 프레임 형식 오류",
}


def printer_settings(profile, available, context, *, cli_override=False, adding=False, windows=False):
    profile = profile or {}
    host = escape(profile.get("host", ""))
    serial = escape(profile.get("serial", ""))
    checked = " checked" if profile.get("camera_enabled", True) else ""
    required = "" if profile else " required"
    hint = ("저장된 코드 사용" if profile else "프린터 화면의 LAN Access Code")
    action = "/printer/add" if adding else "/printer/register"
    if adding:
        context += "<label>프린터 이름<input name='name' placeholder='예: 작업실 2호' maxlength='28' required></label>"
    if available:
        forms = (
            f"<form class='printer-form' method='post' action='{action}' autocomplete='off'>" + context
            + f"<label>프린터 IP<input name='host' value='{host}' placeholder='예: 192.168.1.50'"
            " maxlength='48' spellcheck='false' required></label>"
            + f"<label>일련번호<input name='serial' value='{serial}' autocapitalize='characters'"
            " maxlength='32' spellcheck='false' required></label>"
            + f"<label>LAN Access Code<input type='password' name='access_code' placeholder='{hint}'"
            f" autocomplete='new-password' maxlength='64'{required}></label>"
            + "<div class='printer-save-row'>"
            f"<label class='printer-checkbox'><input type='checkbox' name='camera' value='on'{checked}>카메라 수신</label>"
            + ("<button type='submit'>프린터 추가</button>" if adding else "<button type='submit'>연결 정보 저장</button>")
            + "</div></form>"
        )
        if profile:
            forms += ("<div class='printer-actions'><form method='post' action='/printer/retry'>"
                      + context + "<button class='sec' type='submit'>다시 연결</button></form>"
                      "<form method='post' action='/printer/remove' onsubmit=\"return confirm('저장한 프린터 연결 정보를 삭제할까요?')\">"
                      + context + "<button class='sec' type='submit'>등록 해제</button></form></div>")
        hint_text = "<p class='note'>LAN Access Code는 이 Mac의 키체인에 저장됩니다.</p>"
        if windows:
            hint_text = "<p class='note'>LAN Access Code는 이 Windows 서버에서 DPAPI로 암호화해 저장됩니다.</p>"
        if adding:
            hint_text += "<p class='note'>이름은 원격 앱에도 표시됩니다. IP, 일련번호, 코드를 이름에 넣지 마세요.</p>"
    else:
        forms = ""
        note = ("서버 시작 시 지정한 첫 프린터를 사용 중입니다." if cli_override and windows
                else "터미널에서 지정한 연결 정보를 사용 중입니다." if cli_override
                else "이 설치 환경에서는 Mac 키체인을 이용한 앱 등록을 사용할 수 없습니다.")
        hint_text = f"<p class='note'>{escape(note)}</p>"
    if adding:
        return ("<section class='wide' id='printer-add'><h2>프린터 추가</h2>" + forms + hint_text + "</section>")
    return ("<section class='wide' id='printer-connection'><h2>프린터 등록</h2>"
            f"{forms}{hint_text}</section>")


def _diagnostic_card(title, label, tone, stamp=None, explanation=None, follow_up=None):
    receipt = f"<p class='note'>마지막 수신 {local_time(stamp)}</p>" if stamp else ""
    detail = f"<p>{escape(explanation)}</p>" if explanation else ""
    advice = f"<p class='note'>{escape(follow_up)}</p>" if follow_up else ""
    return (f"<article class='panel printer-diagnostic'><div class='panel-heading'>"
            f"<h3>{escape(title)}</h3><span class='status-pill tone-{tone}'>{escape(label)}</span></div>"
            f"{detail}{advice}{receipt}</article>")


def printer_diagnostics(link, camera, *, profile=None, setup_error=None):
    state = link["state"]
    label, tone = _STAGE.get(state, ("상태 수신 미확인", "neutral"))
    detail, check = None, None
    error = link.get("error")
    if error:
        label, tone = _FAILURE.get(error.get("code"), label), "bad"
        detail, check = error.get("reason"), error.get("check")
    elif setup_error and not link.get("configured"):
        label, tone, detail = "연결 정보 확인 필요", "warn", setup_error
    elif link.get("freshness") == "stale" and state == "receiving":
        label, tone = "상태 갱신 지연", "warn"
    elif state == "awaiting_report":
        detail = "프린터 연결은 수립됐습니다. 새 상태가 들어오면 진행률을 표시합니다."
    status_card = _diagnostic_card("상태 수신", label, tone, link.get("last_report_at"), detail, check)

    camera_label = camera["status_label"]
    camera_tone = "ok" if camera.get("fresh") else "neutral"
    camera_detail = None
    camera_error = camera.get("error")
    if camera_error:
        camera_label = _FAILURE.get(camera_error.get("code"), camera_label)
        camera_tone, camera_detail = "bad", camera_error.get("reason")
    elif profile and not profile.get("camera_enabled"):
        camera_label = "카메라 사용 안 함"
    camera_card = _diagnostic_card("카메라", camera_label, camera_tone, camera.get("received_at"), camera_detail)
    notice = ""
    if setup_error and link.get("configured"):
        notice = f"<p class='banner printer-diagnostic-notice'>{escape(setup_error)}</p>"
    return status_card + camera_card + notice


PRINTER_SETUP_CSS = """
.printer-form { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%, 180px),1fr)); gap: 12px; align-items: end; }
.printer-form label { display: grid; gap: 4px; min-width: 0; color: var(--muted); font-size: 13px; font-weight: 620; }
.printer-form input:not([type="checkbox"]):not([type="hidden"]) { width: 100%; }
.printer-form .printer-checkbox { display: flex; align-items: center; gap: 6px; }
.printer-checkbox input { min-height: auto; accent-color: var(--accent); }
.printer-save-row, .printer-actions { display: flex; gap: 8px 14px; align-items: center; flex-wrap: wrap; }
.printer-save-row { grid-column: 1 / -1; }
.printer-actions { margin-top: 9px; }
.printer-diagnostics { margin-bottom: 16px; }
.printer-diagnostics > h2 { font-size: 17px; margin-block: 16px 8px; }
.printer-diagnostic-grid { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,220px),1fr)); gap: 10px; }
.printer-diagnostic .panel-heading { margin-bottom: 4px; }
.printer-diagnostic h3 { margin: 0; }
.printer-diagnostic-notice { grid-column: 1 / -1; }
"""
