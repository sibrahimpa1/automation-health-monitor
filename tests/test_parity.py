"""The browser decides which buttons work, so its rules must match the Python ones in every state."""
import itertools
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tripwire.desk import ROLES, gate
from tripwire.detect import BLOCKING_FIX
from tripwire.evals import run_week
from tripwire.replay import plan
from tripwire.world import BY_ID, PEOPLE

ROOT = Path(__file__).resolve().parent.parent
RUN = """const {gate}=require(process.argv[2]),fs=require('fs');const c=JSON.parse(fs.readFileSync(process.argv[3]));
fs.writeFileSync(process.argv[4],JSON.stringify(c.cases.map(x=>gate(x.state,c.incidents[x.inc],x.plan?c.plans[x.inc]:null,x.user,c.ctx))))"""


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_gate_matches_python(tmp_path):
    w = run_week()
    by = {r["id"]: r for r in w["runs"]}
    incs = {i["id"]: {k: i[k] for k in ("id", "cause", "automation")} for i in w["incidents"]}
    plans = {i["id"]: {"risky": plan(i, by)["risky"]} for i in w["incidents"]}
    cases = []
    for iid, st, fix, prop, appr, failed, has_plan, user in itertools.product(incs, ("open", "acknowledged", "planned", "approved", "replayed", "resolved", "closed"), (False, True), (None, "theo", "ines"), (None, "ines"), (0, 2), (False, True), ROLES):
        cases.append({"inc": iid, "user": user, "plan": has_plan, "state": {"status": st, "fix_verified": fix, "proposed_by": prop, "approved_by": appr, "failed": failed}})
    ctx = {"blocking": list(BLOCKING_FIX), "automations": {k: {"owner": v["owner"]} for k, v in BY_ID.items()}, "roles": ROLES, "people": PEOPLE}
    (tmp_path / "c.json").write_text(json.dumps({"cases": cases, "incidents": incs, "plans": plans, "ctx": ctx}))
    (tmp_path / "r.js").write_text(RUN)
    subprocess.run(["node", str(tmp_path / "r.js"), str(ROOT / "tripwire" / "web" / "gate.js"), str(tmp_path / "c.json"), str(tmp_path / "o.json")], check=True)
    js = json.loads((tmp_path / "o.json").read_text())
    for c, j in zip(cases, js):
        assert gate(c["state"], incs[c["inc"]], plans[c["inc"]] if c["plan"] else None, c["user"]) == j, c
