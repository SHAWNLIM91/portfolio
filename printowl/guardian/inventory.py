"""Per-printer material ledger. Only the validated LAN collector can close a run."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import re

from guardian.job_months import SEOUL
from print_guardian import timestamp


SCHEMA = """
CREATE TABLE IF NOT EXISTS material_runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, job_key TEXT NOT NULL, name TEXT,
    started TEXT NOT NULL, last_at TEXT NOT NULL, state TEXT NOT NULL,
    spool_id INTEGER, assignment TEXT, channel TEXT, material TEXT, color TEXT,
    multiple INTEGER DEFAULT 0, grams REAL, basis TEXT, balance REAL, applied TEXT,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS material_job ON material_runs(job_key,id);
CREATE TABLE IF NOT EXISTS spool_humidity(
    spool_id INTEGER NOT NULL, rh REAL NOT NULL, on_date TEXT NOT NULL,
    PRIMARY KEY(spool_id,on_date)
);
CREATE TABLE IF NOT EXISTS spool_slots(
    channel TEXT PRIMARY KEY, spool_id INTEGER NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS supply_version(
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL
);
INSERT OR IGNORE INTO supply_version VALUES (1,1);
"""

OPEN = {"PRINTING", "PAUSED"}


class Changed(ValueError):
    """An explicit re-read is necessary before changing this selection."""


def today():
    return datetime.now(SEOUL).date()


def positive(value):
    if type(value) is not int or not 1 <= value <= 2**53 - 1:
        raise ValueError("invalid id")
    return value


def weight(value, *, zero=False):
    if isinstance(value, bool) or not isinstance(value, (float, int, str)) or len(str(value)) > 18:
        raise ValueError("invalid mass")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid mass") from None
    if not amount.is_finite() or not 0 <= amount <= 100000 or (not zero and not amount):
        raise ValueError("invalid mass")
    if amount.as_tuple().exponent < -3:
        raise ValueError("use up to three decimal places")
    return float(amount)


def _debit(db, row, at):
    """Called within BEGIN IMMEDIATE. Debit and receipt are committed together."""
    if row["state"] != "COMPLETED" or row["applied"] or not row["grams"] or not row["spool_id"] or row["multiple"]:
        return
    spool = db.execute("SELECT remaining_g FROM spools WHERE id=?", (row["spool_id"],)).fetchone()
    if not spool or spool[0] is None or spool[0] < row["grams"]:
        return
    left = float(Decimal(str(spool[0])) - Decimal(str(row["grams"])))
    changed = db.execute("UPDATE material_runs SET applied=?, balance=?, revision=revision+1 "
                         "WHERE id=? AND applied IS NULL", (at, left, row["id"]))
    if changed.rowcount == 1:
        db.execute("UPDATE spools SET remaining_g=?, remaining_source=?, updated_at=? WHERE id=?",
                   (left, "사용량 차감 · " + row["basis"], at, row["spool_id"]))
        db.execute("UPDATE supply_version SET revision=revision+1")


def _publish_link(db, run):
    db.execute("UPDATE jobs SET spool_id=? WHERE job_key=? AND source='live-lan'",
               (run["spool_id"] if not run["multiple"] else None, run["job_key"]))


def observe(store, job, stamp, name, feed, *, explicit_finish=False, feed_only=False, new_session=False):
    """A terminal report by itself cannot charge a historical or restarted print."""
    if not job.get("id") or timestamp(stamp) is None:
        return
    key = "live-lan:" + job["id"]
    state = job.get("state")
    if state not in OPEN | {"COMPLETED", "FAILED", "IDLE", "CANCELED"}:
        return
    if state == "COMPLETED" and not explicit_finish:
        return
    db = store._conn
    with store._lock, db:
        db.execute("BEGIN IMMEDIATE")
        last = store._one("SELECT * FROM material_runs ORDER BY id DESC LIMIT 1")
        if last and timestamp(stamp) <= timestamp(last["last_at"]):
            return
        current = last and last["job_key"] == key and last["state"] in OPEN
        if feed_only and not current:
            return
        # A terminal report after a connection gap cannot prove the feed stayed the same.
        if new_session and last and last["state"] in OPEN:
            db.execute("UPDATE material_runs SET state='INTERRUPTED',revision=revision+1 WHERE id=?", (last["id"],))
            current = False
            last = None
        if not current:
            if state != "PRINTING":
                return
            if last and last["state"] in OPEN:
                db.execute("UPDATE material_runs SET state='INTERRUPTED', revision=revision+1 WHERE id=?", (last["id"],))
            db.execute("INSERT INTO material_runs (job_key, name, started, last_at, state) VALUES(?,?,?,?,?)",
                       (key, name, stamp, stamp, state))
            last = store._one("SELECT * FROM material_runs ORDER BY id DESC LIMIT 1")
        row = dict(last)
        row["state"] = state
        row["name"] = row["name"] or name
        if feed and (timestamp(feed.get("received_at")) or timestamp(row["started"])) >= timestamp(row["started"]):
            _observe_feed(store, row, feed)
        if row != last or not current:
            db.execute("UPDATE material_runs SET state=?,last_at=?,name=?,channel=?,material=?,color=?,"
                       "multiple=?,spool_id=?,assignment=?,revision=revision+1 WHERE id=?",
                       (state, stamp, row["name"], row["channel"], row["material"], row["color"],
                        row["multiple"], row["spool_id"], row["assignment"], row["id"]))
            _publish_link(db, row)
            _debit(db, row, stamp)


def assign(store, run_id, revision, spool_id, grams=None, basis=None):
    """Link a real print, or enter an estimate while printing / weighed usage afterwards."""
    positive(run_id)
    positive(revision)
    positive(spool_id)
    if grams is not None:
        grams = weight(grams)
        if basis not in ("슬라이서 예상", "저울 실측"):
            raise ValueError("invalid source")
    elif basis is not None:
        raise ValueError("missing mass")
    db = store._conn
    with store._lock, db:
        db.execute("BEGIN IMMEDIATE")
        row = store._one("SELECT * FROM material_runs WHERE id=?", (run_id,))
        if not row or not store.get_spool(spool_id):
            raise ValueError("unknown record")
        if row["revision"] != revision or row["applied"] or row["multiple"] or row["state"] not in OPEN | {"COMPLETED"}:
            raise Changed("refresh print")
        if basis == "저울 실측" and row["state"] != "COMPLETED":
            raise ValueError("weigh after printing")
        db.execute("UPDATE material_runs SET spool_id=?, assignment='직접 선택', grams=?, basis=?, "
                   "revision=revision+1 WHERE id=?", (spool_id, grams, basis, run_id))
        row = store._one("SELECT * FROM material_runs WHERE id=?", (run_id,))
        if not store._one("SELECT 1 FROM material_runs WHERE job_key=? AND id>?", (row["job_key"], run_id)):
            _publish_link(db, row)
        _debit(db, row, datetime.now(timezone.utc).isoformat())


def receipt(row, spool):
    if row["applied"]:
        return f'{row["basis"]} · {row["grams"]:g} g 차감 · 잔량 {row["balance"]:g} g'
    if row["state"] not in OPEN | {"COMPLETED"}:
        return "완료 미확인 · 차감 안 함"
    if row["multiple"]:
        return "공급 변경 · 스풀별 사용량 확인 필요"
    if not spool:
        return "스풀 선택 필요"
    if not row["grams"]:
        return "사용량 입력 필요"
    if spool["remaining_g"] is None or spool["remaining_g"] < row["grams"]:
        return "잔량 부족 또는 미입력 · 차감 보류"
    return f'{row["basis"]} · {row["grams"]:g} g 완료 시 차감 예정'


def days_since(value, on):
    try:
        days = (on - date.fromisoformat(value)).days
        return days if days >= 0 else None
    except (ValueError, TypeError):
        return None


def care(spool, storage=None, *, on=None):
    on = on or today()
    elapsed = days_since(spool.get("opened_on"), on)
    dried = days_since(spool.get("last_dried_on"), on)
    rule = product_rule(spool)
    recorded = storage or {}
    humidity = recorded.get("rh") if recorded.get("on_date") == on.isoformat() else None
    if not rule:
        result = "확인 필요 · 제조사와 정확한 제품명 확인"
    elif elapsed is None or (spool.get("last_dried_on") and (dried is None or dried > elapsed)):
        result = "확인 필요 · 개봉일과 건조일 확인"
    elif rule["required"] and dried is None:
        result = "출력 전 건조 필요 · 건조 이력 없음"
    elif humidity is not None and humidity >= rule["rh"]:
        result = "보관 습도 기준 초과 · 건조 여부 재확인"
    elif not spool.get("storage") or humidity is None:
        result = "확인 필요 · 보관 방식과 오늘의 보관함 습도 확인"
    elif rule["required"]:
        result = "건조 이력 있음 · 건조 후 노출 여부 확인"
    else:
        result = "건조 선택 사항 · 사용 전 습기 징후 확인"
    return {"age": elapsed, "dry_age": dried, "verdict": result, "rule": rule,
            "rh": recorded.get("rh"), "sampled": recorded.get("on_date")}


CHANNELS = {"external": "외부 스풀", **{f"{a}.{b}": f"AMS {a} · 슬롯 {b}"
                                     for a in range(1, 5) for b in range(1, 5)}}


def _canonical(value):
    return re.sub(r"[\s_-]", "", (value or "").casefold())


def _matches(spool, material, color, *, exact):
    observed = _canonical(material)
    listed = _canonical(spool.get("material"))
    rgb = (spool.get("color") or "").strip().lstrip("#").upper()
    if exact and not (observed and listed and color and re.fullmatch("[A-F0-9]{6}", rgb)):
        return False
    return (not observed or not listed or observed == listed) and (
        not color or not re.fullmatch("[A-F0-9]{6}", rgb) or color == rgb)


def _observe_feed(store, row, feed):
    channel = feed.get("source")
    if channel == "ams":
        channel = f'{feed.get("ams_unit")}.{feed.get("ams_slot")}'
    if channel not in CHANNELS:
        return
    material, color = feed.get("material"), feed.get("color_hex")
    if any(row[k] and v and row[k] != v for k, v in (
            ("channel", channel), ("material", material), ("color", color))):
        row.update(multiple=1, spool_id=None, assignment=None)
    if row["multiple"]:
        return
    row.update(channel=channel, material=material or row["material"], color=color or row["color"])
    if row["spool_id"]:
        if row["assignment"] != "직접 선택" and not _matches(
                store.get_spool(row["spool_id"]), row["material"], row["color"], exact=False):
            row.update(spool_id=None, assignment=None)
        return
    bound = store._one("SELECT s.* FROM spools s JOIN spool_slots b ON s.id=b.spool_id WHERE b.channel=?", (channel,))
    if bound:
        if _matches(bound, row["material"], row["color"], exact=False):
            row.update(spool_id=bound["id"], assignment="공급 위치")
        return
    choices = [s for s in store._rows("SELECT * FROM spools WHERE id NOT IN (SELECT spool_id FROM spool_slots)")
               if _matches(s, row["material"], row["color"], exact=True)]
    if len(choices) == 1:
        row.update(spool_id=choices[0]["id"], assignment="재질·색상 일치")


# Specific TDS values for a forced-air drying oven. Never use heatbed temperatures here.
GUIDE = "https://cdn1.bambulab.com/filament/filament-guide/wksdyyzd8n9/filament-guide-en.pdf"
PRODUCTS = {
    "plabasic": ("PLA", 50, False, "https://store.bblcdn.eu/s8/default/073e722a4aa44f7cbfdc419d597475cc/Bambu_PLA_Basic_Technical_Data_Sheet.pdf"),
    "petghf": ("PETG", 65, True, "https://store.bblcdn.com/s6/default/20423d7f839c4a66b9712508549c68b4/Bambu_PETG_HF_TDS.pdf"),
    "asa": ("ASA", 80, False, "https://store.bblcdn.com/ad7b08230c164e72856cffbe06bb7dc9.pdf"),
}


def product_rule(spool):
    if _canonical(spool.get("maker")) not in ("bambulab", "bambu", "뱀부랩", "밤부랩"):
        return None
    product = re.sub("^(bambulab|bambu|뱀부랩|밤부랩)", "", _canonical(spool.get("product")))
    material = _canonical(spool.get("material"))
    if product not in PRODUCTS or material not in (product, PRODUCTS[product][0].lower()):
        return None
    _, temp, required, url = PRODUCTS[product]
    return {"rh": 20, "required": required, "url": url,
            "guide": f"밀봉·건조제 · 20% RH 미만 · 열풍 건조기 {temp} °C 8시간 · 건조 {'필수' if required else '선택'}"}


def configure(store, spool_id, revision, channel, opened, dried, storage, humidity, remaining, box=None):
    positive(spool_id)
    positive(revision)
    if not isinstance(channel, str) or channel and channel not in CHANNELS:
        raise ValueError("unknown channel")
    if not isinstance(storage, str) or len(storage) > 120 or (storage and not storage.isprintable()):
        raise ValueError("invalid storage")
    on = today()
    for value in (opened, dried):
        if not isinstance(value, str) or value and (len(value) != 10 or days_since(value, on) is None):
            raise ValueError("invalid date")
    if opened and dried and opened > dried:
        raise ValueError("invalid drying date")
    if humidity is not None:
        humidity = weight(humidity, zero=True)
        if humidity > 100:
            raise ValueError("invalid humidity")
    if remaining is not None:
        remaining = weight(remaining, zero=True)
    db = store._conn
    with store._lock, db:
        db.execute("BEGIN IMMEDIATE")
        if not store.get_spool(spool_id):
            raise ValueError("missing spool")
        if store._one("SELECT revision FROM supply_version")["revision"] != revision:
            raise Changed("refresh spools")
        existing = store._one("SELECT channel FROM spool_slots WHERE spool_id=?", (spool_id,))
        previous = existing["channel"] if existing else ""
        if previous != channel and store._one(
                "SELECT 1 FROM material_runs WHERE state IN ('PRINTING','PAUSED') AND "
                "(spool_id=? OR (channel IN (?,?) AND spool_id IS NOT NULL))", (spool_id, channel, previous)):
            raise Changed("active spool, edit the print instead")
        if channel and store._one("SELECT 1 FROM spool_slots WHERE channel=? AND spool_id<>?", (channel, spool_id)):
            raise Changed("slot occupied")
        db.execute("DELETE FROM spool_slots WHERE spool_id=?", (spool_id,))
        if channel:
            db.execute("INSERT INTO spool_slots VALUES (?,?)", (channel, spool_id))
        if box is not None:
            if type(box) is not int or (box and not store._one("SELECT id FROM dryboxes WHERE id=?", (box,))):
                raise ValueError("unknown drybox")
            db.execute("DELETE FROM drybox_spools WHERE spool=?", (spool_id,))
            if box:
                db.execute("INSERT INTO drybox_spools VALUES (?,?)", (spool_id, box))
        if humidity is not None:
            db.execute("INSERT OR REPLACE INTO spool_humidity VALUES (?,?,?)", (spool_id, humidity, on.isoformat()))
        db.execute("UPDATE spools SET opened_on=?,last_dried_on=?,storage=?,updated_at=? WHERE id=?",
                   (opened or None, dried or None, storage.strip() or None, datetime.now(timezone.utc).isoformat(), spool_id))
        if remaining is not None:
            db.execute("UPDATE spools SET remaining_g=?,remaining_source='사용자 보정' WHERE id=?", (remaining, spool_id))
        db.execute("UPDATE supply_version SET revision=revision+1")
