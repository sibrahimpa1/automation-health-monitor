"""Zapier-style, Make-style and n8n run payloads become one shape. Anything unreadable is rejected, not guessed.

n8n: an execution (from the Error Trigger workflow, a webhook node, or GET /api/v1/executions?includeData=true)
lists the workflow's nodes and, per node that ran, its runData: executionStatus, executionTime, the items it
passed on and any error. A node that passed no items on stopped the run there (a filter); a node that never
ran is skipped.

tidy() then checks every field the rest of the monitor relies on. One odd run in the history would
otherwise break every page that adds up amounts or sorts by time."""
from __future__ import annotations

import math
from datetime import datetime, timezone


class BadPayload(ValueError):
    pass


ZAP_STATUS = {"success": "success", "errored": "error", "filtered": "filtered", "halted": "error", "held": "held"}
ZAP_STEP = {"success": "ok", "errored": "error", "skipped": "skipped", "filtered": "filtered"}
MAKE_STATUS = {1: "success", 2: "filtered", 3: "error"}
MAKE_STEP = {"ok": "ok", "error": "error", "ignored": "skipped", "filtered": "filtered"}


def when(value) -> str:
    """An ISO time in any offset, as UTC without one."""
    s = str(value).strip().replace("Z", "+00:00")
    head, dot, rest = s.partition(".")
    if dot:                                  # Python 3.9 reads only 3 or 6 digits of a second
        digits = len(rest) - len(rest.lstrip("0123456789"))
        s = head + rest[digits:]
    try:
        t = datetime.fromisoformat(s)
        t = t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo else t
    except (ValueError, OverflowError):
        raise BadPayload("The run's start time can't be read.")
    return t.isoformat(timespec="seconds")       # strftime drops the zeros of an early year, which would then sort last


def _text(v, what, limit=200):
    if isinstance(v, bool) or not isinstance(v, (str, int)) or not str(v).strip() or len(str(v)) > limit:
        raise BadPayload(f"The run's {what} is missing or can't be read.")
    return str(v)


def _fields(v) -> dict:
    d = dict(v) if isinstance(v, dict) else {} if v is None else {"value": v}
    if "amount_cents" in d:
        n = d["amount_cents"]
        try:
            n = float(n) if not isinstance(n, bool) else math.nan
        except (TypeError, ValueError):
            n = math.nan
        if math.isfinite(n) and abs(n) < 1e13:
            d["amount_cents"] = int(n)
        else:
            d.pop("amount_cents")
    return d


def tidy(run: dict) -> dict:
    for k in ("id", "automation", "trigger"):
        run[k] = _text(run[k], k)
    run["at"] = when(run["at"])
    if not isinstance(run["steps"], list) or not 1 <= len(run["steps"]) <= 200:
        raise BadPayload("A run needs between 1 and 200 steps.")
    for s in run["steps"]:
        s["app"], s["action"] = _text(s["app"], "app"), _text(s["action"], "action")
        s["input"], s["output"] = _fields(s["input"]), _fields(s["output"])
        s["ms"] = s["ms"] if isinstance(s["ms"], (int, float)) and not isinstance(s["ms"], bool) else 0
        if s["error"]:
            try:
                http = int(s["error"]["http"]) if s["error"]["http"] is not None else None
            except (TypeError, ValueError):
                http = None
            s["error"] = {"http": http, "message": str(s["error"]["message"] or "")[:2000]}
        if s["status"] == "error" and not s["error"]:
            s["error"] = {"http": None, "message": ""}
    return run


def from_zapier(p: dict) -> dict:
    try:
        steps = [{"app": s["app"], "action": s["action"], "status": ZAP_STEP[s["status"]], "ms": s.get("duration_ms", 0), "input": s.get("input") or {}, "output": s.get("output") or {},
                  "error": {"http": s["error"].get("http_status"), "message": s["error"].get("message", "")} if s.get("error") else None} for s in p["steps"]]
        return tidy({"id": p["id"], "automation": p["zap_id"], "platform": "zapier", "at": p["start_time"], "status": ZAP_STATUS[p["status"]], "trigger": p["trigger_id"], "steps": steps})
    except (KeyError, TypeError, AttributeError) as e:
        raise BadPayload(f"Not a Zapier run: {e}")


def from_make(p: dict) -> dict:
    try:
        steps = [{"app": m["app"], "action": m["module"], "status": MAKE_STEP[m["status"]], "ms": m.get("durationMs", 0), "input": m.get("bundleIn") or {}, "output": m.get("bundleOut") or {},
                  "error": {"http": m["error"].get("statusCode"), "message": m["error"].get("message", "")} if m.get("error") else None} for m in p["modules"]]
        return tidy({"id": p["imtId"], "automation": p["scenarioId"], "platform": "make", "at": p["timestamp"], "status": MAKE_STATUS[p["status"]], "trigger": p["bundleId"], "steps": steps})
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
            # a node in a loop runs more than once, and one that branches passes its items on through any of its outputs
            r = next((x for x in ran if x["executionStatus"] == "error"), ran[0])
            items = next((branch for x in ran for branch in (x.get("data") or {}).get("main") or [] if branch), [])
            err = r.get("error")
            st = "error" if r["executionStatus"] == "error" else "ok" if items else "filtered"
            filtered = filtered or st == "filtered"
            steps.append({"app": node["app"], "action": node["parameters"]["operation"], "status": st, "ms": r.get("executionTime", 0),
                          "input": (r.get("inputOverride") or {}).get("main", [[{"json": {}}]])[0][0]["json"], "output": items[0]["json"] if items else {},
                          "error": {"http": int(err["httpCode"]) if err.get("httpCode") else None, "message": err.get("message", "")} if err else None})
        status = N8N_STATUS[p["status"]]
        if status == "success" and filtered:
            status = "filtered"
        return tidy({"id": p["id"], "automation": p["workflowId"], "platform": "n8n", "at": p["startedAt"], "status": status,
                     "trigger": p["customData"]["trigger"], "steps": steps})
    except BadPayload:
        raise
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
