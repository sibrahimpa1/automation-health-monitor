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


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_repair_rules_match_python(tmp_path):
    import random

    from tripwire.evals import DOMAINS, REPAIR_CASES
    from tripwire.repair import known_domains, suggest, valid
    w = run_week()
    domains = known_domains(w["runs"], "A-07")
    rng, values = random.Random(7), [v for v, _, _ in REPAIR_CASES]
    values += [s["input"].get("email", "") for r in w["runs"] for s in r["steps"][:1] if r["automation"] == "A-07"]
    base = ["nora.kim41@example.com", "ops@brightwell.example", "x.y@gmail.com"]
    for _ in range(400):
        v = list(rng.choice(base))
        for _ in range(rng.randint(1, 3)):
            k, op = rng.randrange(len(v)), rng.choice("dirs")
            if op == "d":
                del v[k]
            elif op == "i":
                v.insert(k, rng.choice("@ ,.aex"))
            elif op == "r":
                v[k] = rng.choice("@,.mxq")
            elif k + 1 < len(v):
                v[k], v[k + 1] = v[k + 1], v[k]
        values.append("".join(v))
    cases = [(v, d) for v in values for d in (domains, DOMAINS)]
    (tmp_path / "c.json").write_text(json.dumps([[v, d] for v, d in cases]))
    (tmp_path / "r.js").write_text("const r=require(process.argv[2]),fs=require('fs');fs.writeFileSync(process.argv[4],JSON.stringify(JSON.parse(fs.readFileSync(process.argv[3])).map(([v,d])=>[r.valid(v),r.suggest(v,d)])))")
    subprocess.run(["node", str(tmp_path / "r.js"), str(ROOT / "tripwire" / "web" / "repair.js"), str(tmp_path / "c.json"), str(tmp_path / "o.json")], check=True)
    js = json.loads((tmp_path / "o.json").read_text())
    assert sum(1 for (v, d) in cases if suggest(v, d)) > 100
    for (v, d), (ok, s) in zip(cases, js):
        assert [valid(v), suggest(v, d)] == [ok, s], v
