"""Scenario catalogue with bundled demos, local development replay and live input."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
from pathlib import Path

from print_guardian import mock_document, timestamp


PACKAGE = Path(__file__).resolve().parent
FIXTURES = PACKAGE / "fixtures"
MOCK_CLOCK = datetime(2026, 12, 9, 1, 0, 0, tzinfo=timezone.utc)
CHECKOUT_REPLAY = PACKAGE.parent / "fixtures" / "replay" / "p1s-2026-12-08-microsd.json"
REPLAY_SCENARIOS = [
    ("replay-microsd-sample", {"title": "재생 · 합성 microSD 오류 예시", "source": "replay", "group": "재생",
                              "fixture": FIXTURES / "replay" / "microsd-sample.json"}),
]
if (PACKAGE.parent / "AGENTS.md").is_file() and CHECKOUT_REPLAY.is_file():
    REPLAY_SCENARIOS.append(
        ("replay-2026-12-08", {"title": "재생 · 2026-12-08 P1S microSD 장애", "source": "replay", "group": "재생",
                              "fixture": CHECKOUT_REPLAY}),
    )

CATALOGUE = OrderedDict([
    ("mock-ready", {"title": "모의 · 대기 중, microSD 정상", "source": "mock", "group": "정상 모의"}),
    ("mock-printing-normal", {"title": "모의 · 정상 출력 중", "source": "mock", "group": "정상 모의",
                              "fixture": FIXTURES / "mock" / "printing-normal.json"}),
    ("mock-anomaly", {"title": "모의 · 풀린 필라멘트 → 일시정지 확인", "source": "mock", "group": "이상 모의",
                      "fixture": FIXTURES / "mock" / "anomaly-loose-filament.json"}),
    ("mock-anomaly-unconfirmed", {"title": "모의 · 이상 → 전송 수락, 결과 미확인", "source": "mock",
                                  "group": "이상 모의", "fixture": FIXTURES / "mock" / "anomaly-result-unknown.json"}),
    ("mock-anomaly-send-failed", {"title": "모의 · 이상 → 전송 실패", "source": "mock", "group": "이상 모의",
                                  "fixture": FIXTURES / "mock" / "anomaly-send-failed.json"}),
    ("mock-camera-lost", {"title": "모의 · 출력 중 카메라 유실", "source": "mock", "group": "장애 모의",
                          "fixture": FIXTURES / "mock" / "camera-lost.json"}),
    ("mock-microsd-error", {"title": "모의 · microSD 오류 + 원격 접근 불가", "source": "mock", "group": "장애 모의"}),
    *REPLAY_SCENARIOS,
    ("live", {"title": "Live · 정규화 입력 (수신 경로 미검증)", "source": "live", "group": "Live"}),
    # Filled by guardian.live_link.LiveLink, never by manually posted JSON.
    ("lan", {"title": "Live · P1S LAN 직접 수신(읽기 전용)", "source": "live-lan", "group": "Live"}),
])


def _load(path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def load_scenario(name, store=None):
    """Return (document, mode, at). ``at`` is the evaluation clock or None."""
    if name not in CATALOGUE:
        raise KeyError(name)
    meta = CATALOGUE[name]
    if name == "mock-ready":
        document = mock_document("ready", MOCK_CLOCK)
        document["camera"] = {"available": True, "source": "mock", "frames": []}
    elif name == "mock-microsd-error":
        document = mock_document("microsd-error", MOCK_CLOCK)
        document["observations"][0]["job"]["id"] = "mock-job-0009"
        document["camera"] = {"available": None, "source": "mock", "frames": []}
    elif name == "lan":
        # The LAN document lives in the running LiveLink; the dashboard asks it directly.
        return None, "live", datetime.now(timezone.utc)
    elif name == "live":
        latest = store.latest_live_document() if store else None
        if latest is None:
            return None, "live", datetime.now(timezone.utc)
        document = dict(latest["document"])
        document.setdefault("source", "live")
        document.setdefault("title", meta["title"])
        document["scenario"] = "live"
        document["live_received_at"] = latest["received_at"]
        return document, "live", datetime.now(timezone.utc)
    else:
        document = _load(meta["fixture"])

    document.setdefault("scenario", name)
    document.setdefault("title", meta["title"])
    document.setdefault("source", meta["source"])
    document.setdefault("device_id", "p1s-mock" if meta["source"] == "mock" else "p1s-replay")
    if meta["source"] == "replay":
        at = timestamp(document.get("at")) if document.get("at") else None
        return document, "replay", at
    at = timestamp(document.get("at")) if document.get("at") else MOCK_CLOCK
    return document, "mock", at
