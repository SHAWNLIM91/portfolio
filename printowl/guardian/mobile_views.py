"""Read-only dashboard sections for the iPhone. No printer or settings controls."""

from itertools import islice

from guardian import inventory, service_due, supplies, recording

from guardian.dashboard_observation import local_time
from guardian.dashboard_overview import overview_alert
from guardian.dashboard_print import JOB_LABELS
from guardian.dashboard_sdcard import manual_storage_summary, storage_summary
from guardian.job_months import by_month, select_month
from guardian.mobile_live import mobile_snapshot
from guardian.store import latest_replacement, maintenance_datetime
from print_guardian import number


def _text(value):
    return " ".join(str(value).split())[:600] if value is not None else ""


def _measure(value, unit):
    return f"{value:g}{unit}" if number(value) is not None else "미확인"


def _card(title, rows=(), *, status=None, tone=None, notes=()):
    return {"title": _text(title)[:120], "status": status, "tone": tone,
            "rows": [{"label": label, "value": _text(value) or "미확인"} for label, value in rows],
            "notes": [line for note in notes if (line := _text(note))]}


def storage_status(state):
    status = state.get("status", {})
    if state.get("source") != "live-lan":
        return status
    values = (state.get("link") or {}).get("values") or {}
    return dict(status, storage_field_received_at={
        "mounted": (values.get("sdcard") or {}).get("updated_at"),
        "error": (values.get("print_error") or {}).get("updated_at"),
    })


def _dashboard(state):
    data = mobile_snapshot(state)
    fresh = data["status_fresh"]
    label = JOB_LABELS.get(data["job_state"], "상태 확인 중")
    if not fresh:
        label = "마지막 수신 상태" if data["status_received_at"] else "프린터 상태 대기"
    title, detail, tone = overview_alert(state, fresh)
    return [
        _card(data["job_name"] or "Bambu Lab P1S",
              (("진행률", _measure(data["progress_pct"], "%")),
               ("현재 레이어", _measure(data["layer"], "")),
               ("남은 시간", _measure(data["remaining_min"], "분")),
               ("상태 수신", local_time(data["status_received_at"])),
               ("카메라", data["camera"]["status_label"])), status=label, tone="ok" if fresh else "warn"),
        _card(title, tone=tone, notes=(detail,)),
        _card("장비 온도", (("노즐", _measure(data["nozzle_c"], " °C")),
                          ("베드", _measure(data["bed_c"], " °C")))),
    ]


def _weather(snapshot):
    status, tone = {"fresh": ("최신 모델값", "ok"), "stale": ("마지막 조회값", "warn"),
                    "unavailable": ("조회 불가", "bad"), "unconfigured": ("지역 미등록", "neutral")}[snapshot["state"]]
    observation = snapshot.get("observation") or {}
    location = snapshot.get("location") or {}
    readings = ()
    if observation:
        readings = (("기온", _measure(observation.get("temperature_c"), " °C")),
                    ("상대습도", _measure(observation.get("humidity_pct"), "%")),
                    ("강수량", _measure(observation.get("precipitation_mm"), " mm")),
                    ("유효 시각", local_time(observation.get("valid_at"))),
                    ("조회 시각", local_time(observation.get("fetched_at"))))
    rows = (("설치 지역", location.get("label")),) + readings + (("출처", "Open-Meteo"),) if location else ()
    return _card("설치 지역 외기", rows=rows, status=status, tone=tone,
                 notes=("Mac의 설정에서 설치 지역을 등록하세요.",) if not location else ())


MOBILE_JOB_LIMIT = 20


def _jobs(store, state, month=None, page=1):
    """Filter by Seoul month, then page through the selected work history."""
    current = mobile_snapshot(state)
    spools = {row["id"]: row for row in store.list_spools()}
    months, groups = by_month(job for job in store.list_jobs() if job["source"] in {"live", "live-lan"} and job["job_id"])
    selected = select_month(month, months)
    jobs = groups.get(selected, [])
    page_count = max(1, (len(jobs) + MOBILE_JOB_LIMIT - 1) // MOBILE_JOB_LIMIT)
    page = max(1, min(page, page_count))
    offset = (page - 1) * MOBILE_JOB_LIMIT
    meta = {"month": selected, "months": months, "page": page, "page_count": page_count}
    cards = []
    for job in islice(jobs, offset, offset + MOBILE_JOB_LIMIT):
        spool = spools.get(job.get("spool_id"), {})
        run = store._one("SELECT * FROM material_runs WHERE job_key=? ORDER BY id DESC LIMIT 1", (job["job_key"],))
        usage = inventory.receipt(run, spool) if run else None
        title = current["job_name"] if job["job_key"] == state.get("job_key") else None
        history = recording.job_notes(store, job["job_key"], run["started"] if run else None)
        cards.append(_card(title or (run or {}).get("name") or "출력 작업", (
            ("마지막 관측", local_time(job["last_observed_at"])),
            ("진행률", _measure(job["progress_pct"], "%")),
            ("출처", "P1S 직접 수신" if job["source"] == "live-lan" else "정규화된 실기 입력"),
            ("필라멘트", spool.get("product") or spool.get("material") or "미연결"),
        ) + tuple(("감시 이력", note) for note in history), status=JOB_LABELS.get(job["last_state"], "상태 확인 중"), notes=(usage, job.get("result_note"), job.get("user_check_note"))))
    return cards or [_card("작업 기록", notes=("저장된 실기 작업이 없습니다.",))], meta


def due_cards(store):
    return [_card(f'{r["part"]} · {r["kind"]}', status="정비 시기 도래", tone="warn",
                  notes=(r["status"], "정비한 뒤 새 이력을 등록하세요."))
            for r in service_due.rules(store) if r["due"]]


def care_cards(store):
    def elapsed(days):
        return f"{days}일 경과" if days is not None else "미확인"

    def card(s):
        label = inventory.CHANNELS.get(s["channel"], "위치 미지정")
        rh = f'{s["rh"]:g}% · {s["sampled"]}' if s["rh"] is not None else "미측정"
        return _card(s["label"], (("공급", label), ("개봉 후", elapsed(s["age"])),
                                  ("건조 후", elapsed(s["dry_age"])), ("보관함 습도", rh)),
                     notes=(s["verdict"], s["guide"]))

    items = supplies.summary(store, "materials")["spools"]
    return [card(s) for s in sorted(items, key=lambda s: not s["channel"])[:20]]


def _materials(store):
    return [_card(spool["product"] or spool["material"] or f"스풀 #{spool['id']}", (
        ("제조사", spool["maker"]), ("재질", spool["material"]), ("색상", spool["color"]),
        ("개봉일", spool["opened_on"]), ("마지막 건조", spool["last_dried_on"]), ("보관", spool["storage"]),
        ("잔량", _measure(spool["remaining_g"], " g")), ("잔량 출처", spool["remaining_source"]),
    ), notes=(spool["note"],)) for spool in islice(reversed(store.list_spools()), 20)] or [
        _card("필라멘트 스풀", notes=("등록된 스풀이 없습니다.",))]


def storage_history(store):
    entry = next(iter(store.list_maintenance(part="microSD")), None)
    if not entry:
        return _card("최근 microSD 정비 기록", notes=("Mac의 정비 메뉴에서 사용자가 확인한 내용을 기록할 수 있습니다.",))
    return _card("최근 microSD 정비 기록", (("작업 일시", maintenance_datetime(entry)), ("종류", entry["kind"])),
                 notes=(entry["note"],))


def _maintenance(store):
    baseline = store.hour_baseline()
    usage = None
    if baseline:
        observed = baseline["observed_seconds"] / 3600
        usage = {"total_hours": baseline["hours"] + observed, "observed_hours": observed}
        cards = [_card("장비 사용시간", (("누적 사용시간", f"{usage['total_hours']:.2f}시간"),
                                        ("기준값", _measure(baseline["hours"], "시간")), ("기준일", baseline["as_of"]),
                                        ("출처", baseline["source"]), ("기준 저장 후 관측", f"{observed:.2f}시간")),
                       notes=("연속으로 확인된 출력 시간만 합산합니다.",))]
    else:
        cards = [_card("장비 사용시간", notes=("기록된 누적시간 기준값이 없습니다.",))]
    history_cards = []
    records = []
    for part, entries in islice(store.maintenance_by_part().items(), 29):
        replacement = latest_replacement(entries)
        rows = [("최근 교체", maintenance_datetime(replacement) if replacement else "교체 기록 없음")]
        if replacement and replacement["hours_at"] is not None:
            hours = _measure(replacement["hours_at"], "시간")
            rows.append(("교체 당시 사용시간", f"{hours} ({replacement['hours_source'] or '출처 없음'})"))
        summary_count = len(rows)
        visible = entries[:20]
        for entry in visible:
            details = [entry["kind"]]
            if entry["hours_at"] is not None:
                hours = _measure(entry["hours_at"], "시간")
                details.append(f"당시 {hours} ({entry['hours_source'] or '출처 없음'})")
            if entry["related_incident_id"]:
                details.append(f"사건 {entry['related_incident_id']}")
            if entry["note"]:
                details.append(entry["note"])
            rows.append((maintenance_datetime(entry)[:120], " · ".join(details)))
        card = _card(part, rows, status="최근 기록 " + _text(entries[0]["kind"])[:110])
        for row, entry in zip(card["rows"][summary_count:], visible):
            row["record_id"] = entry["id"]
        history_cards.append(card)
        records.extend(visible)
    return (cards + (history_cards or [_card("정비 이력", notes=("저장된 정비 기록이 없습니다.",))]),
            {"baseline": baseline, "usage_hours": usage, "maintenance_records": records})


def mobile_view(section, *, store, state, weather, month=None, page=1, microsd_checks=None):
    meta = {}
    if section == "dashboard":
        cards = _dashboard(state) + due_cards(store)
    elif section == "preflight":
        cards = [storage_summary(storage_status(state)), _weather(weather()), storage_history(store)]
        if microsd_checks is not None:
            cards.insert(1, manual_storage_summary(microsd_checks))
        cards.extend(care_cards(store) + due_cards(store))
    elif section == "jobs":
        cards, meta = _jobs(store, state, month, page)
    elif section == "materials":
        cards = _materials(store)
    elif section == "maintenance":
        cards, meta = _maintenance(store)
        cards.extend(due_cards(store))
    else:
        raise ValueError("unknown mobile view")
    return {"version": 1, "section": section, "cards": cards, **meta}
