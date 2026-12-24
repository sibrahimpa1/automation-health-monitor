"""What an attacker, a broken sender or a crash could do, one test per hole."""
import json
import multiprocessing
import threading

import pytest

from tripwire import world
from tripwire.alerts import slack_payload
from tripwire.desk import Denied
from tripwire.normalize import BadPayload, normalize, when
from tripwire.platform import egress
from tripwire.platform.audit import Audit
from tripwire.platform.jobs import Jobs
from tripwire.platform.store import Store
from tripwire.repair import valid
from tripwire.service import Service, _csv, check_setting, platform_of, sign

T0 = 1795467600.0   # 2026-11-23 21:00 UTC


def loaded(path=":memory:", t=None, **kw):
    t = t or [T0]
    s = Service(Store(path, clock=lambda: t[0]), **kw)
    for n in world.generate()[0]:
        s._ingest(platform_of(n), n, "webhook")
    return s, t


def zap(**kw):
    n = json.loads(json.dumps(next(x for x in world.generate()[0] if x.get("zap_id") == "A-01")))
    return {**n, **kw}


# ---------------------------------------------------------------- a real install
def test_a_real_install_never_accepts_the_published_demo_secrets():
    s = Service(Store(clock=lambda: T0), demo=False)
    body = json.dumps(zap()).encode()
    for secret in ("demo-zapier-secret", ""):
        with pytest.raises(PermissionError, match="no secret is set"):
            s.webhook("zapier", {"X-Tripwire-Signature": sign(secret, body, T0)}, body)
    assert s.s.setting("webhook_url") == "" and s.s.setting("webhook_secret") == ""


def test_demo_secrets_left_in_an_old_database_are_cleared():
    st = Store(clock=lambda: T0)
    Service(st)
    assert st.setting("make_secret") == "demo-make-secret"
    Service(st, demo=False)
    assert st.setting("make_secret") == ""


# ---------------------------------------------------------------- outgoing requests
@pytest.mark.parametrize("url", ["http://hooks.example.com/x", "https://localhost/x", "https://127.0.0.1/x", "https://10.0.0.8/x", "https://169.254.169.254/latest/meta-data", "https://[::1]/x",
                                 "https://[::ffff:10.0.0.1]/x", "https://2130706433/", "https://user:pw@hooks.example.com/", "https://hooks.example.com:22/", "https://db.internal/x", "https://intranet/x",
                                 "https://100.64.0.1/", "https://[64:ff9b::a00:1]/", "file:///etc/passwd", "https://hooks.example.com/a b"])
def test_webhook_address_must_be_public_https(url):
    with pytest.raises(ValueError):
        check_setting("webhook_url", url)


def test_a_name_that_points_inside_is_refused_at_send_time(monkeypatch):
    monkeypatch.setattr(egress.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("10.0.0.5", 443))])
    with pytest.raises(egress.Blocked, match="isn't public"):
        egress.post("https://hooks.example.com/x", b"{}", {})


def test_the_checked_address_is_the_one_connected_to_and_redirects_fail():
    seen = {}

    class Conn:
        def __init__(self, ip, host, port, timeout):
            seen.update(ip=ip, host=host, timeout=timeout)

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return type("R", (), {"status": 302})()

        def close(self):
            seen["closed"] = True
    with pytest.raises(ConnectionError, match="302"):
        egress.post("https://hooks.example.com/x", b"{}", {}, resolver=lambda h, p: "93.184.216.34", conn=Conn)
    assert seen == {"ip": "93.184.216.34", "host": "hooks.example.com", "timeout": 10, "closed": True}


# ---------------------------------------------------------------- what arrives
def test_odd_payloads_are_refused_or_cleaned_and_never_break_the_pages():
    s, _ = loaded()
    base = zap()
    step = base["steps"][0]
    odd = [zap(id="X-1", steps=[]), zap(id=["a"]), zap(id="X-2", start_time="yesterday"), zap(id="X-3", trigger_id=None), zap(id="X-4", start_time="2999-01-01T00:00:00Z")]
    for p in odd:
        with pytest.raises(Exception) as e:
            s._ingest("zapier", p, "webhook")
        assert type(e.value).__name__ == "Permanent"
    s._ingest("zapier", zap(id=77, steps=[{**step, "input": {"amount_cents": "a lot"}}, *base["steps"][1:]]), "webhook")
    s._ingest("zapier", zap(id="X-5", steps=[{**step, "input": ["not", "a", "record"]}, *base["steps"][1:]]), "webhook")
    s._ingest("zapier", zap(id="X-6", status="errored", steps=[{**step, "status": "errored", "error": {"http_status": "teapot", "message": "x" * 9000}}, *base["steps"][1:]]), "webhook")
    assert s.desk().runs["77"]["steps"][0]["input"] == {} and len(s.desk().runs["X-6"]["steps"][0]["error"]["message"]) == 2000
    assert s.connections() and s.automations() and s.digest()


def test_times_with_an_offset_become_utc():
    assert when("2026-11-23T21:00:00+02:00") == "2026-11-23T19:00:00" and when("2026-11-23T21:00:00.1234567Z") == "2026-11-23T21:00:00"
    with pytest.raises(BadPayload):
        when("23/11/2026")


def test_two_platforms_may_use_the_same_run_id():
    s, _ = loaded()
    make = next(n for n in world.generate()[0] if "scenarioId" in n)
    a = s._ingest("make", {**make, "imtId": zap()["id"]}, "webhook")
    assert a == {"stored": True, "id": f"make:{zap()['id']}"}
    assert s._ingest("make", {**make, "imtId": zap()["id"]}, "webhook")["stored"] is False


def test_one_unreadable_execution_doesnt_hide_the_rest_of_a_poll():
    n8n = [n for n in world.generate()[0] if "workflowId" in n][:3]
    s = Service(Store(clock=lambda: T0), natives=[n8n[0], {"workflowId": "A-14", "id": 5}, n8n[1], n8n[2]])
    assert s._poll("n8n") == {"listed": 4, "backfilled": 3}
    assert s.s.list("polls")[0]["unreadable"] == 1


def test_forged_webhooks_cant_fill_the_audit_log():
    s = Service(Store(clock=lambda: T0), natives=[])
    for _ in range(50):
        with pytest.raises(PermissionError):
            s.webhook("make", {"X-Tripwire-Signature": "t=1,v1=00"}, b"{}")
    assert sum(a["action"] == "webhook.refused" for a in s.audit.entries(limit=1000)) == 6


def test_an_edited_automation_keeps_its_sends_and_needs_review():
    """Before, effects were matched by position: a step put in first made the Slack post look like a write."""
    s, _ = loaded()
    p = zap(id="X-9", start_time="2026-11-23T20:59:00Z")
    p["steps"] = [p["steps"][0], {**p["steps"][1], "app": "Clearbit", "action": "Find company"}, *p["steps"][1:]]
    s._ingest("zapier", p, "webhook")
    a = s.autos["A-01"]
    assert [x["effect"] for x in a["steps"]] == ["read", "read", "read", "write", "send"] and not a["reviewed"]
    assert [x["effect"] for x in s.desk().runs["X-9"]["steps"]] == ["read", "read", "read", "write", "send"]
    old = next(r for r in s.desk().runs.values() if r["automation"] == "A-01" and r["id"] != "X-9")
    assert [x["effect"] for x in old["steps"]] == ["read", "read", "write", "send"]
    from tripwire.replay import plan
    inc = next(i for i in s.desk().incidents.values() if i["automation"] == "A-01")
    item = plan(inc, s.desk().runs, notify=True, autos=s.autos)["items"][0]
    assert item["via"] == [["HubSpot", "write"], ["Slack", "send"]]


# ---------------------------------------------------------------- text that ends up somewhere else
def test_exports_cant_carry_a_formula():
    out = _csv(["a"], [["=1+1"], [" =1+1"], ["\r=1"], ["@x"], ["fine"], [-3]])
    assert out.startswith("a\n'=1+1\n' =1+1\n") and "'\r=1" in out and out.endswith("'@x\nfine\n-3\n")


def test_names_from_a_platform_cant_ping_a_channel():
    s, _ = loaded()
    inc = next(iter(s.desk().incidents.values()))
    autos = {**s.autos, inc["automation"]: {**s.autos[inc["automation"]], "name": "<!channel> <https://evil.example|Reset>"}}
    text = json.dumps(slack_payload(inc, {"why": "<!here>", "fix": "x"}, autos)["blocks"])
    assert "<!" not in text and "<https" not in text


def test_an_address_with_a_line_break_isnt_valid():
    assert not valid("a@b.com\n") and not valid("a" * 100000 + "@")


# ---------------------------------------------------------------- who may do what
def test_a_specialist_cant_arrange_their_own_approval():
    s, _ = loaded()
    with pytest.raises(Denied, match="ops lead"):
        s.review_automation("theo", "A-01", {"owner": "priya"})
    with pytest.raises(Denied, match="make you the owner"):
        s.review_automation("theo", "A-01", {"owner": "theo"})
    with pytest.raises(Denied, match="no longer sends"):
        s.review_automation("theo", "A-01", {"effects": ["read", "read", "write", "write"]})
    s.review_automation("theo", "A-01", {"object": "enquiry"})
    s.review_automation("ines", "A-01", {"owner": "priya"})
    assert sum(a["action"] == "denied" for a in s.audit.entries()) == 3


def test_api_edges():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tripwire.api import make_app
    s, _ = loaded()
    c = TestClient(make_app(s, trust_x_user=True))
    who = lambda u: {"X-User": u}  # noqa: E731
    assert c.get("/healthz").json() == c.get("/readyz").json() == {"ok": True}
    assert c.get("/api/health").status_code == 401
    for path in ("/api/health", "/api/errors", "/api/logs", "/api/audit", "/api/settings"):
        assert c.get(path, headers=who("kai")).status_code == 403 and c.get(path, headers=who("ines")).status_code == 200, path
    r = c.get("/incidents", headers=who("kai"))
    assert r.headers["x-content-type-options"] == "nosniff" and "default-src 'none'" in r.headers["content-security-policy"] and r.headers["cache-control"] == "no-store"
    assert c.post("/incidents/INC-110/ack", headers={**who("theo"), "If-Match": "abc"}).status_code == 400
    assert c.post("/webhooks/zapier", content=b"x" * 1_000_001).status_code == 413

    def chunks():
        for _ in range(12):
            yield b"x" * 100_000
    assert c.post("/webhooks/zapier", content=chunks()).status_code == 413       # no length announced
    deep = b"[" * 200_000
    r = c.post("/webhooks/zapier", content=deep, headers={"X-Tripwire-Signature": sign(s.s.setting("zapier_secret"), deep, T0)})
    assert r.status_code == 202 and s.jobs.run_due()[0]["status"] == "dead"


# ---------------------------------------------------------------- crashes and races
def test_a_job_whose_worker_died_is_taken_over():
    t = [T0]
    st = Store(clock=lambda: t[0])
    dead, alive = Jobs(st, Audit(st), lease=300), Jobs(st, Audit(st), lease=300)
    ran = []
    alive.handler("x")(lambda p, j: ran.append(j["attempts"]))
    dead.enqueue("x", {}, max_attempts=2)
    stuck = dead._claim()                       # and the process is gone
    assert alive.run_due() == []                # its lease still runs
    t[0] += 301
    assert alive.run_due()[0]["status"] == "done" and ran == [2]
    assert dead._finish(stuck, "status='retry'", ()) is False and alive.get(stuck["id"])["status"] == "done"    # back from the dead, too late


def test_a_job_that_keeps_killing_its_worker_is_parked():
    t = [T0]
    st = Store(clock=lambda: t[0])
    j = Jobs(st, Audit(st))
    j.handler("x")(lambda p, job: None)
    j.enqueue("x", {}, max_attempts=2)
    for _ in range(2):
        j._claim()
        t[0] += 301
    assert j.run_due()[0]["status"] == "dead" and "too many times" in j.list("dead")[0]["last_error"]


def test_a_failed_change_leaves_nothing_behind(monkeypatch):
    s, _ = loaded()
    s.verify_fix("theo", "INC-107", "reconnected")
    s.propose("theo", "INC-107")
    s.approve("sam", "INC-107")
    s.run_replay("theo", "INC-107")
    real = s.s.put

    def crash(collection, *a, **k):
        if collection == "replays":
            raise RuntimeError("disk full")
        return real(collection, *a, **k)
    monkeypatch.setattr(s.s, "put", crash)
    assert s.jobs.run_due()[0]["status"] == "retry"
    monkeypatch.undo()
    assert s.desk().state["INC-107"]["status"] != "resolved" and not s.desk().apps.written
    s.s.x("UPDATE jobs SET run_after=0")
    s.jobs.run_due()
    assert s.desk().state["INC-107"]["status"] == "resolved"


def _hammer(path, n):
    st = Store(path)
    a, j = Audit(st), Jobs(st)
    for i in range(n):
        a.record("system", "tick", str(i))
        j.enqueue("x", {}, key=f"same:{i}")


def test_two_processes_share_one_database(tmp_path):
    """The API and the worker. The audit chain used to fork and a key could be queued twice."""
    path = str(tmp_path / "t.db")
    ctx = multiprocessing.get_context("spawn")
    ps = [ctx.Process(target=_hammer, args=(path, 60)) for _ in range(3)]
    [p.start() for p in ps]
    [p.join(60) for p in ps]
    assert [p.exitcode for p in ps] == [0, 0, 0]
    st = Store(path)
    assert Audit(st).verify()["ok"] and len(Audit(st).entries(limit=1000)) == 180 and Jobs(st).counts() == {"queued": 60}


def test_the_api_sees_an_automation_the_worker_discovered(tmp_path):
    path, t = str(tmp_path / "t.db"), [T0 + 50000]
    api, worker = (Service(Store(path, clock=lambda: t[0]), natives=[]) for _ in range(2))
    api.desk()
    worker._ingest("n8n", world.REFUNDS, "webhook")
    assert "wf-refunds" in {a["id"] for a in api.automations()} and api.connections()


def test_acknowledging_twice_at_once_lets_one_through(tmp_path):
    path, t = str(tmp_path / "t.db"), [T0]
    loaded(path, t)
    out = []

    def go(who):
        s = Service(Store(path, clock=lambda: t[0]))
        try:
            s.ack(who, "INC-110")
            out.append("ok")
        except Denied:
            out.append("denied")
    ts = [threading.Thread(target=go, args=(u,)) for u in ("theo", "ines")]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert sorted(out) == ["denied", "ok"]


def test_the_worker_stops_between_jobs():
    st = Store(clock=lambda: T0)
    j = Jobs(st)

    @j.handler("x")
    def x(p, job):
        j.stopping = True
    j.enqueue("x", {})
    j.enqueue("x", {})
    assert len(j.run_due()) == 1 and j.counts() == {"done": 1, "queued": 1}


def test_normalize_keeps_reading_the_sample_week():
    for n in world.generate()[0][:50]:
        assert normalize(n)["at"][:4] == "2026"
