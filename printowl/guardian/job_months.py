"""Group stored print jobs by Korean calendar month (FR-17 job history).

A job's date is its stored start (``first_observed_at``), falling back to its stored end
(``last_observed_at``) when the start is missing. Months are read in Asia/Seoul. Jobs without
either timestamp are kept under the explicit ``undated`` token instead of being dropped.
"""

from datetime import timedelta, timezone
import re

from print_guardian import timestamp

try:
    from zoneinfo import ZoneInfo
    SEOUL = ZoneInfo("Asia/Seoul")
except Exception:  # tzdata missing: Korea has had no DST since 1988.
    SEOUL = timezone(timedelta(hours=9), "KST")

UNDATED = "undated"
_MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def job_time(job):
    """The job's start (or end when the start is missing) in Asia/Seoul, or ``None``."""
    stamp = timestamp(job.get("first_observed_at")) or timestamp(job.get("last_observed_at"))
    return stamp.astimezone(SEOUL) if stamp else None


def job_month(job):
    stamp = job_time(job)
    return stamp.strftime("%Y-%m") if stamp else UNDATED


def month_label(token):
    if token == UNDATED:
        return "날짜 미확인"
    year, month = token.split("-")
    return f"{year}년 {int(month)}월"


def valid_month(token):
    return isinstance(token, str) and (token == UNDATED or bool(_MONTH.fullmatch(token)))


def by_month(jobs):
    """Return ``(months, groups)``. ``months`` lists ``{token, label, count}`` newest first with
    ``undated`` last; each group holds that month's jobs newest first (undated keep input order)."""
    groups = {}
    for job in jobs:
        groups.setdefault(job_month(job), []).append(job)
    for token, rows in groups.items():
        if token != UNDATED:
            rows.sort(key=job_time, reverse=True)
    order = sorted((t for t in groups if t != UNDATED), reverse=True) + ([UNDATED] if UNDATED in groups else [])
    months = [{"token": t, "label": month_label(t), "count": len(groups[t])} for t in order]
    return months, groups


def select_month(requested, months):
    """The requested month if it has jobs, else the latest available month (``None`` when empty)."""
    tokens = [m["token"] for m in months]
    if valid_month(requested) and requested in tokens:
        return requested
    return tokens[0] if tokens else None
