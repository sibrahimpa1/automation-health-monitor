"""Automations Tripwire knows. One it has never seen is registered from its first run instead of being
dropped: the steps come from the run, what each step does is inferred, and until a person has reviewed it
every replay of it needs approval."""
from __future__ import annotations

import re

READ = re.compile(r"\b(new|watch|find|search|get|list|read|lookup|filter|format|trigger|created|completed|updated)\b", re.I)
WRITE = re.compile(r"\b(create|update|upsert|add|append|insert|delete|upload|set|record payment|unsubscribe)\b", re.I)
SEND = re.compile(r"\b(send|post|email|sms|message|notify|reply|refund|charge|pay)\b", re.I)
EFFECTS = ("read", "write", "send")


def infer_effect(index: int, action: str) -> str:
    """The trigger only reads. Anything that might reach a person or move money counts as a send; when
    the action says neither, it is treated as a write."""
    if index == 0:
        return "read"
    if SEND.search(action):
        return "send"
    return "read" if READ.search(action) and not WRITE.search(action) else "write"


def shape(steps: list) -> list:
    return [[s["app"], s["action"]] for s in steps]


def match(steps: list, known: list) -> list:
    """Each step's effect and required fields, found by what the step is and not by where it sits. Somebody
    inserting a step moves the ones after it, and a "send" read as a harmless write would go out twice."""
    out, used = [], set()
    for i, s in enumerate(steps):
        same = [k for k, d in enumerate(known) if k not in used and (d["app"], d["action"]) == (s["app"], s["action"])]
        k = i if i in same else same[0] if same else None
        if k is None:
            out.append({"app": s["app"], "action": s["action"], "effect": infer_effect(i, s["action"]), "required": []})
        else:
            used.add(k)
            out.append(known[k])
    return out


def reshaped(a: dict, run: dict) -> dict | None:
    """The automation with the steps this run shows, or None if nothing changed. A run that lists only its
    first steps, or one older than the last change, proves nothing."""
    now, was = shape(run["steps"]), shape(a["steps"])
    if now == was[:len(now)] or run["at"] <= (a.get("shape_at") or ""):
        return None
    steps = [{"app": d["app"], "action": d["action"], "effect": d["effect"], "required": list(d.get("required") or [])} for d in match(run["steps"], a["steps"])]
    return {**a, "steps": steps, "reviewed": False, "vetted": bool(a.get("reviewed") or a.get("vetted")), "shape_at": run["at"]}


def weaker(old: str, new: str) -> bool:
    """Whether calling a step `new` instead of `old` makes a replay of it easier to start."""
    return EFFECTS.index(new) < EFFECTS.index(old)


def name_of(payload: dict) -> str | None:
    return payload.get("zap_title") or payload.get("scenarioName") or (payload.get("workflowData") or {}).get("name")


def discover(run: dict, payload: dict, owner: str) -> dict:
    return {"id": run["automation"], "name": name_of(payload) or run["automation"], "platform": run["platform"], "owner": owner, "object": "record", "per_day": None, "value": 0,
            "steps": [{"app": s["app"], "action": s["action"], "effect": infer_effect(i, s["action"]), "required": []} for i, s in enumerate(run["steps"])],
            "reviewed": False, "first_seen": run["at"]}


def edited(a: dict, change: dict, people) -> dict:
    """The automation after a review. Raises ValueError with the reason if the change makes no sense."""
    extra = set(change) - {"name", "owner", "object", "schedule", "effects", "required"}
    if extra:
        raise ValueError(f"Can't change {', '.join(sorted(extra))}.")
    out = {**a, "steps": [dict(s) for s in a["steps"]]}
    if "owner" in change and (not isinstance(change["owner"], str) or change["owner"] not in people):
        raise ValueError(f"Unknown owner {change['owner']}.")
    if change.get("schedule") and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(change["schedule"])):
        raise ValueError("A schedule is a time like 06:00, or empty.")
    for k in ("name", "object"):
        if k in change and not (isinstance(change[k], str) and change[k].strip() and len(change[k]) <= 200):
            raise ValueError(f"The {k} has to be text and can't be empty.")
    for k, values, ok in (("effects", change.get("effects"), lambda v: v in EFFECTS), ("required", change.get("required"), lambda v: isinstance(v, list) and all(isinstance(f, str) for f in v))):
        if values is None:
            continue
        if not isinstance(values, list) or len(values) != len(out["steps"]) or not all(ok(v) for v in values):
            raise ValueError(f"{k} needs one valid entry per step ({len(out['steps'])}).")
        for s, v in zip(out["steps"], values):
            s["effect" if k == "effects" else "required"] = v
    out.update({k: change[k] for k in ("name", "owner", "object", "schedule") if k in change})
    out["reviewed"] = True
    out.pop("vetted", None)
    return out
