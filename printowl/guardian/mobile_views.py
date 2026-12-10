"""Read-only dashboard sections for the iPhone. No printer or settings controls."""

from itertools import islice

from guardian.dashboard_observation import local_time
from guardian.dashboard_overview import overview_alert
from guardian.dashboard_print import JOB_LABELS
from guardian.dashboard_sdcard import storage_summary
from guardian.mobile_live import mobile_snapshot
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


def _jobs(store, state):
    current = mobile_snapshot(state)
    spools = {row["id"]: row for row in store.list_spools()}
    jobs = (job for job in store.list_jobs() if job["source"] in {"live", "live-lan"} and job["job_id"])
    cards = []
    for job in islice(jobs, 20):
        spool = spools.get(job.get("spool_id"), {})
        title = current["job_name"] if job["job_key"] == state.get("job_key") else None
        cards.append(_card(title or "출력 작업", (
            ("마지막 관측", local_time(job["last_observed_at"])),
            ("진행률", _measure(job["progress_pct"], "%")),
            ("출처", "P1S 직접 수신" if job["source"] == "live-lan" else "정규화된 실기 입력"),
            ("필라멘트", spool.get("product") or spool.get("material") or "미연결"),
        ), status=JOB_LABELS.get(job["last_state"], "상태 확인 중"), notes=(job.get("result_note"), job.get("user_check_note"))))
    return cards or [_card("작업 기록", notes=("저장된 실기 작업이 없습니다.",))]


def _materials(store):
    return [_card(spool["product"] or spool["material"] or f"스풀 #{spool['id']}", (
        ("제조사", spool["maker"]), ("재질", spool["material"]), ("색상", spool["color"]),
        ("개봉일", spool["opened_on"]), ("마지막 건조", spool["last_dried_on"]), ("보관", spool["storage"]),
        ("잔량", _measure(spool["remaining_g"], " g")), ("잔량 출처", spool["remaining_source"]),
    ), notes=(spool["note"],)) for spool in store.list_spools()[:20]] or [
        _card("필라멘트 스풀", notes=("등록된 스풀이 없습니다. Mac에서 스풀을 등록할 수 있습니다.",))]


def storage_history(store):
    entry = next(iter(store.list_maintenance(part="microSD")), None)
    if not entry:
        return _card("최근 microSD 정비 기록", notes=("Mac의 정비 메뉴에서 사용자가 확인한 내용을 기록할 수 있습니다.",))
    return _card("최근 microSD 정비 기록", (("날짜", entry["performed_on"]), ("종류", entry["kind"])),
                 notes=(entry["note"],))


def _maintenance(store):
    baseline = store.hour_baseline()
    cards = [_card("장비 사용시간", (("기준값", _measure(baseline["hours"], "시간")),
                                    ("기준일", baseline["as_of"]), ("출처", baseline["source"]))) if baseline else
             _card("장비 사용시간", notes=("기록된 누적시간 기준값이 없습니다.",))]
    records = [_card(entry["part"], (("날짜", entry["performed_on"]),
                                    ("당시 사용시간", _measure(entry["hours_at"], "시간"))),
                     status=_text(entry["kind"])[:120], notes=(entry["note"],))
               for entry in store.list_maintenance()[:20]]
    return cards + (records or [_card("정비 이력", notes=("저장된 정비 기록이 없습니다.",))])


def mobile_view(section, *, store, state, weather):
    if section == "dashboard":
        cards = _dashboard(state)
    elif section == "preflight":
        cards = [storage_summary(storage_status(state)), _weather(weather()), storage_history(store)]
    elif section == "jobs":
        cards = _jobs(store, state)
    elif section == "materials":
        cards = _materials(store)
    elif section == "maintenance":
        cards = _maintenance(store)
    else:
        raise ValueError("unknown mobile view")
    return {"version": 1, "section": section, "cards": cards}
