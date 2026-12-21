"""Builds the live demo: one self-contained HTML file with inline CSS, JS and the synthetic week."""
from __future__ import annotations

import json
from pathlib import Path

from .alerts import DEFAULT_RULES, QUIET, route, slack_payload
from .desk import ROLES
from .detect import BLOCKING_FIX, CAUSES, SILENT
from .replay import SandboxApps, execute, plan
from .world import AUTOMATIONS, BY_ID, CONNECTIONS, NOW, PEOPLE, START

WEB = Path(__file__).parent / "web"


def _slim(r):
    return {**{k: r[k] for k in ("id", "automation", "at", "status", "trigger", "platform")}, "steps": r["steps"]}


HOW = {"zapier": "A Webhooks by Zapier step at the end of each Zap (and on its error path) posts the run. Zapier has no run-history API, so webhooks are the only source.",
       "make": "An error handler route and a final webhook module post the scenario run. GET /scenarios/{id}/logs lists executions, so missed deliveries are backfilled.",
       "n8n": "An Error Trigger workflow and a final HTTP Request node post the execution. GET /api/v1/executions?includeData=true lists them with node runData."}


def _sample(n, keep=2):
    import copy
    n = copy.deepcopy(n)
    if "steps" in n:
        n["steps"] = n["steps"][:keep]
    elif "modules" in n:
        n["modules"] = n["modules"][:keep]
    else:
        names = [x["name"] for x in n["workflowData"]["nodes"]][:keep]
        n["workflowData"]["nodes"] = n["workflowData"]["nodes"][:keep]
        n["data"]["resultData"]["runData"] = {k: v for k, v in n["data"]["resultData"]["runData"].items() if k in names}
    return n


def svc_payload():
    from .platform.logs import RECENT
    from .service import demo_run, platform_of
    RECENT.clear()
    svc = demo_run()
    sn = svc.snapshot()
    jobs = svc.jobs.list(limit=100000)
    sn["jobs"] = [j for j in jobs if j["kind"] != "run.ingest" or j["status"] != "done"][:40]
    sn["retried"] = sum(1 for j in jobs if j["attempts"] > 1 and j["status"] == "done")
    sn["refused"] = sum(1 for a in sn["audit"] if a["action"] == "webhook.refused")
    sn["malformed"] = sum(1 for j in jobs if j["kind"] == "run.ingest" and j["status"] in ("dead", "dropped"))
    errs = {}
    for n in svc.history:
        p = platform_of(n)
        failed = n.get("status") in ("errored", 3, "error")
        if failed and p not in errs:
            errs[p] = _sample(n)
    sn["samples"] = errs
    sn["how"] = HOW
    sn["logs"] = [{k: v for k, v in r.items() if k != "ts"} for r in RECENT]
    return sn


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
    from . import connections as CN
    from .repair import known_domains
    repair = {i["id"]: {"domains": known_domains(w["runs"], i["automation"]), "rows": [{"run": r, "at": by[r]["at"], "name": by[r]["steps"][0]["input"].get("name", ""), "value": by[r]["steps"][i["step"]]["input"].get("email", ""),
                                                                                    "error": (by[r]["steps"][i["step"]]["error"] or {}).get("message")} for r in i["runs"]]} for i in w["incidents"] if i["cause"] == "bad_data"}
    conns = CN.order([CN.forecast({"app": app, "account": acc, "auth": auth, "expires": exp, "ok": True}, BY_ID, w["runs"], NOW, 7) for app, (acc, auth, exp) in CONNECTIONS.items()])
    data = {"now": NOW.strftime("%Y-%m-%dT%H:%M"), "start": START.strftime("%Y-%m-%d"), "automations": {a["id"]: a for a in AUTOMATIONS}, "people": PEOPLE, "roles": ROLES, "causes": CAUSES, "silent": SILENT, "blocking": BLOCKING_FIX,
            "incidents": w["incidents"], "explanations": w["explanations"], "health": w["health"], "plans": plans, "outcomes": outcomes, "runs": {x: _slim(by[x]) for x in sorted(keep)},
            "recent": recent, "score": score, "rules": DEFAULT_RULES, "quiet": QUIET, "routes": {i["id"]: route(i) for i in w["incidents"]}, "slack": {i["id"]: slack_payload(i, w["explanations"][i["id"]]) for i in w["incidents"]}, "svc": svc_payload(), "repair": repair, "conns": conns, "login_causes": list(CN.LOGIN_CAUSES)}
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for mark, name in (("/*__CSS__*/", "style.css"), ("/*__GATE__*/", "gate.js"), ("/*__REPAIR__*/", "repair.js"), ("/*__OPS__*/", "ops.js"), ("/*__APP__*/", "app.js")):
        html = html.replace(mark, (WEB / name).read_text(encoding="utf-8"))
    html = html.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
