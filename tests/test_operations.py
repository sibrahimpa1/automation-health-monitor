"""What changed, error budgets, staged replays and the report."""
import json
from datetime import datetime, timedelta

import pytest

from tripwire import budgets as BG
from tripwire import changes as CH
from tripwire import world
from tripwire.desk import Denied
from tripwire.evals import canary_eval, change_eval, run_week
from tripwire.platform.auth import Forbidden
from tripwire.platform.store import Store
from tripwire.service import Service, demo_run, platform_of, sign

T0 = 1795467600.0   # 2026-11-23 21:00 UTC
W = run_week()
CHANGES = [CH.clean({k: v for k, v in c.items() if k != "cause"}, world.BY_ID) for c in world.CHANGES]


@pytest.fixture(scope="module")
def svc():
    return demo_run()


def fresh(path=":memory:", t=None):
    t = t or [T0]
    s = Service(Store(path, clock=lambda: t[0]))
    for n in world.generate()[0]:
        s._ingest(platform_of(n), n, "webhook")
    for c in world.CHANGES:
        s._store_change({k: v for k, v in c.items() if k != "cause"})
    return s, t


def inc(cause):
    return next(i for i in W["incidents"] if i["cause"] == cause)


# ---------------------------------------------------------------- what changed
def test_every_planted_cause_is_named_and_no_other_change_is_blamed():
    e = change_eval(W)
    assert e["right"] == e["cases"] and e["wrongly_blamed"] == 0 and e["decoys"] >= 5


def test_a_change_is_cleared_when_runs_got_through_after_it():
    s = {x["change"]: x for x in CH.suspects(inc("schema_changed"), W["runs"], CHANGES, world.BY_ID)}
    assert s["C-12"]["verdict"] == "likely" and "Touched step 3, the one that fails" in s["C-12"]["for"]
    assert s["C-11"]["verdict"] == "cleared" and "got through this step after it" in s["C-11"]["against"][0]
    assert "C-08" not in s                      # another automation's edit isn't a suspect at all


def test_the_evidence_moves_the_verdict():
    i = inc("permission")
    base = next(c for c in CHANGES if c["id"] == "C-18")
    top = lambda **kw: CH.suspects(i, W["runs"], [{**base, **kw}], world.BY_ID)  # noqa: E731
    assert top()[0]["score"] > top(kind="bulk")[0]["score"]                # a kind that doesn't cause this
    assert top(at="2026-11-22T20:00:00") == []                             # after it broke
    assert top(at="2026-11-18T08:00:00") == []                             # too long before
    late = (datetime.strptime(i["first"], world.FMT) + timedelta(minutes=20)).strftime(world.FMT)
    assert "Reported 20 min after" in top(kind="outage", at=late)[0]["for"][0] and top(kind="login", at=late) == []      # only a status page is allowed to be late


def test_changes_arrive_signed_once_and_are_checked():
    s = Service(Store(clock=lambda: T0), natives=[])
    c = {k: v for k, v in world.CHANGES[3].items() if k != "cause"}
    body = json.dumps(c).encode()
    sig = {"X-Tripwire-Signature": sign(s.s.setting("changes_secret"), body, T0)}
    assert not s.change_webhook(sig, body)["duplicate"] and s.change_webhook(sig, body)["duplicate"]
    with pytest.raises(PermissionError):
        s.change_webhook({"X-Tripwire-Signature": sign("demo-zapier-secret", body, T0)}, body)
    for bad in ({**c, "id": "x", "kind": "magic"}, {**c, "id": "y", "automation": "A-99"}, {**c, "id": "z", "at": "soon"}, {**c, "id": "w", "extra": 1}, [1]):
        b = json.dumps(bad).encode()
        s.change_webhook({"X-Tripwire-Signature": sign(s.s.setting("changes_secret"), b, T0)}, b)
    s.jobs.run_due()
    assert [x["id"] for x in s.changes()] == ["C-04"] and s.jobs.counts() == {"done": 1, "dead": 5}


def test_an_edit_nobody_reported_is_seen_in_the_runs():
    s, _ = fresh()
    n = json.loads(json.dumps(next(x for x in world.generate()[0] if x.get("zap_id") == "A-01")))
    n.update(id="X-1", start_time="2026-11-23T20:59:30Z")
    n["steps"].insert(1, {**n["steps"][1], "app": "Clearbit", "action": "Find company"})
    s._ingest("zapier", n, "webhook")
    c = next(c for c in s.changes() if c["source"] == "seen in runs")
    assert c["automation"] == "A-01" and "Clearbit" in c["after"] and c["at"] < "2026-11-23T20:59:30"


def test_confirming_a_cause_and_taking_it_back():
    s, _ = fresh()
    with pytest.raises(Forbidden):
        s.confirm_cause("kai", "INC-107", "C-09")
    with pytest.raises(ValueError):
        s.confirm_cause("theo", "INC-107", "C-99")
    s.confirm_cause("theo", "INC-107", "C-09")
    assert s.suspects("INC-107")["confirmed"]["by"] == "theo" and "Password reset" in s.report("INC-107")["markdown"]
    s.confirm_cause("theo", "INC-107", None)
    assert s.suspects("INC-107")["confirmed"] is None


# ---------------------------------------------------------------- error budgets
def ev(*hours, good=()):
    t = datetime(2026, 11, 23, 0, 0)
    return sorted([((t + timedelta(hours=h)).strftime(world.FMT), False) for h in hours] + [((t + timedelta(hours=h)).strftime(world.FMT), True) for h in good])


NOW = datetime(2026, 11, 23, 21, 0)
GOOD = [-24 * d + h for d in range(1, 7) for h in range(8, 20)]          # 12 good runs a day before


def test_a_burst_pages_and_one_odd_failure_does_not():
    burst = BG.track(ev(9, 9.2, 9.4, 9.6, good=GOOD), .95, NOW, 12)
    assert [a["kind"] for a in burst["alerts"]] == ["page"] and burst["alerts"][-1]["failures"] == 3
    one = BG.track(ev(9, good=[*GOOD, 10, 11]), .95, NOW, 12)
    assert one["alerts"] == [] and one["state"] == "ok"


def test_a_page_isnt_repeated_while_it_keeps_failing_and_comes_back_after_a_quiet_day():
    many = BG.track(ev(*[9 + k / 4 for k in range(30)], good=GOOD), .95, NOW, 12)
    assert sum(a["kind"] == "page" for a in many["alerts"]) == 1
    twice = BG.track(ev(-100, -99.9, -99.8, 9, 9.1, 9.2, good=GOOD), .95, NOW, 12)
    assert sum(a["kind"] == "page" for a in twice["alerts"]) == 2


def test_a_daily_run_pages_on_a_single_miss():
    r = BG.track(ev(6, good=[-24 * d + 6 for d in range(1, 7)]), .95, NOW, 1)
    assert [a["kind"] for a in r["alerts"]] == ["page"] and r["alerts"][0]["at"] == "2026-11-23T06:00:00"


def test_a_looser_target_never_uses_more_budget():
    e = BG.events(W["runs"], W["incidents"])
    for a in world.AUTOMATIONS:
        used = [BG.track(e[a["id"]], t, world.NOW, a["per_day"]) for t in BG.TARGETS]
        assert all(x["used"] <= y["used"] and len(x["line"]) == 28 for x, y in zip(used, used[1:]))


def test_budgets_replace_an_alert_per_failure():
    s, _ = fresh()
    b = s.budgets()
    pages = sum(a["kind"] == "page" for x in b for a in x["alerts"])
    assert sum(x["bad"] for x in b) > 200 and pages <= len(b)
    assert next(x for x in b if x["automation"] == "A-11")["bad"] == 0        # duplicates cost nothing


def test_recovering_runs_doesnt_give_budget_back(svc):
    assert svc.budget("A-01")["bad"] == 26 and svc.desk().state["INC-107"]["episode"] == 2


def test_who_may_change_a_target():
    s, _ = fresh()
    with pytest.raises(Forbidden):
        s.set_target("theo", "A-02", .95)
    with pytest.raises(Denied, match="Priya Raman"):
        s.set_target("sam", "A-02", .95)
    with pytest.raises(ValueError):
        s.set_target("priya", "A-02", .5)
    s.set_target("priya", "A-02", .9)
    assert s.budget("A-02")["target"] == .9 and s.budgets(.99)[1]["target"] == .99 and s.budgets()[1]["saved"] == .9


def test_nobody_is_paged_for_something_that_stopped_by_itself():
    s, t = fresh()
    s.detect()
    t[0] += 31 * 60
    s.jobs.run_due(limit=500)
    out = {e["incident"]: e for e in s.s.list("escalations")}
    assert out["INC-106"]["_status"] == "not needed" and "nothing has failed since" in out["INC-106"]["outcome"]      # Wednesday's rate limit
    assert out["INC-101"]["_status"] == "paged"


# ---------------------------------------------------------------- staged replays
def test_a_fix_that_didnt_work_costs_one_record():
    e = canary_eval(W)
    assert e["most_touched"] == 1 and e["planned"] > 200


def start(s, iid="INC-108", approver="priya"):
    s.verify_fix("theo", iid, "made the folder again")
    s.propose("theo", iid)
    s.approve(approver, iid)
    return s.run_replay("theo", iid)


def test_the_first_record_is_cheap_and_the_sample_covers_every_day():
    s, _ = fresh()
    s.verify_fix("theo", "INC-102", "mapped the email")
    p = s.propose("theo", "INC-102")
    names = [x["name"] for x in p["stages"]]
    days = {s.desk().runs[r]["at"][:10] for r in s.desk().incidents["INC-102"]["runs"]}
    seen = {s.desk().runs[r]["at"][:10] for x in p["stages"][:2] for r in x["runs"]}
    assert names == ["first", "sample", "rest"] and len(p["stages"][0]["runs"]) == 1 and seen == days
    assert sorted(r for x in p["stages"] for r in x["runs"]) == sorted(s.desk().incidents["INC-102"]["runs"])


def test_the_replay_stops_at_a_second_problem_and_goes_on_after_the_fix():
    s, _ = fresh()
    start(s)
    s.jobs.run_due(limit=100)
    d = s.desk()
    st, r = d.state["INC-108"], d.results["INC-108"]
    assert st["status"] == "stopped" and st["blocked"]["app"] == "Xero" and st["blocked"]["stage"] == "sample"
    assert (r["recovered"], r["failed"], r["waiting"]) == (1, 1, 9)
    uploads = [k for k, app in d.apps.written.items() if app == "Google Drive"]
    assert len(uploads) == 2                          # the failed one got as far as Drive
    with pytest.raises(Denied, match="Fix and test what stopped it"):
        s.run_replay("theo", "INC-108")
    with pytest.raises(Denied, match="Finish or close"):
        s.propose("theo", "INC-108")
    s.verify_fix("theo", "INC-108", "unlocked the period")
    s.run_replay("theo", "INC-108")
    s.jobs.run_due(limit=100)
    d = s.desk()
    assert d.state["INC-108"]["status"] == "resolved" and d.results["INC-108"]["recovered"] == 11
    assert sum(app == "Google Drive" for app in d.apps.written.values()) == 11 and d.apps.calls == 23      # 22 writes and the refused one
    assert "replay.stopped" in {j["payload"].get("event") for j in s.jobs.list(limit=500)}


def test_a_stopped_replay_survives_a_restart(tmp_path):
    path, t = str(tmp_path / "t.db"), [T0]
    s, _ = fresh(path, t)
    start(s)
    s.jobs.run_due(limit=100)
    again = Service(Store(path, clock=lambda: t[0]))
    assert again.desk().state["INC-108"]["blocked"]["app"] == "Xero" and not again.desk().apps.test("Xero")
    again.verify_fix("theo", "INC-108", "unlocked")
    again.run_replay("theo", "INC-108")
    again.jobs.run_due(limit=100)
    assert again.desk().state["INC-108"]["status"] == "resolved" and again.desk().apps.calls == 23


def test_a_person_can_stop_between_batches_and_nothing_changes_under_a_running_replay():
    s, t = fresh()
    s.update_setting("ines", "canary_wait_seconds", 60)
    start(s, "INC-107", "sam")
    assert s.run_replay("theo", "INC-107")["duplicate"]
    s.jobs.run_due(limit=100)
    r = s.desk().results["INC-107"]
    assert r["recovered"] == 1 and s.desk().state["INC-107"]["status"] == "running"
    for act in (lambda: s.propose("theo", "INC-107"), lambda: s.close("theo", "INC-107", "x")):
        with pytest.raises(Denied):
            act()
    with pytest.raises(Forbidden):
        s.halt_replay("sam", "INC-107")
    s.halt_replay("theo", "INC-107")
    t[0] += 120
    s.jobs.run_due(limit=100)
    assert s.desk().results["INC-107"]["recovered"] == 1 and s.desk().state["INC-107"]["status"] == "stopped"
    s.run_replay("theo", "INC-107")
    for _ in range(4):
        s.jobs.run_due(limit=100)
        t[0] += 61
    assert s.desk().state["INC-107"]["status"] == "resolved" and s.desk().results["INC-107"]["recovered"] == 24


def test_rate_limited_replays_are_really_paced():
    s, t = fresh()
    s.propose("theo", "INC-106")
    s.approve("sam", "INC-106")
    s.run_replay("theo", "INC-106")
    done = []
    for _ in range(6):
        s.jobs.run_due(limit=100)
        done.append(s.desk().results["INC-106"]["recovered"])
        t[0] += 60
    assert done[0] == 4 and done[1] == 7 and done[-1] == 9           # one, then three a minute


# ---------------------------------------------------------------- the report
def test_the_report_is_written_from_the_record(svc):
    m = svc.report("INC-108")["markdown"]
    assert "11 recovered." in m and "Replay stopped at" in m and "Find the cause" in m and ".." not in m
    s, _ = fresh()
    s.close("ines", "INC-112", "sent by hand")
    f = s.report("INC-112")["facts"]
    assert f["impact"]["dropped"] == 17 and f["impact"]["waiting"] == 0


def test_the_report_escapes_what_platforms_send():
    from tripwire.report import md
    assert md("a\n# b <img src=x> [x](y)") == "a \\# b \\<img src=x\\> \\[x\\](y)"


def test_operations_over_the_api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tripwire.api import make_app
    s, _ = fresh()
    c = TestClient(make_app(s, trust_x_user=True))
    who = lambda u: {"X-User": u}  # noqa: E731
    r = c.get("/incidents/INC-107/suspects", headers=who("kai")).json()
    assert r["suspects"][0]["change"]["id"] == "C-09" and r["window"]["last_good"] < r["suspects"][0]["change"]["at"] < r["window"]["first_bad"]
    assert c.put("/incidents/INC-107/cause", json={"change": "C-09"}, headers=who("kai")).status_code == 403
    assert c.put("/incidents/INC-107/cause", json={"change": "C-09"}, headers=who("sam")).json()["state"]["cause"]["change"] == "C-09"
    assert c.post("/api/changes", json={"kind": "edit", "at": "2026-11-23T10:00:00Z", "automation": "A-01", "what": "Paused it"}, headers=who("sam")).status_code == 201
    assert c.post("/api/changes", json={"kind": "edit"}, headers=who("sam")).status_code == 422
    assert len(c.get("/api/changes", headers=who("kai")).json()) == 20
    assert c.get("/api/budgets?target=0.9", headers=who("kai")).json()[0]["target"] == .9
    assert c.get("/api/budgets?target=0.3", headers=who("kai")).status_code == 422
    assert c.put("/api/budgets/A-02", json={"target": .95}, headers=who("sam")).status_code == 403
    assert c.put("/api/budgets/A-02", json={"target": .95}, headers=who("priya")).json()["target"] == .95
    assert c.post("/incidents/INC-107/halt", headers=who("theo")).status_code == 403
    assert c.get("/incidents/INC-107/report.md", headers=who("kai")).text.startswith("# INC-107")
    body = json.dumps({"kind": "outage", "at": "2026-11-23T10:00:00Z", "app": "Slack", "what": "Down"}).encode()
    assert c.post("/webhooks/changes", content=body, headers={"X-Tripwire-Signature": sign(s.s.setting("changes_secret"), body, T0)}).status_code == 202
