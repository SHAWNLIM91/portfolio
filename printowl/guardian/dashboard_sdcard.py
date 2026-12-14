"""Present the storage evaluator's evidence on the Mac and iPhone."""

from html import escape

from print_guardian import MICROSD_ERROR, timestamp


_VERDICTS = {
    "ready": ("진행 가능", "ok"),
    "hold": ("출력 보류", "bad"),
    "unknown": ("확인 필요", "warn"),
}
_FIELDS = (
    ("장착·인식", "mounted", "확인됨", "미장착 또는 미인식 보고"),
    ("읽기", "readable", "읽기 확인됨", "읽기 실패 보고"),
    ("쓰기", "writable", "쓰기 확인됨", "쓰기 실패 보고"),
)
_CHECK_OPERATIONS = (("read", "읽기"), ("write", "쓰기"))
_CHECK_RESULTS = {"confirmed": "확인 성공", "failed": "확인 실패", "unknown": "다시 확인 필요"}


def _display_receipt(value):
    receipt = timestamp(value)
    return receipt.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if receipt else None


def storage_summary(status):
    """Keep current telemetry, last observations and missing evidence distinct."""
    status = status or {}
    verdict = status.get("preflight", "unknown")
    title, tone = _VERDICTS.get(verdict, _VERDICTS["unknown"])
    evidence = status.get("storage_evidence") or {}
    field_times = status.get("storage_field_received_at") or {}
    freshness = status.get("freshness")
    receipt = _display_receipt(status.get("last_received_at"))
    codes = status.get("observed_error_codes")

    def evidence_value(value, field):
        stamp = _display_receipt(field_times.get(field))
        if stamp:
            return f"{value} · 마지막 해당 항목 수신 {stamp}"
        return f"{value} · 마지막 관측" if freshness != "fresh" else value

    rows = []
    for label, field, confirmed, failed in _FIELDS:
        value = evidence.get(field)
        if value is True:
            display = evidence_value(confirmed, field)
        elif value is False:
            display = evidence_value(failed, field)
        else:
            display = "확인 근거 없음"
        rows.append({"label": label, "value": display})

    error_label = "저장장치 오류 보고"
    if codes is None:
        error = "오류 코드 수신 근거 없음"
    elif MICROSD_ERROR in codes:
        error = evidence_value(f"0x{MICROSD_ERROR:08X} 관측", "error")
    else:
        error = evidence_value("저장장치 오류 코드 미보고", "error")
    rows.append({"label": error_label, "value": error})
    receipt_status = {"fresh": "최신", "stale": "갱신 지연", "unknown": "신선도 미확인"}.get(freshness, "신선도 미확인")
    rows.append({"label": "장비 상태 수신", "value": f"{receipt} · {receipt_status}" if receipt else "수신 근거 없음"})

    notes = []
    if verdict == "ready":
        notes.append("최신 보고에서 카드 인식과 읽기·쓰기를 확인했습니다. 출력 시작은 사용자가 결정합니다.")
    elif verdict == "hold":
        notes.append("새 출력을 보류하고 프린터 화면의 카드 인식과 저장장치 오류를 확인하세요.")
    elif freshness != "fresh":
        notes.append("최신 프린터 보고를 기다립니다. 새 보고가 들어오면 판정이 갱신됩니다.")
    elif evidence.get("mounted") is True and any(evidence.get(field) is None for field in ("readable", "writable")):
        notes.append("장착 보고는 카드 인식을 확인합니다. 읽기·쓰기는 별도 근거가 필요합니다.")

    if verdict != "ready":
        if evidence.get("readable") is not True or freshness != "fresh":
            notes.append("읽기 확인은 출력이 끝난 뒤 Bambu Studio에서 SD 카드 기능이 보이면 기존 파일을 열거나 다운로드해 보세요.")
        if evidence.get("writable") is not True or freshness != "fresh":
            notes.append("쓰기 확인은 다음에 사용할 출력 파일을 실제로 카드에 저장한 뒤, 목록에 나타나고 다시 열리는지 확인하세요.")
        notes.append("직접 확인한 결과는 등록된 프린터의 출력 전 점검에서 기록할 수 있습니다.")

    return {"title": "출력 전 microSD 판정", "status": title, "tone": tone, "rows": rows, "notes": notes}


def render_storage_card(status):
    card = storage_summary(status)
    rows = "".join(
        f"<tr><th scope='row'>{escape(row['label'])}</th><td>{escape(row['value'])}</td></tr>"
        for row in card["rows"]
    )
    notes = "".join(f"<p class='note'>{escape(note)}</p>" for note in card["notes"])
    return (f"<section><h2>{escape(card['title'])} "
            f"<span class='badge b-{card['tone']}'>{escape(card['status'])}</span></h2>"
            f"<table>{rows}</table>{notes}</section>")


def manual_storage_summary(checks):
    recorded = {check["operation"]: check for check in checks}
    rows = []
    for operation, label in _CHECK_OPERATIONS:
        entry = recorded.get(operation)
        value = (f"{_CHECK_RESULTS[entry['result']]} · 사용자 입력 · {_display_receipt(entry['recorded_at'])} 기록"
                 if entry else "기록 없음")
        rows.append({"label": label, "value": value})
    return {"title": "microSD 직접 확인 기록", "rows": rows, "notes": [
        "카드를 바꿨다면 직접 확인한 결과를 다시 기록하세요.",
    ]}


def render_manual_storage_card(checks, device_key, context):
    card = manual_storage_summary(checks)
    rows = "".join(f"<dt>{escape(row['label'])}</dt><dd>{escape(row['value'])}</dd>" for row in card["rows"])
    notes = "".join(f"<p class='note'>{escape(note)}</p>" for note in card["notes"])
    options = "".join(f"<option value='{result}'>{label}</option>" for result, label in _CHECK_RESULTS.items())
    fields = "".join(f"<label>{label} 결과<select name='{operation}'>"
                     f"<option value=''>변경 없음</option>{options}</select></label>"
                     for operation, label in _CHECK_OPERATIONS)
    return (f"<section id='microsd-checks'><h2>{escape(card['title'])}</h2><dl class='kv'>{rows}</dl>{notes}"
            "<form class='inline' method='post' action='/microsd/checks'>"
            f"{context}<input type='hidden' name='device_key' value='{escape(device_key)}'>{fields}"
            "<button type='submit'>확인 결과 기록</button></form></section>")
