"""Small owner-only projections and validated changes used by all three clients."""
from guardian import inventory, service_due, drybox
from guardian.dashboard_observation import local_time


def summary(store, section):
    with store._lock:
        if section == "maintenance":
            return {"rules": service_due.rules(store), "spools": [], "runs": [], "revision": 0}
        if section != "materials":
            raise ValueError("unknown section")
        revision = store._one("SELECT revision FROM supply_version")["revision"]
        slots = {r["spool_id"]: r["channel"] for r in store._rows("SELECT * FROM spool_slots")}
        boxes = {r["spool"]: r["box"] for r in store._rows("SELECT * FROM drybox_spools")}
        spools = []
        for s in store._rows("SELECT * FROM spools ORDER BY id DESC LIMIT 200"):
            sample = store._one("SELECT rh,on_date FROM spool_humidity WHERE spool_id=? ORDER BY on_date DESC LIMIT 1",
                                (s["id"],))
            info = inventory.care(s, sample)
            name = s["product"] or s["material"] or "스풀"
            label = f'#{s["id"]} {name[:60]} {(s["color"] or "")[:30]}'.strip()
            spools.append({"id": s["id"], "box": boxes.get(s["id"], 0), "label": label, "channel": slots.get(s["id"], ""),
                           "remaining": s["remaining_g"], "storage": (s["storage"] or "")[:120],
                           "opened": s["opened_on"] or "", "dried": s["last_dried_on"] or "",
                           "age": info["age"], "dry_age": info["dry_age"], "verdict": info["verdict"],
                           "guide": (info["rule"] or {}).get("guide"), "url": (info["rule"] or {}).get("url"),
                           "rh": info["rh"], "sampled": info["sampled"]})
        runs = []
        for r in store._rows("SELECT * FROM material_runs ORDER BY id DESC LIMIT 24"):
            spool = store.get_spool(r["spool_id"])
            runs.append({"id": r["id"], "label": f'#{r["id"]} · {local_time(r["started"])} · {(r["name"] or "출력")[:72]}',
                         "state": r["state"], "spool": r["spool_id"], "channel": r["channel"] or "",
                         "revision": r["revision"], "assignment": r["assignment"], "grams": r["grams"],
                         "basis": r["basis"], "receipt": inventory.receipt(r, spool),
                         "editable": not r["applied"] and not r["multiple"]
                                     and r["state"] in inventory.OPEN | {"COMPLETED"}})
        return {"boxes": drybox.summary(store), "revision": revision, "spools": spools, "runs": runs, "rules": []}


def save(store, data):
    if not isinstance(data, dict):
        raise ValueError("expected object")
    op = data.get("op")
    if op == "slot" and set(data) <= {"op", "id", "revision", "channel", "storage", "opened", "dried", "rh", "remaining", "box"}:
        inventory.configure(store, data.get("id"), data.get("revision"), data.get("channel"), data.get("opened"),
                            data.get("dried"), data.get("storage"), data.get("rh"), data.get("remaining"), data.get("box"))
    elif op == "drybox" and set(data) == {"op", "address", "ceiling", "revision"}:
        drybox.configure(store, data)
    elif op == "usage" and set(data) <= {"op", "id", "revision", "spool", "grams", "basis"}:
        inventory.assign(store, data.get("id"), data.get("revision"), data.get("spool"),
                         data.get("grams"), data.get("basis"))
    elif op == "service" and set(data) == {"op", "record", "version", "revision", "every", "unit"}:
        service_due.configure(store, data["record"], data["version"], data["revision"], data["every"], data["unit"])
    else:
        raise ValueError("invalid supply operation")
    return {"saved": True}
