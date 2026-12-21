"""The incident workflow, and who may do what.

    open → acknowledged → fix verified → plan proposed → approved → replayed → resolved

Nothing replays before its cause is fixed and tested. A plan that sends messages, touches $1,000 or more,
or covers many runs needs someone else's approval: the ops lead or that automation's owner.
"""
from __future__ import annotations

from .detect import BLOCKING_FIX
from .replay import SandboxApps, execute, plan
from .world import BY_ID, PEOPLE

ROLES = {"ines": "lead", "theo": "specialist", "priya": "owner", "sam": "owner"}


class Denied(Exception):
    pass


def gate(state: dict, inc: dict, plan_: dict | None, user: str, autos: dict = BY_ID) -> dict:
    """{action: why not, or None if allowed}. web/gate.js is a port of this and a test keeps them equal."""
    s, needs_fix = state["status"], inc["cause"] in BLOCKING_FIX
    closed = s in ("resolved", "closed")
    can_approve = ROLES[user] == "lead" or autos[inc["automation"]]["owner"] == user
    out = {}
    out["ack"] = "Already resolved." if closed else "Already acknowledged." if s != "open" else None
    out["verify"] = "Already resolved." if closed else "Not needed for this cause." if not needs_fix else "Already verified." if state["fix_verified"] else None
    out["plan"] = "Already resolved." if closed else "Fix and test the cause first." if needs_fix and not state["fix_verified"] else "Already replayed." if s == "replayed" else None
    if closed or s == "replayed":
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
    elif not plan_:
        out["run"] = "Propose a replay plan first."
    elif plan_["risky"] and not state["approved_by"]:
        out["run"] = "This plan needs approval first."
    else:
        out["run"] = None
    out["close"] = "Already closed." if closed else None
    return out


def blank() -> dict:
    """A new incident's state. `handled` lists runs settled in earlier episodes; `repaired` and `discarded`
    are the bad records someone corrected or gave up on (see repair.py)."""
    return {"status": "open", "fix_verified": False, "proposed_by": None, "approved_by": None, "failed": 0, "episode": 1,
            "handled": [], "repaired": {}, "discarded": {}, "log": []}


class Desk:
    def __init__(self, incidents, runs, autos=BY_ID):
        self.autos = autos
        self.incidents = {i["id"]: i for i in incidents}
        self.runs = {r["id"]: r for r in runs}
        self.apps = SandboxApps(incidents, self.runs)
        self.state = {i["id"]: blank() for i in incidents}
        self.plans, self.results = {}, {}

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
        if repaired:
            self.apps.repair(inc["app"])
        if not self.apps.test(inc["app"]):
            self._log(iid, user, f"test failed: {inc['app']}")
            raise Denied(f"{inc['app']} still fails the test. Fix it and try again.")
        st["fix_verified"] = True
        if st["status"] == "open":
            st["status"] = "acknowledged"
        self._log(iid, user, f"fix verified: {note}")

    def propose(self, iid, user, notify=False):
        st, inc = self._act(iid, user, "plan")
        self.plans[iid] = plan(inc, self.runs, notify, self.autos)
        st.update(status="planned", proposed_by=user, approved_by=None)
        self._log(iid, user, f"proposed a replay of {self.plans[iid]['replay']} runs" + (" with notifications" if notify else ""))
        return self.plans[iid]

    def approve(self, iid, user):
        st, _ = self._act(iid, user, "approve")
        st.update(status="approved", approved_by=user)
        self._log(iid, user, "approved the plan")

    def run(self, iid, user):
        st, inc = self._act(iid, user, "run")
        res = execute(self.plans[iid], inc, self.apps, self.autos)
        self.results[iid] = res
        st["failed"] = res["failed"]
        dead = res["dead"] - sum(r in st["repaired"] or r in st["discarded"] for r in inc["runs"])
        st["status"] = "resolved" if not res["failed"] and dead <= 0 else "replayed"
        self._log(iid, user, f"replayed: {res['recovered']} recovered, {res['already']} already there, {res['failed']} failed, {res['dead']} need a corrected record")
        return res

    def close(self, iid, user, reason):
        st, _ = self._act(iid, user, "close")
        if not (reason or "").strip():
            raise Denied("Say why you're closing it.")
        st["status"] = "closed"
        self._log(iid, user, f"closed: {reason}")
