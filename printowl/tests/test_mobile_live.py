"""Mobile projection of LiveLink/CameraLink state (offline: no network, no printer, no control).

Reuses the AT-22 split (session vs. new report vs. freshness) and the AT-02 camera rule
(only a current, distinct frame is shown) on the mobile side. Inputs here are scripted
payloads and in-memory frames; nothing in this file is real-device evidence.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import unittest

from guardian import harness
from guardian.live_link import LiveLink, not_configured_snapshot
from guardian.mobile_live import mobile_snapshot
from guardian.p1s_camera import CameraFrame, CameraLink
from guardian.p1s_lan import LanConfig, Secret
from guardian.server import App
from guardian.store import Store


SENTINEL_CODE = "sentinel-access-code-42"
SERIAL = "01P00A123456789"
HOST = "192.168.0.50"
AT = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
KEYS = {"source", "scenario", "job_name", "job_state", "status_fresh", "status_received_at", "connection_state",
        "progress_pct", "layer", "total_layers", "remaining_min", "nozzle_c", "nozzle_target_c", "bed_c",
        "bed_target_c", "camera", "filament", "print_settings"}
CAMERA_KEYS = {"fresh", "state", "status_label", "received_at", "frame_id"}


def config():
    return LanConfig(host=HOST, serial=SERIAL, ca_file="/nonexistent/printer.cer")


def payload(**fields):
    return json.dumps({"print": fields}).encode("utf-8")


class Clock:
    def __init__(self, value=0.0):
        self.value = value

    def __call__(self):
        return self.value


def make_link(store, now=None):
    return LiveLink(config(), Secret(SENTINEL_CODE), store, connector=lambda cfg: None,
                    now=now or (lambda: AT), monotonic=Clock(), eval_interval=0)


def lan_state(link, store, at):
    """Same composition as ``App._lan_state`` with a fixed evaluation clock."""
    base = {"scenario": "lan", "title": "LAN", "source": "live-lan", "mode": "live", "auto_pause": False,
            "link": link.snapshot(at)}
    document = link.document()
    if not document["observations"]:
        return dict(base, empty=True)
    result = harness.run(document, store, mode="live", at=at, max_age=link.max_age, auto_pause=False,
                         rules=link.rules)
    result.update(base)
    result["empty"] = False
    return result


def jpeg(tag):
    return b"\xff\xd8" + tag + b"\xff\xd9"


def make_camera(mono):
    return CameraLink(config(), Secret(SENTINEL_CODE), connector=None, now=lambda: AT, monotonic=mono)


def keep(camera, tag, received_at=AT):
    data = jpeg(tag)
    camera._keep_frame(CameraFrame(data, hashlib.sha256(data).hexdigest(), received_at.isoformat(), 1280, 720))
    return hashlib.sha256(data).hexdigest()


class LanStatusTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.link = make_link(self.store)

    def snap(self, at, camera=None):
        return mobile_snapshot(lan_state(self.link, self.store, at), camera)

    def test_sparse_reports_keep_last_values_of_the_same_job(self):
        self.link.handle_payload(payload(task_id="77", subtask_name="bracket.3mf", gcode_state="RUNNING",
                                         mc_percent=7, layer_num=20, total_layer_num=300, mc_remaining_time=95,
                                         nozzle_temper=219.5, nozzle_target_temper=220, bed_temper=60,
                                         bed_target_temper=60), AT)
        self.link.handle_payload(payload(mc_percent=8), AT + timedelta(seconds=5))
        snap = self.snap(AT + timedelta(seconds=6))
        self.assertEqual(set(snap), KEYS)
        self.assertEqual(snap["source"], "live-lan")
        self.assertEqual(snap["scenario"], "lan")
        self.assertTrue(snap["status_fresh"])
        self.assertEqual(snap["connection_state"], "receiving")
        self.assertEqual(snap["status_received_at"], (AT + timedelta(seconds=5)).isoformat())
        self.assertEqual(snap["job_state"], "PRINTING")
        self.assertEqual(snap["job_name"], "bracket.3mf")
        self.assertEqual((snap["progress_pct"], snap["layer"], snap["total_layers"]), (8, 20, 300))
        self.assertEqual(snap["remaining_min"], 95)
        self.assertEqual((snap["nozzle_c"], snap["nozzle_target_c"], snap["bed_c"], snap["bed_target_c"]),
                         (219.5, 220, 60, 60))

    def test_current_ams_slot_and_settings_are_separate_from_tray_profile(self):
        ams = {"tray_now": "5", "ams": [{"id": "1", "tray": [
            {"id": "1", "tray_type": "PETG", "tray_info_idx": "GFG01", "tray_color": "3DA1FFFF",
             "nozzle_temp_min": "220", "tag_uid": "keep-private", "tray_uuid": "keep-private"},
        ]}]}
        self.link.handle_payload(payload(task_id="77", gcode_state="RUNNING", ams=ams,
                                         nozzle_target_temper=250, bed_target_temper=75, spd_lvl=2, spd_mag=100), AT)
        self.link.handle_payload(payload(mc_percent=13, ams={"ams": [{"id": 1, "tray": [{"id": 1, "remain": 42}]}]}),
                                 AT + timedelta(seconds=4))
        snap = self.snap(AT + timedelta(seconds=5))
        self.assertEqual(snap["filament"], {"source": "ams", "ams_unit": 2, "ams_slot": 2, "material": "PETG",
                                            "color_hex": "3DA1FF", "profile_id": "GFG01", "received_at": AT.isoformat()})
        self.assertEqual(snap["print_settings"], {"source": "p1s-report", "nozzle_target_c": 250, "bed_target_c": 75,
                                                  "speed_mode": 2, "speed_pct": 100})
        self.link.handle_payload(payload(mc_percent=14, ams={"ams": [{"id": 1, "tray": [
            {"id": 1, "tray_type": "PLA", "tray_info_idx": "GFA00"},
        ]}]}), AT + timedelta(seconds=6))
        changed = self.snap(AT + timedelta(seconds=7))["filament"]
        self.assertEqual((changed["material"], changed["profile_id"], changed["color_hex"]), ("PLA", "GFA00", None))

    def test_supply_change_waits_for_fresh_job_and_switches_to_external_spool(self):
        self.link.handle_payload(payload(task_id="77", gcode_state="RUNNING", ams={"tray_now": 0}), AT)
        self.assertFalse(self.link.handle_payload(payload(
            ams={"tray_now": "254"}, vt_tray={"id": "254", "tray_type": "PLA", "tray_color": "000000FF"},
            spd_lvl="3", spd_mag="124"), AT + timedelta(seconds=1)))
        waiting = self.snap(AT + timedelta(seconds=2))
        self.assertEqual(waiting["status_received_at"], AT.isoformat())
        self.assertIsNone(waiting["filament"])
        self.link.handle_payload(payload(mc_percent=25), AT + timedelta(seconds=3))
        self.assertFalse(self.link.handle_payload(payload(command="ams_filament_setting",
            ams={"tray_now": 0}, spd_mag="200"), AT + timedelta(seconds=4)))
        snap = self.snap(AT + timedelta(seconds=4))
        self.assertEqual(snap["filament"], {"source": "external", "ams_unit": None, "ams_slot": None, "material": "PLA",
                                            "color_hex": "000000", "profile_id": None,
                                            "received_at": (AT + timedelta(seconds=1)).isoformat()})
        self.assertEqual(snap["print_settings"]["speed_pct"], 124)
        self.assertIsNone(snap["print_settings"]["bed_target_c"])

    def test_unknown_slot_and_removal_do_not_reuse_tray_metadata(self):
        self.link.handle_payload(payload(task_id="77", gcode_state="RUNNING", ams={
            "tray_now": 0, "tray_exist_bits": "1", "ams": [{"id": "0", "tray": [
                {"id": "0", "tray_type": "PLA", "tray_color": "FFFFFFFF"},
            ]}]}), AT)
        self.link.handle_payload(payload(mc_percent=30, ams={"tray_exist_bits": "0"}), AT + timedelta(seconds=2))
        self.assertIsNone(self.snap(AT + timedelta(seconds=3))["filament"]["material"])
        self.link.handle_payload(payload(mc_percent=31, ams={"tray_now": "255"}), AT + timedelta(seconds=4))
        self.assertEqual(self.snap(AT + timedelta(seconds=5))["filament"]["source"], "none")
        self.link.handle_payload(payload(mc_percent=32, ams={"tray_now": "128"}), AT + timedelta(seconds=6))
        self.assertIsNone(self.snap(AT + timedelta(seconds=7))["filament"])

    def test_new_run_with_reused_id_and_interruption_hide_previous_print_settings(self):
        self.link.handle_payload(payload(task_id="77", gcode_state="RUNNING", ams={"tray_now": 1},
                                         spd_lvl=1, spd_mag=50, nozzle_target_temper=230), AT)
        stale = self.snap(AT + timedelta(seconds=61))
        self.assertIsNone(stale["filament"])
        self.assertIsNone(stale["print_settings"])
        self.link.handle_payload(payload(task_id="77", gcode_state="FINISH"), AT + timedelta(seconds=62))
        self.link.handle_payload(payload(task_id="77", gcode_state="RUNNING", bed_target_temper=45),
                                 AT + timedelta(seconds=64))
        new = self.snap(AT + timedelta(seconds=65))
        self.assertIsNone(new["filament"])
        self.assertEqual(new["print_settings"], {"source": "p1s-report", "bed_target_c": 45, "speed_mode": None,
                                                 "speed_pct": None, "nozzle_target_c": None})

    def test_zero_is_kept_and_missing_is_none(self):
        self.link.handle_payload(payload(task_id="5", gcode_state="RUNNING", mc_percent=0, layer_num=0,
                                         mc_remaining_time=0, bed_temper=0), AT)
        snap = self.snap(AT + timedelta(seconds=1))
        self.assertEqual(snap["progress_pct"], 0)
        self.assertEqual(snap["layer"], 0)
        self.assertEqual(snap["remaining_min"], 0)
        self.assertEqual(snap["bed_c"], 0)
        self.assertIsNone(snap["total_layers"])
        self.assertIsNone(snap["nozzle_c"])
        self.assertIsNone(snap["nozzle_target_c"])
        self.assertIsNone(snap["job_name"])  # no file name reported: not invented

    def test_job_change_drops_previous_file_name_and_remaining_time(self):
        self.link.handle_payload(payload(task_id="1", subtask_name="old.3mf", gcode_state="RUNNING",
                                         mc_percent=90, mc_remaining_time=12), AT)
        self.link.handle_payload(payload(task_id="2", gcode_state="RUNNING", mc_percent=0),
                                 AT + timedelta(seconds=10))
        snap = self.snap(AT + timedelta(seconds=11))
        self.assertTrue(snap["status_fresh"])
        self.assertEqual(snap["progress_pct"], 0)
        self.assertIsNone(snap["job_name"])        # old.3mf belongs to task 1
        self.assertIsNone(snap["remaining_min"])   # 12 min belonged to task 1

        self.link.handle_payload(payload(subtask_name="new.3mf", mc_remaining_time=240), AT + timedelta(seconds=12))
        snap = self.snap(AT + timedelta(seconds=13))
        self.assertEqual(snap["job_name"], "new.3mf")
        self.assertEqual(snap["remaining_min"], 240)

    def test_local_run_without_device_ids_uses_only_its_own_file_name(self):
        self.link.handle_payload(payload(subtask_name="a.3mf", gcode_state="RUNNING", mc_percent=50), AT)
        self.link.handle_payload(payload(gcode_state="FINISH"), AT + timedelta(seconds=5))
        self.link.handle_payload(payload(subtask_name="b.3mf", gcode_state="RUNNING", mc_percent=1,
                                         mc_remaining_time=30), AT + timedelta(seconds=10))
        snap = self.snap(AT + timedelta(seconds=11))
        self.assertEqual(snap["job_name"], "b.3mf")
        self.assertEqual(snap["progress_pct"], 1)
        self.assertEqual(snap["remaining_min"], 30)

    def test_stale_report_keeps_last_observation_but_not_remaining_time(self):
        self.link.handle_payload(payload(task_id="9", subtask_name="x.3mf", gcode_state="RUNNING", mc_percent=40,
                                         layer_num=100, nozzle_temper=220, mc_remaining_time=60), AT)
        snap = self.snap(AT + timedelta(seconds=61))
        self.assertFalse(snap["status_fresh"])
        self.assertEqual(snap["job_state"], "unknown")
        self.assertEqual((snap["progress_pct"], snap["layer"], snap["nozzle_c"]), (40, 100, 220))
        self.assertEqual(snap["job_name"], "x.3mf")
        self.assertIsNone(snap["remaining_min"])
        self.assertEqual(snap["status_received_at"], AT.isoformat())

    def test_reconnect_waits_for_a_new_report(self):
        self.link.handle_payload(payload(task_id="3", gcode_state="RUNNING", mc_percent=20, mc_remaining_time=50), AT)
        # Session dropped: the link marks the interruption and waits to retry.
        self.link._mark_interrupted("disconnected")
        with self.link._lock:
            self.link._set_state("retry_wait")
        snap = self.snap(AT + timedelta(seconds=2))
        self.assertFalse(snap["status_fresh"])
        self.assertEqual(snap["connection_state"], "retry_wait")
        self.assertEqual(snap["progress_pct"], 20)
        self.assertIsNone(snap["remaining_min"])

        # New session subscribed but no report yet: still not fresh, earlier values are not relabelled.
        with self.link._lock:
            self.link.report_state.reset()
            self.link._set_state("awaiting_report")
        snap = self.snap(AT + timedelta(seconds=4))
        self.assertFalse(snap["status_fresh"])
        self.assertEqual(snap["connection_state"], "awaiting_report")
        self.assertEqual(snap["job_state"], "unknown")
        self.assertIsNone(snap["remaining_min"])

        self.link.handle_payload(payload(task_id="3", gcode_state="RUNNING", mc_percent=21, mc_remaining_time=48),
                                 AT + timedelta(seconds=6))
        snap = self.snap(AT + timedelta(seconds=7))
        self.assertTrue(snap["status_fresh"])
        self.assertEqual(snap["progress_pct"], 21)
        self.assertEqual(snap["remaining_min"], 48)

    def test_link_not_receiving_overrides_a_fresh_evaluation(self):
        self.link.handle_payload(payload(task_id="4", gcode_state="RUNNING", mc_percent=10, mc_remaining_time=5), AT)
        state = lan_state(self.link, self.store, AT + timedelta(seconds=1))
        state["link"] = dict(state["link"], state="connecting", freshness="stale")
        snap = mobile_snapshot(state)
        self.assertFalse(snap["status_fresh"])
        self.assertEqual(snap["job_state"], "unknown")
        self.assertIsNone(snap["remaining_min"])

    def test_link_snapshot_newer_than_the_evaluation_hides_job_fields(self):
        self.link.handle_payload(payload(task_id="6", subtask_name="a.3mf", gcode_state="RUNNING", mc_percent=10,
                                         mc_remaining_time=50), AT)
        state = lan_state(self.link, self.store, AT + timedelta(seconds=1))
        # A newer report lands after the harness ran but before the link snapshot was read.
        self.link.handle_payload(payload(mc_percent=11, mc_remaining_time=49), AT + timedelta(seconds=2))
        state["link"] = self.link.snapshot(AT + timedelta(seconds=2))
        snap = mobile_snapshot(state)
        self.assertEqual(snap["progress_pct"], 10)          # the evaluated report
        self.assertIsNone(snap["job_name"])
        self.assertIsNone(snap["remaining_min"])            # 49 belongs to a later report

        state["link"] = dict(state["link"], last_report_at=None)
        self.assertIsNone(mobile_snapshot(state)["job_name"])

    def test_field_received_after_the_evaluated_report_is_rejected(self):
        self.link.handle_payload(payload(task_id="6", subtask_name="a.3mf", gcode_state="RUNNING",
                                         mc_remaining_time=50), AT)
        state = lan_state(self.link, self.store, AT + timedelta(seconds=1))
        later = (AT + timedelta(seconds=3)).isoformat()
        values = dict(state["link"]["values"], file={"value": "a.3mf", "updated_at": later},
                      remaining_min={"value": 47, "updated_at": later})
        state["link"] = dict(state["link"], values=values)
        snap = mobile_snapshot(state)
        self.assertIsNone(snap["job_name"])
        self.assertIsNone(snap["remaining_min"])

    def test_remaining_time_only_for_a_printing_or_paused_job(self):
        self.link.handle_payload(payload(task_id="8", subtask_name="c.3mf", gcode_state="RUNNING", mc_percent=99,
                                         mc_remaining_time=1), AT)
        self.link.handle_payload(payload(gcode_state="FINISH", mc_percent=100), AT + timedelta(seconds=5))
        snap = self.snap(AT + timedelta(seconds=6))
        self.assertTrue(snap["status_fresh"])
        self.assertEqual(snap["job_state"], "COMPLETED")
        self.assertEqual(snap["job_name"], "c.3mf")
        self.assertIsNone(snap["remaining_min"])            # earlier field of a finished job

        for offset, raw, expected in ((7, "IDLE", "IDLE"), (9, "FAILED", "FAILED")):
            self.link.handle_payload(payload(gcode_state=raw), AT + timedelta(seconds=offset))
            snap = self.snap(AT + timedelta(seconds=offset + 1))
            self.assertEqual(snap["job_state"], expected)
            self.assertIsNone(snap["remaining_min"])

    def test_paused_job_keeps_valid_zero_minutes(self):
        self.link.handle_payload(payload(task_id="9", gcode_state="PAUSE", mc_percent=100, mc_remaining_time=0), AT)
        snap = self.snap(AT + timedelta(seconds=1))
        self.assertEqual(snap["job_state"], "PAUSED")
        self.assertEqual(snap["remaining_min"], 0)

    def test_no_identifier_or_secret_leaves_the_projection(self):
        self.link.handle_payload(payload(task_id="77", subtask_name="part.3mf", gcode_state="RUNNING",
                                         mc_percent=3, wifi_signal="-50dBm"), AT)
        mono = Clock(1.0)
        camera = make_camera(mono)
        keep(camera, b"frame-a")
        snap = self.snap(AT + timedelta(seconds=1), camera)
        text = json.dumps(snap)  # JSON compatible, no bytes
        for secret in (SENTINEL_CODE, SERIAL, SERIAL[-4:], HOST, "device/", "report", "bblp", "7000", "jpeg",
                       "wifi", "-50", "task:77"):
            self.assertNotIn(secret, text)
        self.assertEqual(set(snap["camera"]), CAMERA_KEYS)


class EmptyAndMalformedStateTests(unittest.TestCase):
    def test_lan_without_link_or_reports(self):
        snap = mobile_snapshot({"scenario": "lan", "source": "live-lan", "empty": True,
                                "link": not_configured_snapshot()})
        self.assertEqual(snap["connection_state"], "not_configured")
        self.assertFalse(snap["status_fresh"])
        self.assertEqual(snap["job_state"], "unknown")
        for key in ("job_name", "status_received_at", "progress_pct", "layer", "remaining_min", "nozzle_c"):
            self.assertIsNone(snap[key])
        self.assertEqual(snap["camera"]["state"], "not_configured")
        self.assertFalse(snap["camera"]["fresh"])

    def test_unknown_numbers_and_text_become_none(self):
        state = {"scenario": "live", "source": "live", "empty": False, "job_id": "j",
                 "status": {"freshness": "fresh", "local_access": "weird", "current_job_state": "EXPLODING",
                            "last_received_at": "yesterday",
                            "last_observed_job": {"progress_pct": True, "layer": "12", "total_layers": float("nan"),
                                                  "nozzle_c": None, "bed_c": 0.0}}}
        snap = mobile_snapshot(state)
        self.assertEqual(snap["connection_state"], "unknown")
        self.assertEqual(snap["job_state"], "unknown")
        self.assertIsNone(snap["status_received_at"])
        self.assertIsNone(snap["progress_pct"])
        self.assertIsNone(snap["layer"])
        self.assertIsNone(snap["total_layers"])
        self.assertIsNone(snap["nozzle_c"])
        self.assertEqual(snap["bed_c"], 0.0)
        self.assertEqual(snap["source"], "live")
        odd = mobile_snapshot({"source": "cloud", "scenario": "../x"})
        self.assertIsNone(odd["source"])
        self.assertIsNone(odd["scenario"])
        self.assertIsNone(mobile_snapshot(None)["scenario"])


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.mono = Clock(1.0)
        self.camera = make_camera(self.mono)
        self.state = {"scenario": "lan", "source": "live-lan", "empty": True, "link": not_configured_snapshot()}

    def test_fresh_frame_reference_is_a_sha256(self):
        frame_id = keep(self.camera, b"one")
        camera = mobile_snapshot(self.state, self.camera)["camera"]
        self.assertEqual(camera, {"fresh": True, "state": "receiving", "status_label": camera["status_label"],
                                  "received_at": AT.isoformat(), "frame_id": frame_id})

    def test_previous_frame_is_not_presented_as_current(self):
        keep(self.camera, b"one")
        self.mono.value += 13  # older than max_age
        camera = mobile_snapshot(self.state, self.camera)["camera"]
        self.assertFalse(camera["fresh"])
        self.assertEqual(camera["state"], "stale")
        self.assertIsNone(camera["frame_id"])
        self.assertEqual(camera["received_at"], AT.isoformat())  # when it was last seen, not "now"

    def test_reconnecting_camera_has_no_frame_reference(self):
        keep(self.camera, b"one")
        self.camera._transition("retry_wait", "connection_closed")
        camera = mobile_snapshot(self.state, self.camera.snapshot())["camera"]
        self.assertFalse(camera["fresh"])
        self.assertEqual(camera["state"], "retry_wait")
        self.assertIsNone(camera["frame_id"])

    def test_only_lowercase_64_hex_frame_ids_are_allowed(self):
        base = {"state": "receiving", "fresh": True, "received_at": AT.isoformat()}
        for bad in ("A" * 64, "a" * 63, "a" * 65, "a" * 64 + "\n", "mock-f-001", "g" * 64, 123, None):
            camera = mobile_snapshot(self.state, dict(base, frame_id=bad))["camera"]
            self.assertFalse(camera["fresh"], bad)
            self.assertEqual(camera["state"], "stale")
            self.assertIsNone(camera["frame_id"], bad)
        for receipt in (None, "", "yesterday", "2026-12-09T10:00:00"):  # missing, invalid or no time zone
            camera = mobile_snapshot(self.state, dict(base, frame_id="a" * 64, received_at=receipt))["camera"]
            self.assertFalse(camera["fresh"], receipt)
            self.assertIsNone(camera["frame_id"])
        self.assertEqual(mobile_snapshot(self.state, dict(base, frame_id="a" * 64))["camera"]["frame_id"], "a" * 64)
        camera = mobile_snapshot(self.state, dict(base, frame_id="a" * 64, state="awaiting_frame"))["camera"]
        self.assertFalse(camera["fresh"])
        self.assertIsNone(camera["frame_id"])

    def test_no_camera_is_not_configured(self):
        camera = mobile_snapshot(self.state)["camera"]
        self.assertEqual(camera, {"fresh": False, "state": "not_configured", "status_label": camera["status_label"],
                                  "received_at": None, "frame_id": None})

    def test_camera_falls_back_to_state_camera_link(self):
        frame_id = keep(self.camera, b"one")
        state = dict(self.state, camera_link=self.camera.snapshot())
        self.assertEqual(mobile_snapshot(state)["camera"]["frame_id"], frame_id)

    def test_status_and_camera_freshness_are_independent(self):
        store = Store()
        self.addCleanup(store.close)
        link = make_link(store)
        link.handle_payload(payload(task_id="1", gcode_state="RUNNING", mc_percent=5), AT)
        keep(self.camera, b"one")
        stale_status = mobile_snapshot(lan_state(link, store, AT + timedelta(seconds=90)), self.camera)
        self.assertFalse(stale_status["status_fresh"])
        self.assertTrue(stale_status["camera"]["fresh"])

        self.mono.value += 13
        fresh_status = mobile_snapshot(lan_state(link, store, AT + timedelta(seconds=1)), self.camera)
        self.assertTrue(fresh_status["status_fresh"])
        self.assertFalse(fresh_status["camera"]["fresh"])


class SourceSeparationTests(unittest.TestCase):
    """Mock/replay example values stay labelled and never borrow real LAN or camera data."""

    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.mono = Clock(1.0)
        self.camera = make_camera(self.mono)
        keep(self.camera, b"real")
        self.link = LiveLink(config(), Secret(SENTINEL_CODE), self.store, connector=lambda cfg: None,
                             monotonic=Clock(), eval_interval=0)
        self.app = App(self.store, link=self.link, camera=self.camera)

    def test_mock_scenario_is_labelled_and_hides_the_real_camera(self):
        self.link.handle_payload(payload(task_id="88", subtask_name="real.3mf", gcode_state="RUNNING",
                                         mc_percent=64, mc_remaining_time=33))
        snap = mobile_snapshot(self.app.state("mock-printing-normal", False), self.camera)
        self.assertEqual(snap["source"], "mock")
        self.assertEqual(snap["scenario"], "mock-printing-normal")
        self.assertEqual(snap["progress_pct"], 41)
        self.assertIsNone(snap["job_name"])
        self.assertIsNone(snap["remaining_min"])
        self.assertEqual(snap["camera"]["state"], "not_configured")
        self.assertFalse(snap["camera"]["fresh"])
        self.assertIsNone(snap["camera"]["frame_id"])

    def test_replay_scenario_is_labelled(self):
        snap = mobile_snapshot(self.app.state("replay-microsd-sample", False), self.camera)
        self.assertEqual(snap["source"], "replay")
        self.assertIsNone(snap["remaining_min"])
        self.assertEqual(snap["camera"]["state"], "not_configured")

    def test_real_lan_scenario_through_app(self):
        self.link.handle_payload(payload(task_id="88", subtask_name="real.3mf", gcode_state="RUNNING",
                                         mc_percent=64, mc_remaining_time=33))
        snap = mobile_snapshot(self.app.state("lan", False))
        self.assertEqual(snap["source"], "live-lan")
        self.assertTrue(snap["status_fresh"])
        self.assertEqual(snap["job_name"], "real.3mf")
        self.assertEqual(snap["progress_pct"], 64)
        self.assertEqual(snap["remaining_min"], 33)
        self.assertTrue(snap["camera"]["fresh"])  # from state["camera_link"]
        self.assertRegex(snap["camera"]["frame_id"], r"^[0-9a-f]{64}$")

    def test_manual_live_input_has_no_lan_only_fields(self):
        state = {"scenario": "live", "source": "live", "empty": False, "job_id": "88",
                 "job": {"job_id": "88", "first_observed_at": AT.isoformat()},
                 "link": {"state": "receiving", "freshness": "fresh",
                          "values": {"job_id": "88", "file": {"value": "x.3mf", "updated_at": AT.isoformat()},
                                     "remaining_min": {"value": 9, "updated_at": AT.isoformat()}}},
                 "status": {"freshness": "fresh", "local_access": "connected", "current_job_state": "PRINTING",
                            "last_received_at": AT.isoformat(), "last_observed_job": {"progress_pct": 3}}}
        snap = mobile_snapshot(state)
        self.assertEqual(snap["connection_state"], "connected")
        self.assertIsNone(snap["job_name"])
        self.assertIsNone(snap["remaining_min"])


if __name__ == "__main__":
    unittest.main()
