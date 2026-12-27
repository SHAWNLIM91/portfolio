"""AT-41: synthetic BLE frames only."""
import struct
import unittest
from guardian import drybox, supplies
from guardian.store import Store

MAC = "AA:BB:CC:DD:EE:01"


def frame(packet=255, temp=2180, rh=4021):
    return struct.pack("<BBBBhBH", 64, 0, packet, 2, temp, 3, rh)


class DryboxTests(unittest.TestCase):
    def setUp(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.db.ble_state = "수신 중"
        self.register(MAC)

    def register(self, address, limit=40):
        supplies.save(self.db, dict(op="drybox", address=address, ceiling=limit,
                                    revision=supplies.summary(self.db, "materials")["revision"]))

    def test_only_registered_exact_valid_frames(self):
        self.assertFalse(drybox.record(self.db, MAC[:-1]+"2", frame(), -51))
        for payload in (None, b"", frame()[:-1], b"X"+frame()[1:], frame(rh=10001), frame(temp=9000)):
            self.assertFalse(drybox.record(self.db, MAC, payload, -54))
        for address in ("", "bogus", MAC+"!", 2):
            with self.assertRaises(ValueError):
                self.register(address)
        with self.assertRaises(ValueError):
            self.register(MAC, 101)

    def test_repetition_rollover_threshold_stale(self):
        self.assertTrue(drybox.record(self.db, MAC, frame(), 80, 10000))
        self.assertFalse(drybox.record(self.db, MAC, frame(), -55, 10004))
        box = drybox.summary(self.db, 10010)[0]
        self.assertEqual(box["status"], "습도 초과")
        self.assertIsNone(box["history"][0]["rssi"])
        self.assertEqual(box["history"][0]["rh"], 40.21)
        self.register(MAC.lower(), 45)
        self.assertTrue(drybox.record(self.db, MAC, frame(0, -105), -59, 13600))
        self.assertTrue(drybox.record(self.db, MAC, frame(0), -59, 17200))
        box = drybox.summary(self.db, 17201)[0]
        self.assertEqual(box["status"], "정상")
        self.assertEqual(box["history"][1]["temp"], -1.05)
        self.assertEqual(drybox.summary(self.db, 21700)[0]["status"], "수신 지연")

    def test_multiple_boxes_manual_history_independent(self):
        other = MAC[:-1]+"2"
        self.register(other)
        spool = self.db.add_spool(material="PLA")
        data = dict(op="slot", id=spool, channel="", storage="밀봉", opened="", dried="", rh=31,
                    revision=supplies.summary(self.db, "materials")["revision"])
        with self.assertRaises(ValueError):
            supplies.save(self.db, dict(data, box=99))
        supplies.save(self.db, dict(data, box=2))
        for i in range(26):
            drybox.record(self.db, other, frame(i), -62, 10000+i*3600)
        view = supplies.summary(self.db, "materials")
        self.assertEqual(view["spools"][0]["box"], 2)
        self.assertEqual(view["spools"][0]["rh"], 31)
        self.assertEqual(view["boxes"][0]["history"], [])
        self.assertEqual(len(view["boxes"][1]["history"]), 24)

    def test_worker_receives_ad_and_stops(self):
        import asyncio
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch

        stop = threading.Event()

        class Scanner:
            def __init__(self, callback):
                self.callback = callback

            async def __aenter__(self):
                self.callback(SimpleNamespace(address=MAC.lower()),
                              SimpleNamespace(service_data={drybox.UUID: frame()}, rssi=-57))
                stop.set()
                return self

            async def __aexit__(self, *args):
                pass

        with patch.dict("sys.modules", {"bleak": SimpleNamespace(BleakScanner=Scanner)}):
            asyncio.run(asyncio.wait_for(drybox.scan(self.db, stop), timeout=3))
        self.assertEqual(supplies.summary(self.db, "materials")["boxes"][0]["history"][0]["rssi"], -57)
