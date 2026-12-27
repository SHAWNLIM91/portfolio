"""Opt-in text-only notifications via ntfy.sh for one privately shared topic."""

from contextlib import closing
import hashlib
from http import client
import json
from pathlib import Path
import re
import sqlite3
import time

from guardian.native_push import _read_private


_TOPIC = re.compile(r"printowl-[a-f0-9]{32}")
_INCIDENT = re.compile(r"vision-loose-[a-f0-9]{24}")
_ALERT = "출력물 이상이 반복 감지됐습니다. printowl에서 출력을 확인하세요."
_TEST = "printowl 잠금 화면 알림 테스트입니다."
_SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    incident TEXT, slot INTEGER, at INTEGER, outcome TEXT NOT NULL, PRIMARY KEY (incident, slot)
);
CREATE TABLE IF NOT EXISTS attempt_topics (
    incident TEXT NOT NULL, slot INTEGER NOT NULL, topic_digest TEXT NOT NULL, PRIMARY KEY (incident, slot)
);
CREATE TRIGGER IF NOT EXISTS attempt_topics_delete AFTER DELETE ON attempts BEGIN
    DELETE FROM attempt_topics WHERE incident = OLD.incident AND slot = OLD.slot;
END;
"""


class NtfyPush:
    @classmethod
    def from_config(cls, config_path, attempts_path):
        try:
            settings = json.loads(_read_private(Path(config_path), 1024))
        except FileNotFoundError:
            return None
        if not isinstance(settings, dict) or set(settings) != {"topic"}:
            raise ValueError("invalid ntfy settings")
        return cls(settings["topic"], attempts_path)

    def __init__(self, topic, attempts_path, *, clock=time.time):
        if not isinstance(topic, str) or _TOPIC.fullmatch(topic) is None:
            raise ValueError("invalid ntfy topic")
        self._topic = topic
        self._topic_digest = hashlib.sha256(topic.encode("ascii")).hexdigest()
        self._attempts_path = Path(attempts_path)
        self._clock = clock
        with closing(sqlite3.connect(self._attempts_path, timeout=5)) as db, db:
            db.executescript(_SCHEMA)

    def has_subscriptions(self):
        # This means the owner configured a topic. It provides no device receipt.
        return True

    @property
    def topic(self):
        return self._topic

    def sent_slots(self, incident):
        """Return alert slots accepted by ntfy.sh for the configured topic."""
        if not isinstance(incident, str) or _INCIDENT.fullmatch(incident) is None:
            raise ValueError("invalid ntfy incident")
        with closing(sqlite3.connect(self._attempts_path, timeout=5)) as db:
            rows = db.execute("SELECT slot FROM attempts JOIN attempt_topics USING (incident, slot) "
                              "WHERE incident = ? AND topic_digest = ? AND outcome = 'accepted' "
                              "AND slot BETWEEN 1 AND 6 ORDER BY slot", (incident, self._topic_digest))
            return tuple(row[0] for row in rows)

    def _claim(self, incident, slot):
        now = int(self._clock())
        with closing(sqlite3.connect(self._attempts_path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE at < ?", (now - 7 * 86400,))
            if incident == "test":
                db.execute("DELETE FROM attempts WHERE incident = 'test' AND at <= ?", (now - 30,))
            if db.execute("INSERT OR IGNORE INTO attempts VALUES (?, ?, ?, 'claimed')",
                          (incident, slot, now)).rowcount != 1:
                return None
            # Leave older attempts without a proven topic unscoped. They remain useful for deduplication.
            db.execute("INSERT INTO attempt_topics VALUES (?, ?, ?)", (incident, slot, self._topic_digest))
            return now

    def _deliver(self, incident, slot, message, current=None):
        claimed_at = self._claim(incident, slot)
        if claimed_at is None:
            return False
        outcome = "withdrawn"
        if current is None or current():
            try:
                with closing(client.HTTPSConnection("ntfy.sh", timeout=5)) as connection:
                    connection.request("POST", "/" + self._topic, message.encode("utf-8"), headers={
                        "Content-Type": "text/plain; charset=utf-8", "Title": "printowl", "Cache": "no",
                    })
                    with connection.getresponse() as response:
                        outcome = "accepted" if response.status == 200 else "rejected"
            except (OSError, client.HTTPException):
                outcome = "unknown"
        with closing(sqlite3.connect(self._attempts_path, timeout=5)) as db, db:
            changed = db.execute("UPDATE attempts SET outcome = ? "
                                 "WHERE incident = ? AND slot = ? AND at = ? AND outcome = 'claimed' "
                                 "AND EXISTS (SELECT 1 FROM attempt_topics AS t WHERE t.incident = attempts.incident "
                                 "AND t.slot = attempts.slot AND t.topic_digest = ?)",
                                 (outcome, incident, slot, claimed_at, self._topic_digest)).rowcount
        return changed == 1 and outcome == "accepted"

    def send_monitor(self, token, *, current, reason=None):
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
            raise ValueError("invalid monitor incident")
        from guardian.push_monitor import monitor_message
        message = monitor_message(reason)
        return self._deliver("monitor-" + token, 1, message, current)

    def send_alert(self, incident, slot, *, current=None):
        if not isinstance(incident, str) or _INCIDENT.fullmatch(incident) is None or type(slot) is not int or not 1 <= slot <= 6:
            raise ValueError("invalid ntfy incident or slot")
        if current is not None and not current():
            return False
        return self._deliver(incident, slot, _ALERT, current=current)

    def send_maintenance(self, token, *, current):
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
            raise ValueError("invalid maintenance token")
        return self._deliver("service-" + token, 1, "정비 시기가 됐습니다. printowl 정비 탭을 확인하세요.", current)

    def test(self):
        return self._deliver("test", 0, _TEST)
