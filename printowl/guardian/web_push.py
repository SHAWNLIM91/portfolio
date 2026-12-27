"""Opt-in Web Push for one home-screen installation on the authenticated remote server."""

import base64
import copy
import hashlib
import json
import os
import re
import sqlite3
from urllib.parse import urlsplit

from guardian.native_push import (DevicePush, RegistrationLimitError, TestRateLimitError,
                                  _b64, _json, _RECEIPT_WINDOW, httpx, supported)

if supported():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF


_ROOT = "/api/v1/webpush/"
WRITE_PATHS = frozenset(_ROOT + name for name in ("register", "unregister", "test", "receipt"))
# A subscription is user input. Only browser push services may receive outbound requests.
_PROVIDERS = {"web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com"}
_CONTACT = "https://github.com/SHAWNLIM91/portfolio"
_MAINTENANCE = "정비 시기가 됐습니다. printowl 정비 탭을 확인하세요."


def _decode(value, size):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("expected a base64url push key")
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(decoded) != size or _b64(decoded).decode("ascii") != value:
        raise ValueError("invalid push key")
    return decoded


def _subscription(data):
    if not isinstance(data, dict) or set(data) - {"endpoint", "expirationTime", "keys"}:
        raise ValueError("invalid push subscription")
    endpoint, keys = data.get("endpoint"), data.get("keys")
    if not isinstance(endpoint, str) or not re.fullmatch(r"https://[a-z0-9.]+/[A-Za-z0-9_:/=-]{1,2048}", endpoint):
        raise ValueError("invalid push endpoint")
    if urlsplit(endpoint).netloc not in _PROVIDERS:
        raise ValueError("unsupported push provider")
    if not isinstance(keys, dict) or set(keys) != {"auth", "p256dh"}:
        raise ValueError("invalid push keys")
    auth = _decode(keys["auth"], 16)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _decode(keys["p256dh"], 65))
    return endpoint, auth, public


def _point(public):
    return public.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _encrypt(payload, auth, public):
    # RFC 8291 §§3–4. One aes128gcm record with a fresh sender key and salt per message.
    sender = ec.generate_private_key(ec.SECP256R1())
    sender_point = _point(sender.public_key())
    shared = sender.exchange(ec.ECDH(), public)
    context = b"WebPush: info\x00" + _point(public) + sender_point
    material = HKDF(hashes.SHA256(), 32, auth, context).derive(shared)
    salt = os.urandom(16)
    key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(material)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(material)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(sender_point)]) + sender_point
    return header + AESGCM(key).encrypt(nonce, payload + b"\x02", None)


def _authorization(key, public_key, endpoint, now):
    # RFC 8292. The signing key is distinct from the ephemeral encryption key.
    claims = {"aud": "https://" + urlsplit(endpoint).netloc, "exp": now + 3600, "sub": _CONTACT}
    message = _b64(_json({"typ": "JWT", "alg": "ES256"})) + b"." + _b64(_json(claims))
    r, s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    signature = _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return "vapid t=" + (message + b"." + signature).decode("ascii") + ", k=" + public_key


class WebPush(DevicePush):
    """Reuse single-device claims and receipts in a dedicated owner-only database."""

    accepted_statuses = (201, 202)
    expired_statuses = (404, 410)

    @classmethod
    def open(cls, directory, *, client=None, clock=None, sleep=None):
        if not supported():
            return None
        return cls(directory, client=client, clock=clock, sleep=sleep)

    def __init__(self, directory, *, client, clock, sleep):
        super().__init__(directory, clock=clock, sleep=sleep)
        self._initialize()
        with self._database(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS vapid (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
                       "private_key BLOB NOT NULL)")
            row = db.execute("SELECT private_key FROM vapid WHERE singleton=1").fetchone()
            if row:
                self._key = serialization.load_der_private_key(row[0], password=None)
                if not isinstance(self._key, ec.EllipticCurvePrivateKey) or not isinstance(self._key.curve, ec.SECP256R1):
                    raise ValueError("invalid VAPID key")
            else:
                self._key = ec.generate_private_key(ec.SECP256R1())
                encoded = self._key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption())
                db.execute("INSERT INTO vapid VALUES(1, ?)", (encoded,))
        self.public_key = _b64(_point(self._key.public_key())).decode("ascii")
        self.scope = "webpush:" + self.public_key
        self.printer_id = "main"
        self._client = client or httpx.Client(http2=True, timeout=5, trust_env=False, follow_redirects=False)

    def close(self):
        self._client.close()

    def for_printer(self, printer_id):
        if not re.fullmatch(r"main|p1s-[a-f0-9]{16}", printer_id):
            raise ValueError("invalid printer")
        # Share the initialized transport and registration, bind only this call's printer.
        channel = copy.copy(self)
        channel.printer_id = printer_id
        return channel

    def _incident_key(self, incident_id):
        return incident_id + "/" + self.printer_id

    def _test_key(self, bucket):
        # Give each test a separate receipt in the shared one-to-six-slot schema.
        return f"test/{bucket}", 1

    def register(self, registration_id, subscription):
        endpoint, auth, public = _subscription(subscription)
        canonical = {"endpoint": endpoint, "keys": {"p256dh": _b64(_point(public)).decode("ascii"),
                                                     "auth": _b64(auth).decode("ascii")}}
        return self._save_registration(registration_id, _json(canonical).decode("ascii"))

    def reset_registration(self, expected_hash):
        if not isinstance(expected_hash, str) or not re.fullmatch("[a-f0-9]{64}", expected_hash):
            raise ValueError("invalid registration hash")
        with self._database(write=True) as db:
            current = self._recipient(db)
            if not current or _registration_hash(current) != expected_hash:
                return False
            db.execute("DELETE FROM recipient WHERE singleton=1")
            return True

    def registration_status(self):
        with self._database() as db:
            db.execute("BEGIN")
            recipient = self._recipient(db)
            if not recipient:
                return None, None, None
            registration_id, _, generation = recipient

            def latest(is_test):
                row = db.execute(
                    "SELECT a.created_at, a.outcome, d.received_at, a.incident_id, a.slot "
                    "FROM delivery_receipts AS d JOIN attempts AS a USING (id, scope, incident_id, slot) "
                    "WHERE d.id=? AND d.scope=? AND d.generation=? AND (a.incident_id LIKE 'test/%')=? "
                    "ORDER BY a.created_at DESC, a.rowid DESC LIMIT 1",
                    (registration_id, self.scope, generation, is_test),
                ).fetchone()
                if not row:
                    return None
                at, outcome, received_at, incident, slot = row
                return {"at": at, "outcome": outcome, "received_at": received_at,
                        "printer_id": None if is_test else incident.rsplit("/", 1)[-1], "slot": slot}

            return _registration_hash(recipient), latest(True), latest(False)

    def send_maintenance(self, token, *, current):
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
            raise ValueError("invalid maintenance token")
        return bool(self._send_once("service-" + token, 1, _MAINTENANCE, current=current))

    def _post(self, token, incident_id, slot, message, receipt, now):
        endpoint, auth, public = _subscription(json.loads(token))
        payload = {"title": "printowl", "body": message,
                   "printer_id": None if incident_id.startswith("test/") else self.printer_id,
                   "section": "maintenance" if incident_id.startswith("service-") else "print"}
        if receipt:
            payload["receipt"] = receipt
        headers = {"Authorization": _authorization(self._key, self.public_key, endpoint, now),
                   "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                   "TTL": str(_RECEIPT_WINDOW), "Urgency": "high"}
        body = _encrypt(_json(payload), auth, public)
        with self._client.stream("POST", endpoint, headers=headers, content=body) as response:
            return response.status_code


def _registration_hash(recipient):
    return hashlib.sha256(recipient[0].encode("ascii")).hexdigest()


def status(service):
    digest, test, alert = service.registration_status() if service else (None, None, None)
    return {"configured": service is not None, "public_key": service.public_key if service else None,
            "registered": digest is not None, "registration_hash": digest, "last_test": test, "last_alert": alert}


def action(service, path, data):
    """Called only after same-origin, Tailscale owner and JSON checks."""
    if service is None:
        return 503
    if path not in WRITE_PATHS or not isinstance(data, dict):
        return 400
    try:
        if path == _ROOT + "receipt":
            if set(data) != {"receipt"}:
                return 400
            return 200 if service.record_receipt(data["receipt"]) else 404
        if path == _ROOT + "register":
            if set(data) != {"registration_id", "subscription"}:
                return 400
            service.register(data["registration_id"], data["subscription"])
        elif path == _ROOT + "unregister" and set(data) == {"registration_hash"}:
            return 200 if service.reset_registration(data["registration_hash"]) else 409
        elif set(data) != {"registration_id"}:
            return 400
        elif path == _ROOT + "unregister":
            service.unregister(data["registration_id"])
        elif not service.test(data["registration_id"], delay=7):
            return 502
    except ValueError:
        return 400
    except RegistrationLimitError:
        return 409
    except LookupError:
        return 404
    except TestRateLimitError:
        return 429
    except (OSError, sqlite3.Error):
        return 503
    return 200
