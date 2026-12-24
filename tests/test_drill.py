"""Fire drills say what real detection would do, and a watch really closes the blind spot it promises to close."""
import json
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tripwire import drill as DR, world
from tripwire.alerts import slack_payload
from tripwire.desk import Denied, gate
from tripwire.detect import annotate
from tripwire.evals import run_week
from tripwire.incidents import build
from tripwire.service import demo_run

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def week():
    return run_week()["runs"]


def healed(aid, runs):
    return DR.heal(world.BY_ID[aid], runs, world.NOW)


def all_watched(runs):
    out = {}
    for aid, a in world.BY_ID.items():
        h = healed(aid, runs)
        for fault, field in DR.faults_of(a, h):
            a = DR.watch(a, fault, h, world.NOW, field) or a
        out[aid] = a
    return out


def test_a_healed_week_has_nothing_wrong_with_it_and_leaves_the_real_one_alone(week):
    before = json.dumps(week)
    for aid, a in world.BY_ID.items():
        assert build([annotate(r) for r in healed(aid, week)], world.NOW, {aid: a}) == [], aid
    assert json.dumps(week) == before


def test_every_watch_it_suggests_would_have_been_silent_all_week(week):
    autos = all_watched(week)
    for aid, a in autos.items():
        assert build([annotate(r, {aid: a}) for r in healed(aid, week)], world.NOW, {aid: a}) == [], aid
        assert DR.coverage(a, healed(aid, week), world.NOW)["blind"] == [], aid


def test_watches_dont_change_what_the_real_week_shows(week):
    def seen(autos):
        return sorted((i["automation"], i["step"], i["cause"], len(i["runs"])) for i in build([annotate(json.loads(json.dumps(r)), autos) for r in week], world.NOW, autos))
    assert seen(all_watched(week)) == seen(world.BY_ID)


def test_the_same_fault_is_unheard_without_a_watch_and_heard_with_one(week):
    a, h, at = world.BY_ID["A-04"], healed("A-04", week), "2026-11-17T02:00:00"
    first = next(r["at"] for r in h if r["at"] >= at)
    assert DR.drill(a, h, "blank", at, world.NOW, "amount_cents") is None
    assert DR.drill(DR.watch(a, "blank", h, world.NOW, "amount_cents"), h, "blank", at, world.NOW, "amount_cents")["alerts"][0][0] == first
    assert DR.drill(a, h, "stop", at, world.NOW) is None
    w = DR.watch(a, "stop", h, world.NOW)
    hit = DR.drill(w, h, "stop", at, world.NOW)
    last = max([r["at"] for r in h if r["at"] < at] or [(datetime.fromisoformat(max(r["at"] for r in h if r["at"] < "2026-11-24")) - timedelta(days=7)).isoformat()])
    assert hit["cause"] == "gone_quiet" and datetime.fromisoformat(hit["alerts"][0][0]) - datetime.fromisoformat(last) == timedelta(hours=w["quiet_hours"], minutes=1)


def test_the_first_moment_found_is_the_first_there_is(week):
    """noticed() halves its way there; looking at every moment in turn must give the same answer."""
    a, at = world.BY_ID["A-14"], "2026-11-19T10:00:00"
    runs = [annotate(r) for r in DR.broken(a, healed("A-14", week), "filter", at)]
    slow = next(r["at"] for r in runs if r["at"] >= at and build([x for x in runs if x["at"] <= r["at"]], datetime.fromisoformat(r["at"]), {"A-14": a}))
    assert DR.noticed(a, runs, at, world.NOW)["alerts"][0][0] == slow


def test_an_alert_that_becomes_a_p1_can_be_heard_before_the_digest():
    rules = {"P1": {"channel": "#ops-alerts", "ignore_quiet": True}, "P2": {"channel": "digest", "ignore_quiet": False}, "P3": {"channel": "digest", "ignore_quiet": False}}
    hit, times = {"cause": "silent_blank", "alerts": [["2026-11-17T09:00:00", "P2"], ["2026-11-17T15:00:00", "P1"]]}, [["2026-11-17T08:00:00", 5], ["2026-11-17T09:00:00", 7], ["2026-11-17T16:00:00", 9]]
    out = DR.reach(hit, times, "2026-11-17T08:30:00", "2026-11-23T21:00:00", rules)
    assert out == {"heard": "2026-11-17T15:00:00", "channel": "#ops-alerts", "severity": "P1", "lost": 1, "value_cents": 7}


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_reach_matches_python(tmp_path):
    cases, times = [], [[f"2026-11-{d}T{h:02}:30:00", d * h] for d in range(17, 24) for h in range(0, 24, 3)]
    for quiet in ((20, 7), (0, 6), (9, 17), (22, 0), (5, 5)):
        for channel in ("#ops-alerts", "digest"):
            for loud in (True, False):
                rules = {s: {"channel": channel if s != "P1" else "#ops-alerts", "ignore_quiet": loud} for s in ("P1", "P2", "P3")}
                for h in (0, 5, 7, 12, 20, 23):
                    for alerts in ([[f"2026-11-19T{h:02}:15:09", "P2"]], [[f"2026-11-19T{h:02}:15:09", "P3"], ["2026-11-19T23:40:00", "P1"]]):
                        cases.append([{"alerts": alerts}, times, "2026-11-19T00:00:00", "2026-11-20T06:00:00", rules, quiet])
    cases.append([None, times, "2026-11-19T00:00:00", "2026-11-20T06:00:00", cases[0][4], (20, 7)])
    (tmp_path / "c.json").write_text(json.dumps(cases))
    (tmp_path / "r.js").write_text("const {reach}=require(process.argv[2]),fs=require('fs');fs.writeFileSync(process.argv[4],JSON.stringify(JSON.parse(fs.readFileSync(process.argv[3])).map(c=>reach(...c))))")
    subprocess.run(["node", str(tmp_path / "r.js"), str(ROOT / "tripwire" / "web" / "drill.js"), str(tmp_path / "c.json"), str(tmp_path / "o.json")], check=True)
    assert json.loads((tmp_path / "o.json").read_text()) == [DR.reach(*c) for c in cases]


# ---- the service
@pytest.fixture
def svc():
    return demo_run()


def test_a_watch_closes_the_blind_spot_in_the_service(svc):
    at = "2026-11-18T10:00:00"
    assert svc.drill("A-04", "blank", at, "name")["heard"] is None
    before = set(svc.desk().incidents)
    assert "blank:name" not in svc.set_watch("theo", "A-04", field="name")["blind"]
    out = svc.drill("A-04", "blank", at, "name")
    assert out["heard"] and out["lost"] == 1 and set(svc.desk().incidents) == before
    assert svc.set_watch("theo", "A-04", quiet_hours=18)["quiet_hours"] == 18
    assert svc.drill("A-04", "stop", at)["heard"]          # the drill is about the past, the limit was only just set
    assert set(svc.desk().incidents) == before              # and it isn't used against the past
    assert svc.audit.verify()


def test_quiet_for_too_long_alerts_once_and_resolves_when_a_run_arrives():
    from test_round3 import loaded
    svc, now = loaded()
    svc.set_watch("theo", "A-05", quiet_hours=6)
    now[0] += 7 * 3600
    quiet = lambda: [i for i in svc.desk().incidents.values() if i["cause"] == "gone_quiet"]  # noqa: E731
    svc.detect(), svc.detect()
    svc.jobs.run_due()
    inc = quiet()[0]
    sent = [j for j in svc.s.list("alerts", limit=1000) if j["incident"] == inc["id"]]
    assert len(quiet()) == 1 and len(sent) == 1 and "quiet for more than 6 hours" in json.dumps(slack_payload(inc, svc.explanation(inc["id"]), svc.autos))
    svc.verify_fix("theo", inc["id"], "Switched it on again")
    assert "resolves when the next run arrives" in gate(svc.desk().state[inc["id"]], inc, None, "theo", svc.autos)["plan"]
    run = json.loads(json.dumps(next(r for r in svc.runs() if r["automation"] == "A-05" and r["status"] == "success")))
    svc.s.put("runs", "R-back", {**run, "id": "R-back", "trigger": "back", "at": svc.now().strftime(world.FMT)}, status="success")
    assert svc.desk().state[inc["id"]]["status"] == "resolved"
    assert "Nothing arrived" in svc.report(inc["id"])["markdown"]
    now[0] += 600
    assert svc.desk().state[inc["id"]]["status"] == "resolved"       # and stays so
    now[0] += 7 * 3600
    st = svc.desk().state[inc["id"]]
    assert st["status"] == "open" and st["episode"] == 2             # until it goes quiet again


def test_a_limit_it_is_already_over_alerts_at_once_and_old_spells_dont():
    from tripwire.detect import quiet_spells
    runs = [{"automation": "A", "at": f"2026-11-{d}T08:00:00"} for d in (18, 21, 22)]
    a = {"A": {"quiet_hours": 24, "quiet_since": "2026-11-23T12:00:00"}}
    assert quiet_spells(runs, datetime(2026, 11, 23, 12, 5), a) == {"A": ["2026-11-23T12:00:00"]}
    assert quiet_spells(runs + [{"automation": "A", "at": "2026-11-23T11:00:00"}], datetime(2026, 11, 23, 12, 5), a) == {}


def test_who_may_loosen_a_watch_and_what_is_refused(svc):
    svc.set_watch("theo", "A-04", quiet_hours=18)
    for loosen in ({"quiet_hours": 0}, {"quiet_hours": 24}):
        with pytest.raises(Denied):
            svc.set_watch("theo", "A-04", **loosen)
    with pytest.raises(Denied):          # nor by the back door
        svc.review_automation("theo", "A-01", {"required": [[] for _ in svc.autos["A-01"]["steps"]]})
    svc.set_watch("theo", "A-04", quiet_hours=12)
    svc.set_watch("ines", "A-04", quiet_hours=0)
    for bad in ({}, {"field": "name", "quiet_hours": 5}, {"quiet_hours": True}, {"quiet_hours": -1}, {"quiet_hours": 169}, {"field": "nope"}):
        with pytest.raises(ValueError):
            svc.set_watch("ines", "A-04", **bad)
    for bad in (("A-04", "fire", "2026-11-18"), ("A-04", "filter", "2026-11-18"), ("A-04", "blank", "2026-11-18", None), ("A-04", "login", "2020-01-01"), ("A-04", "login", "2030-01-01"), ("A-04", "login", "soon")):
        with pytest.raises(ValueError):
            svc.drill(*bad)
    with pytest.raises(KeyError):
        svc.drill("A-99", "login", "2026-11-18")


def test_drills_over_the_api(svc):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tripwire.api import make_app
    c, h = TestClient(make_app(svc, trust_x_user=True)), {"X-User": "theo"}
    ask = {"automation": "A-04", "fault": "blank", "field": "amount_cents", "at": "2026-11-18T10:00:00"}
    assert c.post("/api/drills", json=ask, headers=h).json()["heard"] is None
    assert c.put("/api/automations/A-04/watch", json={"field": "amount_cents"}, headers=h).status_code == 200
    assert c.post("/api/drills", json=ask, headers=h).json()["lost"] == 1
    assert "blank:amount_cents" not in next(x for x in c.get("/api/drills", headers=h).json() if x["automation"] == "A-04")["blind"]
    assert c.put("/api/automations/A-04/watch", json={"field": "amount_cents", "on": False}, headers=h).status_code in (403, 409)
    assert c.post("/api/drills", json={**ask, "at": "never"}, headers=h).status_code == 422
    assert c.get("/api/drills").status_code == 401
