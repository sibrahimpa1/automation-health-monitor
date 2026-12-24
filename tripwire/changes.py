"""What changed before it broke. Edits, logins, app changes, plan moves and outages are matched to each
incident, and every match says why: when it landed against the last good run and the first bad one, whether
it touched the step that fails, and whether anything kept working after it, which clears it.

The score only orders the list. A person confirms the cause."""
from __future__ import annotations

from datetime import datetime, timedelta

from .detect import failure_of
from .normalize import BadPayload, when
from .world import FMT

KINDS = {"edit": "Edit", "app": "App change", "login": "Login", "plan": "Plan", "outage": "Outage", "bulk": "Bulk job"}
FITS = {
    "edit": ("schema_changed", "silent_blank", "silent_filter", "missed_schedule", "gone_quiet", "not_found", "bad_data", "quota", "duplicate"),
    "app": ("schema_changed", "silent_blank", "silent_filter", "not_found", "permission", "duplicate"),
    "login": ("auth_expired", "permission", "gone_quiet"),
    "plan": ("quota", "rate_limit", "gone_quiet"),
    "outage": ("upstream_error", "timeout", "partial_send", "rate_limit", "gone_quiet"),
    "bulk": ("rate_limit", "duplicate", "quota"),
}
LOOKBACK_H = 72
LIKELY, POSSIBLE = 70, 40
FIELDS = ("id", "at", "kind", "who", "app", "automation", "step", "field", "what", "before", "after", "source")


def clean(p: dict, autos: dict) -> dict:
    """A change as stored. Raises ValueError with what is wrong."""
    if not isinstance(p, dict) or set(p) - set(FIELDS):
        raise ValueError(f"A change has only these fields: {', '.join(FIELDS)}.")
    out = {k: p.get(k) for k in FIELDS}
    if out["kind"] not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}.")
    for k in ("id", "who", "app", "automation", "field", "what", "before", "after", "source"):
        if out[k] is not None and (not isinstance(out[k], str) or len(out[k]) > 300):
            raise ValueError(f"{k} has to be text of at most 300 characters.")
    if not (out["what"] or "").strip():
        raise ValueError("Say what changed.")
    if not out["app"] and not out["automation"]:
        raise ValueError("Name the app or the automation that changed.")
    if out["automation"] and out["automation"] not in autos:
        raise ValueError(f"Unknown automation {out['automation']}.")
    if out["step"] is not None and (isinstance(out["step"], bool) or not isinstance(out["step"], int) or not 0 <= out["step"] < 200):
        raise ValueError("step is the position of the step, from 0.")
    try:
        out["at"] = when(out["at"])
    except BadPayload:
        raise ValueError("at has to be a time like 2026-11-20T10:52:00Z.")
    return out


def _t(s):
    return datetime.strptime(s if len(s) == 19 else s + ":00", FMT)


def gap(a: str, b: str) -> str:
    m = int(abs((_t(b) - _t(a)).total_seconds()) // 60)
    return f"{m} min" if m < 90 else f"{round(m / 60)} h" if m < 60 * 36 else f"{round(m / 1440)} days"


def passed(run: dict, step: int) -> bool:
    """Whether this run got through the step in question."""
    return failure_of(run) is None and step < len(run["steps"]) and run["steps"][step]["status"] == "ok"


def _uses(auto, app):
    return any(s["app"] == app for s in auto["steps"])


def _n(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def suspects(inc: dict, runs: list, changes: list, autos: dict) -> list:
    """Changes that could have caused this incident, best first, each with the evidence for and against it."""
    aid, step, a = inc["automation"], inc["step"], autos[inc["automation"]]
    first = inc["first"]
    mine = [r["at"] for r in runs if r["automation"] == aid and passed(r, step)]
    last_good = max((t for t in mine if t < first), default=None)
    since = (_t(first) - timedelta(hours=LOOKBACK_H)).strftime(FMT)
    out = []
    for c in changes:
        own = c["automation"] == aid
        if not own and (c["automation"] or not _uses(a, c["app"])):
            continue
        late = c["at"] > first
        if c["at"] < since or late and (c["kind"] != "outage" or _t(c["at"]) - _t(first) > timedelta(hours=1)):
            continue
        yes, no, score = [], [], 0
        good_after = sum(c["at"] <= t < first for t in mine)
        if late:
            yes.append(f"Reported {gap(first, c['at'])} after the first failure, as outages often are")
            score += 25
        elif good_after == 0:
            yes.append(f"{gap(c['at'], first)} before the first failure, with no good run in between")
            score += 40
        else:
            no.append(f"{_n(good_after, 'run')} got through this step after it")
            score -= 25 if good_after < 3 else 100
        if c["step"] is not None and own:
            if c["step"] == step:
                yes.append(f"Touched step {step + 1}, the one that fails")
                score += 30
            elif c["step"] < step:
                yes.append(f"Touched step {c['step'] + 1}, before the one that fails")
                score += 15
            else:
                no.append(f"Touched step {c['step'] + 1}, after the one that fails")
                score -= 25
        elif c["app"] == inc["app"]:
            yes.append(f"{c['app']} is the app that fails")
            score += 20
        elif own:
            yes.append("Same automation")
            score += 10
        elif step and a["steps"][step - 1]["app"] == c["app"]:
            yes.append(f"{c['app']} feeds the step that fails")
            score += 15
        else:
            yes.append(f"{c['app']} is used in this automation")
            score += 5
        if c["field"] and inc.get("field") and c["field"].lower() == inc["field"].lower():
            yes.append(f"Same field: {c['field']}")
            score += 15
        if inc["cause"] in FITS[c["kind"]]:
            score += 20
        else:
            no.append(f"{KINDS[c['kind']]} rarely causes this kind of failure" if c["kind"] != "edit" else "An edit rarely causes this kind of failure")
            score -= 25
        if not c["automation"] and c["app"]:
            until = (_t(c["at"]) + timedelta(hours=24)).strftime(FMT)
            others = [r for r in runs if r["automation"] != aid and r["automation"] in autos and c["at"] <= r["at"] < until and any(s["app"] == c["app"] for s in r["steps"])]
            fine = [r for r in others if any(s["app"] == c["app"] and s["status"] == "ok" for s in r["steps"])]
            broke = {r["automation"] for r in others if any(s["app"] == c["app"] and s["status"] == "error" for s in r["steps"])}
            if broke:
                yes.append(f"{c['app']} also failed in {_n(len(broke), 'other automation')}")
                score += 10
            elif len(fine) >= 5:
                no.append(f"{c['app']} kept working in {_n(len({r['automation'] for r in fine}), 'other automation')}")
                score -= 10
        score = max(0, min(100, score))
        out.append({"change": c["id"], "score": score, "verdict": "likely" if score >= LIKELY else "possible" if score >= POSSIBLE else "cleared" if good_after >= 3 else "unlikely", "for": yes, "against": no})
    # of two equal suspects, the later one is closer to the failure
    at = {c["id"]: c["at"] for c in changes}
    out.sort(key=lambda s: at[s["change"]], reverse=True)
    out.sort(key=lambda s: -s["score"])
    return out


def window(inc: dict, runs: list) -> dict:
    """When it broke, as closely as the runs can tell."""
    good = max((r["at"] for r in runs if r["automation"] == inc["automation"] and r["at"] < inc["first"] and passed(r, inc["step"])), default=None)
    return {"last_good": good, "first_bad": inc["first"]}
