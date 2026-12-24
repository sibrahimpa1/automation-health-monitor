"""The report after an incident, written from what was recorded: the runs, the change someone confirmed, the
actions and the replay. Nothing in it is generated prose, so it can go to a client as it is.

web/report.js is a port of render(); tests/test_parity.py keeps the two identical."""
from __future__ import annotations

import re
from datetime import datetime

from .detect import SILENT

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def md(s) -> str:
    """Platform text inside Markdown: one line, with nothing that formats or links."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", re.sub(r"\s+", " ", str(s))).strip()


def day(at: str) -> str:
    d = datetime.strptime(at[:16], "%Y-%m-%dT%H:%M")
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {at[11:16]}"


def span(a: str, b: str) -> str:
    m = int((datetime.strptime(b[:16], "%Y-%m-%dT%H:%M") - datetime.strptime(a[:16], "%Y-%m-%dT%H:%M")).total_seconds() // 60)
    d, h, m = m // 1440, m % 1440 // 60, m % 60
    parts = [f"{d} d" if d else "", f"{h} h" if h else "", f"{m} min" if m and not d else ""]
    return " ".join(p for p in parts if p) or "0 min"


def _runs(n):
    return f"{n} run{'' if n == 1 else 's'}"


def money(cents) -> str:
    return f"${int(cents / 100 + .5):,}"


def facts(inc: dict, st: dict, res: dict, plan: dict | None, a: dict, owner: str, budget: dict, change: dict | None, by, name) -> dict:
    """Everything the report says, as data. `name` turns a user id into a name."""
    units = inc.get("missed") or inc["runs"]
    fixed = sum(r.get("result") == "recovered" for r in st["repaired"].values())
    got, had, dropped = res.get("recovered", 0) + fixed, res.get("already", 0), len(st["discarded"])
    noop = sum(r["result"] == "nothing to do" for r in res.get("results", []))
    if st["status"] == "closed":
        dropped = len(units) - got - had - noop
    log = st["log"]
    back = max((k for k, e in enumerate(log) if e["who"] == "system" and e["what"].startswith("came back")), default=0)
    log = [e for e in log[back:] if e.get("at")]          # this time round, not the times it was settled before
    timeline = [{"at": inc["first"], "who": None, "what": "First run missed" if inc.get("missed") else "First failure"}, {"at": inc["last"], "who": None, "what": "Last run missed" if inc.get("missed") else "Last failure"}]
    if change:
        timeline.append({"at": change["at"], "who": change["who"], "what": change["what"]})
    timeline += [{"at": e["at"], "who": name(e["who"]), "what": e["what"][:1].upper() + e["what"][1:]} for e in log]
    if inc["cause"] == "gone_quiet":
        timeline[0]["what"], timeline[1]["what"] = "Quiet for too long", "Quiet for too long"
        timeline, got, had, noop, dropped, units = timeline[:1] + (timeline[2:] if inc["first"] == inc["last"] else timeline[1:]), 0, 0, 0, 0, []
    ended = st["status"] in ("resolved", "closed")
    return {"id": inc["id"], "title": inc["title"], "severity": inc["severity"], "status": {"planned": "plan proposed"}.get(st["status"], st["status"]), "owner": owner, "first": inc["first"], "last": inc["last"],
            "missed": bool(inc.get("missed")), "quiet": inc["cause"] == "gone_quiet", "silent": inc["cause"] in SILENT, "one_off": inc["cause"] == "bad_data", "error": (inc.get("error") or {}).get("message"),
            "impact": {"runs": len(units), "value_cents": inc["value_cents"], "recovered": got, "already": had + noop, "dropped": dropped, "waiting": max(0, len(units) - got - had - noop - dropped),
                       "held": plan["held_sends"] if plan and res else 0},
            "budget": {"target": budget["target"], "used": budget["used"]},
            "cause": {**{k: change[k] for k in ("what", "who", "at", "before", "after")}, "by": by} if change else None, "no_cause": by if by and not change else None,
            "timeline": timeline, "acked": next((e["at"] for e in log if e["who"] != "system"), None), "ended": log[-1]["at"] if ended and log else None}


def followups(f: dict) -> list:
    i, out = f["impact"], []
    if not f["cause"] and not f["one_off"]:
        out.append("Find the cause: no change is confirmed.")
    if i["waiting"]:
        out.append(f"Recover the {_runs(i['waiting'])} still waiting.")
    if i["dropped"]:
        out.append(f"Check the {_runs(i['dropped'])} dropped without a replay with the owner.")
    if i["held"]:
        out.append(f"Decide whether to send the {i['held']} notification{'' if i['held'] == 1 else 's'} that were held.")
    if f["silent"]:
        out.append("Add a check on the output: these runs reported no error.")
    if f["budget"]["used"] >= 1:
        out.append(f"The error budget is spent ({int(f['budget']['used'] * 100 + .5)}% of the week's). Hold other changes to this automation.")
    return out


def render(f: dict) -> str:
    i, unit = f["impact"], "scheduled runs didn't start" if f["missed"] else "runs were affected"
    if i["runs"] == 1:
        unit = "scheduled run didn't start" if f["missed"] else "run was affected"
    lines = [f"# {f['id']}: {md(f['title'])}", "", f"{f['severity']}, {f['status']}. Owner: {md(f['owner'])}.", "",
             "## Impact", "", f"- {i['runs']} {unit}, from {day(f['first'])} to {day(f['last'])}." + (f" Value: {money(i['value_cents'])}." if i["value_cents"] else "")]
    if f["quiet"]:
        lines[-1] = f"- Nothing arrived, from {day(f['first'])}" + (f" to {day(f['last'])}." if f["first"] != f["last"] else ".")
    done = [(i["recovered"], "recovered"), (i["already"], "had gone through already"), (i["dropped"], "dropped"), (i["waiting"], "waiting")]
    lines.append("- " + (", ".join(f"{n} {w}" for n, w in done if n) or "Nothing to recover") + ".")
    lines.append(f"- Error budget at a {f['budget']['target'] * 100:g}% target: {int(f['budget']['used'] * 100 + .5)}% used this week.")
    lines += ["", "## Cause", ""]
    if f["cause"]:
        c = f["cause"]
        lines.append(f"{md(c['what'])} ({md(c['who'])}, {day(c['at'])}). Confirmed by {md(c['by'])}.")
        if c["before"] is not None or c["after"] is not None:
            lines += ["", f"- Before: {md(c['before'] or 'nothing')}", f"- After: {md(c['after'] or 'nothing')}"]
    else:
        lines.append(("The records themselves were wrong." if f["one_off"] else "Not confirmed.") if not f["no_cause"] else f"None of the recorded changes, according to {md(f['no_cause'])}.")
    if f["error"]:
        lines += ["", f"The app answered: {md(f['error'])}"]
    lines += ["", "## Timeline", ""] + [f"- {day(e['at'])}: {md(e['what'])}" + (f" ({md(e['who'])})" if e["who"] else "") for e in sorted(f["timeline"], key=lambda e: e["at"][:16])]
    if f["acked"] or f["ended"]:
        lines += ["", "## Response", ""]
        if f["acked"]:
            lines.append(f"- First failure to someone on it: {span(f['first'], f['acked'])}")
        if f["ended"]:
            lines.append(f"- First failure to {f['status']}: {span(f['first'], f['ended'])}")
    todo = followups(f)
    if todo:
        lines += ["", "## Follow-up", ""] + [f"- [ ] {t}" for t in todo]
    return "\n".join(lines) + "\n"
