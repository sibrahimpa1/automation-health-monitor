"""Finding what broke. Loud failures are classified from the error; silent ones from what the runs did."""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from functools import lru_cache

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
    "gone_quiet": ("Gone quiet", "It normally runs more often than this, and nothing has arrived."),
    "unknown": ("Unrecognised error", "Needs a person to look at it."),
}
SILENT = ("silent_blank", "silent_filter", "missed_schedule", "gone_quiet")
BLOCKING_FIX = ("auth_expired", "permission", "schema_changed", "not_found", "quota", "silent_blank", "silent_filter", "missed_schedule", "gone_quiet")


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


@lru_cache(maxsize=100000)
def _t(s):
    return datetime.strptime(s, FMT)


def annotate(run: dict, autos: dict = BY_ID) -> dict:
    """Effects from the automation definition, so 'did a message already go out?' is answerable."""
    a = autos.get(run["automation"])
    if a:
        for st, d in zip(run["steps"], match(run["steps"], a["steps"])):
            st["effect"], st["required"] = d["effect"], d["required"]
    return run


def carried(runs: list) -> set:
    """{(automation, app, action, field)} for every required field some run reported with a value. Only then
    does a run that leaves the field out say something: some platforms never report it at all."""
    return {(r["automation"], s["app"], s["action"], f) for r in runs for s in r["steps"] for f in s.get("required", ()) if not is_blank(s["input"].get(f))}


def is_blank(v) -> bool:
    return v is None or v == [] or v == {} or isinstance(v, str) and not v.strip()


def failure_of(run: dict, seen: set = frozenset()) -> dict | None:
    """(step index, cause) for one run, or None if it's healthy. `seen` comes from carried()."""
    steps = run["steps"]
    for i, s in enumerate(steps):
        if s["status"] == "error":
            sent = any(p["status"] == "ok" and p.get("effect") == "send" for p in steps[:i])
            return {"step": i, "cause": classify_error(s["error"], sent)}
    if run["status"] == "error":        # it crashed or was cancelled, and no step says so
        return {"step": next((i for i, s in enumerate(steps) if s["status"] != "ok"), len(steps) - 1), "cause": "unknown"}
    if run["status"] == "success":
        for i, s in enumerate(steps):
            for f in s.get("required", ()) if s["status"] == "ok" else ():
                if is_blank(s["input"][f]) if f in s["input"] else s["input"] and (run["automation"], s["app"], s["action"], f) in seen:
                    return {"step": i, "cause": "silent_blank", "field": f}
    return None


def filter_breaks(runs: list, floor: float = .1, window: int = 8) -> dict:
    """{automation: ids of the runs it lost} for filters that used to pass and then stopped nearly everything.
    How long a streak has to be depends on how much the filter normally stops: one that drops two runs in
    three needs a much longer one than a filter that drops one in ten."""
    out, by = {}, {}
    for r in runs:
        by.setdefault(r["automation"], []).append(r)
    for aid, rs in by.items():
        stopped, k, before = [r["status"] == "filtered" for r in rs], 0, 0
        n = 0                                    # runs outside a break so far, `before` of them filtered
        while k < len(rs):
            if not stopped[k]:
                k, n = k + 1, n + 1
                continue
            end, lost, passed = k, 0, 0          # as far as nearly everything is stopped, allowing for the odd one through
            for m in range(k, len(rs)):
                lost, passed = lost + stopped[m], 0 if stopped[m] else passed + 1
                if passed > 2 or lost / (m - k + 1) < 1 - floor:
                    break
                end = m if stopped[m] else end
            ids = [r["id"] for r, s in zip(rs[k:end + 1], stopped[k:end + 1]) if s]
            if n >= window and len(ids) >= max(window, math.ceil(math.log(1e-5) / math.log((before + 1) / (n + 2)))):
                out.setdefault(aid, set()).update(ids)
            else:
                n, before = n + end + 1 - k, before + len(ids)
            k = end + 1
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
        d, born = first, a.get("first_seen") or ""         # a day before Tripwire knew it proves nothing
        while d <= now:
            due = d + timedelta(hours=h, minutes=m)
            if due + timedelta(minutes=30) < now and due.strftime(FMT) >= born and d.strftime("%Y-%m-%d") not in seen:
                out.append({"automation": aid, "due": due.strftime(FMT)})
            d += timedelta(days=1)
    return out


def quiet_spells(runs: list, now: datetime, autos: dict) -> dict:
    """{automation: [when it had been quiet for longer than its limit]}, from the moment the limit was set."""
    out = {}
    for aid, a in autos.items():
        if not a.get("quiet_hours"):
            continue
        since = a.get("quiet_since") or ""
        ts = [_t(r["at"]) for r in runs if r["automation"] == aid] or ([_t(since)] if since else [])
        for x, y in zip(ts, [*ts[1:], now]):
            # one that was over the limit already when it was set counts from then; older spells don't
            due = max((x + timedelta(hours=a["quiet_hours"])).strftime(FMT), since)
            if due < y.strftime(FMT):
                out.setdefault(aid, []).append(due)
    return out
