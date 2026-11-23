"""Builds the live demo: one self-contained HTML file with inline CSS, JS and the synthetic week."""
from __future__ import annotations

import json
from pathlib import Path

from .alerts import DEFAULT_RULES, QUIET, route, slack_payload
from .desk import ROLES
from .detect import BLOCKING_FIX, CAUSES, SILENT
from .replay import SandboxApps, execute, plan
from .world import AUTOMATIONS, NOW, PEOPLE, START

WEB = Path(__file__).parent / "web"


def _slim(r):
    return {**{k: r[k] for k in ("id", "automation", "at", "status", "trigger", "platform")}, "steps": r["steps"]}


def build(w: dict, score: dict, out: Path) -> Path:
    by = {r["id"]: r for r in w["runs"]}
    keep = {x for i in w["incidents"] for x in i["runs"]}
    recent = {}
    for r in reversed(w["runs"]):
        if r["id"] not in keep and len(recent.setdefault(r["automation"], [])) < 6:
            recent[r["automation"]].append(r["id"])
    for ids in recent.values():
        keep.update(ids)
    plans, outcomes = {}, {}
    for i in w["incidents"]:
        plans[i["id"]] = {"quiet": plan(i, by, False), "notify": plan(i, by, True)}
        apps = SandboxApps(w["incidents"], by)
        apps.repair(i["app"])
        outcomes[i["id"]] = {v: execute(p, i, apps)["results"] for v, p in (("quiet", plans[i["id"]]["quiet"]),)}
        apps2 = SandboxApps(w["incidents"], by)
        apps2.repair(i["app"])
        outcomes[i["id"]]["notify"] = execute(plans[i["id"]]["notify"], i, apps2)["results"]
    data = {"now": NOW.strftime("%Y-%m-%dT%H:%M"), "start": START.strftime("%Y-%m-%d"), "automations": {a["id"]: a for a in AUTOMATIONS}, "people": PEOPLE, "roles": ROLES, "causes": CAUSES, "silent": SILENT, "blocking": BLOCKING_FIX,
            "incidents": w["incidents"], "explanations": w["explanations"], "health": w["health"], "plans": plans, "outcomes": outcomes, "runs": {x: _slim(by[x]) for x in sorted(keep)},
            "recent": recent, "score": score, "rules": DEFAULT_RULES, "quiet": QUIET, "routes": {i["id"]: route(i) for i in w["incidents"]}, "slack": {i["id"]: slack_payload(i, w["explanations"][i["id"]]) for i in w["incidents"]}}
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for mark, name in (("/*__CSS__*/", "style.css"), ("/*__GATE__*/", "gate.js"), ("/*__APP__*/", "app.js")):
        html = html.replace(mark, (WEB / name).read_text(encoding="utf-8"))
    html = html.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
