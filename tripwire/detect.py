"""Finding what broke. Loud failures are classified from the error; silent ones from what the runs did."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .registry import match
from .world import BY_ID, FMT, NOW

CAUSES = {
    "auth_expired": ("Connection expired", "The login this automation uses has expired."),
    "permission": ("Permission denied", "The connected account is no longer allowed to do this."),
    "schema_changed": ("App changed a required field", "The app now expects a field this automation doesn't send."),
    "rate_limit": ("Rate limited", "Too many requests in a short time."),
    "upstream_error": ("App outage", "The other app was down or returning errors."),
    "timeout": ("Timed out, result unknown", "The request timed out; the action may or may not have happened."),
    "not_found": ("Target missing", "A folder or record this step writes to no longer exists."),
    "bad_data": ("Bad record", "This record's data was rejected. Retrying won't help until it's corrected."),
    "duplicate": ("Already exists", "The record is already there, so nothing was lost."),
    "quota": ("Plan limit reached", "The account ran out of tasks or operations."),
    "partial_send": ("Failed after sending", "A message already went out before a later step failed."),
    "silent_blank": ("Silently writing blanks", "Runs report success but a required field is empty."),
    "silent_filter": ("Filter blocks everything", "Runs report nothing wrong but every one stops at the filter."),
    "missed_schedule": ("Scheduled run missing", "This automation should have run and didn't."),
    "unknown": ("Unrecognised error", "Needs a person to look at it."),
}
SILENT = ("silent_blank", "silent_filter", "missed_schedule")
BLOCKING_FIX = ("auth_expired", "permission", "schema_changed", "not_found", "quota", "silent_blank", "silent_filter", "missed_schedule")


def classify_error(error: dict, sent_before: bool = False) -> str:
    http, m = error.get("http"), (error.get("message") or "").lower()
    if re.search(r"operations? limit|task limit|quota", m):
        return "quota"
    if http == 401 or re.search(r"expired|invalid.{0,12}token|unauthori[sz]ed", m):
        return "auth_expired"
    if http == 429 or "rate limit" in m or "secondly limit" in m:
        return "rate_limit"
    if http == 403:
        return "permission"
    if http == 404:
        return "not_found"
    if http == 409 or "duplicate" in m:
        return "duplicate"
    if http in (400, 422):
        return "schema_changed" if re.search(r"required param|missing required|unknown (field|property)|no such field", m) else "bad_data"
    if http and 500 <= http < 600:
        return "partial_send" if sent_before else "upstream_error"
    if "timed out" in m or "timeout" in m:
        return "partial_send" if sent_before else "timeout"
    return "unknown"


def _t(s):
    return datetime.strptime(s, FMT)


def annotate(run: dict, autos: dict = BY_ID) -> dict:
    """Effects from the automation definition, so 'did a message already go out?' is answerable."""
    a = autos.get(run["automation"])
    if a:
        for st, d in zip(run["steps"], match(run["steps"], a["steps"])):
            st["effect"], st["required"] = d["effect"], d["required"]
    return run


def failure_of(run: dict) -> dict | None:
    """(step index, cause) for one run, or None if it's healthy."""
    steps = run["steps"]
    for i, s in enumerate(steps):
        if s["status"] == "error":
            sent = any(p["status"] == "ok" and p.get("effect") == "send" for p in steps[:i])
            return {"step": i, "cause": classify_error(s["error"], sent)}
    if run["status"] == "success":
        for i, s in enumerate(steps):
            for f in s.get("required", ()):
                if f in s["input"] and not str(s["input"][f]).strip():
                    return {"step": i, "cause": "silent_blank", "field": f}
    return None


def filter_breaks(runs: list, floor: float = .1, window: int = 8) -> dict:
    """{automation: index where it broke} for filters that used to pass and now stop nearly everything."""
    out = {}
    by = {}
    for r in runs:
        by.setdefault(r["automation"], []).append(r)
    for aid, rs in by.items():
        filt = [i for i, r in enumerate(rs) if r["status"] == "filtered"]
        if len(filt) < window:
            continue
        first = filt[0]
        before, after = rs[:first], rs[first:]
        if len(before) >= window and sum(r["status"] == "filtered" for r in after) / len(after) >= 1 - floor:
            out[aid] = rs[first]["id"]
    return out


def missed_runs(runs: list, now: datetime = NOW, autos: dict = BY_ID, lookback: int = 14) -> list:
    """Scheduled automations with no run on a day they should have run, from the first day anything ran
    (or `lookback` days ago, if that is later)."""
    out = []
    if not runs:
        return out
    first = max(min(_t(r["at"]) for r in runs), now - timedelta(days=lookback)).replace(hour=0, minute=0, second=0, microsecond=0)
    for aid, a in autos.items():
        if not a.get("schedule"):
            continue
        h, m = map(int, a["schedule"].split(":"))
        seen = {r["at"][:10] for r in runs if r["automation"] == aid}
        d = first
        while d <= now:
            due = d + timedelta(hours=h, minutes=m)
            if due + timedelta(minutes=30) < now and d.strftime("%Y-%m-%d") not in seen:
                out.append({"automation": aid, "due": due.strftime(FMT)})
            d += timedelta(days=1)
    return out
