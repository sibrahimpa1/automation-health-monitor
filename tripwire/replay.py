"""Replaying failed runs without doing anything twice.

Each run gets its own plan: which steps already happened and are skipped, which run again, and which
would send something to a person. Writes carry an idempotency key, so a repeat is a no-op.
"""
from __future__ import annotations

import hashlib

from .canary import stages
from .world import BY_ID, SCENARIOS

RISKY_VALUE = 100000  # $1,000 of business value
RISKY_RUNS = 20


def idem_key(automation: str, trigger: str, step: int) -> str:
    return hashlib.sha256(f"{automation}|{trigger}|{step}".encode()).hexdigest()[:24]


def plan_run(inc: dict, run: dict, notify: bool = False, retried: bool = False) -> dict:
    cause, steps = inc["cause"], run["steps"]
    item = {"run": run["id"], "trigger": run["trigger"], "at": run["at"], "mode": "resume", "skip": [], "do": [], "held_sends": [], "sends": [], "check_first": False}
    if cause == "duplicate":
        item["mode"] = "noop"
        item["skip"] = [{"step": i, "why": "already in the target app"} for i in range(len(steps))]
        return item
    if retried:
        item["mode"] = "noop"
        item["skip"] = [{"step": i, "why": "a later run did it"} for i in range(len(steps))]
        return item
    if cause == "bad_data":
        item["mode"] = "dead_letter"
        return item
    start = inc["step"] + 1 if cause == "silent_filter" else inc["step"]
    item["check_first"] = cause == "timeout"
    for i, s in enumerate(steps):
        ran_ok = s["status"] == "ok"
        if i < start:
            if s.get("effect") != "read":
                item["skip"].append({"step": i, "why": "already sent" if s.get("effect") == "send" else "already done"})
            continue
        if s.get("effect") == "read":
            item["do"].append(i)
        elif s.get("effect") == "send":
            if ran_ok:
                item["skip"].append({"step": i, "why": "already sent"})
            elif notify:
                item["do"].append(i)
                item["sends"].append(i)
            else:
                item["held_sends"].append(i)
                item["skip"].append({"step": i, "why": "notification held: this is old news"})
        else:
            item["do"].append(i)
    item["via"] = [[steps[i]["app"], steps[i].get("effect", "write")] for i in item["do"]]    # the run's own steps: the automation may have been edited since
    return item


def plan(inc: dict, runs_by_id: dict, notify: bool = False, autos: dict = BY_ID, retried=()) -> dict:
    """`retried` are the runs the platform has since put through itself (see incidents.retried)."""
    a = autos[inc["automation"]]
    if inc["cause"] == "missed_schedule":
        items = [{"run": f"backfill:{d[:10]}", "trigger": f"schedule_{d[:10]}", "at": d, "mode": "backfill", "skip": [], "do": list(range(len(a["steps"]))), "via": [[s["app"], s["effect"]] for s in a["steps"]],
                  "held_sends": [], "sends": [i for i, s in enumerate(a["steps"]) if s["effect"] == "send"], "check_first": False} for d in inc["missed"]]
    else:
        items = [plan_run(inc, runs_by_id[r], notify, r in retried) for r in inc["runs"]]
    active = [x for x in items if x["mode"] in ("resume", "backfill")]
    pace = {"rate_limit": (3, 60), "upstream_error": (5, 30), "quota": (5, 60)}.get(inc["cause"], (100, 0))
    sends = sum(len(x["sends"]) for x in items)
    return {"incident": inc["id"], "notify": notify, "items": items, "replay": len(active), "noop": sum(x["mode"] == "noop" for x in items), "dead_letters": sum(x["mode"] == "dead_letter" for x in items),
            "sends": sends, "held_sends": sum(len(x["held_sends"]) for x in items), "already_sent": sum(1 for x in items for s in x["skip"] if s["why"] == "already sent"),
            "stages": stages(items, runs_by_id), "check_first": sum(x["check_first"] for x in items), "batch": pace[0], "delay_s": pace[1],
            "risky": bool(active) and (bool(sends) or not a.get("reviewed", True) or inc["value_cents"] >= RISKY_VALUE or len(active) > RISKY_RUNS)}


class SandboxApps:
    """Stands in for the connected apps. Keeps what was written, so a double write would be visible."""

    def __init__(self, incidents=(), runs_by_id=None):
        self.written, self.sent, self.calls = {}, [], 0
        self.broken = {i["app"] for i in incidents if i["ongoing"] and i["cause"] in ("auth_expired", "permission", "schema_changed", "quota", "silent_blank", "silent_filter", "not_found")}
        self.landed, self.locks = set(), {}       # locks: {key: [app, message]}, records one app still refuses after the first fix
        for sc in SCENARIOS:
            if sc.get("then") and runs_by_id:
                th, inc = sc["then"], next((i for i in incidents if i["automation"] == sc["automation"] and i["cause"] == sc["cause"]), None)
                for rid in inc["runs"] if inc else []:
                    if runs_by_id[rid]["at"] < th["before"]:
                        self.locks[idem_key(sc["automation"], runs_by_id[rid]["trigger"], th["step"])] = [th["app"], th["message"]]
        for sc in SCENARIOS:  # requests that timed out but did go through
            if sc.get("landed") and runs_by_id:
                inc = next((i for i in incidents if i["automation"] == sc["automation"] and i["cause"] == sc["cause"]), None)
                if inc:
                    for rid in inc["runs"][:sc["landed"]]:
                        self.landed.add(idem_key(sc["automation"], runs_by_id[rid]["trigger"], sc["step"]))

    def dump(self) -> dict:
        return {"broken": sorted(self.broken), "written": self.written, "sent": self.sent, "landed": sorted(self.landed), "calls": self.calls, "locks": self.locks}

    def restore(self, d: dict):
        self.broken, self.written, self.sent, self.landed, self.calls = set(d["broken"]), dict(d["written"]), list(d["sent"]), set(d["landed"]), d["calls"]
        self.locks = dict(d.get("locks", self.locks))

    def test(self, app: str) -> bool:
        return app not in self.broken and not any(a == app for a, _ in self.locks.values())

    def repair(self, app: str):
        self.broken.discard(app)
        self.locks = {k: v for k, v in self.locks.items() if v[0] != app}

    def exists(self, key: str) -> bool:
        return key in self.written or key in self.landed

    def do(self, app: str, key: str, effect: str):
        self.calls += 1
        if app in self.broken:
            raise ConnectionError(f"{app} still refuses the request")
        if key in self.locks:
            raise ConnectionError(self.locks[key][1])
        if effect == "send":
            if key in self.written:
                return
            self.sent.append(key)
        self.written.setdefault(key, app)


def execute(p: dict, inc: dict, apps: SandboxApps, autos: dict = BY_ID) -> dict:
    a = autos[inc["automation"]]
    results = []
    for item in p["items"]:
        if item["mode"] not in ("resume", "backfill"):
            results.append({"run": item["run"], "result": {"noop": "nothing to do", "dead_letter": "needs a corrected record"}[item["mode"]]})
            continue
        app = None
        try:
            found = False
            for i, (app, effect) in zip(item["do"], item.get("via") or [[a["steps"][i]["app"], a["steps"][i]["effect"]] for i in item["do"]]):
                if effect == "read":
                    continue
                key = idem_key(a["id"], item["trigger"], i)
                if apps.exists(key):
                    found = found or (item["check_first"] and i == inc["step"])
                    continue
                apps.do(app, key, effect)
            results.append({"run": item["run"], "result": "found, already there" if found else "recovered"})
        except ConnectionError as e:
            results.append({"run": item["run"], "result": "failed", "app": app, "error": str(e)})
    return tally(results)


def tally(results: list) -> dict:
    return {"results": results, "recovered": sum(r["result"] == "recovered" for r in results), "already": sum(r["result"] == "found, already there" for r in results),
            "failed": sum(r["result"] == "failed" for r in results), "dead": sum(r["result"] == "needs a corrected record" for r in results)}
