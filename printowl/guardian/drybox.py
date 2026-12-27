"""Receive only registered BTHome v2 drybox advertisements. No printer actions."""
import asyncio
from datetime import datetime, timedelta, timezone
import re
import struct
import time

UUID = "0000fcd2-0000-1000-8000-00805f9b34fb"
KST = timezone(timedelta(hours=9))
SCHEMA = """
CREATE TABLE IF NOT EXISTS dryboxes(
    id INTEGER PRIMARY KEY, address TEXT NOT NULL UNIQUE, ceiling INTEGER NOT NULL,
    registered INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS drybox_samples(
    box INTEGER, received INTEGER, packet INTEGER, temp REAL, rh REAL, rssi INTEGER,
    PRIMARY KEY(box,received));
CREATE TABLE IF NOT EXISTS drybox_spools(spool INTEGER PRIMARY KEY, box INTEGER NOT NULL);
"""


def configure(store, data):
    address = data["address"]
    ceiling = data["ceiling"]
    if not isinstance(address, str) or not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", address):
        raise ValueError("invalid BLE address")
    if type(ceiling) is not int or not 1 <= ceiling <= 100 or type(data["revision"]) is not int:
        raise ValueError("invalid humidity threshold or revision")
    db = store._conn
    with store._lock, db:
        db.execute("BEGIN IMMEDIATE")
        if store._one("SELECT revision FROM supply_version")["revision"] != data["revision"]:
            raise ValueError("refresh first")
        address = address.upper()
        if not store._one("SELECT id FROM dryboxes WHERE address=?", (address,)):
            if store._one("SELECT count(*) AS n FROM dryboxes")["n"] >= 8:
                raise ValueError("sensor limit")
        db.execute("INSERT INTO dryboxes(address,ceiling,registered) VALUES(?,?,?) "
                   "ON CONFLICT(address) DO UPDATE SET ceiling=excluded.ceiling",
                   (address, ceiling, int(time.time())))
        db.execute("UPDATE supply_version SET revision=revision+1")


def record(store, address, payload, rssi, now=None):
    if not payload or len(payload) != 9 or payload[0:2] != b'\x40\x00' or payload[3::3] != b'\x02\x03':
        return False
    packet, temp, rh = struct.unpack_from("<BxhxH", payload, 2)
    if not -4000 <= temp <= 8000 or rh > 10000:
        return False
    stamp = int(time.time() if now is None else now)
    signal = rssi if type(rssi) is int and -127 <= rssi < 0 else None
    with store._lock:
        row = store._one("SELECT id FROM dryboxes WHERE address=?", (address.upper(),))
        if not row:
            return False
        box = row["id"]
        last = store._one("SELECT received FROM drybox_samples WHERE box=? ORDER BY received DESC LIMIT 1", (box,))
        if last and 0 <= stamp - last["received"] < 10:
            return False
        with store._conn as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO drybox_samples VALUES(?,?,?,?,?,?)",
                       (box, stamp, packet, temp / 100, rh / 100, signal))
            db.execute("DELETE FROM drybox_samples WHERE box=? AND received<?", (box, stamp - 90*86400))
        return True


def summary(store, now=None):
    now = int(time.time() if now is None else now)
    boxes = []
    for row in store._rows("SELECT * FROM dryboxes ORDER BY id"):
        history = store._rows("SELECT * FROM drybox_samples WHERE box=? ORDER BY received DESC LIMIT 24",
                              (row["id"],))[::-1]
        last = history[-1] if history else None
        age = now - (last["received"] if last else row["registered"])
        state = getattr(store, "ble_state", "수신기 대기")
        alerts = []
        if state != "수신 중":
            alerts.append(state)
        if age >= 4500:
            alerts.append("수신 지연")
        elif not last:
            alerts.append("첫 수신 대기")
        elif last["rh"] > row["ceiling"]:
            alerts.append("습도 초과")
        def display(stamp):
            return datetime.fromtimestamp(stamp, KST).strftime("%m/%d %H:%M")
        boxes.append(dict(id=row["id"], name="drybox-%02d" % row["id"], address=row["address"],
                          ceiling=row["ceiling"], status=" · ".join(alerts) or "정상",
                          received=display(last["received"]) if last else None,
                          expected=display(last["received"] + 3600) if last and age < 3600 else None,
                          history=history))
    return boxes


async def scan(store, stop):
    while not stop.is_set():
        try:
            with store._lock:
                registered = {r["address"] for r in store._rows("SELECT address FROM dryboxes")}
            if not registered:
                await asyncio.sleep(1)
                continue
            from bleak import BleakScanner

            def receive(device, ad):
                if device.address.upper() in registered:
                    record(store, device.address, ad.service_data.get(UUID), ad.rssi)

            async with BleakScanner(receive):
                store.ble_state = "수신 중"
                for i in range(900):
                    await asyncio.sleep(1)
                    if stop.is_set() or len(store._rows("SELECT id FROM dryboxes")) != len(registered):
                        break
        except Exception:
            store.ble_state = "Bluetooth 수신기 확인"
            for _ in range(15):
                if stop.is_set():
                    return
                await asyncio.sleep(1)


def run(store, stop):
    asyncio.run(scan(store, stop))
