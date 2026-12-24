import copy
import hashlib
import hmac
import json

import pytest

from tripwire import world
from tripwire.alerts import in_quiet, route, slack_payload
from tripwire.desk import Denied, Desk
from tripwire.detect import classify_error, filter_breaks, missed_runs
from tripwire.evals import run_week, score
from tripwire.explain import check, code_explanation, explain
from tripwire.incidents import build, load
from tripwire.normalize import BadPayload, normalize
from tripwire.replay import execute, idem_key, plan

W = run_week()


def inc(cause):
    return next(i for i in W["incidents"] if i["cause"] == cause)


def desk():
    return Desk(copy.deepcopy(W["incidents"]), copy.deepcopy(W["runs"]))


def test_every_planted_problem_is_found_with_no_false_alarms():
    s = score(W)
    assert s["found"] == s["scenarios"] and s["silent_found"] == s["silent"] and s["bad_found"] == s["bad_runs"]
    assert s["false_alarms"] == 0 and s["double_effects"] == 0


@pytest.mark.parametrize("err,sent,want", [({"http": 401, "message": "x"}, False, "auth_expired"), ({"http": 429, "message": ""}, False, "rate_limit"), ({"http": 403, "message": "Operations limit reached"}, False, "quota"),
                                           ({"http": 403, "message": "nope"}, False, "permission"), ({"http": 404, "message": ""}, False, "not_found"), ({"http": 409, "message": ""}, False, "duplicate"),
                                           ({"http": 400, "message": "Required param missing: X"}, False, "schema_changed"), ({"http": 400, "message": "invalid email"}, False, "bad_data"),
                                           ({"http": 503, "message": ""}, False, "upstream_error"), ({"http": 503, "message": ""}, True, "partial_send"), ({"http": None, "message": "Request timed out"}, False, "timeout"),
                                           ({"http": None, "message": "strange"}, False, "unknown")])
def test_classifier(err, sent, want):
    assert classify_error(err, sent) == want


def test_normalizer_reads_both_platforms_and_rejects_junk():
    natives, _ = world.generate()
    z = next(n for n in natives if "zap_id" in n)
    m = next(n for n in natives if "scenarioId" in n)
    assert normalize(z)["platform"] == "zapier" and normalize(m)["platform"] == "make"
    for bad in ({}, {"zap_id": "A"}, {"scenarioId": "A", "modules": [{}]}):
        with pytest.raises(BadPayload):
            normalize(bad)


def test_silent_detectors():
    assert inc("silent_blank")["field"] == "email"
    assert "A-14" in filter_breaks(W["runs"])
    assert [m["due"][:10] for m in missed_runs(W["runs"])] == ["2026-11-21", "2026-11-22", "2026-11-23"]


def test_explanations_are_checked_against_the_evidence():
    i = inc("upstream_error")
    assert explain(i)["source"] == "code" and explain(i)["rejected"]
    good = code_explanation(i)
    assert check(good, i) == []
    assert any("status 404" in p for p in check({**good, "why": "It returned 404."}, i))
    assert any("HubSpot" in p for p in check({**good, "why": "HubSpot failed."}, i))
    assert check({"what": "x"}, i) == ["the draft is incomplete"]


def test_model_outage_falls_back_to_code():
    class Down:
        def draft(self, *_):
            raise TimeoutError()

    e = explain(inc("quota"), Down())
    assert e["source"] == "code" and "unavailable" in e["rejected"][0]


def test_replay_never_resends_a_message_already_sent():
    d = desk()
    i = inc("partial_send")
    p = d.propose(i["id"], "theo", notify=True)
    assert p["already_sent"] == len(i["runs"])
    assert all(1 not in x["do"] for x in p["items"])
    d.approve(i["id"], "priya")
    d.run(i["id"], "theo")
    assert d.apps.sent == []


def test_notifications_are_held_unless_asked_for():
    by = {r["id"]: r for r in W["runs"]}
    i = inc("auth_expired")
    assert plan(i, by)["sends"] == 0 and plan(i, by)["held_sends"] == len(i["runs"])
    assert plan(i, by, notify=True)["sends"] == len(i["runs"])


def test_timeouts_check_first_and_dont_create_twice():
    d = desk()
    i = inc("timeout")
    d.propose(i["id"], "theo")
    d.approve(i["id"], "ines")
    r = d.run(i["id"], "theo")
    assert r["already"] == 2 and r["recovered"] == 3


def test_replay_is_idempotent():
    d = desk()
    i = inc("upstream_error")
    p = d.propose(i["id"], "theo")
    d.approve(i["id"], "ines")
    d.run(i["id"], "theo")
    n = len(d.apps.written)
    execute(p, d.incidents[i["id"]], d.apps)
    assert len(d.apps.written) == n and idem_key("a", "t", 1) != idem_key("a", "t", 2)


def test_duplicates_and_bad_records_are_not_replayed():
    by = {r["id"]: r for r in W["runs"]}
    assert plan(inc("duplicate"), by)["replay"] == 0 and not plan(inc("duplicate"), by)["risky"]
    p = plan(inc("bad_data"), by)
    assert p["replay"] == 0 and p["dead_letters"] == len(inc("bad_data")["runs"])


def test_no_replay_before_the_fix_is_verified():
    d = desk()
    i = inc("permission")
    with pytest.raises(Denied, match="Fix and test"):
        d.propose(i["id"], "theo")
    with pytest.raises(Denied, match="Say what"):
        d.verify_fix(i["id"], "theo", " ")
    with pytest.raises(Denied, match="still fails"):
        d.verify_fix(i["id"], "theo", "tried", repaired=False)
    d.verify_fix(i["id"], "theo", "restored project access")
    d.propose(i["id"], "theo")
    assert d.run(i["id"], "theo")["recovered"] == len(i["runs"])
    assert d.state[i["id"]]["status"] == "resolved"


def test_approval_rules():
    d = desk()
    i = inc("schema_changed")
    d.verify_fix(i["id"], "theo", "mapped CustomerRef")
    d.propose(i["id"], "theo")
    with pytest.raises(Denied, match="approval"):
        d.run(i["id"], "theo")
    with pytest.raises(Denied, match="someone else"):
        d.approve(i["id"], "theo")
    with pytest.raises(Denied, match="owner"):
        d.approve(i["id"], "sam")
    d.approve(i["id"], "priya")
    d.run(i["id"], "theo")
    with pytest.raises(Denied):
        d.run(i["id"], "theo")


def test_dead_letters_keep_the_incident_open_until_closed():
    d = desk()
    i = inc("bad_data")
    d.propose(i["id"], "theo")
    d.run(i["id"], "theo")
    assert d.state[i["id"]]["status"] == "replayed"
    with pytest.raises(Denied):
        d.close(i["id"], "theo", "")
    d.close(i["id"], "theo", "records corrected at source")
    assert d.state[i["id"]]["status"] == "closed"


def test_alert_routing():
    assert in_quiet(22) and in_quiet(3) and not in_quiet(12)
    assert route(inc("schema_changed"))["mention"] == "Priya Raman"
    assert route(inc("duplicate"))["channel"] == "digest"
    assert "blocks" in slack_payload(inc("quota"), W["explanations"][inc("quota")["id"]])


def test_webhook_api_end_to_end():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from tripwire.api import make_app
    from tripwire.platform.store import Store
    from tripwire.service import Service, platform_of, sign

    natives, _ = world.generate()
    t = [1795467600.0]          # 2026-11-23 21:00 UTC
    svc = Service(Store(clock=lambda: t[0]))
    c = TestClient(make_app(svc, trust_x_user=True))
    assert c.post("/webhooks/zapier", content=b"{}", headers={"X-Tripwire-Signature": "bad"}).status_code == 401
    for n in natives:
        body, p = json.dumps(n).encode(), platform_of(n)
        r = c.post("/webhooks/" + p, content=body, headers={"X-Tripwire-Signature": sign(svc.s.setting(p + "_secret"), body, t[0])})
        assert r.status_code == 202
    junk = b'{"hello":1}'
    assert c.post("/webhooks/make", content=junk, headers={"X-Tripwire-Signature": sign(svc.s.setting("make_secret"), junk, t[0])}).status_code == 202
    assert c.post("/api/worker/run", headers={"X-User": "kai"}).status_code == 403
    svc.jobs.run_due(limit=5000)
    assert [j["last_error"] for j in c.get("/api/errors", headers={"X-User": "ines"}).json()] == ["Permanent: Payload is neither a Zapier, Make nor n8n run."]
    rows = c.get("/incidents", headers={"X-User": "kai"}).json()
    assert len(rows) == len(world.SCENARIOS)
    iid = next(r["id"] for r in rows if r["cause"] == "permission")
    assert c.post(f"/incidents/{iid}/plan", json={"notify": False}, headers={"X-User": "theo"}).status_code == 403
    assert c.post(f"/incidents/{iid}/verify", json={"note": "fixed"}, headers={"X-User": "theo"}).status_code == 200
    assert c.post(f"/incidents/{iid}/plan", json={"notify": False}, headers={"X-User": "theo"}).status_code == 200
    assert c.post(f"/incidents/{iid}/run", headers={"X-User": "kai"}).status_code == 403
    assert c.post(f"/incidents/{iid}/run", headers={"X-User": "theo"}).status_code == 202
    svc.jobs.run_due(limit=5000)
    assert c.get(f"/incidents/{iid}", headers={"X-User": "theo"}).json()["state"]["status"] == "resolved"


def test_a_failed_replay_can_be_retried_without_doing_anything_twice():
    d = desk()
    i = inc("upstream_error")
    d.propose(i["id"], "theo")
    d.approve(i["id"], "ines")
    d.apps.broken.add(i["app"])
    r = d.run(i["id"], "theo")
    assert r["failed"] == 1 and r["waiting"] == len(i["runs"]) - 1      # it stops at the first record, the rest are untouched
    assert d.state[i["id"]]["status"] == "stopped" and not d.apps.written
    with pytest.raises(Denied, match="Fix and test what stopped it"):
        d.run(i["id"], "theo")
    d.verify_fix(i["id"], "theo", "it is back up")
    assert d.run(i["id"], "theo")["recovered"] == len(i["runs"])
    assert d.state[i["id"]]["status"] == "resolved"
