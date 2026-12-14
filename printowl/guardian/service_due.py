"""User-selected maintenance intervals. A reminder never creates a service record."""

from datetime import date, timedelta
from hashlib import sha256

from guardian.inventory import Changed, positive, today

SCHEMA = """
CREATE TABLE IF NOT EXISTS service_rules(
    part TEXT NOT NULL, kind TEXT NOT NULL, every INTEGER NOT NULL,
    unit TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(part, kind)
);
CREATE TABLE IF NOT EXISTS service_notices(
    token TEXT PRIMARY KEY, outcome TEXT NOT NULL
);
"""


def rules(store, *, on=None):
    on = on or today()
    base = store.hour_baseline()
    total = base["hours"] + base["observed_seconds"] / 3600 if base else None
    settings = {(s["part"], s["kind"]): s for s in store._rows("SELECT * FROM service_rules")}
    seen = set()
    result = []
    for record in store.list_maintenance():
        key = record["part"], record["kind"]
        if key in seen:
            continue
        seen.add(key)
        rule = settings.get(key, {})
        interval = rule.get("every", 0)
        unit = rule.get("unit", "hours" if record["hours_at"] is not None else "days")
        hours = record["hours_at"]
        stamp = record["performed_on"]
        basis = " · ".join(v for v in (stamp, f"{hours:g}시간" if hours is not None else "") if v)
        remaining = None
        target = ""
        if interval:
            if unit == "hours" and hours is not None and total is not None and total >= hours:
                remaining = round(hours + interval - total, 6)
                target = f"{hours + interval:g}시간"
            if unit == "days" and stamp:
                try:
                    day = date.fromisoformat(stamp)
                    due = day + timedelta(days=interval)
                    if day <= on:
                        remaining = (due - on).days
                        target = due.isoformat()
                except (ValueError, OverflowError):
                    pass
        due_now = remaining is not None and remaining <= 0
        label = "시간" if unit == "hours" else "일"
        text = "주기 미설정" if not interval else "기준과 정비 이력 확인 필요"
        if remaining is not None:
            text = f"{target} · " + ("점검 시기 도래" if due_now else f"{remaining:.2f}{label} 남음")
        result.append({"part": key[0], "kind": key[1], "record": record["id"], "version": record["revision"],
                       "revision": rule.get("revision", 0), "every": interval, "unit": unit,
                       "basis": basis or "기준 미기록", "status": text, "due": due_now})
    return sorted(result, key=lambda r: (not r["due"], not r["every"]))


def configure(store, record, version, revision, every, unit):
    positive(record)
    positive(version)
    if type(revision) is not int or revision < 0 or unit not in ("days", "hours") or (
            type(every) is not int or not 0 <= every <= (3650 if unit == "days" else 100000)):
        raise ValueError("invalid interval")
    db = store._conn
    with store._lock, db:
        db.execute("BEGIN IMMEDIATE")
        current = next((r for r in rules(store) if r["record"] == record), None)
        if current is None or (version, revision) != (current["version"], current["revision"]):
            raise Changed("refresh maintenance")
        entry = store._one("SELECT * FROM maintenance WHERE id=?", (record,))
        if every and ((unit == "days" and not entry["performed_on"]) or
                      (unit == "hours" and entry["hours_at"] is None)):
            raise ValueError("missing service date or hours")
        db.execute("INSERT OR REPLACE INTO service_rules VALUES(?,?,?,?,?)",
                   (current["part"], current["kind"], every, unit, revision + 1))


def _token(printer, r):
    items = (printer, r["part"], r["kind"], r["record"], r["basis"], r["unit"], r["every"])
    return sha256(repr(items).encode()).hexdigest()


def notify(store, printer, service, stopping):
    """One generic ntfy alert per due threshold, even across restarts."""
    if not callable(getattr(service, "send_maintenance", None)) or not service.has_subscriptions():
        return
    for r in rules(store):
        if stopping.is_set() or not r["due"]:
            continue
        token = _token(printer, r)
        with store._lock:
            if not store._conn.execute("INSERT OR IGNORE INTO service_notices VALUES(?, 'claimed')",
                                       (token,)).rowcount:
                continue

        def current():
            return not stopping.is_set() and any(x["due"] and _token(printer, x) == token for x in rules(store))

        ok = service.send_maintenance(token, current=current)
        with store._lock:
            store._conn.execute("UPDATE service_notices SET outcome=? WHERE token=?",
                                ("accepted" if ok else "unconfirmed", token))
