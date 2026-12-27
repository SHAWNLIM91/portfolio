"""Deadline decisions for live Vision incidents, isolated from all dashboard GETs.

An adapter is supplied only by a host with validated job-conditional pause
support. No device-wide pause, direct MQTT command or model-chosen action.
"""

from datetime import datetime, timezone, timedelta

from guardian.harness import verify_pause
from guardian.vision_review import PAUSE_AFTER_SECONDS
from print_guardian import timestamp


def _now():
    return datetime.now(timezone.utc)


def outcome(store, device, job, event, events):
    incident = event["incident_id"]
    attempt = store.get_attempt(device, job, incident)
    if attempt:
        if attempt["verification"] == "paused_observed":
            return "paused_observed"
        return attempt["transport"] or "unknown"
    if any(e["kind"] == "vision_pause_blocked" and e["incident_id"] == incident for e in events):
        return "blocked"
    return None


def verified_for(adapter, link):
    if adapter is None or link is None:
        return False
    try:
        return (adapter.job_conditional is True and adapter.verified_for(link.config) is True
                and callable(adapter.pause_if_current))
    except Exception:
        return False


def _verify(store, link, keys, attempt):
    if not attempt["sent_at"] or attempt["verification"] == "paused_observed":
        return
    result = verify_pause(link.document()["observations"], job_id=keys[1], sent_at=timestamp(attempt["sent_at"]))
    if result["result"] == "paused_observed":
        store.update_attempt(*keys, verification="paused_observed", verified_at=result["observed_at"])
        store.record_event(keys[2], "vision_pause_observed", {"state": "PAUSED"}, source="live-lan",
                           job_key="live-lan:" + keys[1], observed_at=result["observed_at"])


def _eligible(app, link, keys, event, state):
    alert = (state.get("auto_vision") or {}).get("alert") or {}
    active = link.active_print()
    return (not event["detail"].get("finding") and app.link is link and app._printer_key() == keys[0]
            and state.get("job_id") == keys[1] and not keys[1].startswith("lan-run:")
            and alert.get("id") == keys[2] and alert.get("pause_ready") is True
            and active is not None and active[0] == keys[1]
            and active[1].isoformat() == event["detail"].get("segment")
            and app.pause_enabled is True and verified_for(app.pause_adapter, link))


def tick(app):
    """Serialize the final decision with 'normal'. Existing claims are observation-only."""
    with app._vision_review_lock:
        store, link = app.store, app.link
        at = _now()
        if at >= app.next_example_cleanup:
            store.expire_pending_examples((at - timedelta(hours=1)).isoformat())
            app.next_example_cleanup = at + timedelta(minutes=1)
        if not link:
            return
        state = app._lan_state(read_only=True)
        if not state.get("job_id"):
            return
        events = state["events"]
        event, normal = app._latest_vision_review(events)
        if not event:
            return
        incident = event["incident_id"]
        keys = (app._printer_key(), state["job_id"], incident)
        attempt = store.get_attempt(*keys)
        if attempt:
            _verify(store, link, keys, attempt)
            return
        created = timestamp(event["created_at"])
        if (normal or not created or (at - created).total_seconds() < PAUSE_AFTER_SECONDS
                or outcome(store, *keys[:2], event, events)):
            return
        if not _eligible(app, link, keys, event, state):
            alert = (state.get("auto_vision") or {}).get("alert") or {}
            store.record_event(incident, "vision_pause_blocked",
                               {"reasons": alert.get("pause_blockers") or ["job_interrupted"]},
                               source="live-lan", job_key=state["job_key"], observed_at=at.isoformat())
            return
        adapter = app.pause_adapter
        claimed, _ = store.claim_attempt(*keys, adapter="job-conditional-pause", at=at.isoformat())
        if not claimed:
            return
        # Re-read status, image freshness, all six sends and any review after claiming.
        final = app._lan_state(read_only=True, checking_claim=incident)
        if adapter is not app.pause_adapter or not _eligible(app, link, keys, event, final):
            store.update_attempt(*keys, transport="failed", verification="unknown", detail={"blocked": True})
            return
        sent_at = _now().isoformat()
        store.update_attempt(*keys, sent_at=sent_at, transport="unknown", verification="unknown")
        store.record_event(incident, "vision_pause_requested", {"action": "PAUSE"}, source="live-lan",
                           job_key=state["job_key"], observed_at=sent_at)
        try:
            result = adapter.pause_if_current(link.config, expected_job_id=keys[1])
            transport = result if result in ("accepted", "failed") else "unknown"
        except Exception:
            transport = "unknown"
        store.update_attempt(*keys, transport=transport)
        store.record_event(incident, "vision_pause_transport", {"result": transport}, source="live-lan",
                           job_key=state["job_key"], observed_at=_now().isoformat())
