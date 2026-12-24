"""Error budgets. Each automation has a target, say 95% good runs, and the rest is its budget for the week.
Alerts look at how fast the budget goes, so six failures in an hour page someone and one odd record
doesn't.

- Page: at least a quarter of the week's budget gone in 6 hours, over 3 or more failures, still failing.
- Ticket: at least half gone in 48 hours, over 2 or more failures.
- An automation that runs about once a day has to page on a single miss, so its minimum is 1.
A duplicate the app refused costs nothing, because nothing was lost. A replay doesn't give budget back:
the customer still waited."""
from __future__ import annotations

from datetime import datetime, timedelta

from .world import FMT

TARGETS = (.90, .95, .98, .99, .995)
FAST_H, FAST_USED, FAST_MIN = 6, .25, 3
SLOW_H, SLOW_USED, SLOW_MIN = 48, .5, 2
QUIET_H = 24        # an alert closes after a day without a failure
FREE = ("duplicate",)


def default_target(a: dict) -> float:
    return a.get("target") or (.98 if a.get("value") else .95)


def check_target(t) -> float:
    if isinstance(t, bool) or t not in TARGETS:
        raise ValueError(f"A target is one of {', '.join(f'{x:.1%}'.replace('.0%', '%') for x in TARGETS)}.")
    return float(t)


def events(runs: list, incidents: list) -> dict:
    """{automation: [(time, good)]}, a missed scheduled run counting as a bad one."""
    bad = {r for i in incidents if i["cause"] not in FREE for r in i["runs"]}
    out = {}
    for r in runs:
        out.setdefault(r["automation"], []).append((r["at"], r["id"] not in bad))
    for i in incidents:
        for due in i.get("missed") or []:
            out.setdefault(i["automation"], []).append((due, False))
    return {k: sorted(v) for k, v in out.items()}


def track(ev: list, target: float, now: datetime, per_day=None, days: int = 7, points: int = 28) -> dict:
    """Where the budget stands, how it got there and which alerts it would have raised."""
    ts = [(datetime.strptime(t, FMT), ok) for t, ok in ev]
    ts = [x for x in ts if x[0] <= now]
    per_day = per_day or 0
    minimum = 1 if per_day and per_day <= 1.5 else None

    def look(t):
        week = [x for x in ts if t - timedelta(days=days) < x[0] <= t]
        if not week:
            return None
        seen = min(days, max(1.0, (t - ts[0][0]).total_seconds() / 86400))
        allowed = (1 - target) * max(len(week) / seen * days, per_day * days)
        bad = [x[0] for x in week if not x[1]]
        fast, slow = (sum(b > t - timedelta(hours=h) for b in bad) for h in (FAST_H, SLOW_H))
        return {"total": len(week), "bad": len(bad), "allowed": allowed, "used": len(bad) / allowed, "fast": fast, "fast_used": fast / allowed, "slow": slow, "slow_used": slow / allowed,
                "last_bad": bad[-1] if bad else None, "failing": not week[-1][1]}

    alerts, open_ = [], None
    for t, ok in ts:
        s = look(t)
        if open_ and (s["last_bad"] is None or t - open_["_last"] > timedelta(hours=QUIET_H)):
            open_ = None
        if ok:
            continue
        kind = "page" if s["fast"] >= (minimum or FAST_MIN) and s["fast_used"] >= FAST_USED else "ticket" if s["slow"] >= (minimum or SLOW_MIN) and s["slow_used"] >= SLOW_USED else None
        if kind and (open_ is None or kind == "page" and open_["kind"] == "ticket"):
            open_ = {"at": t.strftime(FMT), "kind": kind, "failures": s["fast"] if kind == "page" else s["slow"], "hours": FAST_H if kind == "page" else SLOW_H,
                     "used": round(s["fast_used"] if kind == "page" else s["slow_used"], 3)}
            alerts.append(open_)
        if open_:
            open_["_last"] = t
    end = look(now)
    firing = bool(open_ and now - open_["_last"] <= timedelta(hours=QUIET_H) and end and end["failing"])
    line = []
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    for k in range(points):
        t = min(now, start + timedelta(hours=(k + 1) * days * 24 / points))
        s = look(t)
        line.append(None if s is None else round(1 - s["used"], 3))
    end = end or {"total": 0, "bad": 0, "allowed": (1 - target) * per_day * days, "used": 0.0}
    return {"target": target, "total": end["total"], "bad": end["bad"], "allowed": round(end["allowed"], 2), "used": round(end["used"], 3), "firing": firing,
            "state": "burning" if firing else "spent" if end["used"] >= 1 else "ok", "alerts": [{k: v for k, v in a.items() if k != "_last"} for a in alerts], "line": line}
