"""The connection watch: which logins fail now, which will stop working soon, and what each would take down.

The impact is counted from the last seven days of runs, so "renew QuickBooks" comes with the automations,
runs a day and money a day that would stop."""
from __future__ import annotations

from datetime import datetime, timedelta

from .world import FMT

BUILT_IN = ("Formatter", "Filter")           # steps of the platform itself, no login
LOGIN_CAUSES = ("auth_expired", "permission", "quota")


def usage(autos: dict) -> dict:
    """{app: [automation ids]} for every app with a login."""
    out = {}
    for aid, a in autos.items():
        for s in a["steps"]:
            if s["app"] not in BUILT_IN and aid not in out.setdefault(s["app"], []):
                out[s["app"]].append(aid)
    return dict(sorted(out.items()))


def days_left(expires, now: datetime):
    return None if not expires else (datetime.strptime(expires, "%Y-%m-%d").date() - now.date()).days


def impact(aids: list, runs: list, now: datetime, days: int = 7) -> dict:
    """Runs and value a day, from the last `days` days."""
    since = (now - timedelta(days=days)).strftime(FMT)
    rs = [r for r in runs if r["automation"] in aids and since <= r["at"]]
    value = sum(r["steps"][0]["input"].get("amount_cents", 0) for r in rs if r["steps"])
    return {"automations": len(aids), "runs_per_day": round(len(rs) / days, 1), "value_per_day_cents": round(value / days)}


def forecast(conn: dict, autos: dict, runs: list, now: datetime, warn_days: int) -> dict:
    left = days_left(conn["expires"], now)
    level = "failing" if not conn["ok"] else "none" if left is None else "expired" if left < 0 else "soon" if left <= warn_days else "later"
    used = usage(autos).get(conn["app"], [])
    return {**conn, "days_left": left, "level": level, "used_by": used, **impact(used, runs, now)}


def order(rows: list) -> list:
    rank = {"failing": 0, "expired": 1, "soon": 2, "later": 3, "none": 4}
    return sorted(rows, key=lambda c: (rank[c["level"]], c["days_left"] if c["days_left"] is not None else 9999, c["app"]))


def warning(c: dict, autos: dict) -> str:
    names = ", ".join(autos[a]["name"] for a in c["used_by"])
    when = "has expired" if c["days_left"] < 0 else "expires today" if c["days_left"] == 0 else f"expires in {c['days_left']} day{'s' if c['days_left'] != 1 else ''}, on {c['expires']}"
    money = f" and ${c['value_per_day_cents'] / 100:,.0f}" if c["value_per_day_cents"] else ""
    return f"The {c['app']} login ({c['account']}) {when}. It would stop {names}: about {c['runs_per_day']:g} runs{money} a day."
