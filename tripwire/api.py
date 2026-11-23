"""The service: signed webhooks in, incidents and replay actions out.

    pip install -e ".[live]"
    ZAPIER_WEBHOOK_SECRET=... MAKE_WEBHOOK_SECRET=... TRIPWIRE_LIVE=1 uvicorn tripwire.api:app --port 8000

Point a Zapier "Webhooks by Zapier" step or a Make error handler at /webhooks/zapier or /webhooks/make,
signing the raw body with HMAC-SHA256 in X-Tripwire-Signature. X-User stands in for your SSO.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

from .desk import Denied, Desk
from .detect import annotate
from .explain import ClaudeExplainer, explain
from .incidents import build
from .normalize import BadPayload, normalize
from .store import Store

try:
    from fastapi import Body, FastAPI, Header, HTTPException, Request
except ImportError:  # pragma: no cover
    FastAPI = None


def verify(secret: str, body: bytes, signature: str) -> bool:
    return bool(signature) and hmac.compare_digest(hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), signature)


def make_app(store=None, secrets=None, explainer=None):
    app = FastAPI(title="Tripwire")
    store = store or Store(os.environ.get("TRIPWIRE_DB", ":memory:"))
    secrets = secrets or {"zapier": os.environ.get("ZAPIER_WEBHOOK_SECRET", ""), "make": os.environ.get("MAKE_WEBHOOK_SECRET", "")}
    cache = {"count": -1, "desk": None}

    def desk():
        if cache["count"] != store.count():
            old = cache["desk"]
            runs = store.all()
            d = Desk(build(runs), runs)
            if old:  # keep work in progress on incidents that still exist
                for iid, st in old.state.items():
                    if iid in d.state and old.incidents[iid]["automation"] == d.incidents[iid]["automation"] and old.incidents[iid]["cause"] == d.incidents[iid]["cause"]:
                        d.state[iid] = st
                        if iid in old.plans:
                            d.plans[iid] = old.plans[iid]
                d.apps = old.apps
            cache.update(count=store.count(), desk=d)
        return cache["desk"]

    @app.post("/webhooks/{platform}")
    async def hook(platform: str, request: Request, x_tripwire_signature: str = Header("")):
        if platform not in secrets:
            raise HTTPException(404, "Unknown platform.")
        body = await request.body()
        if not secrets[platform] or not verify(secrets[platform], body, x_tripwire_signature):
            raise HTTPException(401, "Bad signature.")
        try:
            run = annotate(normalize(json.loads(body)))
        except (BadPayload, json.JSONDecodeError) as e:
            raise HTTPException(422, str(e))
        return {"stored": store.add(run), "id": run["id"]}

    @app.get("/incidents")
    def incidents():
        d = desk()
        return [{**{k: i[k] for k in ("id", "title", "severity", "cause", "automation", "ongoing", "first", "last")}, "runs": len(i["runs"]), "status": d.state[i["id"]]["status"]} for i in d.incidents.values()]

    @app.get("/incidents/{iid}")
    def incident(iid: str):
        d = desk()
        if iid not in d.incidents:
            raise HTTPException(404, "No such incident.")
        return {**d.incidents[iid], "state": d.state[iid], "explanation": explain(d.incidents[iid], explainer) if explainer else None, "plan": d.plans.get(iid), "result": d.results.get(iid)}

    def act(fn, iid, *a):
        try:
            fn(iid, *a)
        except Denied as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "No such incident.")
        return {"state": cache["desk"].state[iid], "plan": cache["desk"].plans.get(iid), "result": cache["desk"].results.get(iid)}

    @app.post("/incidents/{iid}/ack")
    def ack(iid: str, x_user: str = Header(...)):
        return act(desk().ack, iid, x_user)

    @app.post("/incidents/{iid}/verify")
    def verify_fix(iid: str, note: str = Body(..., embed=True), x_user: str = Header(...)):
        return act(desk().verify_fix, iid, x_user, note)

    @app.post("/incidents/{iid}/plan")
    def propose(iid: str, notify: bool = Body(False, embed=True), x_user: str = Header(...)):
        return act(desk().propose, iid, x_user, notify)

    @app.post("/incidents/{iid}/approve")
    def approve(iid: str, x_user: str = Header(...)):
        return act(desk().approve, iid, x_user)

    @app.post("/incidents/{iid}/run")
    def run(iid: str, x_user: str = Header(...)):
        return act(desk().run, iid, x_user)

    @app.post("/incidents/{iid}/close")
    def close(iid: str, reason: str = Body(..., embed=True), x_user: str = Header(...)):
        return act(desk().close, iid, x_user, reason)

    return app


app = make_app(explainer=ClaudeExplainer()) if FastAPI and os.environ.get("TRIPWIRE_LIVE") == "1" else None
