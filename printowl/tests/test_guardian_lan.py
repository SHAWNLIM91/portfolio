"""P1S LAN read-only link with a scripted in-memory socket (offline: no network, no loopback, no printer).

Covers FR-01/02/07/12/25/28 behaviour on the software side (AT-07, AT-14, AT-22, AT-25 scope).
Real-device AT-01 evidence is out of scope and stays unverified.
"""

from datetime import datetime, timedelta, timezone
import json
import os
import pickle
import socket
import ssl
import tempfile
import threading
import time
import unittest
from unittest import mock

from guardian import __main__ as cli
from guardian import harness
from guardian import p1s_lan
from guardian.live_link import LiveLink
from guardian.p1s_lan import (
    CONNECT, DISCONNECT, PINGREQ, PUBLISH, SUBSCRIBE, LanConfig, LinkError, MqttSession, ReportState, Secret,
    build_tls_context, classify_exception, encode_remaining_length, split_packet,
)
from guardian.server import App, link_rows
from guardian.store import Store


SENTINEL_CODE = "sentinel-access-code-42"
SERIAL = "01P00A123456789"
TOPIC = "device/%s/report" % SERIAL


# ---- scripted broker side ------------------------------------------------------

def _string(text):
    data = text.encode("utf-8")
    return len(data).to_bytes(2, "big") + data


def connack(code=0):
    return bytes([0x20, 2, 0, code])


def suback(code=0):
    return bytes([0x90, 3, 0, 1, code])


def publish(payload, topic=TOPIC, retain=False, qos=0):
    if isinstance(payload, dict):
        payload = json.dumps(payload).encode("utf-8")
    body = _string(topic) + (b"\x00\x07" if qos else b"") + payload
    return bytes([0x30 | (qos << 1) | (0x01 if retain else 0)]) + encode_remaining_length(len(body)) + body


def report(**fields):
    return {"print": fields}


class FakeSocket:
    """recv() pops scripted chunks; an exception instance in the script is raised."""

    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.sent = bytearray()
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, data):
        self.sent.extend(data)

    def recv(self, size):
        if not self.chunks:
            raise ConnectionResetError("peer closed")
        item = self.chunks.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        self.closed = True

    def sent_types(self):
        buffer, types = bytearray(self.sent), []
        while buffer:
            packet = split_packet(buffer)
            types.append(packet[0])
            del buffer[:packet[3]]
        return types


class Ticker:
    def __init__(self, step=0.5):
        self.value, self.step = 0.0, step

    def __call__(self):
        self.value += self.step
        return self.value


class WallClock:
    def __init__(self, start=datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)):
        self.value = start

    def __call__(self):
        self.value += timedelta(seconds=1)
        return self.value


def config():
    return LanConfig(host="192.168.0.50", serial=SERIAL, ca_file="/nonexistent/printer.cer")


def make_link(store, chunks, **kwargs):
    sock = FakeSocket(chunks)
    link = LiveLink(config(), Secret(SENTINEL_CODE), store, connector=lambda cfg: sock,
                    now=WallClock(), monotonic=Ticker(), eval_interval=0, **kwargs)
    return link, sock


# ---- codec and session -----------------------------------------------------------

class CodecTests(unittest.TestCase):
    def test_remaining_length_round_trip(self):
        for length in (0, 1, 127, 128, 16383, 16384, 2097151, p1s_lan.MAX_PACKET):
            packet = bytes([0xD0]) + encode_remaining_length(length) + b"x" * length
            if length > p1s_lan.MAX_PACKET:
                with self.assertRaises(LinkError):      # oversized packets are refused, not buffered
                    split_packet(bytearray(packet))
                continue
            parsed = split_packet(bytearray(packet))
            self.assertEqual(len(parsed[2]), length)
            self.assertEqual(parsed[3], len(packet))
        self.assertEqual(encode_remaining_length(2097152), bytes([0x80, 0x80, 0x80, 0x01]))

    def test_client_cannot_build_publish(self):
        with self.assertRaises(ValueError):
            p1s_lan._packet(PUBLISH, 0, b"")
        with self.assertRaises(ValueError):
            p1s_lan.subscribe_packet(1, "device/+/report")


class SessionTests(unittest.TestCase):
    def open(self, chunks, clock=None):
        sock = FakeSocket([connack(), suback()] + list(chunks))
        session = MqttSession(sock, clock=clock or Ticker())
        session.open("bblp", Secret(SENTINEL_CODE), TOPIC, client_id="t")
        return sock, session

    def test_only_connect_subscribe_ping_and_disconnect_are_sent(self):
        clock = Ticker(step=10)
        sock, session = self.open([publish(report(mc_percent=17)), socket.timeout()], clock)
        self.assertEqual(len(session.poll()), 1)
        session.poll()  # keepalive due → PINGREQ
        session.close()
        types = sock.sent_types()
        self.assertEqual(types[:2], [CONNECT, SUBSCRIBE])
        self.assertIn(PINGREQ, types)
        self.assertEqual(types[-1], DISCONNECT)
        self.assertNotIn(PUBLISH, types)
        self.assertEqual(sock.timeout, 1.0)

    def test_retained_and_foreign_topic_messages_are_not_reports(self):
        sock, session = self.open([publish(report(mc_percent=17), retain=True) +
                                   publish(report(mc_percent=18), topic="device/OTHER/report") +
                                   publish(report(mc_percent=19))])
        payloads = session.poll()
        self.assertEqual([json.loads(p)["print"]["mc_percent"] for p in payloads], [19])
        self.assertEqual(session.retained_ignored, 1)

    def test_qos1_publish_is_a_protocol_error(self):
        _, session = self.open([publish(report(mc_percent=1), qos=1)])
        with self.assertRaises(LinkError) as caught:
            session.poll()
        self.assertEqual(caught.exception.code, "protocol_error")

    def test_refusals_are_classified_and_fatal(self):
        for chunks, code in (([connack(5)], "mqtt_auth_refused"), ([connack(4)], "mqtt_auth_refused"),
                             ([connack(3)], "mqtt_refused"), ([connack(), suback(0x80)], "subscribe_refused"),
                             ([bytes([0x40, 2, 0, 1])], "protocol_error")):  # PUBACK instead of CONNACK
            with self.subTest(code=code):
                session = MqttSession(FakeSocket(chunks), clock=Ticker())
                with self.assertRaises(LinkError) as caught:
                    session.open("bblp", Secret(SENTINEL_CODE), TOPIC)
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn(SENTINEL_CODE, str(caught.exception))

    def test_unanswered_ping_ends_the_session(self):
        _, session = self.open([socket.timeout()] * 10, Ticker(step=40))
        with self.assertRaises(LinkError) as caught:
            for _ in range(10):
                session.poll()
        self.assertEqual(caught.exception.code, "no_response")


# ---- report merging ----------------------------------------------------------------

AT = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


class ReportStateTests(unittest.TestCase):
    def test_partial_reports_merge_within_a_session_and_reset_between_sessions(self):
        state = ReportState()
        self.assertTrue(state.apply(report(gcode_state="RUNNING", mc_percent=17, layer_num=30, total_layer_num=300,
                                           nozzle_temper=219.5, bed_temper=60, subtask_name="bracket",
                                           print_error=0, sdcard=True, wifi_signal="-48dBm"), AT))
        self.assertTrue(state.apply(report(mc_percent=31), AT + timedelta(seconds=5)))
        row = state.observation(AT + timedelta(seconds=5))
        self.assertEqual(row["job"]["state"], "PRINTING")
        self.assertEqual(row["job"]["progress_pct"], 31)
        self.assertEqual(row["job"]["nozzle_c"], 219.5)
        self.assertEqual(row["error_codes"], [])
        self.assertEqual(row["storage"], {"mounted": True})
        self.assertEqual(row["wifi_rssi_dbm"], -48)
        self.assertNotIn("nozzle_target_c", row["job"])        # never reported → stays absent (Unknown)
        state.reset()
        self.assertEqual(state.observation(AT)["job"], {})

    def test_empty_unknown_or_invalid_only_reports_change_nothing(self):
        state = ReportState()
        state.apply(report(gcode_state="RUNNING", mc_percent=17), AT)
        before = (dict(state.fields), dict(state.updated_at))
        later = AT + timedelta(seconds=9)
        for payload in ({"print": {}}, report(command="push_status", sequence_id="1"),
                        report(gcode_state=5, mc_percent="abc"), {"info": {"x": 1}}, {"print": "RUNNING"}):
            with self.subTest(payload=payload):
                self.assertFalse(state.apply(payload, later))
                self.assertEqual((state.fields, state.updated_at), before)

    def test_non_string_state_and_abnormal_numbers_are_rejected_not_raised(self):
        state = ReportState()
        bad = report(gcode_state=["RUNNING"], mc_percent=float("nan"), layer_num=10 ** 400,
                     total_layer_num=-3, nozzle_temper=float("inf"), bed_temper="1e999",
                     mc_remaining_time=True, print_error=-1, wifi_signal="strong", sdcard="yes",
                     task_id={"x": 1}, subtask_name="\x00evil")
        self.assertFalse(state.apply(bad, AT))
        self.assertEqual(state.fields, {})
        self.assertEqual(state.rejected_fields, 12)
        self.assertTrue(state.apply(report(gcode_state=None, mc_percent=150, layer_num=12), AT))
        self.assertEqual(state.fields, {"layer_num": 12})

    def test_task_or_subtask_change_does_not_carry_progress_into_the_new_job(self):
        state = ReportState()
        state.apply(report(task_id="111", subtask_id="a1", gcode_state="RUNNING", mc_percent=50, layer_num=100,
                           total_layer_num=200, mc_remaining_time=30, nozzle_temper=220), AT)
        first = state.job_id
        state.apply(report(task_id="222", subtask_id="a2", gcode_state="PREPARE"), AT + timedelta(seconds=1))
        row = state.observation(AT + timedelta(seconds=1))
        self.assertNotEqual(state.job_id, first)
        for key in ("progress_pct", "layer", "total_layers"):
            self.assertNotIn(key, row["job"])
        self.assertEqual(row["job"]["nozzle_c"], 220)          # printer-level value, not job-scoped
        self.assertNotIn("mc_remaining_time", state.fields)

        state.apply(report(mc_percent=5, layer_num=2), AT + timedelta(seconds=2))
        second = state.job_id
        state.apply(report(subtask_id="a3"), AT + timedelta(seconds=3))   # subtask alone changes
        self.assertNotEqual(state.job_id, second)
        self.assertNotIn("progress_pct", state.observation(AT)["job"])

        state.apply(report(subtask_id="a4", mc_percent=1), AT + timedelta(seconds=4))  # same report carries new values
        self.assertEqual(state.observation(AT)["job"]["progress_pct"], 1)

    def test_filled_in_ids_keep_the_same_job(self):
        state = ReportState()
        state.apply(report(task_id="111", gcode_state="RUNNING", mc_percent=40), AT)
        job = state.job_id
        state.apply(report(subtask_id="a1"), AT + timedelta(seconds=1))   # previously unknown id arrives
        self.assertEqual(state.job_id, job)
        self.assertEqual(state.observation(AT)["job"]["progress_pct"], 40)

    def test_file_based_runs_split_on_restart_of_the_same_file(self):
        state = ReportState()
        state.apply(report(gcode_state="RUNNING", subtask_name="cube", mc_percent=90), AT)
        first = state.job_id
        state.apply(report(gcode_state="FINISH", mc_percent=100), AT + timedelta(minutes=1))
        self.assertEqual(state.job_id, first)
        state.apply(report(gcode_state="PREPARE"), AT + timedelta(minutes=2))
        self.assertNotEqual(state.job_id, first)
        self.assertNotIn("progress_pct", state.observation(AT)["job"])
        self.assertTrue(state.job_id.startswith("lan-run:cube@"))

    def test_new_run_without_device_ids_does_not_reuse_the_previous_task(self):
        state = ReportState()
        state.apply(report(task_id="old", subtask_id="old-plate", subtask_name="old.3mf",
                           gcode_state="RUNNING", mc_percent=95), AT)
        state.apply(report(gcode_state="FINISH"), AT + timedelta(minutes=1))
        at = AT + timedelta(minutes=2)
        state.apply(report(subtask_name="new.3mf", gcode_state="RUNNING"), at)
        job = state.observation(at)["job"]
        self.assertTrue(job["id"].startswith("lan-run:new.3mf@"))
        self.assertNotIn("progress_pct", job)


# ---- live link: session → normalized observation → harness → store ---------------------

class LiveLinkTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)

    def dump_store(self):
        conn = self.store._conn
        return json.dumps([list(map(tuple, conn.execute("SELECT * FROM %s" % table).fetchall()))
                           for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")],
                          default=str)

    def test_first_report_persists_status_and_progress_without_a_second_report(self):
        link, _ = make_link(self.store, [])
        self.assertTrue(link.handle_payload(json.dumps(report(
            task_id="123", gcode_state="RUNNING", mc_percent=42)).encode(), AT))
        job = self.store.get_job("live-lan:task:123")
        self.assertEqual(job["last_state"], "PRINTING")
        self.assertEqual(job["progress_pct"], 42)
        self.assertEqual(job["first_observed_at"], AT.isoformat())

    def test_runtime_only_accrues_between_fresh_same_job_running_reports(self):
        base = self.store.save_hour_baseline(100, "2026-12-13", "사용자 입력")
        at = datetime.fromisoformat(base["created_at"])
        link, _ = make_link(self.store, [])
        reports = (
            (0, report(task_id="123", gcode_state="RUNNING", mc_percent=42)),
            (5, report(mc_percent=43)),
            (6, report(gcode_state="PAUSE")),
            (9, report(gcode_state="RUNNING")),
            (45, report(mc_percent=44)),
            (48, report(mc_percent=45)),
            (49, report(task_id="456", gcode_state="RUNNING", mc_percent=2)),
            (51, report(mc_percent=3)),
        )
        for seconds, payload in reports:
            link.handle_payload(json.dumps(payload).encode(), at + timedelta(seconds=seconds))
        self.assertEqual(self.store.hour_baseline()["observed_seconds"], 10)

    def test_reports_are_evaluated_and_recorded_without_opening_the_page(self):
        link, sock = make_link(self.store, [
            connack(), suback(),
            publish(report(task_id="777", gcode_state="RUNNING", mc_percent=17, layer_num=40, total_layer_num=300,
                           nozzle_temper=220, bed_temper=60, sdcard=True, print_error=0)),
            publish(report(mc_percent=31, layer_num=93)),
        ])
        error = link.run_session()
        self.assertEqual(error.code, "connection_closed")
        self.assertFalse(error.fatal)
        self.assertNotIn(PUBLISH, sock.sent_types())

        job = self.store.get_job("live-lan:task:777")
        self.assertEqual(job["last_state"], "PRINTING")
        self.assertEqual(job["progress_pct"], 31)
        self.assertEqual(job["layer"], 93)
        self.assertEqual(job["source"], "live-lan")
        kinds = [event["kind"] for event in self.store.list_events(job_key="live-lan:task:777")]
        self.assertIn("connection_lost", kinds)               # dropped session recorded by the thread
        self.assertEqual(self.store.list_attempts(), [])      # notification-only: no control attempt

        snap = link.snapshot()
        self.assertEqual(snap["state"], "retry_wait")
        self.assertEqual(snap["freshness"], "stale")
        self.assertEqual(snap["reports_total"], 2)
        self.assertEqual(snap["last_evaluation"]["operating_state"], "CONNECTION_LOST")
        self.assertIsNotNone(snap["session_started_at"])

        for text in (json.dumps(snap, default=str), json.dumps(link.document()), self.dump_store(),
                     repr(link.__dict__), json.dumps(link_rows(snap))):
            self.assertNotIn(SENTINEL_CODE, text)

    def test_session_without_report_is_not_a_fresh_state(self):
        link, _ = make_link(self.store, [connack(), suback(), socket.timeout()])
        link._monotonic = Ticker()
        error = link.run_session()
        snap = link.snapshot()
        self.assertEqual(error.code, "connection_closed")
        self.assertIsNotNone(snap["session_started_at"])
        self.assertIsNone(snap["last_report_at"])
        self.assertEqual(snap["freshness"], "unknown")
        self.assertEqual(link.observations, [])
        self.assertEqual(self.store.list_jobs(), [])

    def test_empty_retained_and_invalid_reports_do_not_advance_the_receive_time(self):
        link, _ = make_link(self.store, [
            connack(), suback(),
            publish(report(task_id="1", gcode_state="RUNNING", mc_percent=17)),
            publish(report(task_id="1", gcode_state="RUNNING", mc_percent=99), retain=True),
            publish({"print": {}}),
            publish(report(gcode_state=7, mc_percent=float("nan"))),
            publish(b"not json"),
            publish(b'{"print":{"layer_num":1' + b"0" * 500 + b',"nozzle_temper":NaN,"bed_temper":1e999}}'),
        ])
        link.run_session()
        snap = link.snapshot()
        self.assertEqual(snap["reports_total"], 1)
        self.assertEqual(snap["retained_ignored"], 1)
        self.assertEqual(snap["reports_ignored"], 3)
        self.assertEqual(snap["reports_invalid"], 1)
        self.assertEqual(snap["values"]["progress_pct"]["value"], 17)
        received = [row["received_at"] for row in link.observations if "received_at" in row]
        self.assertEqual(received, [snap["last_report_at"]])

    def test_bad_reports_and_handler_errors_do_not_end_the_session(self):
        link, _ = make_link(self.store, [
            connack(), suback(),
            publish(report(gcode_state=123, mc_percent=10 ** 400)),
            publish(report(task_id="9", gcode_state="RUNNING", mc_percent=20)),
            publish(report(mc_percent=21)),
            publish(report(mc_percent=22)),
        ])
        real_apply = link.report_state.apply
        calls = {"n": 0}

        def flaky(report_value, at):
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("unexpected")
            return real_apply(report_value, at)

        link.report_state.apply = flaky
        error = link.run_session()
        self.assertEqual(error.code, "connection_closed")       # ended by the script, not by the bad input
        snap = link.snapshot()
        self.assertEqual(snap["internal_errors"], 1)
        self.assertEqual(snap["values"]["progress_pct"]["value"], 22)

    def test_thread_survives_bad_input_and_stops_on_fatal_errors(self):
        link, _ = make_link(self.store, [connack(), suback(), publish(report(gcode_state={"a": 1})),
                                         publish(b"\xff\xfe"), connack()])
        attempts = {"n": 0}
        sockets = [link._connector(None)]

        def connector(cfg):
            attempts["n"] += 1
            if attempts["n"] == 1:
                return sockets[0]
            raise LinkError("tls_verify_failed")

        link._connector = connector
        link._stop.wait = lambda timeout=None: False          # no real sleeping in tests
        link._loop()                                             # returns only after the fatal error
        snap = link.snapshot()
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(snap["state"], "blocked")
        self.assertEqual(snap["error"]["code"], "tls_verify_failed")
        self.assertTrue(snap["error"]["fatal"])
        self.assertIn("--tls-name", snap["error"]["check"])

    def test_auth_refusal_blocks_without_retry(self):
        link, _ = make_link(self.store, [connack(5)])
        link._stop.wait = lambda timeout=None: self.fail("must not retry with a refused Access Code")
        link._loop()
        self.assertEqual(link.snapshot()["state"], "blocked")
        self.assertEqual(link.snapshot()["error"]["code"], "mqtt_auth_refused")

    def test_restart_restores_last_values_as_stale(self):
        link, _ = make_link(self.store, [connack(), suback(),
                                         publish(report(task_id="5", gcode_state="RUNNING", mc_percent=60))])
        link.run_session()
        again = LiveLink(config(), Secret(SENTINEL_CODE), self.store, connector=lambda cfg: None,
                         now=lambda: datetime(2026, 12, 9, 10, 0, 5, tzinfo=timezone.utc), monotonic=Ticker())
        result = again.evaluate()
        self.assertEqual(result["status"]["freshness"], "stale")
        self.assertEqual(result["status"]["last_observed_job"]["progress_pct"], 60)
        self.assertEqual(again.snapshot()["last_report_at"], None)  # no new report in this process

    def test_manual_live_json_is_not_lan_evidence(self):
        self.store.save_live_document({"source": "live", "device_id": "p1s-local", "observations": [{
            "received_at": "2026-12-09T10:00:00+00:00", "local_access": "connected",
            "job": {"id": "manual", "state": "PRINTING", "progress_pct": 88}}]})
        link, _ = make_link(self.store, [connack(), suback(), socket.timeout()])
        link.run_session()
        self.assertEqual(link.document()["observations"], [])
        app = App(self.store, link=link)
        state = app.state("lan", True)
        self.assertTrue(state["empty"])
        self.assertFalse(state["auto_pause"])
        page = app.render("lan", True)
        self.assertIn("새 상태 미수신", page)
        self.assertNotIn("88%", page)                       # the manual 88% never appears on the LAN page
        self.assertIn("LAN 직접 수신이 구성돼 있습니다", app.render("live", False, view="settings"))

    def test_lan_page_labels_and_forces_notification_only(self):
        link, _ = make_link(self.store, [connack(), suback(),
                                         publish(report(task_id="3", gcode_state="RUNNING", mc_percent=17,
                                                        subtask_name="bracket"))])
        link.run_session()
        app = App(self.store, link=link)
        state = app.state("lan", True)
        self.assertFalse(state["auto_pause"])
        self.assertFalse(state["control"]["validation"]["allowed"])
        self.assertIn("automation_enabled", state["control"]["validation"]["blocked_by"])
        self.assertEqual(state["vision"]["monitoring_state"], "UNKNOWN")   # camera not implemented
        page = app.render("lan", True)
        for expected in ("P1S LAN 실시간 동반 화면", "Live(P1S LAN 읽기 전용 수신)", "미확인 · 카메라 수신 경로 미구현",
                         "구독만", "/api/live-link", "data-k='progress'"):
            self.assertIn(expected, page)
        for forbidden in ("P1S 연결됨", "NAS 연결 성공", "실기 검증 완료", SENTINEL_CODE, SERIAL):
            self.assertNotIn(forbidden, page)
        rows = link_rows(link.snapshot())
        self.assertIn("17%", rows["progress"])
        self.assertIn("Unknown", rows["nozzle"])

    def test_unconfigured_lan_page(self):
        app = App(self.store)
        page = app.render("lan", False)
        self.assertIn("LAN 수신이 구성되지 않았습니다", page)
        self.assertEqual(app.link_snapshot()["state"], "not_configured")

    def test_cached_temperatures_are_not_evidence_of_a_sustained_hot_pause(self):
        link, _ = make_link(self.store, [])
        link.handle_payload(json.dumps(report(task_id="T", gcode_state="PAUSE", nozzle_temper=200,
                                              bed_temper=60)).encode(), AT)
        for seconds in (10, 20, 30, 40):   # only Wi-Fi is re-reported; temperatures are cached repeats
            link.handle_payload(json.dumps(report(wifi_signal="-50dBm")).encode(), AT + timedelta(seconds=seconds))
        result = link.evaluate(AT + timedelta(seconds=41))
        status = result["status"]
        self.assertEqual(status["freshness"], "fresh")
        self.assertTrue(status["pause"]["prolonged"])                     # pause duration is still reported
        self.assertEqual(status["pause"]["sustained_temperature"], [])
        self.assertNotIn("temperature_sustained_while_paused", [a["type"] for a in status["advisories"]])
        kinds = [event["kind"] for event in self.store.list_events(job_key=result["job_key"])]
        self.assertNotIn("temperature_sustained_while_paused", kinds)
        # The same document with the generic threshold would have raised it: the hold is what stops it.
        generic = harness.run(link.document(), Store(), mode="live", at=AT + timedelta(seconds=41),
                              max_age=30, rules={"pause_after": 30, "hot_nozzle": 80})
        self.assertEqual(generic["status"]["pause"]["sustained_temperature"], ["nozzle_c"])
        self.assertIn("유보", link_rows(link.snapshot())["temperature_hold"])
        page = App(self.store, link=link).render("lan", False)
        self.assertIn("일시정지 중 온도 유지 판정", page)
        self.assertNotIn("일시정지 중 고온 지속", page)

    def test_current_connection_and_last_report_are_reported_separately(self):
        seen = {}

        class Recording(FakeSocket):
            def recv(self, size):
                if not self.chunks:
                    seen.setdefault("awaiting", link.snapshot())
                return super().recv(size)

        link, _ = make_link(self.store, [connack(), suback(), publish(report(task_id="1", gcode_state="RUNNING",
                                                                            mc_percent=17))])
        link.run_session()
        first = link.snapshot()
        self.assertEqual(first["connection"]["state"], "retry_wait")
        self.assertIsNotNone(first["last_report"]["received_at"])
        self.assertEqual(first["last_report"]["freshness"], "stale")

        second = Recording([connack(), suback()])
        link._connector = lambda cfg: second
        link.run_session()                                  # reconnects, subscribes, no new report
        during = seen["awaiting"]
        self.assertEqual(during["connection"]["state"], "awaiting_report")
        self.assertEqual(during["last_report"]["received_at"], first["last_report"]["received_at"])
        self.assertNotEqual(during["last_report"]["freshness"], "fresh")   # subscription alone is not fresh
        self.assertGreater(during["connection"]["session_started_at"], first["last_report"]["received_at"])
        rows = link_rows(during)
        self.assertIn("MQTT 구독 완료", rows["connection_now"])
        self.assertEqual(rows["last_report_at"], first["last_report"]["received_at"])
        page = App(self.store, link=link).render("lan", False)
        self.assertIn("현재 연결 상태", page)
        self.assertIn("마지막 상태 보고 수신(Mac 시각)", page)


class AlertLineTests(unittest.TestCase):
    """The auto-refreshed LAN panel carries one line of what to check now (FR-07)."""

    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)

    def test_alert_line_follows_the_latest_judgement(self):
        link, _ = make_link(self.store, [])
        self.assertEqual(link_rows(link.snapshot())["alert"], "판정 전 · 새 상태 보고를 받으면 표시")

        link.handle_payload(json.dumps(report(task_id="7", gcode_state="RUNNING", mc_percent=5,
                                              print_error=0)).encode(), AT)
        self.assertIn("확인할 알림 없음", link_rows(link.snapshot(AT))["alert"])

        link.handle_payload(json.dumps(report(gcode_state="PAUSE", print_error=83935248)).encode(),
                            AT + timedelta(seconds=1))
        alert = link_rows(link.snapshot(AT))["alert"]
        self.assertIn("microSD 오류 0x0500C010 관측", alert)
        self.assertIn("저장장치 인식과 오류를 확인", alert)
        self.assertIn("재개·취소는 사용자가 결정", alert)
        self.assertIn("(판정 ", alert)

        link._mark_interrupted("disconnected")
        link.evaluate(AT + timedelta(seconds=2))
        alert = link_rows(link.snapshot(AT))["alert"]
        self.assertIn("연결 유실 · 마지막 수신 %s" % (AT + timedelta(seconds=1)).isoformat(), alert)

    def test_alert_row_is_in_the_polled_panel_and_forms_stay_intact(self):
        link, _ = make_link(self.store, [])
        link.handle_payload(json.dumps(report(task_id="7", gcode_state="RUNNING")).encode(), AT)
        page = App(self.store, link=link).render("lan", False)
        panel = page.split("id='lan-panel'")[1].split("</section>")[0]
        self.assertIn("현재 확인할 알림·점검", panel)
        self.assertIn("data-k='alert'", panel)
        self.assertNotIn("<form", panel)                       # polling only rewrites panel text nodes
        self.assertIn("action='/studio/open'", page)
        summary = page.split("id='dashboard-live'", 1)[1].split("id='refresh-feedback'", 1)[0]
        self.assertNotIn("<form", summary)
        self.assertIn("data-refresh='/ui/overview?scenario=lan'", summary)


class ShutdownTests(unittest.TestCase):
    """stop() vs Store.close(): the reader must never write after serve() closes the store."""

    def test_stop_during_mqtt_negotiation_ends_promptly(self):
        store = Store()
        self.addCleanup(store.close)
        entered = threading.Event()

        class Silent(FakeSocket):
            """Accepts CONNECT but never answers; recv behaves like a 50 ms read timeout."""

            def __init__(self):
                super().__init__([])
                self.shut = threading.Event()

            def recv(self, size):
                entered.set()
                if self.shut.wait(0.05):
                    raise OSError("socket shut down")
                raise socket.timeout()

            def shutdown(self, how):
                self.shut.set()

        sock = Silent()
        link = LiveLink(config(), Secret(SENTINEL_CODE), store, connector=lambda cfg: sock,
                        monotonic=time.monotonic, eval_interval=0)
        link.start()
        self.assertTrue(entered.wait(2))
        started = time.monotonic()
        self.assertTrue(link.stop(timeout=3))
        self.assertLess(time.monotonic() - started, 2.0)     # far below the 15 s CONNACK deadline
        self.assertEqual(link.snapshot()["connection"]["state"], "stopped")
        self.assertEqual(link.internal_errors, 0)
        self.assertNotIn(PUBLISH, sock.sent_types())

    def test_thread_stuck_in_connect_never_writes_after_store_close(self):
        store = Store()
        entered, release = threading.Event(), threading.Event()
        late = FakeSocket([])

        def slow_connector(cfg):
            entered.set()
            release.wait(5)          # simulates a TCP/TLS connect that outlives stop()'s join
            return late

        link = LiveLink(config(), Secret(SENTINEL_CODE), store, connector=slow_connector,
                        monotonic=time.monotonic, eval_interval=0)
        link.observations = [{"received_at": AT.isoformat(), "local_access": "connected",
                              "job": {"id": "x", "state": "PRINTING"}}]
        link.start()
        self.assertTrue(entered.wait(2))
        self.assertFalse(link.stop(timeout=0.1))             # join times out: thread still connecting
        store.close()                                        # what serve() does next
        release.set()
        link._thread.join(3)
        self.assertFalse(link._thread.is_alive())
        self.assertEqual(link.internal_errors, 0)            # no write was attempted on the closed store
        self.assertTrue(late.closed)
        self.assertEqual(link.observations[-1], {"local_access": "unavailable"})
        self.assertIsNone(link.evaluate())                   # gate stays closed


# ---- configuration, secrets and TLS -----------------------------------------------

class ConfigAndSecretTests(unittest.TestCase):
    def test_config_validation(self):
        cfg = config()
        self.assertEqual(cfg.tls_name, SERIAL)
        self.assertEqual(cfg.topic, TOPIC)
        self.assertNotIn(SERIAL, json.dumps(cfg.public()))
        for host in ("8.8.8.8", "127.0.0.1", "0.0.0.0", "printer.local", "224.0.0.1"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                LanConfig(host=host, serial=SERIAL)
        for serial in ("ab/c#", "SER+1", "", "x" * 40):
            with self.subTest(serial=serial), self.assertRaises(ValueError):
                LanConfig(host="192.168.0.5", serial=serial)
        with self.assertRaises(ValueError):
            LanConfig(host="192.168.0.5", serial=SERIAL, tls_name="bad name")
        with self.assertRaises(ValueError):
            LanConfig(host="192.168.0.5", serial=SERIAL, port=1883)
        self.assertEqual(LanConfig(host="10.0.0.9", serial=SERIAL, tls_name="printer-cn").tls_name, "printer-cn")

    def test_secret_hides_itself(self):
        secret = Secret(SENTINEL_CODE)
        self.assertNotIn(SENTINEL_CODE, repr(secret) + str(secret) + "%s %r" % (secret, secret))
        with self.assertRaises(TypeError):
            pickle.dumps(secret)
        for bad in ("", "has space", "x" * 65, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Secret(bad)

    def test_tls_context_always_verifies(self):
        with self.assertRaises(LinkError) as caught:
            build_tls_context("/nonexistent/printer.cer")
        self.assertEqual(caught.exception.code, "ca_missing")
        with tempfile.NamedTemporaryFile("w", suffix=".cer", delete=False) as handle:
            handle.write("not a certificate")
        self.addCleanup(os.unlink, handle.name)
        with self.assertRaises(LinkError) as caught:
            build_tls_context(handle.name)
        self.assertEqual(caught.exception.code, "ca_invalid")
        with mock.patch.object(ssl.SSLContext, "load_verify_locations") as loader:
            context = build_tls_context(handle.name)
        loader.assert_called_once()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_tls_name_is_separate_from_the_ip(self):
        cfg = LanConfig(host="192.168.0.50", serial=SERIAL, tls_name="01P00A123456789")
        wrapped = {}

        class Context:
            def wrap_socket(self, raw, server_hostname):
                wrapped["name"] = server_hostname
                return raw

        with mock.patch.object(p1s_lan, "build_tls_context", return_value=Context()), \
                mock.patch.object(socket, "create_connection", return_value=FakeSocket([])) as connect:
            p1s_lan.open_tls_socket(cfg)
        connect.assert_called_once_with(("192.168.0.50", 8883), timeout=10.0)
        self.assertEqual(wrapped["name"], "01P00A123456789")

        with mock.patch.object(p1s_lan, "build_tls_context", return_value=Context()), \
                mock.patch.object(socket, "create_connection", side_effect=ConnectionRefusedError("x")):
            with self.assertRaises(LinkError) as caught:
                p1s_lan.open_tls_socket(cfg)
        self.assertEqual(caught.exception.code, "tcp_refused")

    def test_exception_classification(self):
        self.assertEqual(classify_exception(ssl.SSLCertVerificationError("bad name")), "tls_verify_failed")
        self.assertEqual(classify_exception(ssl.SSLError("handshake")), "tls_failed")
        self.assertEqual(classify_exception(socket.timeout()), "tcp_timeout")
        self.assertEqual(classify_exception(ConnectionRefusedError()), "tcp_refused")
        self.assertEqual(classify_exception(ConnectionResetError()), "connection_closed")
        self.assertEqual(classify_exception(OSError("no route")), "tcp_unreachable")

    def test_access_code_input_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "code")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(SENTINEL_CODE + "\n")
            os.chmod(path, 0o644)
            with self.assertRaises(SystemExit) as caught:
                cli.read_access_code(path)
            self.assertNotIn(SENTINEL_CODE, str(caught.exception))
            os.chmod(path, 0o600)
            self.assertEqual(cli.read_access_code(path).reveal(), SENTINEL_CODE)

        class NotTty:
            def isatty(self):
                return False

        class Tty:
            def isatty(self):
                return True

        with self.assertRaises(SystemExit):
            cli.read_access_code(stdin=NotTty())
        secret = cli.read_access_code(stdin=Tty(), prompt=lambda text: SENTINEL_CODE)
        self.assertEqual(secret.reveal(), SENTINEL_CODE)

    def test_cli_has_no_access_code_argument_and_validates_before_serving(self):
        with mock.patch.object(cli, "serve") as serve, mock.patch("sys.stderr"):
            for argv in (["serve", "--access-code", SENTINEL_CODE],
                         ["serve", "--printer-host", "8.8.8.8", "--printer-serial", SERIAL],
                         ["serve", "--printer-host", "192.168.0.5"],
                         ["serve", "--tls-name", SERIAL]):
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    cli.main(argv)
            serve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
