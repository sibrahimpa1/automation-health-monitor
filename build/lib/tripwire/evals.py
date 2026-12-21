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
            "explanations": len(w["explanations"]), "rejected": len(rej), "rejected_ids": rej, "double_effects": twice + sent_again, "recovered": recovered, "rows": rows,
            "repair": repair_eval()}


# The repair bench: planted bad addresses with the one right correction, and values that must be left alone.
DOMAINS = {"example.com": 40, "brightwell.example": 12, "gmail.com": 6, "rarely.example": 1}
REPAIR_CASES = [
    ("ana.reed@example", "ana.reed@example.com", "likely"), ("ana.reed@@example.com", "ana.reed@example.com", "fix"),
    (" ana.reed @example.com", "ana.reed@example.com", "fix"), ("ana.reed@example,com", "ana.reed@example.com", "fix"),
    ("ana.reed@exmaple.com", "ana.reed@example.com", "likely"), ("ana.reed@gmial.com", "ana.reed@gmail.com", "likely"),
    ("ana.reed@brightwell", "ana.reed@brightwell.example", "likely"), ("ANA.REED@EXAMPLE,COM", "ANA.REED@EXAMPLE.COM", "fix"),
    ("ana.reed", None, None), ("ana@reed@example.com", None, None), ("ana.reed@nowhere", None, None), ("", None, None),
    ("ana.reed@example.com", None, None), ("ana.reed@rarely.example", None, None), ("ana.reed@exampel.org", None, None),
    ("a@b.co", None, None),
]


def repair_eval() -> dict:
    from .repair import suggest, valid
    rows = []
    for value, want, kind in REPAIR_CASES:
        got = suggest(value, DOMAINS)
        ok = (got is None) if want is None else bool(got) and got["value"] == want and got["kind"] == kind and valid(got["value"])
        rows.append({"value": value, "want": want, "kind": kind, "got": got and got["value"], "got_kind": got and got["kind"], "ok": ok, "control": want is None})
    return {"cases": len(rows), "right": sum(r["ok"] for r in rows), "controls": sum(r["control"] for r in rows),
            "controls_left_alone": sum(r["ok"] for r in rows if r["control"]), "rows": rows}
