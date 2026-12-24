"""The service API (FastAPI): signed webhooks in, incidents, repairs, connections and admin out.

    pip install -e ".[live]"
    TRIPWIRE_SERVICE=1 TRIPWIRE_DB=var/tripwire.db uvicorn tripwire.api:app --port 8000
    python -m tripwire worker                   # runs due jobs, polls, checks and the digest on a timer

Point a Zapier "Webhooks by Zapier" step, a Make error handler or an n8n Error Trigger workflow at
/webhooks/zapier, /webhooks/make or /webhooks/n8n, signing with the platform's secret:
X-Tripwire-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "t.body">. Everything else except the two
probes needs `Authorization: Bearer trw_...`; keys carry their user's role and a rate limit. X-User is
accepted only with TRIPWIRE_TRUST_X_USER=1, behind your own SSO proxy.
"""
from __future__ import annotations

import os

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, Response
    from fastapi.responses import JSONResponse, PlainTextResponse
except ImportError:  # pragma: no cover
    FastAPI = None

from . import budgets as BG
from .desk import Denied
from .platform.auth import Forbidden
from .platform.store import Conflict
from .service import MAX_BODY, Service

HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
CSP = "default-src 'none'; frame-ancestors 'none'"


class Edge:
    """Outermost layer: refuses a body over the limit before anything reads it, and sets the headers."""

    def __init__(self, app, limit=MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        docs = scope["path"] in ("/docs", "/redoc", "/docs/oauth2-redirect")

        async def out(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message["headers"]}
                extra = {**HEADERS, **({} if docs else {"Content-Security-Policy": CSP})}
                message = {**message, "headers": [*message["headers"], *((k.lower().encode(), v.encode()) for k, v in extra.items() if k.lower().encode() not in have)]}
            await send(message)
        # read here, so a body sent in chunks without a length is counted too
        chunks, size, more = [], 0, scope["method"] not in ("GET", "HEAD", "OPTIONS")
        while more:
            m = await receive()
            if m["type"] != "http.request":
                return None
            size += len(m.get("body", b""))
            if size > self.limit:
                return await JSONResponse({"detail": "The request is larger than 1 MB."}, status_code=413)(scope, receive, out)
            chunks.append(m.get("body", b""))
            more = m.get("more_body", False)
        sent = [False]

        async def replay():
            if sent[0]:
                return await receive()
            sent[0] = True
            return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
        return await self.app(scope, replay if chunks else receive, out)


class TooMany(Exception):
    def __init__(self, retry):
        self.retry = retry


def make_app(svc=None, trust_x_user=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    trust = os.environ.get("TRIPWIRE_TRUST_X_USER") == "1" if trust_x_user is None else trust_x_user
    app = FastAPI(title="Tripwire", version="4.0")
    app.add_middleware(Edge)

    @app.exception_handler(TooMany)
    def too_many(_, e):
        return JSONResponse({"detail": "Rate limit reached."}, status_code=429, headers={"Retry-After": str(e.retry)})

    def actor(authorization: str = Header(None), x_user: str = Header(None)):
        if authorization and authorization.lower().startswith("bearer "):
            k = svc.keys.resolve(authorization.split(None, 1)[1].strip())
            if not k:
                raise HTTPException(401, "Unknown or revoked key.")
            ok, retry = svc.limiter.take(k["key_id"])
            if not ok:
                raise TooMany(retry)
            return k["user"]
        if trust and x_user:
            return x_user
        raise HTTPException(401, "Send Authorization: Bearer <key>.")

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except (Forbidden, Denied) as e:
            raise HTTPException(403, str(e))
        except PermissionError as e:
            raise HTTPException(401, str(e))
        except Conflict as e:
            raise HTTPException(412, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(409 if "settled" in str(e) or "Only" in str(e) else 422, str(e))

    def read(who):
        guard(svc.roles.require, who, "read")
        return who

    def reader(who: str = Depends(actor)):
        return read(who)

    def admin(who: str = Depends(actor)):
        guard(svc.roles.require, who, "admin.read")
        return who

    def etag(v):
        if not v:
            return None
        try:
            return int(v.strip('"W/ '))
        except ValueError:
            raise HTTPException(400, "If-Match has to be the ETag of the incident.")

    def state(iid, response=None):
        d = svc.desk()
        if iid not in d.incidents:
            raise HTTPException(404, "No such incident.")
        if response is not None:
            response.headers["ETag"] = f'"{svc.version(iid)}"'
        return {"id": iid, "state": d.state[iid], "plan": d.plans.get(iid), "result": d.results.get(iid)}

    # runs in
    @app.post("/webhooks/{platform}", status_code=202)
    async def hook(platform: str, request: Request):
        if platform == "changes":
            return guard(svc.change_webhook, dict(request.headers), await request.body())
        return guard(svc.webhook, platform, dict(request.headers), await request.body())

    @app.post("/api/worker/run")
    def worker(who: str = Depends(actor)):
        guard(svc.roles.require, who, "monitor.run")
        return {"ran": svc.work()}

    @app.post("/api/poll/{platform}")
    def poll(platform: str, who: str = Depends(actor)):
        guard(svc.roles.require, who, "monitor.run")
        return guard(svc.poll, platform)

    @app.post("/api/detect")
    def detect(who: str = Depends(actor)):
        guard(svc.roles.require, who, "monitor.run")
        return {"queued": svc.detect()}

    # incidents
    @app.get("/incidents")
    def incidents(status: str = None, severity: str = None, who: str = Depends(reader)):
        d = svc.desk()
        rows = [{**{k: i[k] for k in ("id", "title", "severity", "cause", "automation", "ongoing", "first", "last")}, "runs": len(svc._units(i)), "status": d.state[i["id"]]["status"],
                 "episode": d.state[i["id"]]["episode"]} for i in d.incidents.values()]
        return [r for r in rows if (not status or r["status"] == status) and (not severity or r["severity"] == severity)]

    @app.get("/incidents/{iid}")
    def incident(iid: str, response: Response, who: str = Depends(reader)):
        st = state(iid, response)
        return {**svc.desk().incidents[iid], **st, "explanation": svc.explanation(iid)}

    def action(name, *a):
        def run(iid, response, who, if_match):
            guard(getattr(svc, name), who, iid, *a, expect=etag(if_match))
            return state(iid, response)
        return run

    @app.post("/incidents/{iid}/ack")
    def ack(iid: str, response: Response, who: str = Depends(actor), if_match: str = Header(None)):
        return action("ack")(iid, response, who, if_match)

    @app.post("/incidents/{iid}/verify")
    def verify_fix(iid: str, response: Response, note: str = Body(..., embed=True), who: str = Depends(actor), if_match: str = Header(None)):
        return action("verify_fix", note)(iid, response, who, if_match)

    @app.post("/incidents/{iid}/plan")
    def propose(iid: str, response: Response, notify: bool = Body(False, embed=True), who: str = Depends(actor), if_match: str = Header(None)):
        return action("propose", notify)(iid, response, who, if_match)

    @app.post("/incidents/{iid}/approve")
    def approve(iid: str, response: Response, who: str = Depends(actor), if_match: str = Header(None)):
        return action("approve")(iid, response, who, if_match)

    @app.post("/incidents/{iid}/run", status_code=202)
    def run(iid: str, who: str = Depends(actor), if_match: str = Header(None)):
        return guard(svc.run_replay, who, iid, expect=etag(if_match))

    @app.post("/incidents/{iid}/halt")
    def halt(iid: str, response: Response, who: str = Depends(actor), if_match: str = Header(None)):
        return action("halt_replay")(iid, response, who, if_match)

    @app.get("/incidents/{iid}/suspects")
    def suspects(iid: str, who: str = Depends(reader)):
        r = guard(svc.suspects, iid)
        return {**r, "suspects": [{**s, "change": r["changes"][s["change"]]} for s in r["suspects"]], "changes": len(r["changes"])}

    @app.put("/incidents/{iid}/cause")
    def cause(iid: str, response: Response, change: str = Body(None, embed=True), who: str = Depends(actor), if_match: str = Header(None)):
        guard(svc.confirm_cause, who, iid, change, expect=etag(if_match))
        return state(iid, response)

    @app.get("/incidents/{iid}/report.md")
    def report(iid: str, who: str = Depends(reader)):
        return PlainTextResponse(guard(svc.report, iid)["markdown"], media_type="text/markdown", headers={"Content-Disposition": 'attachment; filename="incident-report.md"'})

    # changes and budgets
    @app.get("/api/changes")
    def changes(who: str = Depends(reader)):
        return svc.changes()

    @app.post("/api/changes", status_code=201)
    def record(change: dict = Body(...), who: str = Depends(actor)):
        return guard(svc.record_change, who, change)

    @app.get("/api/budgets")
    def budgets(target: float = None, who: str = Depends(reader)):
        return guard(lambda: svc.budgets(BG.check_target(target) if target is not None else None))

    @app.put("/api/budgets/{aid}")
    def set_target(aid: str, target: float = Body(..., embed=True), who: str = Depends(actor)):
        guard(svc.set_target, who, aid, target)
        return next(b for b in svc.budgets() if b["automation"] == aid)

    @app.post("/incidents/{iid}/close")
    def close(iid: str, response: Response, reason: str = Body(..., embed=True), who: str = Depends(actor), if_match: str = Header(None)):
        return action("close", reason)(iid, response, who, if_match)

    # the repair bench
    @app.get("/incidents/{iid}/records")
    def records(iid: str, who: str = Depends(reader)):
        return guard(svc.bench, iid)

    @app.post("/incidents/{iid}/records/preview")
    def records_preview(iid: str, edits: dict = Body(..., embed=True), who: str = Depends(reader)):
        return guard(svc.repair_preview, iid, edits)

    @app.post("/incidents/{iid}/records/apply", status_code=202)
    def records_apply(iid: str, edits: dict = Body(...), token: str = Body(None), who: str = Depends(actor)):
        return guard(svc.repair_apply, who, iid, edits, token)

    @app.post("/incidents/{iid}/records/{run}/drop")
    def records_drop(iid: str, run: str, reason: str = Body(..., embed=True), who: str = Depends(actor)):
        guard(svc.repair_discard, who, iid, run, reason)
        return state(iid)

    # automations, runs, connections
    @app.get("/api/automations")
    def automations(who: str = Depends(reader)):
        return svc.automations()

    @app.patch("/api/automations/{aid}")
    def review(aid: str, change: dict = Body(...), who: str = Depends(actor)):
        return guard(svc.review_automation, who, aid, change)

    @app.get("/api/drills")
    def coverage(who: str = Depends(reader)):
        return svc.coverage()

    @app.post("/api/drills")
    def drill(automation: str = Body(...), fault: str = Body(...), at: str = Body(...), field: str = Body(None), who: str = Depends(reader)):
        return guard(svc.drill, automation, fault, at, field)

    @app.put("/api/automations/{aid}/watch")
    def watch(aid: str, field: str = Body(None), on: bool = Body(True), quiet_hours: int = Body(None), who: str = Depends(actor)):
        return guard(svc.set_watch, who, aid, field, on, quiet_hours)

    @app.get("/api/runs")
    def runs(automation: str = None, status: str = None, platform: str = None, q: str = None, offset: int = 0, limit: int = 25, who: str = Depends(reader)):
        return svc.runs_page(automation, status, platform, q, offset, limit)

    @app.get("/api/runs/{rid}")
    def one_run(rid: str, who: str = Depends(reader)):
        r = svc.desk().runs.get(rid) or svc.s.get("runs", rid)
        if not r:
            raise HTTPException(404, "No such run in the monitoring window.")
        return {k: v for k, v in r.items() if not k.startswith("_")}

    @app.get("/api/connections")
    def conns(who: str = Depends(reader)):
        return svc.connections()

    @app.post("/api/connections/{app_name}/renew")
    def renew(app_name: str, expires: str = Body(None, embed=True), who: str = Depends(actor)):
        guard(svc.renew_connection, who, app_name, expires)
        return next(c for c in svc.connections() if c["app"] == app_name)

    @app.get("/api/digest")
    def digest(who: str = Depends(reader)):
        return svc.digest()

    # admin
    @app.get("/api/alerts")
    def alerts(who: str = Depends(reader)):
        return {"alerts": svc.s.list("alerts"), "escalations": svc.s.list("escalations"), "warnings": svc.s.list("warnings")}

    @app.get("/api/errors")
    def errors(who: str = Depends(admin)):
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, who: str = Depends(actor)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Not found.")
        guard(svc.error_action, who, job_id, what)
        return {"ok": True}

    @app.get("/api/settings")
    def settings(who: str = Depends(admin)):
        return svc.settings()

    @app.put("/api/settings/{key}")
    def setting(key: str, body: dict = Body(...), who: str = Depends(actor)):
        guard(svc.update_setting, who, key, body.get("value"))
        return {"ok": True}

    @app.get("/api/keys")
    def keys(who: str = Depends(actor)):
        guard(svc.roles.require, who, "keys.manage")
        return svc.keys.list()

    @app.post("/api/keys", status_code=201)
    def issue(user: str = Body(...), label: str = Body(""), who: str = Depends(actor)):
        return guard(svc.issue_key, who, user, label)

    @app.delete("/api/keys/{key_id}")
    def revoke(key_id: str, who: str = Depends(actor)):
        guard(svc.revoke_key, who, key_id)
        return {"ok": True}

    @app.get("/api/audit")
    def audit(action: str = None, person: str = Query(None, alias="actor"), offset: int = 0, limit: int = 50, who: str = Depends(admin)):
        return {**svc.audit_page(action, person, offset, limit), "verify": svc.audit.verify()}

    @app.get("/api/exports/{what}.csv")
    def export(what: str, who: str = Depends(actor)):
        return PlainTextResponse(guard(svc.export_csv, who, what), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="tripwire-{what}.csv"'})

    @app.get("/api/logs")
    def logs(who: str = Depends(admin)):
        return list(RECENT)

    @app.get("/healthz")
    def live():
        return {"ok": True}

    @app.get("/readyz")
    def ready():
        """Up to serve: the database answers. Says nothing else, because anyone can ask."""
        try:
            svc.s.schema_version()
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False}, status_code=503)
        return {"ok": True}

    @app.get("/api/health")
    def health(who: str = Depends(admin)):
        return {"ok": True, "schema_version": svc.s.schema_version(), "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "integrations": svc.integrations()}

    return app


def _service():
    """TRIPWIRE_DEMO=1 starts with the sample company's week, moved so it ends yesterday."""
    from datetime import date

    from . import world
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    demo = os.environ.get("TRIPWIRE_DEMO") == "1"
    days = (date.today() - world.NOW.date()).days - 1
    natives = [world.shift(n, days) for n in world.generate()[0]] if demo else []
    svc = Service(Store(os.environ.get("TRIPWIRE_DB", "var/tripwire.db")), natives=natives, demo=demo)
    boot = os.environ.get("TRIPWIRE_BOOTSTRAP_KEY")
    if boot and not svc.keys.resolve(boot):
        svc.keys.issue("ines", "bootstrap", actor="system", token=boot)
    if demo and not svc.s.counts("runs"):
        for n in natives:
            svc._ingest(platform_of(n), n, "webhook")
        for c in world.CHANGES:
            svc._store_change({**{k: v for k, v in c.items() if k != "cause"}, "at": world.moved(c["at"], days)})
        for c in svc.s.list("connections", limit=1000):
            if c["expires"]:
                svc.s.put("connections", c["app"], {**{k: v for k, v in c.items() if not k.startswith("_")}, "expires": world.moved(c["expires"], days)}, status="ok")
    return make_app(svc)


def platform_of(n):
    from .service import platform_of as p
    return p(n)


app = _service() if FastAPI and os.environ.get("TRIPWIRE_SERVICE") == "1" else None
