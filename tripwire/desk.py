"""The incident workflow, and who may do what.

    open → acknowledged → fix verified → plan proposed → approved → running → resolved
                                                                      ↳ stopped → fix verified → running

A replay goes one record first, then one of each kind, then the rest (canary.py), and stops at the first
failure. What it already did stays done; what it hadn't reached is untouched.

Nothing replays before its cause is fixed and tested. A plan that sends messages, touches $1,000 or more,
or covers many runs needs someone else's approval: the ops lead or that automation's owner.
"""
from __future__ import annotations

from .detect import BLOCKING_FIX
from .canary import stages
from .incidents import retried
from .replay import SandboxApps, execute, plan, tally
from .world import BY_ID, PEOPLE

ROLES = {"ines": "lead", "theo": "specialist", "priya": "owner", "sam": "owner"}


class Denied(Exception):
    pass


def gate(state: dict, inc: dict, plan_: dict | None, user: str, autos: dict = BY_ID) -> dict:
    """{action: why not, or None if allowed}. web/gate.js is a port of this and a test keeps them equal."""
    s, needs_fix = state["status"], inc["cause"] in BLOCKING_FIX
    closed, running, stopped = s in ("resolved", "closed"), s == "running", s == "stopped"
    can_approve = ROLES[user] == "lead" or autos[inc["automation"]]["owner"] == user
    out = {}
    out["ack"] = "Already resolved." if closed else "Already acknowledged." if s != "open" else None
    out["verify"] = "Already resolved." if closed else "A replay is running." if running else None if state.get("blocked") else "Not needed for this cause." if not needs_fix else "Already verified." if state["fix_verified"] else None
    out["plan"] = "Already resolved." if closed else "A replay is running." if running else "Finish or close the replay that stopped." if stopped else "Nothing to replay. It resolves when the next run arrives." if inc["cause"] == "gone_quiet" else "Fix and test the cause first." if needs_fix and not state["fix_verified"] else "Already replayed." if s == "replayed" else None
    if closed or running or stopped or s == "replayed":
        out["approve"] = "Nothing to approve."
    elif not plan_:
        out["approve"] = "Propose a replay plan first."
    elif state["approved_by"]:
        out["approve"] = "Already approved."
    elif not plan_["risky"]:
        out["approve"] = "This plan is low risk and needs no approval."
    elif state["proposed_by"] == user:
        out["approve"] = "You proposed this plan, so someone else has to approve it."
    elif not can_approve:
        out["approve"] = f"Needs {PEOPLE['ines'][0]} or the automation's owner, {PEOPLE[autos[inc['automation']]['owner']][0]}."
    else:
        out["approve"] = None
    if closed or (s == "replayed" and not state.get("failed")):
        out["run"] = "Already replayed."
    elif running:
        out["run"] = "A replay is already running."
    elif state.get("blocked"):
        out["run"] = "Fix and test what stopped it first."
    elif not plan_:
        out["run"] = "Propose a replay plan first."
    elif plan_["risky"] and not state["approved_by"]:
        out["run"] = "This plan needs approval first."
    else:
        out["run"] = None
    out["halt"] = None if running else "Nothing is running."
    out["close"] = "Already closed." if closed else "Stop the replay first." if running else None
    return out


def blank() -> dict:
    """A new incident's state. `handled` lists runs settled in earlier episodes; `repaired` and `discarded`
    are the bad records someone corrected or gave up on (see repair.py); `blocked` is what stopped a replay;
    `cause` is the change someone confirmed (see changes.py)."""
    return {"status": "open", "fix_verified": False, "proposed_by": None, "approved_by": None, "failed": 0, "episode": 1,
            "handled": [], "repaired": {}, "discarded": {}, "blocked": None, "cause": None, "attempts": 0, "log": []}


class Desk:
    def __init__(self, incidents, runs, autos=BY_ID):
        self.autos = autos
        self.incidents = {i["id"]: i for i in incidents}
        self.runs = {r["id"]: r for r in runs}
        self.apps = SandboxApps(incidents, self.runs)
        self.state = {i["id"]: blank() for i in incidents}
        self.plans, self.results = {}, {}
        self.retried = retried(list(self.runs.values()))

    def _act(self, iid, user, action):
        if user not in ROLES:
            raise Denied("Unknown user.")
        why = gate(self.state[iid], self.incidents[iid], self.plans.get(iid), user, self.autos)[action]
        if why:
            raise Denied(why)
        return self.state[iid], self.incidents[iid]

    def _log(self, iid, user, what):
        self.state[iid]["log"].append({"who": user, "what": what})

    def ack(self, iid, user):
        st, _ = self._act(iid, user, "ack")
        st["status"] = "acknowledged"
        self._log(iid, user, "acknowledged")

    def verify_fix(self, iid, user, note, repaired=True):
        st, inc = self._act(iid, user, "verify")
        if not (note or "").strip():
            raise Denied("Say what you changed.")
        app = (st.get("blocked") or inc)["app"]
        if repaired:
            self.apps.repair(app)
        if not self.apps.test(app):
            raise Denied(f"{app} still fails the test. Fix it and try again.")
        if st.get("blocked"):
            st.update(blocked=None, failed=0)
        else:
            st["fix_verified"] = True
        if st["status"] == "open":
            st["status"] = "acknowledged"
        self._log(iid, user, f"fix verified in {app}: {note}")

    def propose(self, iid, user, notify=False):
        st, inc = self._act(iid, user, "plan")
        self.plans[iid] = plan(inc, self.runs, notify, self.autos, self.retried)
        st.update(status="planned", proposed_by=user, approved_by=None)
        self._log(iid, user, f"proposed a replay of {self.plans[iid]['replay']} runs" + (" with notifications" if notify else ""))
        return self.plans[iid]

    def approve(self, iid, user):
        st, _ = self._act(iid, user, "approve")
        st.update(status="approved", approved_by=user)
        self._log(iid, user, "approved the plan")

    def start(self, iid, user):
        """Start a replay, or go on with one that stopped."""
        st, inc = self._act(iid, user, "run")
        p, again = self.plans[iid], st["status"] == "stopped"
        if "stages" not in p:                 # a plan saved before replays had stages
            p["stages"] = stages(p["items"], self.runs)
        if not again:
            idle = {**p, "items": [x for x in p["items"] if x["mode"] not in ("resume", "backfill")]}
            self.results[iid] = {**execute(idle, inc, self.apps, self.autos), "stage": 0}
        st.update(status="running", failed=0, attempts=st.get("attempts", 0) + 1)
        self._log(iid, user, "went on with the replay" if again else "started the replay")
        self._count(iid)

    def _count(self, iid):
        res, p = self.results[iid], self.plans[iid]
        res.update(tally(res["results"]))
        res["waiting"] = sum(len(s["runs"]) for s in p["stages"]) - sum(r["result"] in ("recovered", "found, already there", "failed") for r in res["results"])
        return res

    def advance(self, iid, user="system", limit=100):
        """The next `limit` records of the current stage. The first failure stops everything after it."""
        st, inc, p, res = self.state[iid], self.incidents[iid], self.plans[iid], self.results[iid]
        if st["status"] != "running":
            return res
        res["results"] = [r for r in res["results"] if r["result"] != "failed"]
        done, items = {r["run"] for r in res["results"]}, {x["run"]: x for x in p["items"]}
        if res["stage"] < len(p["stages"]):
            stage = p["stages"][res["stage"]]
            todo = [r for r in stage["runs"] if r not in done]
            for run in todo[:limit]:
                # the platform may have retried it since the plan was made
                out = {"run": run, "result": "found, already there"} if run in self.retried else execute({"items": [items[run]]}, inc, self.apps, self.autos)["results"][0]
                res["results"].append(out)
                if out["result"] == "failed":
                    self._count(iid)
                    st.update(status="stopped", failed=1, blocked={"app": out["app"], "error": out["error"], "run": run, "stage": stage["name"]})
                    self._log(iid, user, f"replay stopped at {run}: {out['error'].rstrip('.')}. {res['recovered'] + res['already']} done, {res['waiting']} not touched")
                    return res
            if len(todo) <= limit:
                res["stage"] += 1
        self._count(iid)
        if res["stage"] >= len(p["stages"]):
            dead = res["dead"] - sum(r in st["repaired"] or r in st["discarded"] for r in inc["runs"])
            st["status"] = "resolved" if dead <= 0 else "replayed"
            self._log(iid, user, f"replayed: {res['recovered']} recovered" + (f", {res['already']} already there" if res["already"] else "") + (f", {res['dead']} need a corrected record" if res["dead"] else ""))
        return res

    def run(self, iid, user):
        self.start(iid, user)
        while self.state[iid]["status"] == "running":
            self.advance(iid, user)
        return self.results[iid]

    def halt(self, iid, user):
        st, _ = self._act(iid, user, "halt")
        st["status"] = "stopped"
        self._log(iid, user, f"stopped the replay: {self.results[iid]['waiting']} not touched")

    def close(self, iid, user, reason):
        st, _ = self._act(iid, user, "close")
        if not (reason or "").strip():
            raise Denied("Say why you're closing it.")
        st["status"] = "closed"
        self._log(iid, user, f"closed: {reason}")
