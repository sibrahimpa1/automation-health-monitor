import json

import pytest

from tripwire import world
from tripwire.desk import Denied
from tripwire.detect import annotate
from tripwire.evals import run_week
from tripwire.normalize import BadPayload, from_n8n, normalize
from tripwire.platform.auth import Forbidden
from tripwire.service import Service, demo_run, sign

W = run_week()


@pytest.fixture(scope="module")
def svc():
    return demo_run()


def test_n8n_executions_round_trip_to_the_same_run():
    natives, _ = world.generate()
    n8n = [n for n in natives if "workflowId" in n]
    assert n8n and {n["workflowId"] for n in n8n} == {"A-08", "A-14"}
    by = {r["id"]: r for r in W["runs"]}
    for n in n8n:
        r = annotate(from_n8n(n))
        assert r == by[r["id"]]


def test_n8n_rejects_what_it_cannot_read():
    with pytest.raises(BadPayload):
        normalize({"workflowId": "A-08", "status": "success"})


def test_service_finds_the_same_incidents_as_the_batch_monitor():
    from tripwire.platform.store import Store
    s = Service(Store(clock=lambda: 1795467600.0))
    for n in world.generate()[0]:
        s._ingest("zapier" if "zap_id" in n else "make" if "scenarioId" in n else "n8n", n, "webhook")
    got = [(i, x["cause"], x["automation"], x["runs"]) for i, x in s.desk().incidents.items()]
    want = [(x["id"], x["cause"], x["automation"], x["runs"]) for x in W["incidents"]]
    assert got == want


def test_webhooks_dedupe_refuse_and_park(svc):
    sn = svc.snapshot()
    assert sn["webhooks"]["duplicate"] == 1
    assert any(a["action"] == "webhook.refused" for a in sn["audit"])
    dead = [j for j in sn["jobs"] if j["kind"] == "run.ingest" and j["status"] == "dropped"]
    assert len(dead) == 1 and "Not a Make run" in dead[0]["last_error"]


def test_poll_backfills_the_webhook_gap(svc):
    sn = svc.snapshot()
    n8n = next(p for p in sn["polls"] if p["platform"] == "n8n")
    assert len(n8n["backfilled"]) == 6 and sn["runs_by_platform"]["n8n"]["poll"] == 6
    assert next(p for p in sn["polls"] if p["platform"] == "make")["backfilled"] == []
    with pytest.raises(ValueError, match="Zapier has no run-history API"):
        svc.poll("zapier")


def test_alerts_quiet_hours_and_retry(svc):
    alerts = {a["incident"] + (f":{a['episode']}" if a["episode"] > 1 else ""): a for a in svc.snapshot()["alerts"]}
    # INC-111 and INC-114 were held for the morning and settled on Sunday evening, so nobody hears about them
    assert {k for k in alerts if ":" not in k} == {f"INC-{101 + k}" for k in range(len(world.SCENARIOS))} - {"INC-111", "INC-114"} and len(alerts) == len(world.SCENARIOS) - 1
    assert all(a["sent"].startswith("2026-11-23T21") for k, a in alerts.items() if a["severity"] == "P1" and ":" not in k)
    assert alerts["INC-107:2"]["title"].startswith("Back again") and alerts["INC-107:2"]["sent"].startswith("2026-11-24T08")
    assert all(a["sent"] == "2026-11-24T07:00" for a in alerts.values() if a["severity"] != "P1")    # held, and the digest
    assert len(svc.snapshot()["digests"]) == 1
    assert any(j["kind"] == "alert.send" and j["attempts"] == 2 for j in svc.jobs.list(limit=5000))     # Slack 503, retried


def test_escalation_pages_only_unacknowledged_p1s(svc):
    esc = {e["incident"]: e["_status"] for e in svc.snapshot()["escalations"]}
    assert {i for i, s in esc.items() if s == "paged"} == {"INC-103", "INC-104"}
    assert sum(e["_status"] == "paged" for e in svc.snapshot()["escalations"]) == 2


def test_replays_as_jobs_with_approvals(svc):
    r = {x["incident"]: x for x in svc.snapshot()["replays"]}
    assert r["INC-107"]["recovered"] == 24 and r["INC-107"]["_status"] == "resolved"
    assert sum(j["kind"] == "replay.run" and j["payload"]["incident"] == "INC-107" for j in svc.jobs.list(limit=5000)) == 1   # the double click
    assert r["INC-111"]["_status"] == "resolved"
    denied = [(a["actor"], a["detail"]["why"]) for a in svc.audit.entries(limit=500) if a["action"] == "denied"]
    assert ("ines", "You proposed this plan, so someone else has to approve it.") in denied
    assert any(w.startswith("Needs Ines Moreau") for _, w in denied)


def test_roles(svc):
    with pytest.raises(Forbidden):
        svc.ack("kai", "INC-110")
    with pytest.raises(Forbidden):
        svc.update_setting("theo", "quiet_start", 22)
    assert svc.s.setting("escalate_minutes") == 20
    assert svc.audit.verify()["ok"]


def test_forged_and_mismatched_webhooks():
    s = Service(natives=[])
    body = json.dumps(world.generate()[0][0]).encode()
    with pytest.raises(PermissionError):
        s.webhook("zapier", {"X-Tripwire-Signature": "nope"}, body)
    with pytest.raises(PermissionError, match="window"):
        s.webhook("zapier", {"X-Tripwire-Signature": sign(s.s.setting("zapier_secret"), body, s.s.clock() - 600)}, body)
    plat = "make" if b"zap_id" in body else "zapier"
    s.webhook(plat, {"X-Tripwire-Signature": sign(s.s.setting(plat + "_secret"), body, s.s.clock())}, body)
    s.jobs.run_due()
    assert s.jobs.list("dead") and "arrived on the" in s.jobs.list("dead")[0]["last_error"]


def test_demo_run_is_deterministic():
    a, b = demo_run().snapshot(), demo_run().snapshot()
    assert a == b
