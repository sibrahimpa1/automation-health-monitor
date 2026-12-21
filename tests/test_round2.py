"""Round 2: incidents that survive restarts and come back, the registry, the repair bench, the connection
watch, the digest, keys, settings, webhooks both ways, paging and exports."""
import csv
import io
import json

import pytest

from tripwire import world
from tripwire.desk import Denied
from tripwire.evals import repair_eval
from tripwire.platform import webhooks as WH
from tripwire.platform.auth import Forbidden
from tripwire.platform.store import SCHEMA_VERSION, Conflict, Store
from tripwire.registry import discover, edited, infer_effect
from tripwire.repair import suggest, valid
from tripwire.service import Service, check_setting, demo_run, platform_of, sign

T0 = 1795467600.0   # 2026-11-23 21:00 UTC


@pytest.fixture(scope="module")
def svc():
    return demo_run()


def fresh(path=":memory:", t=None):
    t = t or [T0]
    s = Service(Store(path, clock=lambda: t[0]))
    for n in world.generate()[0]:
        s._ingest(platform_of(n), n, "webhook")
    return s, t


def test_migrations_are_numbered_and_run_once(tmp_path):
    s = Store(str(tmp_path / "t.db"))
    assert s.schema_version() == SCHEMA_VERSION == 3
    assert Store(str(tmp_path / "t.db")).migrate() == []


def test_incident_state_survives_a_restart(tmp_path):
    db = str(tmp_path / "t.db")
    s, t = fresh(db)
    s.verify_fix("theo", "INC-107", "reconnected")
    s.propose("theo", "INC-107")
    s.approve("sam", "INC-107")
    again = Service(Store(db, clock=lambda: t[0]))
    d = again.desk()
    assert d.state["INC-107"]["status"] == "approved" and d.state["INC-107"]["approved_by"] == "sam" and d.plans["INC-107"]["replay"] == 24
    again.run_replay("theo", "INC-107")
    again.jobs.run_due(limit=100)
    assert again.desk().state["INC-107"]["status"] == "resolved"


def test_ids_are_stable_when_a_new_problem_ranks_first():
    s, t = fresh()
    before = {i: (x["automation"], x["cause"]) for i, x in s.desk().incidents.items()}
    rng = __import__("random").Random(5)
    sc = dict(id="T-99", automation="A-13", cause="permission", step=1, http=403, message="Forbidden: no access to the template.")
    run = world._run(world.BY_ID["A-13"], __import__("datetime").datetime(2026, 11, 23, 20, 30), rng, 40001, sc)
    s._ingest("zapier", world.to_native(run), "webhook")
    after = {i: (x["automation"], x["cause"]) for i, x in s.desk().incidents.items()}
    assert all(after[i] == v for i, v in before.items()) and after["INC-115"] == ("A-13", "permission")


def test_a_resolved_problem_that_returns_reopens_with_only_the_new_runs(svc):
    d = svc.desk()
    st, inc = d.state["INC-107"], d.incidents["INC-107"]
    assert st["episode"] == 2 and st["status"] == "open" and len(inc["runs"]) == 2 and len(st["handled"]) == 24
    assert st["log"][-1]["what"].startswith("came back: 2 new")
    assert any(a["action"] == "incident.reopened" for a in svc.audit.entries(limit=1000))
    assert "came back" in svc.explanation("INC-107")["why"]


def test_if_match_refuses_a_stale_page():
    s, _ = fresh()
    v = s.version("INC-110")
    s.ack("theo", "INC-110", expect=v)
    with pytest.raises(Conflict):
        s.close("ines", "INC-110", "fixed upstream", expect=v)


def test_missed_schedules_are_found_on_the_clock_not_when_a_run_arrives():
    s, t = fresh()
    assert len(s.desk().incidents["INC-104"]["missed"]) == 3
    t[0] += 10 * 3600          # Tuesday 07:00: the 06:00 report didn't run either
    assert len(s.desk().incidents["INC-104"]["missed"]) == 4


def test_an_unknown_automation_is_discovered_and_needs_approval_until_reviewed(svc):
    a = svc.autos["wf-refunds"]
    assert a["name"] == "Refund requests to Stripe" and a["reviewed"] and a["owner"] == "priya"
    assert [x["action"] for x in svc.audit.entries(limit=1000) if x["target"] == "automation:wf-refunds" and x["action"] != "denied"] == ["automation.reviewed", "automation.discovered"]
    run = {"automation": "x", "platform": "n8n", "at": "2026-11-24T00:00:00", "steps": [{"app": "A", "action": "New row"}, {"app": "B", "action": "Find or create customer"},
                                                                                        {"app": "C", "action": "Send SMS"}, {"app": "D", "action": "Do something"}]}
    found = discover(run, {}, "ines")
    assert [s["effect"] for s in found["steps"]] == ["read", "write", "send", "write"] and not found["reviewed"]
    with pytest.raises(ValueError):
        edited(found, {"effects": ["read"]}, world.PEOPLE)
    with pytest.raises(ValueError):
        edited(found, {"owner": "nobody"}, world.PEOPLE)
    assert infer_effect(2, "Create refund") == "send"


def test_unreviewed_automations_always_need_approval():
    from tripwire.replay import plan
    s, _ = fresh()
    inc = s.desk().incidents["INC-110"]
    by = s.desk().runs
    assert not plan(inc, by, autos=s.autos)["risky"]
    autos = {**s.autos, "A-08": {**s.autos["A-08"], "reviewed": False}}
    assert plan(inc, by, autos=autos)["risky"]


def test_repair_suggestions_match_the_planted_cases():
    e = repair_eval()
    assert e["right"] == e["cases"] and e["controls_left_alone"] == e["controls"]
    assert not valid("a@b") and valid("a.b@c.example") and suggest("x@@y.com", {})["value"] == "x@y.com"


def test_repair_bench_story(svc):
    rows = {r["run"]: r for r in svc.bench("INC-114")}
    assert all(r["repaired"]["result"] == "recovered" for r in rows.values())
    assert sum(1 for r in rows.values() if r["suggestion"] is None) == 1
    denied = [a["detail"]["why"] for a in svc.audit.entries(limit=2000) if a["action"] == "denied" and a["target"] == "incident:INC-114"]
    assert any("isn't a valid email" in w for w in denied) and any("changed after the preview" in w for w in denied)
    assert svc.desk().state["INC-114"]["status"] == "resolved"
    assert {d["event"] for d in svc.snapshot()["deliveries"]} >= {"records.repaired", "incident.resolved"}


def test_repair_rules():
    s, _ = fresh()
    rows = s.bench("INC-114")
    with pytest.raises(Forbidden):
        s.repair_apply("sam", "INC-114", {}, None)
    with pytest.raises(Denied, match="Nothing"):
        s.repair_apply("theo", "INC-114", {}, None)
    typo = next(r for r in rows if "exmaple" in r["value"])
    with pytest.raises(Denied, match="Same as"):
        s.repair_apply("theo", "INC-114", {typo["run"]: typo["value"]}, "x")
    with pytest.raises(ValueError, match="Only rejected"):
        s.bench("INC-112")
    s.repair_discard("theo", "INC-114", rows[0]["run"], "test contact, not a real person")
    with pytest.raises(Denied, match="Already"):
        s.repair_discard("theo", "INC-114", rows[0]["run"], "again")
    edits = {r["run"]: r["suggestion"]["value"] for r in rows[1:] if r["suggestion"]}
    edits[next(r["run"] for r in rows if not r["suggestion"])] = "ruth.patel34@example.com"
    s.repair_apply("theo", "INC-114", edits, s.repair_preview("INC-114", edits)["token"])
    s.jobs.run_due(limit=100)
    assert s.desk().state["INC-114"]["status"] == "resolved"
    writes = [k for k in s.desk().apps.written]
    s.repair_apply.__self__.jobs.run_due(limit=100)
    assert writes == list(s.desk().apps.written)


def test_connection_watch(svc):
    cs = {c["app"]: c for c in svc.connections()}
    assert cs["Jira"]["level"] == "failing" and cs["Webflow"]["level"] == "failing"
    assert cs["QuickBooks"]["level"] == "soon" and cs["QuickBooks"]["used_by"] == ["A-02"] and cs["QuickBooks"]["runs_per_day"] > 0
    assert cs["Calendly"]["expires"] == "2027-05-24" and cs["Calendly"]["level"] == "later"
    warned = [w["app"] for w in svc.snapshot()["warnings"]]
    assert warned == ["Calendly", "QuickBooks"]
    assert any(a["action"] == "denied" and a["target"] == "connection:Jira" for a in svc.audit.entries(limit=2000))
    with pytest.raises(ValueError):
        svc.renew_connection("theo", "Xero", "2020-01-01")


def test_a_warning_is_skipped_once_the_login_is_renewed():
    s, t = fresh()
    s._check_connections()
    s.renew_connection("theo", "Calendly", "2027-01-01")
    s.renew_connection("theo", "QuickBooks", None)
    t[0] += 11 * 3600
    s.jobs.run_due(limit=100)
    assert s.s.list("warnings") == [] and all(j["result"] == {"skipped": "renewed in the meantime"} for j in s.jobs.list(limit=500) if j["kind"] == "connection.warn")


def test_digest(svc):
    g = svc.snapshot()["digests"][0]
    assert g["date"] == "2026-11-24" and g["failing"] == ["Jira", "Webflow"] and len(g["expiring"]) == 2
    assert "Automations this morning" in g["text"]


def test_settings_have_ranges():
    for k, v in (("escalate_minutes", 0), ("warn_days", 61), ("webhook_url", "http://x"), ("max_attempts", True), ("zapier_secret", "short")):
        with pytest.raises(ValueError):
            check_setting(k, v)
    bad = {"P1": {"channel": "digest", "mention_owner": True, "ignore_quiet": True}, "P2": {"channel": "#a", "mention_owner": False, "ignore_quiet": False},
           "P3": {"channel": "digest", "mention_owner": False, "ignore_quiet": False}}
    with pytest.raises(ValueError, match="P1"):
        check_setting("rules", bad)
    bad["P1"]["channel"] = "#on-call"
    assert check_setting("rules", bad)


def test_outgoing_webhooks_are_signed(svc):
    calls = svc.adapters["Outgoing webhooks"].calls
    assert calls and all(WH.verify(c["signature"], c["body"].encode(), svc.s.setting("webhook_secret"), int(c["signature"][2:12])) for c in calls)
    with pytest.raises(WH.BadSignature):
        WH.verify(calls[0]["signature"], calls[0]["body"].encode() + b" ", svc.s.setting("webhook_secret"), int(calls[0]["signature"][2:12]))
    events = [d["event"] for d in svc.snapshot()["deliveries"]]
    assert events.count("incident.opened") == 14 and "incident.reopened" in events and "connection.expiring" in events


def test_paging_search_and_exports(svc):
    p = svc.runs_page(status="failed", automation="A-07", limit=4)
    assert p["total"] == 6 and len(p["items"]) == 4 and p["next"] == 4
    assert svc.runs_page(q="exmaple")["total"] == 1
    rows = list(csv.reader(io.StringIO(svc.export_csv("theo", "repairs"))))
    assert rows[0][:5] == ["incident", "run", "field", "before", "after"] and len(rows) == 7
    with pytest.raises(Forbidden):
        svc.export_csv("kai", "audit")
    assert svc.audit_page(action="denied", limit=5)["total"] > 5


def test_api_keys_and_rate_limits():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tripwire.api import make_app
    s, t = fresh()
    c = TestClient(make_app(s, trust_x_user=False))
    assert c.get("/incidents").status_code == 401 and c.get("/incidents", headers={"X-User": "ines"}).status_code == 401
    lead = s.keys.issue("ines", "test", actor="system")["token"]
    H = {"Authorization": "Bearer " + lead}
    kai = c.post("/api/keys", json={"user": "kai", "label": "bi"}, headers=H).json()
    K = {"Authorization": "Bearer " + kai["token"]}
    assert c.get("/incidents", headers=K).status_code == 200 and c.post("/api/worker/run", headers=K).status_code == 403
    r = c.get("/incidents/INC-110", headers=H)
    assert r.headers["ETag"] == '"1"'
    assert c.post("/incidents/INC-110/ack", headers={**H, "If-Match": '"1"'}).status_code == 200
    assert c.post("/incidents/INC-110/close", json={"reason": "x"}, headers={**H, "If-Match": '"1"'}).status_code == 412
    s._check_connections()
    assert c.get("/api/connections", headers=K).json()[0]["level"] == "failing"
    assert c.put("/api/settings/warn_days", json={"value": 99}, headers=H).status_code == 422
    rec = c.get("/incidents/INC-114/records", headers=K).json()
    edits = {x["run"]: x["suggestion"]["value"] for x in rec if x["suggestion"]}
    tok = c.post("/incidents/INC-114/records/preview", json={"edits": edits}, headers=K).json()["token"]
    assert c.post("/incidents/INC-114/records/apply", json={"edits": edits, "token": tok}, headers=K).status_code == 403
    assert c.post("/incidents/INC-114/records/apply", json={"edits": edits, "token": tok}, headers=H).status_code == 202
    assert c.get("/api/exports/incidents.csv", headers=H).text.startswith("id,severity")
    c.delete(f"/api/keys/{kai['id']}", headers=H)
    assert c.get("/incidents", headers=K).status_code == 401
    s.update_setting("ines", "rate_limit_per_minute", 10)
    codes = [c.get("/api/digest", headers=H).status_code for _ in range(14)]
    assert 429 in codes


def test_demo_run_story_holds(svc):
    sn = svc.snapshot()
    assert sn["audit_ok"]["ok"] and sn["schema_version"] == 3
    assert sum(a["action"] == "webhook.refused" for a in sn["audit"]) == 2
    assert [k["user_id"] for k in sn["keys"]] == ["ines", "theo", "kai"] and sn["keys"][2]["revoked_at"]
