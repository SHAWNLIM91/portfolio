"""Native APNs diagnostics with generated credentials and a simulated provider."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from guardian import native_push


PHONE = "01e681ca-e8e6-423d-ab1c-23540bb3fc22"
OTHER = "da6ac291-d989-4604-b903-fb022a582837"
TOKEN = "ab" * 32
NEW_TOKEN = "de" * 43
INCIDENT = "vision-loose-" + "1" * 24
TEAM = "Z123456789"
KEY = "K123456789"
TOPIC = "local.printowl.ios"


class UnconfiguredTests(unittest.TestCase):
    def test_no_configuration_needs_no_dependencies_or_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(native_push.NativePush.from_config(root / "missing.json", root / "state"))
            self.assertEqual(list(root.iterdir()), [])


@unittest.skipUnless(native_push.supported(), "install the optional APNs dependencies")
class NativePushTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.config_path = root / "print_guardian.apns.json"
        self.sidecar = root / "print_guardian.apns"
        self.config = {"team_id": TEAM, "key_id": KEY, "topic": TOPIC, "environment": "development",
                       "private_key": "developer.p8"}
        self.private = native_push.ec.generate_private_key(native_push.ec.SECP256R1())
        key_file = root / self.config["private_key"]
        key_file.write_bytes(self.private.private_bytes(native_push.serialization.Encoding.PEM,
                                                        native_push.serialization.PrivateFormat.PKCS8,
                                                        native_push.serialization.NoEncryption()))
        key_file.chmod(0o600)
        self.save_config()
        self.calls = []
        self.now = 1_800_000_000

    def save_config(self):
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        self.config_path.chmod(0o600)

    def sender(self, token, headers, body, now):
        self.calls.append((token, headers, json.loads(body), now))
        return 200

    def service(self, *, sender=None, sleep=None):
        return native_push.NativePush.from_config(self.config_path, self.sidecar, sender=sender or self.sender,
                                                  clock=lambda: self.now, sleep=sleep)

    def test_one_phone_can_rotate_token_and_racing_slots_send_once(self):
        service = self.service()
        self.assertFalse(service.has_subscriptions())
        self.assertEqual(service.sent_slots(INCIDENT), ())
        self.assertFalse(self.sidecar.exists())
        self.assertTrue(service.register(PHONE, TOKEN))
        self.assertTrue(service.has_subscriptions())
        with self.assertRaises(native_push.RegistrationLimitError):
            service.register(OTHER, TOKEN)
        for invalid in ("x", TOKEN.upper(), TOKEN + "c", TOKEN + "\n", TOKEN * 5):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                service.register(PHONE, invalid)
        self.assertTrue(service.register(PHONE, NEW_TOKEN))
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: self.service().send_alert(INCIDENT, 1), range(4)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(self.service().send_alert(INCIDENT, 1), 0)
        self.assertEqual(self.service().sent_slots(INCIDENT), (1,))
        self.assertEqual(service.sent_slots("vision-loose-" + "2" * 24), ())
        self.assertEqual(service.delivered_slots(INCIDENT), ())
        token, headers, payload, now = self.calls[0]
        self.assertEqual(token, NEW_TOKEN)
        self.assertEqual((headers["apns-topic"], headers["apns-priority"], headers["apns-push-type"]), (TOPIC, "10", "alert"))
        self.assertEqual(int(headers["apns-expiration"]), now + 120)
        self.assertEqual(len(headers["apns-collapse-id"]), 64)
        self.assertEqual(set(payload), {"aps", "printowl_receipt"})
        self.assertRegex(payload["printowl_receipt"], r"^[a-f0-9]{64}$")
        self.assertEqual(payload["aps"]["mutable-content"], 1)
        self.assertEqual(payload["aps"]["sound"], "default")
        self.assertNotIn(INCIDENT, json.dumps(payload))
        self.assertNotIn(NEW_TOKEN, json.dumps(payload))

    def test_test_delay_opt_out_and_rate_limit(self):
        delays = []
        service = self.service(sleep=delays.append)
        with self.assertRaises(LookupError):
            service.test(PHONE)
        service.register(PHONE, TOKEN)
        self.assertTrue(service.test(PHONE, delay=7))
        self.assertEqual(delays, [7])
        self.assertIn("테스트", self.calls[0][2]["aps"]["alert"]["body"])
        self.assertNotIn("printowl_receipt", self.calls[0][2])
        self.assertNotIn("mutable-content", self.calls[0][2]["aps"])
        with self.assertRaises(native_push.TestRateLimitError):
            self.service().test(PHONE)
        self.now += 30
        disabling = self.service(sleep=lambda _: service.unregister(PHONE))
        self.assertFalse(disabling.test(PHONE, delay=7))
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(service.has_subscriptions())
        self.assertTrue(service.register(OTHER, NEW_TOKEN))

    def test_uncertain_send_is_not_retried_and_410_frees_registration(self):
        def uncertain(*_):
            raise OSError("example uncertain delivery")

        service = self.service(sender=uncertain)
        service.register(PHONE, TOKEN)
        current = iter((True, False))
        self.assertEqual(service.send_alert(INCIDENT, 1, current=lambda: next(current)), 0)
        self.assertEqual(service.send_alert(INCIDENT, 2), 0)
        self.assertEqual(self.service().send_alert(INCIDENT, 2), 0)
        self.assertEqual(self.service().sent_slots(INCIDENT), ())
        self.assertEqual(self.calls, [])
        self.assertEqual(self.service(sender=lambda *_: 410).send_alert(INCIDENT, 3), 0)
        self.assertFalse(service.has_subscriptions())
        self.assertTrue(service.register(OTHER, NEW_TOKEN))

    def test_receipt_can_precede_provider_response_but_needs_http_200(self):
        statuses = iter((200, 503))

        def receiver(token, headers, body, now):
            self.sender(token, headers, body, now)
            receipt = json.loads(body)["printowl_receipt"]
            self.assertTrue(service.record_receipt(receipt))
            self.assertNotIn(len(self.calls), service.sent_slots(INCIDENT))
            self.assertNotIn(len(self.calls), service.delivered_slots(INCIDENT))
            return next(statuses)

        service = self.service(sender=receiver)
        service.register(PHONE, TOKEN)
        self.assertEqual(service.send_alert(INCIDENT, 1), 1)
        self.assertEqual(service.delivered_slots(INCIDENT), (1,))
        self.assertEqual(service.send_alert(INCIDENT, 2), 0)
        self.assertEqual(service.sent_slots(INCIDENT), (1,))
        receipt = self.calls[0][2]["printowl_receipt"]
        self.assertTrue(service.record_receipt(receipt))
        self.assertFalse(service.record_receipt(self.calls[1][2]["printowl_receipt"]))
        self.assertNotIn(receipt, service.path.read_bytes().decode("ascii", errors="ignore"))
        self.assertEqual(self.service().delivered_slots(INCIDENT), (1,))
        self.now += 30 * 60
        self.assertFalse(service.record_receipt(receipt))
        self.assertEqual(service.delivered_slots(INCIDENT), (1,))

    def test_receipts_expire_and_do_not_transfer_to_another_token_generation(self):
        service = self.service()
        self.assertFalse(service.record_receipt("1" * 64))
        self.assertFalse(self.sidecar.exists())
        service.register(PHONE, TOKEN)
        self.assertEqual(service.send_alert(INCIDENT, 1), 1)
        receipt = self.calls[-1][2]["printowl_receipt"]
        self.assertEqual(service.delivered_slots(INCIDENT), ())
        self.now -= 1
        self.assertFalse(service.record_receipt(receipt))
        self.now += 1
        self.assertTrue(service.record_receipt(receipt))
        service.register(PHONE, TOKEN)
        self.assertEqual(service.delivered_slots(INCIDENT), (1,))
        service.register(PHONE, NEW_TOKEN)
        service.register(PHONE, TOKEN)
        self.assertFalse(service.record_receipt(receipt))
        self.assertEqual(service.delivered_slots(INCIDENT), ())
        self.assertEqual(service.sent_slots(INCIDENT), ())
        self.assertEqual(service.send_alert(INCIDENT, 1), 0)
        self.assertEqual(service.send_alert(INCIDENT, 2), 1)
        self.now += 120
        self.assertFalse(service.record_receipt(self.calls[-1][2]["printowl_receipt"]))
        self.assertEqual(service.send_alert(INCIDENT, 3), 1)
        new_receipt = self.calls[-1][2]["printowl_receipt"]
        self.assertTrue(service.unregister(PHONE))
        service.register(PHONE, TOKEN)
        self.assertFalse(service.record_receipt(new_receipt))
        self.assertEqual(service.delivered_slots(INCIDENT), ())

    def test_current_legacy_registration_stays_usable_after_additive_migration(self):
        service = self.service()
        self.sidecar.mkdir(mode=0o700)
        with closing(sqlite3.connect(service.path)) as legacy, legacy:
            legacy.execute("CREATE TABLE recipient (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), "
                           "id TEXT NOT NULL, token TEXT NOT NULL, scope TEXT NOT NULL)")
            legacy.execute("INSERT INTO recipient VALUES (1, ?, ?, ?)", (PHONE, TOKEN, service.scope))
        service.path.chmod(0o600)
        self.assertTrue(service.has_subscriptions())
        self.assertEqual(service.send_alert(INCIDENT, 1), 1)
        receipt = self.calls[-1][2]["printowl_receipt"]
        self.assertTrue(service.record_receipt(receipt))
        with closing(sqlite3.connect(service.path)) as legacy, legacy:
            legacy.execute("INSERT INTO recipient VALUES (1, ?, ?, ?) ON CONFLICT(singleton) DO UPDATE SET "
                           "token=excluded.token, scope=excluded.scope", (PHONE, NEW_TOKEN, service.scope))
        self.assertEqual(service.delivered_slots(INCIDENT), ())

    def test_only_apple_host_fixed_http2_transport_and_provider_signature(self):
        with patch("guardian.native_push.httpx.Client") as client:
            connection = client.return_value
            connection.stream.return_value.__enter__.return_value.status_code = 200
            service = native_push.NativePush.from_config(self.config_path, self.sidecar, clock=lambda: self.now)
            self.addCleanup(service.close)
            client.assert_called_once_with(http1=False, http2=True, trust_env=False, follow_redirects=False, timeout=5)
            service.register(PHONE, TOKEN)
            self.assertEqual(service.send_alert(INCIDENT, 1), 1)
            self.assertEqual(service.send_alert(INCIDENT, 2), 1)
            call = connection.stream.call_args
            self.assertEqual(call.args, ("POST", f"https://api.sandbox.push.apple.com/3/device/{TOKEN}"))
            header, claims, signature = call.kwargs["headers"]["authorization"].split()[1].split(".")
            self.assertEqual(connection.stream.call_args_list[0].kwargs["headers"]["authorization"],
                             call.kwargs["headers"]["authorization"])
        def decode(value):
            return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        self.assertEqual(json.loads(decode(header)), {"alg": "ES256", "kid": KEY})
        self.assertEqual(json.loads(decode(claims)), {"iss": TEAM, "iat": self.now})
        raw = decode(signature)
        der = native_push.utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        self.private.public_key().verify(der, f"{header}.{claims}".encode("ascii"),
                                         native_push.ec.ECDSA(native_push.hashes.SHA256()))

    def test_configuration_scope_and_private_local_paths(self):
        service = self.service()
        service.register(PHONE, TOKEN)
        self.config["environment"] = "production"
        self.save_config()
        production = self.service()
        self.assertFalse(production.has_subscriptions())
        production.register(PHONE, NEW_TOKEN)
        self.assertFalse(service.has_subscriptions())
        self.assertTrue(production.has_subscriptions())
        self.config["private_key"] = "../developer.p8"
        self.save_config()
        with self.assertRaises(ValueError):
            self.service()
        if os.name == "posix":
            self.config_path.chmod(0o644)
            with self.assertRaises(OSError):
                self.service()
