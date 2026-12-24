"""Fire drills: break an automation on paper and see who would have heard, and when.

A drill takes the automation's own week, puts right whatever really failed in it, breaks it at a moment you
pick, and runs the result through the same detection and alert rules as real runs. Nothing is replayed and
nothing is sent. A fault nobody would hear about is a blind spot, and it can be closed with a watch: a field
that must never be empty, or the longest time an automation may stay quiet.

web/drill.js is a port of reach(); tests/test_drill.py keeps the two equal."""
from __future__ import annotations

from datetime import datetime, timedelta

from .alerts import DEFAULT_RULES, QUIET, in_quiet
from .connections import BUILT_IN
from .detect import _t, annotate, is_blank, missed_runs
from .incidents import build
from .world import FMT

FAULTS = {"login": "The login expires", "blank": "A field goes blank", "filter": "The filter stops everything", "stop": "It stops running"}
LIMITS = (3, 6, 12, 18, 24, 36, 48, 72, 96, 168)     # hours an automation may stay quiet
MIN_RUNS = 10
STEP = timedelta(minutes=1)


def _copy(run: dict, **over) -> dict:
    """A run that can be broken without breaking the original."""
    return {**run, "steps": [{**s, "input": dict(s["input"])} for s in run["steps"]], **over}


def heal(a: dict, runs: list, now: datetime) -> list:
    """The automation's runs as they would have been with nothing wrong, with missed scheduled runs put back."""
    mine = [_copy(r) for r in runs if r["automation"] == a["id"]]
    samples = {}
    for r in mine:
        for k, s in enumerate(r["steps"]):
            for f, v in s["input"].items():
                if not is_blank(v):
                    samples.setdefault((k, f), v)
    for r in mine:
        r["status"] = "success"
        for k, s in enumerate(r["steps"]):
            s.update(status="ok", error=None)
            for (j, f), v in samples.items():
                if j == k and is_blank(s["input"].get(f)):
                    s["input"][f] = v
    if mine:
        for m in missed_runs(mine, now, {a["id"]: a}):
            mine.append(_copy(mine[0], id=f"due:{m['due']}", trigger=f"due:{m['due']}", at=m["due"]))
    return sorted(mine, key=lambda r: (r["at"], r["id"]))


def _filter_at(a):
    return next((k for k, s in enumerate(a["steps"]) if s["app"] == "Filter" or s["action"].lower().startswith(("filter", "only "))), None)


def _login_at(a):
    """The first step that logs in to write something; an automation that writes nothing fails at its last login."""
    logins = [k for k, s in enumerate(a["steps"]) if s["app"] not in BUILT_IN]
    return next((k for k in logins if a["steps"][k]["effect"] != "read"), logins[-1] if logins else 0)


def fields(a: dict, healed: list) -> list:
    """[{field, step, watched}] for the fields the automation writes, taken from its first step that writes them.
    A field counts once nearly every run carried it, so an optional one isn't offered."""
    out = {}
    for k, s in enumerate(a["steps"]):
        if s["effect"] == "read":
            continue
        have = [r["steps"][k]["input"] for r in healed if len(r["steps"]) > k]
        for f in sorted({f for i in have for f in i}):
            if f not in out and sum(not is_blank(i.get(f)) for i in have) >= max(MIN_RUNS, .95 * len(have)):
                out[f] = {"field": f, "step": k, "watched": f in s["required"]}
    return sorted(out.values(), key=lambda x: (x["field"] != "amount_cents", x["field"] != "email", x["field"]))


def quiet_limit(healed: list, now: datetime):
    """The shortest limit that wouldn't have raised a single alarm this week, with a quarter to spare. None
    without enough history to say."""
    if len(healed) < MIN_RUNS:
        return None
    ts = [_t(r["at"]) for r in healed] + [now]
    gap = max((b - a).total_seconds() / 3600 for a, b in zip(ts, ts[1:]))
    return next((x for x in LIMITS if x >= gap * 1.25), None)


def broken(a: dict, healed: list, fault: str, at: str, field=None) -> list:
    """The healed runs with the fault in every one from `at` on."""
    if fault == "stop":
        return [r for r in healed if r["at"] < at]
    out = []
    k = {"login": _login_at(a), "filter": _filter_at(a), "blank": next((x["step"] for x in fields(a, healed) if x["field"] == field), None)}[fault]
    if k is None:
        raise ValueError("This automation has no filter." if fault == "filter" else "That field isn't written by this automation.")
    for r in healed:
        if r["at"] >= at:
            r = _copy(r)
            if fault == "blank":
                for s in r["steps"][k:]:
                    if field in s["input"]:
                        s["input"][field] = ""
            else:
                r["status"] = "error" if fault == "login" else "filtered"
                r["steps"][k].update(status=r["status"], output={}, error={"http": 401, "message": "The access token is expired or invalid."} if fault == "login" else None)
                for s in r["steps"][k + 1:]:
                    s.update(status="skipped", input={}, output={})
        out.append(r)
    return out


def noticed(a: dict, runs: list, at: str, now: datetime) -> dict | None:
    """What real detection makes of it: {cause, alerts: [[time, severity]]}, an alert when it first sees an
    incident and another if that becomes a P1 later. None if it never does."""
    looks = {_t(r["at"]) for r in runs if r["at"] >= at}
    if a.get("quiet_hours"):
        looks.add(max((_t(r["at"]) for r in runs), default=_t(at)) + timedelta(hours=a["quiet_hours"]) + STEP)
    if a.get("schedule"):
        h, m = map(int, a["schedule"].split(":"))
        d = _t(at).replace(hour=h, minute=m, second=0)
        looks |= {d + timedelta(days=k, minutes=31) for k in range((now - d).days + 1)}
    looks = sorted(x for x in looks if _t(at) <= x <= now)

    def seen(k, need):
        upto = looks[k].strftime(FMT)
        found = build([r for r in runs if r["at"] <= upto], looks[k], {a["id"]: a})
        return next((i for i in found if i["last"] >= at and (i["severity"] == "P1" or not need)), None)

    def earliest(need):          # a fault that is still there is still found later, so the first look that finds it can be halved towards
        lo, hi = 0, len(looks) - 1
        if hi < 0 or not seen(hi, need):
            return None
        while lo < hi:
            mid = (lo + hi) // 2
            lo, hi = (lo, mid) if seen(mid, need) else (mid + 1, hi)
        return [looks[lo].strftime(FMT), seen(lo, need)]
    first = earliest(False)
    if not first:
        return None
    alerts = [[first[0], first[1]["severity"]]]
    if first[1]["severity"] != "P1":
        worse = earliest(True)
        if worse:
            alerts.append([worse[0], "P1"])
    return {"cause": first[1]["cause"], "alerts": alerts}


def reach(hit: dict | None, times: list, at: str, end: str, rules=None, quiet=QUIET) -> dict:
    """When a person hears about it and what is lost by then. `times` is [[time, cents]] for every run the
    automation should have made."""
    heard, where, sev = None, None, None
    for t, s in hit["alerts"] if hit else ():
        rule, t = (rules or DEFAULT_RULES)[s], _t(t)
        if rule["channel"] == "digest" or in_quiet(t.hour, quiet) and not rule["ignore_quiet"]:
            t = t.replace(hour=quiet[1], minute=0, second=0) + timedelta(days=1 if t.hour >= quiet[1] else 0)
        t = t.strftime(FMT)
        if heard is None or t < heard:
            heard, where, sev = t, rule["channel"], s
    stop = heard if heard and heard < end else end
    lost = [c for x, c in times if at <= x <= stop]
    return {"heard": heard, "channel": where, "severity": sev, "lost": len(lost), "value_cents": sum(lost)}


def times_of(healed: list) -> list:
    return [[r["at"], r["steps"][0]["input"].get("amount_cents", 0)] for r in healed]


def faults_of(a: dict, healed: list) -> list:
    """[(fault, field)] that can be drilled on this automation."""
    if not healed:
        return []
    return [("login", None), *(("blank", f["field"]) for f in fields(a, healed)), *([("filter", None)] if _filter_at(a) is not None else []), ("stop", None)]


def watch(a: dict, fault: str, healed: list, now: datetime, field=None) -> dict | None:
    """The automation with the watch that would close this blind spot, or None if there isn't one."""
    if fault == "blank":
        f = next((x for x in fields(a, healed) if x["field"] == field), None)
        return f and set_field(a, f["step"], field, True)
    if fault == "stop" and not a.get("schedule"):       # a missed schedule is noticed by itself
        n = quiet_limit(healed, now)
        return {**a, "quiet_hours": n} if n else None
    return None


def set_field(a: dict, step: int, field: str, on: bool) -> dict:
    steps = [dict(s) for s in a["steps"]]
    steps[step]["required"] = sorted(set(steps[step]["required"]) | {field}) if on else [f for f in steps[step]["required"] if f != field]
    return {**a, "steps": steps}


def drill(a: dict, healed: list, fault: str, at: str, now: datetime, field=None) -> dict | None:
    """What noticed() says for one fault, with the automation's watches as they are."""
    a = {**a, "quiet_since": None, "first_seen": None}       # as if it had been watched like this all week
    runs = [annotate(r, {a["id"]: a}) for r in broken(a, healed, fault, at, field)]
    # the week before, so a drill on the first day has history to compare with
    before = [_copy(r, id=f"before:{r['id']}", trigger=f"before:{r['trigger']}", at=(_t(r["at"]) - timedelta(days=7)).strftime(FMT)) for r in healed if _t(r["at"]) > now - timedelta(days=7)]
    return noticed(a, sorted([annotate(r, {a["id"]: a}) for r in before] + runs, key=lambda r: r["at"]), at, now)


def coverage(a: dict, healed: list, now: datetime) -> dict:
    """What is watched on one automation and what would go wrong unheard."""
    fs = fields(a, healed)
    return {"automation": a["id"], "fields": fs, "filter": _filter_at(a) is not None, "schedule": a.get("schedule"), "quiet_hours": a.get("quiet_hours"), "suggested_hours": quiet_limit(healed, now), "runs": len(healed),
            "blind": [f"blank:{f['field']}" for f in fs if not f["watched"]] + (["stop"] if healed and not a.get("schedule") and not a.get("quiet_hours") else [])}


def table(autos: dict, runs: list, now: datetime, starts: list) -> dict:
    """Every drill the console offers, worked out in advance: as things are, and with the blind spot closed."""
    out = {}
    for aid, a in autos.items():
        healed = heal(a, runs, now)
        rows = {}
        for fault, field in faults_of(a, healed):
            w = watch(a, fault, healed, now, field)
            closed = w and w != a
            rows[f"{fault}:{field}" if field else fault] = {"now": [drill(a, healed, fault, at, now, field) for at in starts], "watched": [drill(w, healed, fault, at, now, field) for at in starts] if closed else None}
        out[aid] = {**coverage(a, healed, now), "times": times_of(healed), "faults": rows}
    return out
