"""The service API (FastAPI): signed webhooks in, incidents, replays and admin out.

    pip install -e ".[live]"
    TRIPWIRE_SERVICE=1 TRIPWIRE_DB=var/tripwire.db uvicorn tripwire.api:app --port 8000

Point a Zapier "Webhooks by Zapier" step, a Make error handler or an n8n Error Trigger workflow at
/webhooks/zapier, /webhooks/make or /webhooks/n8n, signing the raw body with HMAC-SHA256 in
X-Tripwire-Signature. Each delivery becomes a background job; run the worker (POST /api/worker/run,
or on a timer) to process jobs. X-User stands in for your SSO.

    POST /webhooks/{zapier|make|n8n}            signed run payloads (a retried delivery is stored once)
    POST /api/poll/{make|n8n}                   backfill runs whose webhook never arrived
    POST /api/detect                            queue alerts and escalations for new incidents
    GET  /incidents, /incidents/{id}            incidents with their state, explanation, plan and result
    POST /incidents/{id}/ack|verify|plan|approve|run|close
    GET  /api/alerts, /api/escalations, /api/errors, /api/audit, /api/logs, /api/health
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}
"""
from __future__ import annotations

import os

try:
    from fastapi import Body, FastAPI, Header, HTTPException, Request
except ImportError:  # pragma: no cover
    FastAPI = None

from .desk import Denied
from .explain import explain
from .platform.auth import Forbidden
from .service import Service


def make_app(svc=None):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Tripwire", version="2.0")

    def guard(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, Denied) as e:
            raise HTTPException(403, str(e))
        except PermissionError as e:
            raise HTTPException(401, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.post("/webhooks/{platform}", status_code=202)
    async def hook(platform: str, request: Request):
        return guard(svc.webhook, platform, dict(request.headers), await request.body())

    @app.post("/api/worker/run")
    def worker():
        return {"ran": len(svc.jobs.run_due(limit=5000))}

    @app.post("/api/poll/{platform}")
    def poll(platform: str):
        return guard(svc.poll, platform)

    @app.post("/api/detect")
    def detect():
        return {"queued": svc.detect()}

    def state(iid):
        d = svc.desk()
        return {"state": d.state[iid], "plan": d.plans.get(iid), "result": d.results.get(iid)}

    @app.get("/incidents")
    def incidents(x_user: str = Header(...)):
        read(x_user)
        d = svc.desk()
        return [{**{k: i[k] for k in ("id", "title", "severity", "cause", "automation", "ongoing", "first", "last")}, "runs": len(i["runs"]), "status": d.state[i["id"]]["status"]} for i in d.incidents.values()]

    @app.get("/incidents/{iid}")
    def incident(iid: str, x_user: str = Header(...)):
        read(x_user)
        d = svc.desk()
        if iid not in d.incidents:
            raise HTTPException(404, "No such incident.")
        return {**d.incidents[iid], **state(iid), "explanation": explain(d.incidents[iid])}

    @app.post("/incidents/{iid}/ack")
    def ack(iid: str, x_user: str = Header(...)):
        guard(svc.ack, x_user, iid)
        return state(iid)

    @app.post("/incidents/{iid}/verify")
    def verify_fix(iid: str, note: str = Body(..., embed=True), x_user: str = Header(...)):
        guard(svc.verify_fix, x_user, iid, note)
        return state(iid)

    @app.post("/incidents/{iid}/plan")
    def propose(iid: str, notify: bool = Body(False, embed=True), x_user: str = Header(...)):
        guard(svc.propose, x_user, iid, notify)
        return state(iid)

    @app.post("/incidents/{iid}/approve")
    def approve(iid: str, x_user: str = Header(...)):
        guard(svc.approve, x_user, iid)
        return state(iid)

    @app.post("/incidents/{iid}/run", status_code=202)
    def run(iid: str, x_user: str = Header(...)):
        return guard(svc.run_replay, x_user, iid)

    @app.post("/incidents/{iid}/close")
    def close(iid: str, reason: str = Body(..., embed=True), x_user: str = Header(...)):
        guard(svc.close, x_user, iid, reason)
        return state(iid)

    @app.get("/api/alerts")
    def alerts(x_user: str = Header(...)):
        read(x_user)
        return {"alerts": svc.s.list("alerts"), "escalations": svc.s.list("escalations")}

    @app.get("/api/errors")
    def errors(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Header(...)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Not found.")
        guard(svc.error_action, x_user, job_id, what)
        return {"ok": True}

    @app.put("/api/settings/{key}")
    def setting(key: str, body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.update_setting, x_user, key, body.get("value"))
        return {"ok": True}

    @app.get("/api/audit")
    def audit(x_user: str = Header(...)):
        read(x_user)
        return {"entries": svc.audit.entries(), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(x_user: str = Header(...)):
        read(x_user)
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "integrations": svc.integrations()}

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    return make_app(Service(Store(os.environ.get("TRIPWIRE_DB", "var/tripwire.db"))))


app = _service() if FastAPI and os.environ.get("TRIPWIRE_SERVICE") == "1" else None
