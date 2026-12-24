"""Thousands of runs become a short list: one incident per automation, step and cause, ranked by what it costs."""
from __future__ import annotations

from .detect import CAUSES, SILENT, _t, annotate, carried, failure_of, filter_breaks, missed_runs, quiet_spells
from .normalize import normalize
from .world import BY_ID, NOW

SEV_ORDER = {"P1": 0, "P2": 1, "P3": 2}


def load(natives: list, autos: dict = BY_ID) -> list:
    return [annotate(normalize(p), autos) for p in natives]


def severity(cause, a, ongoing, n, value) -> str:
    if cause in ("duplicate", "bad_data"):
        return "P3"
    if cause in SILENT or ongoing:
        return "P1" if a["value"] or cause in SILENT and n > 20 else "P2"
    if cause == "partial_send" or value >= 500000:
        return "P1" if value >= 500000 else "P2"
    return "P2" if n >= 10 else "P3"


def build(runs: list, now=NOW, autos: dict = BY_ID) -> list:
    groups = {}
    breaks, seen = filter_breaks(runs), carried(runs)
    by_auto = {}
    for r in runs:
        by_auto.setdefault(r["automation"], []).append(r)
    for aid, rs in by_auto.items():
        for r in rs:
            f = failure_of(r, seen)
            if not f and r["id"] in breaks.get(aid, ()):
                f = {"step": next(i for i, s in enumerate(r["steps"]) if s["status"] == "filtered"), "cause": "silent_filter"}
            if f:
                groups.setdefault((aid, f["step"], f["cause"]), {"field": f.get("field"), "runs": []})["runs"].append(r)
    out = []
    for (aid, step, cause), g in groups.items():
        a, rs = autos[aid], g["runs"]
        last = rs[-1]["at"]
        healthy_after = any(r["at"] > last and r["status"] == "success" and not failure_of(r, seen) for r in by_auto[aid])
        value = sum(r["steps"][0]["input"].get("amount_cents", 0) for r in rs)
        sample = next((s["error"] for r in rs for s in r["steps"] if s.get("error")), None)
        out.append({"automation": aid, "step": step, "cause": cause, "field": g["field"], "first": rs[0]["at"], "last": last, "ongoing": not healthy_after,
                    "runs": [r["id"] for r in rs], "value_cents": value, "error": sample, "app": rs[0]["steps"][step]["app"], "action": rs[0]["steps"][step]["action"],
                    "severity": severity(cause, a, not healthy_after, len(rs), value)})
    missed = {}
    for m in missed_runs(runs, now, autos):
        missed.setdefault(m["automation"], []).append(m["due"])
    for aid, due in missed.items():
        a = autos[aid]
        out.append({"automation": aid, "step": 0, "cause": "missed_schedule", "field": None, "first": due[0], "last": due[-1], "ongoing": not any(r["at"] > due[-1] for r in by_auto.get(aid, ())), "runs": [], "missed": due, "value_cents": 0,
                    "error": None, "app": a["steps"][0]["app"], "action": a["steps"][0]["action"], "severity": "P1"})
    for aid, due in quiet_spells(runs, now, autos).items():
        a = autos[aid]
        ongoing = not any(r["at"] > due[-1] for r in by_auto.get(aid, ()))
        out.append({"automation": aid, "step": 0, "cause": "gone_quiet", "field": None, "first": due[0], "last": due[-1], "ongoing": ongoing, "runs": [], "missed": due, "value_cents": 0,
                    "error": None, "app": a["steps"][0]["app"], "action": a["steps"][0]["action"], "severity": severity("gone_quiet", a, ongoing, len(due), 0)})
    out.sort(key=lambda x: (SEV_ORDER[x["severity"]], not x["ongoing"], -x["value_cents"], x["first"]))
    for i, x in enumerate(out):
        x["id"] = f"INC-{i + 101}"
        x["title"] = f"{CAUSES[x['cause']][0]}: {autos[x['automation']]['name']}"
    return out


def retried(runs: list) -> set:
    """Ids of runs whose trigger went through in a later run: the platform, or a person in it, already
    replayed them, so doing it here as well would write everything twice."""
    seen, out, good = carried(runs), set(), set()
    for r in reversed(runs):
        k = (r["automation"], r["trigger"])
        if r["status"] == "success" and not failure_of(r, seen):
            good.add(k)
        elif k in good:
            out.add(r["id"])
    return out


def signature(inc: dict) -> str:
    """What makes two incidents the same problem: the automation, the step and the cause."""
    return f"{inc['automation']}:{inc['step']}:{inc['cause']}"


def health(runs: list, incidents: list, autos: dict = BY_ID, start=None) -> dict:
    """Per automation: runs per hour-bucket and a status, for the status wall."""
    out = {}
    bad = {r: i["id"] for i in incidents for r in i["runs"]}
    start = start or min((_t(r["at"]) for r in runs), default=NOW)
    for aid in autos:
        rs = [r for r in runs if r["automation"] == aid]
        buckets = [[0, 0] for _ in range(7 * 4)]
        for r in rs:
            b = max(0, min(int((_t(r["at"]) - start.replace(hour=0, minute=0, second=0)).total_seconds() // (6 * 3600)), 27))
            buckets[b][1 if r["id"] in bad else 0] += 1
        incs = [i for i in incidents if i["automation"] == aid]
        out[aid] = {"runs": len(rs), "failed": sum(r["id"] in bad for r in rs), "buckets": buckets, "last": rs[-1]["at"] if rs else None, "incidents": [i["id"] for i in incs],
                    "state": "down" if any(i["ongoing"] and i["severity"] != "P3" for i in incs) else "degraded" if incs else "healthy"}
    return out
