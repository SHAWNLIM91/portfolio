"""AT-30/31/32/37. Simulated browser and push provider, no network or printer."""

import base64
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from guardian import web_push as push
from guardian.push_monitor import watch_push


PHONE = "9a3dcbed-b123-4948-9020-1b08a82a9b6e"
OTHER = "91cde31c-7800-4fd9-a12d-77201272b21a"
INCIDENT = "vision-loose-" + "a" * 24
SECOND = "p1s-" + "1" * 16
ROOT = "/api/v1/webpush/"


def encode(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class PushUnavailableTests(unittest.TestCase):
    def test_without_optional_libraries(self):
        with patch.object(push, "supported", return_value=False):
            self.assertIsNone(push.WebPush.open("unavailable"))
        self.assertFalse(push.status(None)["configured"])
        self.assertEqual(push.action(None, ROOT + "register", {}), 503)


@unittest.skipUnless(push.supported(), "install the optional push dependencies")
class WebPushTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "state"
        self.phone = push.ec.generate_private_key(push.ec.SECP256R1())
        self.point = self.phone.public_key().public_bytes(push.serialization.Encoding.X962,
                                                          push.serialization.PublicFormat.UncompressedPoint)
        self.auth = b"example-auth-key"
        self.sub = {"endpoint": "https://web.push.apple.com/example-endpoint", "expirationTime": None,
                    "keys": {"p256dh": encode(self.point), "auth": encode(self.auth)}}
        self.requests = []
        self.messages = []
        self.provider_status = 201
        self.now = 1_800_000_000
        self.delays = []
        self.service = self.open()

    def open(self):
        client = push.httpx.Client(transport=push.httpx.MockTransport(self.provider))
        self.addCleanup(client.close)
        return push.WebPush.open(self.root, client=client, clock=lambda: self.now, sleep=self.delays.append)

    def provider(self, request):
        self.requests.append(request)
        self.messages.append(self.decrypt(request.content))
        return push.httpx.Response(self.provider_status)

    def decrypt(self, body):
        # Browser side of RFC 8291, deriving each component using the expanded HMAC steps.
        salt = body[:16]
        self.assertEqual(int.from_bytes(body[16:20], "big"), 4096)
        self.assertEqual(body[20], 65)
        point = body[21:86]
        sender = push.ec.EllipticCurvePublicKey.from_encoded_point(push.ec.SECP256R1(), point)
        shared = self.phone.exchange(push.ec.ECDH(), sender)
        secret = hmac.digest(self.auth, shared, "sha256")
        material = hmac.digest(secret, b"WebPush: info\0" + self.point + point + b"\1", "sha256")
        prk = hmac.digest(salt, material, "sha256")
        key = hmac.digest(prk, b"Content-Encoding: aes128gcm\0\1", "sha256")[:16]
        nonce = hmac.digest(prk, b"Content-Encoding: nonce\0\1", "sha256")[:12]
        payload = push.AESGCM(key).decrypt(nonce, body[86:], None)
        self.assertEqual(payload[-1], 2)
        return json.loads(payload[:-1])

    def action(self, name, **data):
        return push.action(self.service, ROOT + name, data)

    def test_provider_vapid_signature_encrypted_message_and_receipt_across_restart(self):
        self.assertFalse(push.status(self.service)["registered"])
        self.assertEqual(self.action("register", registration_id=PHONE, subscription=self.sub), 200)
        state = push.status(self.service)
        self.assertEqual(state["registration_hash"], hashlib.sha256(PHONE.encode()).hexdigest())
        self.assertNotIn(PHONE, json.dumps(state))
        self.assertNotIn("endpoint", json.dumps(state))
        restarted = self.open()
        self.assertEqual(state, push.status(restarted))
        self.assertEqual(restarted.send_alert(INCIDENT, 1), 1)
        self.assertEqual(self.service.send_alert(INCIDENT, 1), 0)
        request, = self.requests
        self.assertEqual(str(request.url), self.sub["endpoint"])
        self.assertEqual(request.headers["content-encoding"], "aes128gcm")
        self.assertEqual(request.headers["ttl"], "120")
        self.assertNotIn(b"printowl", request.content)
        authorization, public = request.headers["authorization"].split(", k=")
        self.assertEqual(public, state["public_key"])
        header, claims, signature = authorization.removeprefix("vapid t=").split(".")
        self.assertEqual(json.loads(decode(header))["alg"], "ES256")
        claims_data = json.loads(decode(claims))
        self.assertEqual(claims_data["aud"], "https://web.push.apple.com")
        self.assertEqual(claims_data["exp"], self.now + 3600)
        raw = decode(signature)
        der = push.utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        verifier = push.ec.EllipticCurvePublicKey.from_encoded_point(push.ec.SECP256R1(), decode(public))
        verifier.verify(der, f"{header}.{claims}".encode("ascii"), push.ec.ECDSA(push.hashes.SHA256()))
        message = self.messages[0]
        self.assertEqual(message["printer_id"], "main")
        self.assertNotIn(INCIDENT, json.dumps(message))
        self.assertEqual(self.service.sent_slots(INCIDENT), (1,))
        self.assertEqual(self.service.delivered_slots(INCIDENT), ())
        self.assertEqual(self.action("receipt", receipt=message["receipt"]), 200)
        self.assertEqual(restarted.delivered_slots(INCIDENT), (1,))
        self.now += 120
        self.assertEqual(self.action("receipt", receipt=message["receipt"]), 404)

    def test_owner_controls_one_device_and_test_receipt_is_separate(self):
        self.assertEqual(self.action("test", registration_id=PHONE), 404)
        self.service.register(PHONE, self.sub)
        self.assertEqual(self.action("register", registration_id=OTHER, subscription=self.sub), 409)
        self.assertEqual(self.action("test", registration_id=PHONE), 200)
        self.assertEqual(self.delays, [7])
        self.assertEqual(self.action("test", registration_id=PHONE), 429)
        self.assertIsNone(self.messages[0]["printer_id"])
        self.assertIsNone(push.status(self.service)["last_test"]["received_at"])
        self.assertEqual(self.action("receipt", receipt=self.messages[0]["receipt"]), 200)
        state = push.status(self.open())
        self.assertIsNone(state["last_alert"])
        self.assertEqual(state["last_test"], {"at": self.now, "outcome": "accepted",
                                              "received_at": self.now, "slot": 1, "printer_id": None})
        self.assertEqual(self.action("unregister", registration_id=OTHER), 200)
        self.assertTrue(self.service.has_subscriptions())
        self.assertEqual(self.action("unregister", registration_id=PHONE), 200)
        self.assertFalse(self.service.has_subscriptions())
        self.assertEqual(self.service.send_alert(INCIDENT, 1), 0)

    def test_owner_reset_requires_current_hash_and_cannot_delete_replacement(self):
        self.service.register(PHONE, self.sub)
        digest = push.status(self.service)["registration_hash"]
        self.assertEqual(self.action("unregister", registration_hash="bad"), 400)
        self.assertEqual(self.action("unregister", registration_hash="f" * 64), 409)
        self.assertTrue(self.service.has_subscriptions())
        self.assertEqual(self.action("unregister", registration_hash=digest), 200)
        self.assertFalse(self.service.has_subscriptions())
        self.service.register(OTHER, self.sub)
        self.assertEqual(self.action("unregister", registration_hash=digest), 409)
        self.assertTrue(self.service.has_subscriptions())

    def test_malformed_keys_and_arbitrary_endpoints_never_reach_transport(self):
        for url in ("https://127.0.0.1/device", "http://web.push.apple.com/device",
                    "https://web.push.apple.com:8080/x", "https://web.push.apple.com.invalid/device",
                    "https://web.push.apple.com@localhost/test", "https://web.push.apple.com/device#fragment"):
            with self.subTest(url=url):
                self.assertEqual(self.action("register", registration_id=PHONE,
                                             subscription=dict(self.sub, endpoint=url)), 400)
        for key in ({"auth": "A"}, {"auth": "!"}, {"p256dh": encode(bytes(65))}):
            sub = dict(self.sub, keys={**self.sub["keys"], **key})
            self.assertEqual(self.action("register", registration_id=PHONE, subscription=sub), 400)
        self.assertEqual(self.action("test", registration_id=PHONE, extra=True), 400)
        self.assertFalse(self.service.has_subscriptions())
        self.assertFalse(self.requests)

    def test_rejection_expiry_and_subscription_rotation(self):
        self.service.register(PHONE, self.sub)
        self.provider_status = 403
        self.assertEqual(self.service.send_alert(INCIDENT, 1), 0)
        self.assertEqual(self.action("receipt", receipt=self.messages[0]["receipt"]), 404)
        self.provider_status = 201
        self.assertEqual(self.service.send_alert(INCIDENT, 2), 1)
        self.service.register(PHONE, dict(self.sub, endpoint="https://fcm.googleapis.com/fcm/send/updated:abc"))
        self.assertEqual(self.action("receipt", receipt=self.messages[1]["receipt"]), 404)
        self.assertEqual(self.service.sent_slots(INCIDENT), ())
        self.provider_status = 410
        self.assertEqual(self.service.send_alert(INCIDENT, 3), 0)
        self.assertFalse(self.service.has_subscriptions())

    def test_scheduler_isolates_provider_and_printer_and_rechecks_current_state(self):
        self.service.register(PHONE, self.sub)
        stopping = Mock()
        stopping.wait.side_effect = [False, True]
        stopping.is_set.return_value = False
        snapshot = Mock(return_value={"print": {"source": "live-lan", "job_state": "PRINTING",
                                                "status_fresh": True, "camera": {"fresh": True}},
                                      "vision": {"alert": {"id": INCIDENT, "reminder_number": 1,
                                                           "reviewed_normal": False}}})
        fleet = Mock()
        fleet.members.return_value = [Mock(printer_id=key, remote_snapshot=snapshot, link=None)
                                      for key in ("main", SECOND)]
        primary = Mock()
        primary.send_alert.side_effect = OSError()
        watch_push(primary, snapshot, stopping, fleet=fleet, web_push=self.service)
        self.assertEqual([m["printer_id"] for m in self.messages], ["main", SECOND])
        self.assertEqual(self.action("receipt", receipt=self.messages[1]["receipt"]), 200)
        channel = self.service.for_printer(SECOND)
        self.assertEqual(channel.delivered_slots(INCIDENT), (1,))
        self.assertEqual(self.service.delivered_slots(INCIDENT), ())
        conditions = iter([True, False])
        self.assertEqual(channel.send_alert(INCIDENT, 2, current=lambda: next(conditions)), 0)
        self.assertTrue(channel.send_maintenance("d" * 64, current=lambda: True))
        self.assertFalse(channel.send_maintenance("d" * 64, current=lambda: True))
        self.assertEqual(len(self.messages), 3)
        self.assertEqual(self.messages[-1]["section"], "maintenance")
        self.assertEqual(self.messages[-1]["printer_id"], SECOND)
        self.assertEqual(self.action("receipt", receipt=self.messages[-1]["receipt"]), 200)
        self.assertEqual(push.status(self.service)["last_alert"]["printer_id"], SECOND)
