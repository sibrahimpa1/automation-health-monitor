"""Zapier-style, Make-style and n8n run payloads become one shape. Anything unreadable is rejected, not guessed.

n8n: an execution (from the Error Trigger workflow, a webhook node, or GET /api/v1/executions?includeData=true)
lists the workflow's nodes and, per node that ran, its runData: executionStatus, executionTime, the items it
passed on and any error. A node that passed no items on stopped the run there (a filter); a node that never
ran is skipped."""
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


N8N_STATUS = {"success": "success", "error": "error", "crashed": "error", "canceled": "error"}


def from_n8n(p: dict) -> dict:
    try:
        run_data = p["data"]["resultData"]["runData"]
        steps, filtered = [], False
        for node in p["workflowData"]["nodes"]:
            ran = run_data.get(node["name"])
            if not ran:
                steps.append({"app": node["app"], "action": node["parameters"]["operation"], "status": "skipped", "ms": 0, "input": {}, "output": {}, "error": None})
                continue
            r = ran[0]
            items = (r.get("data") or {}).get("main", [[]])[0]
            err = r.get("error")
            st = "error" if r["executionStatus"] == "error" else "ok" if items else "filtered"
            filtered = filtered or st == "filtered"
            steps.append({"app": node["app"], "action": node["parameters"]["operation"], "status": st, "ms": r.get("executionTime", 0),
                          "input": (r.get("inputOverride") or {}).get("main", [[{"json": {}}]])[0][0]["json"], "output": items[0]["json"] if items else {},
                          "error": {"http": int(err["httpCode"]) if err.get("httpCode") else None, "message": err.get("message", "")} if err else None})
        status = N8N_STATUS[p["status"]]
        if status == "success" and filtered:
            status = "filtered"
        return {"id": p["id"], "automation": p["workflowId"], "platform": "n8n", "at": p["startedAt"].rstrip("Z")[:19], "status": status,
                "trigger": p["customData"]["trigger"], "steps": steps}
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as e:
        raise BadPayload(f"Not an n8n execution: {e}")


def normalize(p: dict) -> dict:
    if "zap_id" in p:
        return from_zapier(p)
    if "scenarioId" in p:
        return from_make(p)
    if "workflowId" in p:
        return from_n8n(p)
    raise BadPayload("Payload is neither a Zapier, Make nor n8n run.")
