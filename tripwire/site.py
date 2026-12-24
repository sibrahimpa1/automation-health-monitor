"""Builds the live demo: one self-contained HTML file with inline CSS, JS and the synthetic week."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import timedelta
from pathlib import Path

from . import budgets as BG
from . import changes as CH
from . import drill as DR
from .alerts import DEFAULT_RULES, QUIET, slack_payload
from .desk import ROLES
from .detect import BLOCKING_FIX, CAUSES, SILENT
from .replay import SandboxApps, execute, plan
from .world import AUTOMATIONS, BY_ID, CHANGES, CONNECTIONS, NOW, PEOPLE, START

WEB = Path(__file__).parent / "web"


DRILL_STARTS = [f"{START + timedelta(days=d):%Y-%m-%d}T{h}:00:00" for d in range(7) for h in ("02", "10")]


def _slim(r):
    return {**{k: r[k] for k in ("id", "automation", "at", "status", "trigger", "platform")}, "steps": r["steps"]}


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
    from .service import demo_run, platform_of
    svc = demo_run(until="alerts")
    sn = svc.snapshot()
    for k in ("discovered", "digests", "replays", "repairs", "incidents", "connections", "budgets", "changes", "deliveries", "warnings", "role_matrix", "audit_ok"):
        sn.pop(k, None)
    jobs = svc.jobs.list(limit=100000)
    sn["jobs"] = [j for j in jobs if j["kind"] not in ("run.ingest", "change.ingest") or j["status"] != "done"][:60]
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
    # what each replay would do, worked out by the same code the service runs: once with only the first
    # problem fixed (`stops`), once with everything fixed (`outcomes`)
    plans, outcomes, stops = {}, {}, {}
    for i in w["incidents"]:
        plans[i["id"]] = {"quiet": plan(i, by, False), "notify": plan(i, by, True)}
        outcomes[i["id"]] = {}
        for v, p in plans[i["id"]].items():
            for all_fixed in (False, True):
                apps = SandboxApps(w["incidents"], by)
                apps.repair(i["app"])
                if all_fixed:
                    apps.locks = {}
                res = execute(p, i, apps)["results"]
                if all_fixed:
                    outcomes[i["id"]][v] = {r["run"]: r["result"] for r in res}
                else:
                    stops.setdefault(i["id"], {r["run"]: {"app": r["app"], "error": r["error"]} for r in res if r["result"] == "failed"})
            for x in p["items"]:
                x.pop("via", None)
    changes = [CH.clean({k: v for k, v in c.items() if k != "cause"}, BY_ID) for c in CHANGES]
    suspects = {i["id"]: CH.suspects(i, w["runs"], changes, BY_ID) for i in w["incidents"]}
    windows = {i["id"]: CH.window(i, w["runs"]) for i in w["incidents"]}
    ev = BG.events(w["runs"], w["incidents"])
    budgets = {a["id"]: {"saved": BG.default_target(a), "at": {f"{t:g}": BG.track(ev[a["id"]], t, NOW, a["per_day"]) for t in BG.TARGETS}} for a in AUTOMATIONS}
    from . import connections as CN
    from .repair import known_domains
    repair = {i["id"]: {"domains": known_domains(w["runs"], i["automation"]), "rows": [{"run": r, "at": by[r]["at"], "name": by[r]["steps"][0]["input"].get("name", ""), "value": by[r]["steps"][i["step"]]["input"].get("email", ""),
                                                                                    "error": (by[r]["steps"][i["step"]]["error"] or {}).get("message")} for r in i["runs"]]} for i in w["incidents"] if i["cause"] == "bad_data"}
    conns = CN.order([CN.forecast({"app": app, "account": acc, "auth": auth, "expires": exp, "ok": True}, BY_ID, w["runs"], NOW, 7) for app, (acc, auth, exp) in CONNECTIONS.items()])
    data = {"now": NOW.strftime("%Y-%m-%dT%H:%M"), "start": START.strftime("%Y-%m-%d"), "automations": {a["id"]: a for a in AUTOMATIONS}, "people": PEOPLE, "roles": ROLES, "causes": CAUSES, "silent": SILENT, "blocking": BLOCKING_FIX,
            "incidents": w["incidents"], "explanations": w["explanations"], "health": w["health"], "plans": plans, "outcomes": outcomes, "runs": {x: _slim(by[x]) for x in sorted(keep)},
            "recent": recent, "score": score, "rules": DEFAULT_RULES, "quiet": QUIET, "slack": {i["id"]: slack_payload(i, w["explanations"][i["id"]]) for i in w["incidents"]}, "svc": svc_payload(), "repair": repair, "conns": conns, "login_causes": list(CN.LOGIN_CAUSES),
            "stops": stops, "changes": changes, "suspects": suspects, "windows": windows, "budgets": budgets, "drills": {"starts": DRILL_STARTS, "autos": DR.table(BY_ID, w["runs"], NOW, DRILL_STARTS)}, "targets": [f"{t:g}" for t in BG.TARGETS]}
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for mark, name in (("/*__CSS__*/", "style.css"), ("/*__ICONS__*/", "icons.js"), ("/*__GATE__*/", "gate.js"), ("/*__REPAIR__*/", "repair.js"), ("/*__REPORT__*/", "report.js"), ("/*__DRILL__*/", "drill.js"), ("/*__OPS__*/", "ops.js"), ("/*__APP__*/", "app.js")):
        html = html.replace(mark, (WEB / name).read_text(encoding="utf-8"))
    html = html.replace("__FONT__", base64.b64encode((WEB / "inter.woff2").read_bytes()).decode())
    html = html.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
    # only these exact scripts may run, and the page can't call out anywhere
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", html, re.S))
    html = html.replace("__CSP__", f"default-src 'none'; script-src {hashes}; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
