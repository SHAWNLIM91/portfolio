"""Durable single-device notifications and the native Apple APNs provider."""

from __future__ import annotations

import base64
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
from threading import Lock
import time

try:
    import h2  # Included by httpx[http2], including in the frozen Mac build.
    import httpx
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
except ImportError:
    httpx = None


_APPLE = {"development": "https://api.sandbox.push.apple.com", "production": "https://api.push.apple.com"}
_APPLE_ID = re.compile(r"[A-Z0-9]{10}")
_TOPIC = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PRIVATE_KEY_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}\.p8")
_DEVICE_TOKEN = re.compile(r"(?:[a-f0-9]{2}){1,128}")
_REGISTRATION_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_INCIDENT_ID = re.compile(r"vision-loose-[a-f0-9]{24}")
_RECEIPT = re.compile(r"[a-f0-9]{64}")
_TEST_INTERVAL = 30
_RECEIPT_WINDOW = 120
_ATTEMPT_RETENTION = 7 * 86400
_TEST_MESSAGE = "잠금 화면 알림 테스트입니다."
_VISION_MESSAGE = "출력물 이상이 반복 감지됐습니다. 출력을 확인하세요."

_SCHEMA = """
CREATE TABLE IF NOT EXISTS recipient (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    id TEXT NOT NULL, token TEXT NOT NULL, scope TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    id TEXT NOT NULL, scope TEXT NOT NULL, incident_id TEXT NOT NULL, slot INTEGER NOT NULL,
    created_at INTEGER NOT NULL, outcome TEXT NOT NULL,
    PRIMARY KEY (id, scope, incident_id, slot)
);
CREATE TABLE IF NOT EXISTS recipient_generation (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1), generation TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS recipient_generation_insert AFTER INSERT ON recipient BEGIN
    INSERT INTO recipient_generation VALUES (NEW.singleton, lower(hex(randomblob(16))))
    ON CONFLICT(singleton) DO UPDATE SET generation = excluded.generation;
END;
CREATE TRIGGER IF NOT EXISTS recipient_generation_update AFTER UPDATE ON recipient
WHEN OLD.id != NEW.id OR OLD.token != NEW.token OR OLD.scope != NEW.scope BEGIN
    UPDATE recipient_generation SET generation = lower(hex(randomblob(16))) WHERE singleton = NEW.singleton;
END;
CREATE TRIGGER IF NOT EXISTS recipient_generation_delete AFTER DELETE ON recipient BEGIN
    DELETE FROM recipient_generation WHERE singleton = OLD.singleton;
END;
INSERT OR IGNORE INTO recipient_generation SELECT singleton, lower(hex(randomblob(16))) FROM recipient;
CREATE TABLE IF NOT EXISTS delivery_receipts (
    digest TEXT PRIMARY KEY, id TEXT NOT NULL, scope TEXT NOT NULL, generation TEXT NOT NULL,
    incident_id TEXT NOT NULL, slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 6),
    expires_at INTEGER NOT NULL, received_at INTEGER,
    UNIQUE (id, scope, generation, incident_id, slot)
);
"""


class RegistrationLimitError(RuntimeError):
    """A different iPhone is already registered."""


class TestRateLimitError(RuntimeError):
    """A test notification was recently attempted for this registration."""


def supported():
    return httpx is not None


def _match(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _registration_id(value):
    if not _match(value, _REGISTRATION_ID):
        raise ValueError("invalid push registration identity")
    return value


def _check_private(info, kind):
    if not kind(info.st_mode) or (os.name == "posix" and
                                 (info.st_mode & 0o077 or info.st_uid != os.geteuid())):
        raise OSError("Push credentials and state require an owner-only path")


def _open_private(path, flags):
    if path.is_symlink():
        raise OSError("Push paths cannot be symlinks")
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        _check_private(os.fstat(fd), stat.S_ISREG)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _read_private(path, limit):
    with os.fdopen(_open_private(path, os.O_RDONLY), "rb") as handle:
        content = handle.read(limit + 1)
    if len(content) > limit:
        raise ValueError("APNs credential file exceeds its expected size")
    return content


def _json(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def _provider_token(key, team_id, key_id, now):
    message = b".".join((_b64(_json({"alg": "ES256", "kid": key_id})),
                         _b64(_json({"iss": team_id, "iat": now}))))
    r, s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    return b".".join((message, _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big")))).decode("ascii")


class _Transport:
    def __init__(self, environment, team_id, key_id, private_key):
        self.origin = _APPLE[environment]
        self.team_id, self.key_id, self.private_key = team_id, key_id, private_key
        self.client = httpx.Client(http1=False, http2=True, trust_env=False, follow_redirects=False, timeout=5)
        self.auth_lock = Lock()
        self.token = ""
        self.issued_at = None

    def send(self, token, headers, body, now):
        with self.auth_lock:
            if self.issued_at is None or not 0 <= now - self.issued_at < 2700:
                self.token = _provider_token(self.private_key, self.team_id, self.key_id, now)
                self.issued_at = now
            authorization = "bearer " + self.token
        with self.client.stream("POST", f"{self.origin}/3/device/{token}",
                                headers={**headers, "authorization": authorization}, content=body) as response:
            return response.status_code

    def close(self):
        self.client.close()


class DevicePush:
    """Share one-device registration, claims and receipt validation across transports."""

    def __init__(self, directory, *, clock, sleep):
        self.directory = Path(directory)
        self.path = self.directory / "registrations.sqlite3"
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.lock = Lock()
        self.ready = False

    def _initialize(self):
        with self.lock:
            if self.ready:
                return
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check_private(self.directory.lstat(), stat.S_ISDIR)
            os.close(_open_private(self.path, os.O_CREAT | os.O_RDWR))
            with self._database() as db:
                db.executescript(_SCHEMA)
            self.ready = True

    @contextmanager
    def _database(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _save_registration(self, registration_id, token):
        registration_id = _registration_id(registration_id)
        self._initialize()
        with self._database(write=True) as db:
            current = db.execute("SELECT id FROM recipient WHERE singleton = 1").fetchone()
            if current and current[0] != registration_id:
                raise RegistrationLimitError("One device is already registered")
            db.execute("INSERT INTO recipient VALUES (1, ?, ?, ?) ON CONFLICT(singleton) DO UPDATE SET "
                       "token=excluded.token, scope=excluded.scope", (registration_id, token, self.scope))
        return True

    def unregister(self, registration_id):
        registration_id = _registration_id(registration_id)
        self._initialize()
        with self._database(write=True) as db:
            return db.execute("DELETE FROM recipient WHERE id = ?", (registration_id,)).rowcount == 1

    def has_subscriptions(self):
        if not self.path.is_file():
            return False
        self._initialize()
        with self._database() as db:
            return self._recipient(db) is not None

    def _recipient(self, db):
        return db.execute("SELECT r.id, r.token, g.generation FROM recipient AS r "
                          "JOIN recipient_generation AS g USING (singleton) WHERE r.singleton = 1 AND r.scope = ?",
                          (self.scope,)).fetchone()

    def record_receipt(self, receipt):
        """Record an authenticated receipt for the current registration's live delivery attempt."""
        if not _match(receipt, _RECEIPT):
            raise ValueError("invalid push receipt")
        if not self.path.is_file():
            return False
        self._initialize()
        digest = hashlib.sha256(receipt.encode("ascii")).hexdigest()
        now = int(self.clock())
        with self._database(write=True) as db:
            recipient = self._recipient(db)
            if not recipient:
                return False
            registration_id, _, generation = recipient
            return db.execute(
                "UPDATE delivery_receipts SET received_at = COALESCE(received_at, ?) "
                "WHERE digest = ? AND id = ? AND scope = ? AND generation = ? AND ? < expires_at "
                "AND expires_at <= ? AND EXISTS (SELECT 1 FROM attempts AS a "
                "WHERE a.id = delivery_receipts.id AND a.scope = delivery_receipts.scope "
                "AND a.incident_id = delivery_receipts.incident_id AND a.slot = delivery_receipts.slot "
                "AND a.outcome IN ('claimed', 'accepted'))",
                (now, digest, registration_id, self.scope, generation, now, now + _RECEIPT_WINDOW),
            ).rowcount == 1

    def sent_slots(self, incident_id):
        """Require provider acceptance of an alert dispatched to the current registration."""
        return self._accepted_slots(incident_id, require_receipt=False)

    def delivered_slots(self, incident_id):
        """Require provider acceptance and a timely receipt from the current registered device."""
        return self._accepted_slots(incident_id, require_receipt=True)

    def _accepted_slots(self, incident_id, *, require_receipt):
        if not _match(incident_id, _INCIDENT_ID):
            raise ValueError("invalid Vision incident")
        incident_id = self._incident_key(incident_id)
        if not self.path.is_file():
            return ()
        self._initialize()
        with self._database() as db:
            rows = db.execute(
                "SELECT d.slot FROM delivery_receipts AS d JOIN attempts AS a USING (id, scope, incident_id, slot) "
                "JOIN recipient AS r USING (id, scope) JOIN recipient_generation AS g USING (singleton) "
                "WHERE d.scope = ? AND d.incident_id = ? AND d.generation = g.generation "
                "AND a.outcome = 'accepted' AND (? = 0 OR d.received_at IS NOT NULL) ORDER BY d.slot",
                (self.scope, incident_id, require_receipt),
            )
            return tuple(row[0] for row in rows)

    def _test_key(self, bucket):
        return "test", bucket

    def test(self, registration_id, *, delay=0):
        registration_id = _registration_id(registration_id)
        if type(delay) is not int or not 0 <= delay <= 7:
            raise ValueError("test delay must be between 0 and 7 seconds")
        self._initialize()
        now = int(self.clock())
        incident_id, slot = self._test_key(now // _TEST_INTERVAL)
        with self._database(write=True) as db:
            recipient = self._recipient(db)
            if not recipient or recipient[0] != registration_id:
                raise LookupError("Device is not registered")
            previous = db.execute("SELECT MAX(created_at) FROM attempts WHERE id = ? AND scope = ? "
                                  "AND (incident_id = 'test' OR incident_id LIKE 'test/%')",
                                  (registration_id, self.scope)).fetchone()[0]
            if (previous is not None and now - previous < _TEST_INTERVAL
                    or not self._claim(db, recipient[0], incident_id, slot, now)):
                raise TestRateLimitError("recent push test attempt")
        if delay:
            self.sleep(delay)
        return self._deliver(recipient, incident_id, slot, _TEST_MESSAGE)

    def send_monitor(self, token, *, current, reason=None):
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
            raise ValueError("invalid monitor incident")
        from guardian.push_monitor import monitor_message
        message = monitor_message(reason)
        return self._send_once("monitor-" + token, 1, message, current=current)

    def send_alert(self, incident_id, slot, *, current=None):
        """Attempt a slot once, including across worker and process restarts."""
        if not _match(incident_id, _INCIDENT_ID) or type(slot) is not int or not 1 <= slot <= 6:
            raise ValueError("invalid Vision incident or reminder slot")
        return self._send_once(incident_id, slot, _VISION_MESSAGE, current=current)

    def _incident_key(self, incident_id):
        return incident_id

    def _send_once(self, incident_id, slot, message, *, current):
        if current is not None and not current():
            return 0
        incident_id = self._incident_key(incident_id)
        self._initialize()
        with self._database(write=True) as db:
            recipient = self._recipient(db)
            if not recipient or not self._claim(db, recipient[0], incident_id, slot, int(self.clock())):
                return 0
        return int(self._deliver(recipient, incident_id, slot, message, current=current))

    def _claim(self, db, registration_id, incident_id, slot, now):
        db.execute("DELETE FROM attempts WHERE created_at < ?", (now - _ATTEMPT_RETENTION,))
        db.execute("DELETE FROM delivery_receipts WHERE expires_at < ?", (now - _ATTEMPT_RETENTION,))
        return db.execute("INSERT OR IGNORE INTO attempts VALUES (?, ?, ?, ?, ?, 'claimed')",
                          (registration_id, self.scope, incident_id, slot, now)).rowcount == 1

    def _deliver(self, recipient, incident_id, slot, message, *, current=None):
        registration_id, token, generation = recipient
        now = int(self.clock())
        expires_at = now + _RECEIPT_WINDOW
        receipt = None
        needs_receipt = incident_id != "test"
        with self._database(write=needs_receipt) as db:
            latest = self._recipient(db)
            if latest == recipient and needs_receipt:
                receipt = secrets.token_hex(32)
                digest = hashlib.sha256(receipt.encode("ascii")).hexdigest()
                db.execute("INSERT INTO delivery_receipts VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                           (digest, registration_id, self.scope, generation, incident_id, slot, expires_at))
        status = None
        if latest != recipient or (current is not None and not current()):
            outcome = "withdrawn"
        else:
            try:
                status = self._post(token, incident_id, slot, message, receipt, now)
            except (OSError, httpx.HTTPError):
                outcome = "unknown"
            else:
                outcome = "accepted" if status in self.accepted_statuses else "rejected"
        with self._database(write=True) as db:
            if status in self.expired_statuses and self._recipient(db) == recipient:
                db.execute("DELETE FROM recipient WHERE id = ? AND token = ? AND scope = ?",
                           (registration_id, token, self.scope))
            db.execute("UPDATE attempts SET outcome = ? WHERE id = ? AND scope = ? AND incident_id = ? AND slot = ?",
                       (outcome, registration_id, self.scope, incident_id, slot))
        return outcome == "accepted"


class NativePush(DevicePush):
    """Local APNs configuration and durable one-phone delivery-attempt state."""

    accepted_statuses = (200,)
    expired_statuses = (410,)

    @classmethod
    def from_config(cls, config_path, state_directory, *, sender=None, clock=None, sleep=None):
        config_path = Path(config_path)
        try:
            raw = _read_private(config_path, 4096)
        except FileNotFoundError:
            return None
        if not supported():
            raise RuntimeError("native push dependencies are unavailable")
        config = json.loads(raw)
        if not isinstance(config, dict) or set(config) != {"team_id", "key_id", "topic", "environment", "private_key"}:
            raise ValueError("invalid APNs configuration")
        team, key_id, topic, environment, filename = (config[key] for key in
                                                      ("team_id", "key_id", "topic", "environment", "private_key"))
        if (not _match(team, _APPLE_ID) or not _match(key_id, _APPLE_ID) or not _match(topic, _TOPIC)
                or len(topic) > 255 or environment not in ("development", "production")
                or not _match(filename, _PRIVATE_KEY_NAME)):
            raise ValueError("invalid APNs configuration values")
        key = serialization.load_pem_private_key(_read_private(config_path.with_name(filename), 4096), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError("APNs requires a P-256 signing key")
        return cls(state_directory, team, key_id, topic, environment, key, sender=sender, clock=clock, sleep=sleep)

    def __init__(self, directory, team, key_id, topic, environment, key, *, sender, clock, sleep):
        super().__init__(directory, clock=clock, sleep=sleep)
        self.topic = topic
        self.scope = f"{team}:{topic}:{environment}"
        self.transport = None if sender is not None else _Transport(environment, team, key_id, key)
        self.sender = sender if sender is not None else self.transport.send

    def close(self):
        if self.transport is not None:
            self.transport.close()

    def register(self, registration_id, token):
        if not _match(token, _DEVICE_TOKEN):
            raise ValueError("invalid APNs device token")
        return self._save_registration(registration_id, token)

    def _post(self, token, incident_id, slot, message, receipt, now):
        collapse_id = hashlib.sha256(f"{incident_id}:{slot}".encode("ascii")).hexdigest()
        expires_at = now + _RECEIPT_WINDOW
        headers = {"apns-topic": self.topic, "apns-push-type": "alert", "apns-priority": "10",
                   "apns-expiration": str(expires_at), "apns-collapse-id": collapse_id,
                   "content-type": "application/json"}
        payload = {"aps": {"alert": {"title": "printowl", "body": message}, "sound": "default"}}
        if receipt:
            payload["aps"]["mutable-content"] = 1
            payload["printowl_receipt"] = receipt
        return self.sender(token, headers, _json(payload), now)
