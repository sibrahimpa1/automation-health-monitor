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
    if "owner" in change and change["owner"] not in people:
        raise ValueError(f"Unknown owner {change['owner']}.")
    if change.get("schedule") and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(change["schedule"])):
        raise ValueError("A schedule is a time like 06:00, or empty.")
    for k in ("name", "object"):
        if k in change and not str(change[k] or "").strip():
            raise ValueError(f"The {k} can't be empty.")
    for k, values, ok in (("effects", change.get("effects"), lambda v: v in EFFECTS), ("required", change.get("required"), lambda v: isinstance(v, list) and all(isinstance(f, str) for f in v))):
        if values is None:
            continue
        if not isinstance(values, list) or len(values) != len(out["steps"]) or not all(ok(v) for v in values):
            raise ValueError(f"{k} needs one valid entry per step ({len(out['steps'])}).")
        for s, v in zip(out["steps"], values):
            s["effect" if k == "effects" else "required"] = v
    out.update({k: change[k] for k in ("name", "owner", "object", "schedule") if k in change})
    out["reviewed"] = True
    return out
