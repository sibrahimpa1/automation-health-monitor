"""Scores the monitor against what really happened in the synthetic week."""
from __future__ import annotations

from . import world
from .desk import Desk
from .explain import explain
from .incidents import build, health, load
from .replay import plan


def run_week() -> dict:
    natives, labels = world.generate()
    runs = load(natives)
    incidents = build(runs)
    return {"runs": runs, "labels": labels, "incidents": incidents, "explanations": {i["id"]: explain(i) for i in incidents}, "health": health(runs, incidents)}


def score(w: dict) -> dict:
    rows = []
    for sc in world.SCENARIOS:
        hit = next((i for i in w["incidents"] if i["automation"] == sc["automation"] and i["cause"] == sc["cause"]), None)
        true_runs = {r for r, s in w["labels"].items() if s == sc["id"]}
        found = set(hit["runs"]) if hit else set()
        rows.append({"id": sc["id"], "automation": sc["automation"], "cause": sc["cause"], "found": bool(hit), "incident": hit["id"] if hit else None,
                     "true_runs": len(true_runs), "matched": len(true_runs & found), "extra": len(found - true_runs), "silent": sc["cause"].startswith("silent") or sc["cause"] == "missed_schedule"})
    healthy = [r for r in w["runs"] if r["id"] not in w["labels"]]
    flagged = {x for i in w["incidents"] for x in i["runs"]}
    rej = [i for i, e in w["explanations"].items() if e["rejected"]]
    # replay safety: run every incident's plan twice and count anything done twice
    desk = Desk(w["incidents"], w["runs"])
    for i in w["incidents"]:
        desk.apps.repair(i["app"])
    by = {r["id"]: r for r in w["runs"]}
    from .replay import execute
    twice, sent_again, recovered = 0, 0, 0
    for i in w["incidents"]:
        p = plan(i, by, notify=True)
        before = len(desk.apps.sent)
        recovered += execute(p, i, desk.apps)["recovered"]
        once = len(desk.apps.sent)
        execute(p, i, desk.apps)
        twice += len(desk.apps.sent) - once
        for x in p["items"]:
            if any(s["why"] == "already sent" and s["step"] in x["do"] for s in x["skip"]):
                sent_again += 1
        _ = before
    return {"scenarios": len(rows), "found": sum(r["found"] for r in rows), "silent": sum(r["silent"] for r in rows), "silent_found": sum(r["found"] for r in rows if r["silent"]),
            "runs": len(w["runs"]), "bad_runs": len(w["labels"]), "bad_found": sum(r["matched"] for r in rows), "false_alarms": len([r for r in healthy if r["id"] in flagged]), "healthy_runs": len(healthy),
            "explanations": len(w["explanations"]), "rejected": len(rej), "rejected_ids": rej, "double_effects": twice + sent_again, "recovered": recovered, "rows": rows}
