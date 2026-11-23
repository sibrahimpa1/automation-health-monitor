"""Zapier-style and Make-style run payloads become one shape. Anything unreadable is rejected, not guessed."""
from __future__ import annotations


class BadPayload(ValueError):
    pass


ZAP_STATUS = {"success": "success", "errored": "error", "filtered": "filtered", "halted": "error", "held": "held"}
ZAP_STEP = {"success": "ok", "errored": "error", "skipped": "skipped", "filtered": "filtered"}
MAKE_STATUS = {1: "success", 2: "filtered", 3: "error"}
MAKE_STEP = {"ok": "ok", "error": "error", "ignored": "skipped", "filtered": "filtered"}


def from_zapier(p: dict) -> dict:
    try:
        steps = [{"app": s["app"], "action": s["action"], "status": ZAP_STEP[s["status"]], "ms": s.get("duration_ms", 0), "input": s.get("input") or {}, "output": s.get("output") or {},
                  "error": {"http": s["error"].get("http_status"), "message": s["error"].get("message", "")} if s.get("error") else None} for s in p["steps"]]
        return {"id": p["id"], "automation": p["zap_id"], "platform": "zapier", "at": p["start_time"].rstrip("Z")[:19], "status": ZAP_STATUS[p["status"]], "trigger": p["trigger_id"], "steps": steps}
    except (KeyError, TypeError, AttributeError) as e:
        raise BadPayload(f"Not a Zapier run: {e}")


def from_make(p: dict) -> dict:
    try:
        steps = [{"app": m["app"], "action": m["module"], "status": MAKE_STEP[m["status"]], "ms": m.get("durationMs", 0), "input": m.get("bundleIn") or {}, "output": m.get("bundleOut") or {},
                  "error": {"http": m["error"].get("statusCode"), "message": m["error"].get("message", "")} if m.get("error") else None} for m in p["modules"]]
        return {"id": p["imtId"], "automation": p["scenarioId"], "platform": "make", "at": p["timestamp"].rstrip("Z")[:19], "status": MAKE_STATUS[p["status"]], "trigger": p["bundleId"], "steps": steps}
    except (KeyError, TypeError, AttributeError) as e:
        raise BadPayload(f"Not a Make run: {e}")


def normalize(p: dict) -> dict:
    if "zap_id" in p:
        return from_zapier(p)
    if "scenarioId" in p:
        return from_make(p)
    raise BadPayload("Payload is neither a Zapier nor a Make run.")
