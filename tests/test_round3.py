"""Round 3: what goes wrong after the first incident. Late runs, platforms that retry by themselves, filters
that get fixed, severities that rise, replays stopped and continued, and payloads with holes in them."""
import copy
import json
import random
from datetime import date, datetime, timedelta

import pytest

from tripwire import world
from tripwire.desk import Denied
from tripwire.detect import failure_of, filter_breaks, missed_runs
from tripwire.incidents import build
from tripwire.normalize import normalize, when
from tripwire.platform import webhooks as WH
from tripwire.platform.store import Store
from tripwire.replay import plan
from tripwire.service import Service, platform_of

T0 = 1795467600.0   # 2026-11-23 21:00 UTC
NATIVES = world.generate()[0]


def loaded(t=None, natives=NATIVES):
    t = t or [T0]
    s = Service(Store(":memory:", clock=lambda: t[0]), natives=[])
    for n in natives:
        s._ingest(platform_of(n), n, "webhook")
    return s, t


def run_of(aid, at, k, sc=None, **kw):
    r = world._run(world.BY_ID[aid], at, random.Random(k), k, sc)
    r.update(kw)
    return r


def put(s, run):
    n = world.to_native(run)
    s._ingest(platform_of(n), n, "webhook")


# ---------------------------------------------------------------- incidents that change under you
def test_a_late_run_doesnt_take_the_whole_desk_down():
    s, t = loaded()
    s.verify_fix("theo", "INC-104", "turned the schedule back on")
    s.propose("theo", "INC-104")
    s.approve("priya", "INC-104")
    s.run_replay("theo", "INC-104")
    s.jobs.run_due()
    assert s.desk().state["INC-104"]["status"] == "resolved"
    t[0] += 10 * 3600                                  # Tuesday 07:00: the 06:00 report is missing again
    assert s.desk().state["INC-104"]["status"] == "open"
    put(s, run_of("A-12", datetime(2026, 11, 24, 6, 50), 40100))      # and then it does run
    d = s.desk()
    assert d.state["INC-104"]["status"] == "resolved" and d.state["INC-104"]["episode"] == 2
    assert "nothing is left" in d.state["INC-104"]["log"][-1]["what"]


def test_a_schedule_that_came_back_isnt_still_failing():
    s, t = loaded()
    s.desk()
    t[0] += 11 * 3600
    put(s, run_of("A-12", datetime(2026, 11, 24, 6, 0), 40101))
    inc = s.desk().incidents["INC-104"]
    assert len(inc["missed"]) == 3 and not inc["ongoing"]


def test_a_new_automation_has_no_missed_runs_from_before_it_existed():
    runs = [normalize(n) for n in NATIVES]
    a = {**world.BY_ID["A-12"], "id": "NEW", "first_seen": "2026-11-22T10:00:00"}
    assert [m["due"][:10] for m in missed_runs(runs, world.NOW, {"NEW": a})] == ["2026-11-23"]


def _filtered(statuses):
    t = datetime(2026, 11, 20)
    return [{"id": f"r{k}", "automation": "A-14", "at": (t + timedelta(minutes=k)).strftime(world.FMT), "status": "filtered" if c == "f" else "success"} for k, c in enumerate(statuses)]


def test_a_filter_that_was_fixed_keeps_its_lost_runs():
    broke = filter_breaks(_filtered("." * 20 + "f" * 30 + "." * 40))
    assert broke == {"A-14": {f"r{k}" for k in range(20, 50)}}


def test_a_filter_that_normally_stops_some_runs_is_still_watched():
    normal = "..f...f..f...f..f...f.."
    assert filter_breaks(_filtered(normal)) == {}
    assert filter_breaks(_filtered(normal + "f" * 30)) == {"A-14": {f"r{k}" for k in range(len(normal), len(normal) + 30)}}


def test_a_filter_that_stops_most_runs_every_day_isnt_an_alarm():
    rnd = random.Random(7)
    assert filter_breaks(_filtered("".join("f" if rnd.random() < .7 else "." for _ in range(400)))) == {}


# ---------------------------------------------------------------- what the platforms send
def test_a_failed_run_without_a_failing_step_is_still_a_failure():
    r = normalize(world.to_native(run_of("A-08", datetime(2026, 11, 23, 20, 0), 40102)))
    r["status"] = "error"                              # n8n "crashed": the process died, no node reports it
    assert failure_of(r) == {"step": 2, "cause": "unknown"}
    s, _ = loaded()
    n = world.to_native(run_of("A-08", datetime(2026, 11, 23, 20, 30), 40103))
    n["status"] = "crashed"
    s._ingest("n8n", n, "webhook")
    inc = next(i for i in s.desk().incidents.values() if i["cause"] == "unknown")
    s.explanation(inc["id"])
    assert s.report(inc["id"])["markdown"] and plan(inc, s.desk().runs, autos=s.autos)["replay"] == 1


@pytest.mark.parametrize("value", [None, "", "  ", [], "gone"])
def test_a_required_field_that_is_null_or_left_out_is_a_blank(value):
    r = copy.deepcopy(next(x for x in (normalize(n) for n in NATIVES) if x["automation"] == "A-01" and x["status"] == "success"))
    from tripwire.detect import annotate
    annotate(r)
    if value == "gone":
        r["steps"][2]["input"].pop("email")
    else:
        r["steps"][2]["input"]["email"] = value
    assert failure_of(r, {("A-01", "HubSpot", "Create or update contact", "email")}) == {"step": 2, "cause": "silent_blank", "field": "email"}


def test_zero_and_false_are_values_not_blanks():
    r = {"status": "success", "steps": [{"status": "ok", "input": {"n": 0, "b": False}, "required": ["n", "b"]}, {"status": "ok", "input": {}, "required": ["n"]}]}
    assert failure_of(r) is None                       # the second step came without any captured input: nothing is known


def test_an_n8n_branch_isnt_a_filter_and_a_later_pass_can_fail():
    n = next(copy.deepcopy(x) for x in NATIVES if x.get("workflowId") == "A-08" and x["status"] == "success")
    first = n["data"]["resultData"]["runData"][n["workflowData"]["nodes"][1]["name"]]
    out = first[0]["data"]["main"][0]
    first[0]["data"]["main"] = [None, out]             # an IF node: everything went out through "false"
    assert normalize(n)["status"] == "success"
    first.append({"executionStatus": "error", "executionTime": 5, "error": {"httpCode": "500", "message": "boom"}})     # the second pass of a loop
    n["status"] = "error"
    r = normalize(n)
    assert r["steps"][1]["status"] == "error" and r["steps"][1]["error"] == {"http": 500, "message": "boom"}


def test_odd_dates_are_refused_and_old_ones_sort_first():
    with pytest.raises(ValueError):
        when("0001-01-01T00:00:00+05:00")
    assert when("0999-05-01T00:00:00") == "0999-05-01T00:00:00"
    s, _ = loaded()
    n = copy.deepcopy(NATIVES[0])
    n.update({"id": "R-old"} if "zap_id" in n else {"imtId": "R-old"} if "scenarioId" in n else {"id": "R-old"})
    n["start_time" if "zap_id" in n else "timestamp" if "scenarioId" in n else "startedAt"] = "0999-05-01T00:00:00Z"
    s._ingest(platform_of(n), n, "webhook")
    assert "R-old" not in s.desk().runs


def test_a_signature_with_odd_letters_is_refused_not_a_crash():
    with pytest.raises(WH.BadSignature):
        WH.verify(f"t={int(T0)},v1=é", b"{}", "s" * 20, T0)


# ---------------------------------------------------------------- nothing twice
def test_a_run_the_platform_retried_itself_isnt_written_again():
    s, _ = loaded()
    d = s.desk()
    lost = d.runs[d.incidents["INC-107"]["runs"][0]]
    put(s, run_of("A-01", datetime(2026, 11, 23, 20, 40), 40104, trigger=lost["trigger"]))       # Zapier's own replay got through
    s.verify_fix("theo", "INC-107", "reconnected")
    p = s.propose("theo", "INC-107")
    item = next(x for x in p["items"] if x["run"] == lost["id"])
    assert item["mode"] == "noop" and p["replay"] == 23
    s.approve("sam", "INC-107")
    s.run_replay("theo", "INC-107")
    s.jobs.run_due()
    d = s.desk()
    assert d.state["INC-107"]["status"] == "resolved"
    from tripwire.replay import idem_key
    assert idem_key("A-01", lost["trigger"], 2) not in d.apps.written
    assert s.report("INC-107")["facts"]["impact"] == {**s.report("INC-107")["facts"]["impact"], "recovered": 23, "already": 1, "waiting": 0}


def test_a_platform_retry_during_the_replay_is_noticed():
    s, _ = loaded()
    s.verify_fix("theo", "INC-107", "reconnected")
    p = s.propose("theo", "INC-107")
    last = s.desk().runs[p["stages"][-1]["runs"][-1]]
    s.approve("sam", "INC-107")
    s.run_replay("theo", "INC-107")
    put(s, run_of("A-01", datetime(2026, 11, 23, 20, 41), 40105, trigger=last["trigger"]))
    s.jobs.run_due()
    res = {r["run"]: r["result"] for r in s.desk().results["INC-107"]["results"]}
    assert res[last["id"]] == "found, already there" and s.desk().state["INC-107"]["status"] == "resolved"


def test_stopping_and_going_on_doesnt_double_the_pace():
    s, t = loaded()
    s.propose("theo", "INC-106")
    s.desk().plans["INC-106"]["batch"] = 1             # one a minute, so there is something left to count
    s.approve("sam", "INC-106")
    s.run_replay("theo", "INC-106")
    s.jobs.run_due()
    s.halt_replay("theo", "INC-106")
    s.run_replay("theo", "INC-106")
    s.jobs.run_due()
    before = s.desk().results["INC-106"]["recovered"]
    t[0] += 60
    s.jobs.run_due()
    assert s.desk().results["INC-106"]["recovered"] - before == 1


# ---------------------------------------------------------------- alerts
def test_an_incident_that_gets_worse_alerts_and_escalates_again():
    s, t = loaded(natives=[])
    fail = dict(id="T-99", automation="A-08", cause="unknown", step=1, http=418, message="odd")
    for k in range(3):
        put(s, run_of("A-11", datetime(2026, 11, 23, 12, k), 50000 + k))
    put(s, run_of("A-12", datetime(2026, 11, 23, 6, 0), 50100))
    put(s, run_of("A-11", datetime(2026, 11, 23, 13, 0), 50010, dict(fail, automation="A-11")))
    put(s, run_of("A-11", datetime(2026, 11, 23, 13, 30), 50011))
    first = next(iter(s.desk().incidents.values()))
    assert first["severity"] == "P3"
    s.detect()
    t[0] += 11 * 3600
    put(s, run_of("A-12", datetime(2026, 11, 24, 6, 0), 50101))
    s.jobs.run_due()
    sent = len(s.adapters["Slack"].calls)
    put(s, run_of("A-11", datetime(2026, 11, 24, 7, 30), 50012, dict(fail, automation="A-11")))
    assert s.desk().incidents[first["id"]]["severity"] == "P1"
    assert s.detect() == [first["id"]] and s.detect() == []
    s.jobs.run_due()
    assert len(s.adapters["Slack"].calls) == sent + 1
    t[0] += 31 * 60
    s.jobs.run_due()
    assert [e["_status"] for e in s.s.list("escalations")] == ["paged"]


def test_a_held_alert_isnt_sent_once_the_incident_is_settled():
    s, t = loaded()
    s.detect()
    s.close("ines", "INC-110", "known, fixed upstream")
    t[0] += 10 * 3600
    s.jobs.run_due()
    assert "INC-110" not in {a["incident"] for a in s.s.list("alerts")}
    assert not [j for j in s.jobs.list("retry") + s.jobs.list("dead")]


def test_jobs_for_an_incident_that_is_gone_finish_quietly():
    s, t = loaded()
    s.detect()
    t[0] += 40 * 86400                                 # everything has left the 30-day window
    s.jobs.run_due()
    s.jobs.run_due()
    assert not s.jobs.list("dead") and not s.jobs.list("retry")


# ---------------------------------------------------------------- who may do what
def test_editing_an_automation_doesnt_open_a_way_around_approval():
    s, _ = loaded()
    r = run_of("A-01", datetime(2026, 11, 23, 20, 50), 40106)
    n = world.to_native(r)
    n["steps"] = [n["steps"][0], {**n["steps"][1], "app": "Clearbit", "action": "Find company"}, *n["steps"][1:]]
    s._ingest("zapier", n, "webhook")
    assert not s.autos["A-01"]["reviewed"]
    with pytest.raises(Denied, match="no longer sends"):
        s.review_automation("theo", "A-01", {"effects": ["read", "read", "read", "write", "read"]})
    with pytest.raises(Denied, match="owner"):
        s.review_automation("theo", "A-01", {"owner": "priya"})
    s.review_automation("theo", "A-01", {"effects": ["read", "read", "read", "write", "send"]})


def test_the_audit_log_filters_by_person_over_the_api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tripwire.api import make_app
    s, _ = loaded()
    s.ack("theo", "INC-101")
    s.ack("ines", "INC-102")
    c = TestClient(make_app(s, trust_x_user=True))
    items = c.get("/api/audit?actor=theo", headers={"X-User": "ines"}).json()["items"]
    assert items and {i["actor"] for i in items} == {"theo"}


def test_the_demo_service_starts_with_its_change_log_and_living_logins(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from tripwire import api
    monkeypatch.setenv("TRIPWIRE_DEMO", "1")
    monkeypatch.setenv("TRIPWIRE_DB", str(tmp_path / "t.db"))
    got = []
    monkeypatch.setattr(api, "make_app", got.append)
    api._service()
    s = got[0]
    assert len(s.changes()) == len(world.CHANGES)
    iid = next(k for k, i in s.desk().incidents.items() if i["cause"] == "auth_expired")
    assert s.suspects(iid)["suspects"][0]["verdict"] == "likely"
    left = {c["app"]: c["days_left"] for c in s.connections()}
    assert left["Calendly"] == (date.fromisoformat("2026-11-27") - world.NOW.date()).days - 1


def test_the_sample_week_still_builds_the_same_incidents():
    from tripwire.evals import run_week
    w = run_week()
    assert len(build(w["runs"])) == len(world.SCENARIOS) and json.dumps(w["incidents"])
