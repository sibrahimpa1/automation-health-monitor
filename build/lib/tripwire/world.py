"""A synthetic company's automations and one week of their run history, in the shapes the platforms use.

Fourteen Zapier Zaps, Make scenarios and n8n workflows run for a made-up agency. Fourteen things go wrong during the
week, each with a known cause, so detection, explanation and replay can all be scored. Runs are emitted
in a Zapier-style, Make-style or n8n payload and go through the same normaliser real webhooks would.
"""
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta

START = datetime(2026, 11, 17, 0, 0)
NOW = datetime(2026, 11, 23, 21, 0)
FMT = "%Y-%m-%dT%H:%M:%S"
PEOPLE = {"ines": ("Ines Moreau", "Ops lead"), "theo": ("Theo Marsh", "Automation specialist"), "priya": ("Priya Raman", "Finance manager"), "sam": ("Sam Whitfield", "Sales ops")}


def S(app, action, effect="write", required=None):
    """effect: read (safe), write (idempotent with a key), send (can't be taken back: email, SMS, charge)."""
    return {"app": app, "action": action, "effect": effect, "required": required or []}


AUTOMATIONS = [
    dict(id="A-01", name="Website lead to HubSpot", platform="zapier", owner="sam", object="lead", per_day=26, value=42000,
         steps=[S("Webflow", "New form submission", "read"), S("Formatter", "Clean phone number", "read"), S("HubSpot", "Create or update contact", "write", ["email"]), S("Slack", "Post to #new-leads", "send")]),
    dict(id="A-02", name="Stripe payment to QuickBooks invoice", platform="make", owner="priya", object="invoice", per_day=14, value=86000,
         steps=[S("Stripe", "Watch payments", "read"), S("QuickBooks", "Find or create customer", "write"), S("QuickBooks", "Create invoice", "write", ["CustomerRef"]), S("QuickBooks", "Record payment", "write")]),
    dict(id="A-03", name="Typeform intake to Sheets and Slack", platform="zapier", owner="ines", object="intake form", per_day=11, value=0,
         steps=[S("Typeform", "New entry", "read"), S("Google Sheets", "Add row", "write", ["email"]), S("Slack", "Post to #intake", "send")]),
    dict(id="A-04", name="WooCommerce order to ShipStation", platform="make", owner="ines", object="order", per_day=34, value=7400,
         steps=[S("WooCommerce", "Watch orders", "read"), S("ShipStation", "Create order", "write"), S("WooCommerce", "Add tracking note", "write")]),
    dict(id="A-05", name="Calendly booking to HubSpot deal", platform="zapier", owner="sam", object="booking", per_day=18, value=120000,
         steps=[S("Calendly", "Invitee created", "read"), S("HubSpot", "Find contact", "read"), S("HubSpot", "Create deal", "write")]),
    dict(id="A-06", name="Emailed bills to Drive and Xero", platform="make", owner="priya", object="bill", per_day=9, value=64000,
         steps=[S("Gmail", "Watch label: bills", "read"), S("Google Drive", "Upload to Bills folder", "write"), S("Xero", "Create draft bill", "write")]),
    dict(id="A-07", name="Unsubscribes to Mailchimp", platform="zapier", owner="ines", object="contact", per_day=12, value=0,
         steps=[S("HubSpot", "Contact unsubscribed", "read"), S("Mailchimp", "Unsubscribe member", "write", ["email"])]),
    dict(id="A-08", name="Intercom escalation to Jira", platform="n8n", owner="theo", object="ticket", per_day=8, value=0,
         steps=[S("Intercom", "Conversation tagged", "read"), S("Jira", "Create issue", "write"), S("Intercom", "Add internal note", "write")]),
    dict(id="A-09", name="Failed payment dunning", platform="make", owner="priya", object="failed payment", per_day=7, value=31000,
         steps=[S("Stripe", "Watch failed charges", "read"), S("Postmark", "Send payment reminder", "send"), S("HubSpot", "Update account status", "write")]),
    dict(id="A-10", name="Airtable to Webflow CMS", platform="make", owner="theo", object="page", per_day=6, value=0,
         steps=[S("Airtable", "Watch records", "read"), S("Webflow", "Upsert CMS item", "write")]),
    dict(id="A-11", name="Partner referrals to Salesforce", platform="zapier", owner="sam", object="referral", per_day=10, value=95000,
         steps=[S("Google Forms", "New response", "read"), S("Salesforce", "Create lead", "write")]),
    dict(id="A-12", name="Nightly revenue report to Slack", platform="make", owner="priya", object="report", per_day=1, value=0, schedule="06:00",
         steps=[S("Google Sheets", "Read revenue tab", "read"), S("Formatter", "Build summary", "read"), S("Slack", "Post to #finance", "send")]),
    dict(id="A-13", name="Signed contract to Asana onboarding", platform="zapier", owner="ines", object="contract", per_day=4, value=480000,
         steps=[S("DocuSign", "Envelope completed", "read"), S("Asana", "Create project from template", "write"), S("Slack", "Post to #onboarding", "send")]),
    dict(id="A-14", name="Zendesk CSAT to Notion", platform="n8n", owner="theo", object="survey", per_day=15, value=0,
         steps=[S("Zendesk", "Satisfaction rated", "read"), S("Filter", "Only bad or good ratings", "read"), S("Notion", "Add database row", "write")]),
]
BY_ID = {a["id"]: a for a in AUTOMATIONS}

# What really happened this week. `cause` is the ground truth the classifier is scored against.
SCENARIOS = [
    dict(id="T-01", automation="A-01", cause="auth_expired", start="2026-11-19T14:05", end="2026-11-20T09:40", step=2, n=24, http=401, message="The access token is expired or invalid. EXPIRED_AUTHENTICATION", connection="HubSpot"),
    dict(id="T-02", automation="A-02", cause="schema_changed", start="2026-11-20T11:00", end=None, step=2, n=33, http=400, message="Required param missing: CustomerRef.value", field="CustomerRef"),
    dict(id="T-03", automation="A-05", cause="rate_limit", start="2026-11-18T10:02", end="2026-11-18T10:26", step=2, n=9, http=429, message="You have reached your secondly limit. Retry after 10 seconds."),
    dict(id="T-04", automation="A-03", cause="silent_blank", start="2026-11-18T16:30", end=None, step=1, n=56, field="email", note="The Typeform question was renamed, so the mapped email is empty."),
    dict(id="T-05", automation="A-12", cause="missed_schedule", start="2026-11-21T00:00", end=None),
    dict(id="T-06", automation="A-04", cause="upstream_error", start="2026-11-21T13:12", end="2026-11-21T13:58", step=1, n=17, http=503, message="Service Unavailable"),
    dict(id="T-07", automation="A-06", cause="not_found", start="2026-11-19T08:10", end="2026-11-20T17:00", step=1, n=11, http=404, message="File not found: Bills/2026-11. The parent folder does not exist.", field="folderId"),
    dict(id="T-08", automation="A-08", cause="permission", start="2026-11-22T09:30", end=None, step=1, n=10, http=403, message="You do not have permission to create issues in this project (OPS).", connection="Jira"),
    dict(id="T-09", automation="A-09", cause="partial_send", start="2026-11-20T15:00", end="2026-11-22T10:00", step=2, n=13, http=502, message="Bad gateway from HubSpot while updating company."),
    dict(id="T-10", automation="A-07", cause="bad_data", start="2026-11-17T00:00", end=None, step=1, n=6, http=400, message="Invalid resource: {email} looks fake or invalid, please enter a real email address.", field="email"),
    dict(id="T-11", automation="A-10", cause="quota", start="2026-11-22T00:00", end=None, step=1, n=9, http=403, message="Operations limit reached for this organization. Scenario stopped."),
    dict(id="T-12", automation="A-13", cause="timeout", start="2026-11-21T10:00", end="2026-11-21T16:00", step=1, n=5, http=None, message="Request timed out after 30000 ms", landed=2),
    dict(id="T-13", automation="A-14", cause="silent_filter", start="2026-11-20T08:00", end=None, step=1, n=48, note="The rating value changed from good/bad to a number, so the filter stops every run."),
    dict(id="T-14", automation="A-11", cause="duplicate", start="2026-11-19T00:00", end="2026-11-23T00:00", step=1, n=7, http=409, message="DUPLICATES_DETECTED: Use one of these records?"),
]

# How the rejected addresses are broken. All but the last can be corrected by rule (see repair.py).
BAD_EMAILS = [lambda e: e.replace("@example.com", "@example"), lambda e: e.replace("@", "@@"), lambda e: " " + e.replace("@", " @"),
              lambda e: e.replace("example.com", "example,com"), lambda e: e.replace("example.com", "exmaple.com"), lambda e: e.split("@")[0]]

FIRST = ["Hannah", "Marco", "Aisha", "Daniel", "Sofia", "Kenji", "Olivia", "Mateo", "Grace", "Ibrahim", "Chloe", "Noah", "Lucas", "Emma", "Omar", "Zoe", "Ethan", "Leila", "Mia", "Diego", "Nora", "Felix", "Ruth", "Tariq"]
LAST = ["Brooks", "Silva", "Khan", "Novak", "Rossi", "Tanaka", "Reed", "Garcia", "Liu", "Haddad", "Martin", "Okafor", "Patel", "Meyer", "Walsh", "Costa", "Kim", "Nguyen", "Fischer", "Larsen"]


def _record(rng, a):
    first, last = rng.choice(FIRST), rng.choice(LAST)
    rec = {"name": f"{first} {last}", "email": f"{first}.{last}{rng.randrange(10, 99)}@example.com".lower()}
    if a["value"]:
        rec["amount_cents"] = int(a["value"] * rng.uniform(.55, 1.5))
    return rec


def _run(a, at, rng, seq, fail=None):
    """One run as neutral data; `fail` says how it went wrong."""
    trigger = "%s_%s" % (a["object"].split()[0][:3], hashlib.sha1((a["id"] + str(seq)).encode()).hexdigest()[:10])
    rec = _record(rng, a)
    steps, status = [], "success"
    t = 0
    fail_step = fail["step"] if fail and "step" in fail else None
    for i, st in enumerate(a["steps"]):
        ms = rng.randint(120, 1400)
        t += ms
        step = {"app": st["app"], "action": st["action"], "effect": st["effect"], "status": "ok", "ms": ms, "input": {k: v for k, v in rec.items() if k in ("email", "name", "amount_cents")}, "output": {"id": f"{st['app'][:2].lower()}_{rng.randrange(10**6, 10**7)}"}, "error": None}
        if fail:
            c = fail["cause"]
            if c == "silent_blank" and i >= fail_step:
                step["input"] = {**step["input"], fail["field"]: ""}
            elif c == "silent_filter" and i == fail_step:
                step.update(status="filtered", output={"passed": False, "condition": "rating is one of good, bad", "value": rng.choice([1, 2, 4, 5])})
                status = "filtered"
                steps.append(step)
                for rest in a["steps"][i + 1:]:
                    steps.append({"app": rest["app"], "action": rest["action"], "effect": rest["effect"], "status": "skipped", "ms": 0, "input": {}, "output": {}, "error": None})
                break
            elif fail_step == i and c not in ("silent_blank", "silent_filter"):
                sent = BAD_EMAILS[fail["variant"] % len(BAD_EMAILS)](rec["email"]) if c == "bad_data" else rec["email"]
                msg = fail["message"].replace("{email}", sent)
                step.update(status="error", output={}, error={"http": fail.get("http"), "message": msg})
                if fail.get("field") and c == "bad_data":
                    step["input"]["email"] = sent
                status = "error"
                steps.append(step)
                for rest in a["steps"][i + 1:]:
                    steps.append({"app": rest["app"], "action": rest["action"], "effect": rest["effect"], "status": "skipped", "ms": 0, "input": {}, "output": {}, "error": None})
                break
        steps.append(step)
    return {"id": f"R-{seq:05d}", "automation": a["id"], "at": at.strftime(FMT), "status": status, "trigger": trigger, "record": rec, "steps": steps, "truth": fail["id"] if fail else None}


def to_native(run: dict) -> dict:
    """Render a neutral run in the platform's own payload shape."""
    a = BY_ID[run["automation"]]
    if a["platform"] == "zapier":
        return {"id": run["id"], "zap_id": a["id"], "zap_title": a["name"], "status": {"success": "success", "error": "errored", "filtered": "filtered"}[run["status"]],
                "start_time": run["at"] + "Z", "trigger_id": run["trigger"],
                "steps": [{"step": i + 1, "app": s["app"], "action": s["action"], "status": {"ok": "success", "error": "errored", "skipped": "skipped", "filtered": "filtered"}[s["status"]],
                           "duration_ms": s["ms"], "input": s["input"], "output": s["output"], **({"error": {"http_status": s["error"]["http"], "message": s["error"]["message"]}} if s["error"] else {})} for i, s in enumerate(run["steps"])]}
    if a["platform"] == "n8n":
        nodes = [{"name": f"{s['app']} · {s['action']}", "app": s["app"], "type": "n8n-nodes-base." + s["app"].lower().replace(" ", ""), "parameters": {"operation": s["action"]}} for s in run["steps"]]
        rd = {}
        for n, s in zip(nodes, run["steps"]):
            if s["status"] == "skipped":
                continue
            rd[n["name"]] = [{"startTime": 0, "executionTime": s["ms"], "executionStatus": "error" if s["status"] == "error" else "success",
                              "inputOverride": {"main": [[{"json": s["input"]}]]}, "data": {"main": [[{"json": s["output"]}] if s["status"] == "ok" else []]},
                              **({"error": {"httpCode": str(s["error"]["http"]) if s["error"]["http"] else None, "message": s["error"]["message"]}} if s["error"] else {})}]
        return {"id": run["id"], "workflowId": a["id"], "workflowData": {"name": a["name"], "nodes": nodes}, "mode": "trigger", "status": "error" if run["status"] == "error" else "success",
                "startedAt": run["at"] + ".000Z", "customData": {"trigger": run["trigger"]}, "data": {"resultData": {"runData": rd, "lastNodeExecuted": next((n["name"] for n, s in reversed(list(zip(nodes, run["steps"]))) if s["status"] != "skipped"), None)}}}
    return {"imtId": run["id"], "scenarioId": a["id"], "scenarioName": a["name"], "status": {"success": 1, "filtered": 2, "error": 3}[run["status"]], "timestamp": run["at"] + "Z", "bundleId": run["trigger"],
            "modules": [{"id": i + 1, "app": s["app"], "module": s["action"], "status": {"ok": "ok", "error": "error", "skipped": "ignored", "filtered": "filtered"}[s["status"]],
                         "durationMs": s["ms"], "bundleIn": s["input"], "bundleOut": s["output"], **({"error": {"statusCode": s["error"]["http"], "message": s["error"]["message"]}} if s["error"] else {})} for i, s in enumerate(run["steps"])]}


def generate(seed: int = 11) -> tuple:
    """All runs for the week as native payloads, oldest first, plus {run id: true scenario}."""
    rng = random.Random(seed)
    runs, seq = [], 10000
    by_auto = {}
    for sc in SCENARIOS:
        by_auto.setdefault(sc["automation"], []).append(sc)
    days = (NOW - START).days + 1
    for a in AUTOMATIONS:
        scs = by_auto.get(a["id"], [])
        stamps = []
        for d in range(days):
            day = START + timedelta(days=d)
            if a.get("schedule"):
                h, m = map(int, a["schedule"].split(":"))
                stamps.append(day + timedelta(hours=h, minutes=m, seconds=rng.randrange(40)))
                continue
            for _ in range(max(1, int(a["per_day"] * (.55 if d in (4, 5) else 1) + rng.uniform(-2, 2)))):
                hour = min(23, max(0, int(rng.gauss(13, 4))))
                stamps.append(day + timedelta(hours=hour, minutes=rng.randrange(60), seconds=rng.randrange(60)))
        stamps = sorted(t for t in stamps if t < NOW)
        fails = []
        for sc in scs:
            st = datetime.strptime(sc["start"], "%Y-%m-%dT%H:%M")
            en = datetime.strptime(sc["end"], "%Y-%m-%dT%H:%M") if sc.get("end") else NOW
            if sc["cause"] == "missed_schedule":
                stamps = [t for t in stamps if t < st]
                continue
            if sc["cause"] == "bad_data":  # scattered through the week: individual bad records
                picks = rng.sample(range(len(stamps)), sc["n"])
                for k, p in enumerate(picks):
                    fails.append((stamps[p], {**sc, "variant": k}))
                stamps = [t for i, t in enumerate(stamps) if i not in picks]
                continue
            stamps = [t for t in stamps if not (st <= t < en)]
            span = (en - st).total_seconds()
            for k in range(sc["n"]):
                fails.append((st + timedelta(seconds=span * (k + rng.uniform(.1, .9)) / sc["n"]), sc))
        for t in stamps:
            seq += 1
            runs.append(_run(a, t, rng, seq))
        for t, sc in fails:
            seq += 1
            runs.append(_run(a, t, rng, seq, sc))
    runs.sort(key=lambda r: r["at"])
    return [to_native(r) for r in runs], {r["id"]: r["truth"] for r in runs if r["truth"]}


def shift(native: dict, days: int) -> dict:
    """The same run `days` later, so the sample week can end yesterday when the service runs for real."""
    k = "start_time" if "zap_id" in native else "timestamp" if "scenarioId" in native else "startedAt"
    at = datetime.strptime(native[k][:19], FMT) + timedelta(days=days)
    return {**native, k: at.strftime(FMT) + native[k][19:]}


# The accounts these automations log in with. `expires` is when the login stops working unless someone
# renews it (OAuth refresh tokens that lapse, keys with an end date); None means it doesn't lapse.
CONNECTIONS = {
    "Airtable": ("ops@brightwell.example", "personal token", "2027-03-01"), "Asana": ("ops@brightwell.example", "OAuth", None),
    "Calendly": ("sam@brightwell.example", "OAuth", "2026-11-27"), "DocuSign": ("legal@brightwell.example", "JWT consent", "2026-12-19"),
    "Gmail": ("bills@brightwell.example", "OAuth", None), "Google Drive": ("bills@brightwell.example", "OAuth", None),
    "Google Forms": ("ops@brightwell.example", "OAuth", None), "Google Sheets": ("ops@brightwell.example", "OAuth", None),
    "HubSpot": ("ops@brightwell.example", "OAuth", None), "Intercom": ("support@brightwell.example", "access token", None),
    "Jira": ("automation@brightwell.example", "API token", "2027-01-15"), "Mailchimp": ("marketing@brightwell.example", "API key", None),
    "Notion": ("ops@brightwell.example", "integration token", None), "Postmark": ("billing@brightwell.example", "server token", None),
    "QuickBooks": ("finance@brightwell.example", "OAuth, 100-day refresh token", "2026-11-29"), "Salesforce": ("sam@brightwell.example", "OAuth", None),
    "ShipStation": ("orders@brightwell.example", "API key", None), "Slack": ("tripwire app", "bot token", None),
    "Stripe": ("finance@brightwell.example", "restricted key", "2026-12-08"), "Typeform": ("ops@brightwell.example", "personal token", None),
    "Webflow": ("web@brightwell.example", "site token", None), "WooCommerce": ("orders@brightwell.example", "REST key", None),
    "Xero": ("finance@brightwell.example", "OAuth, 60-day refresh token", "2026-12-02"), "Zendesk": ("support@brightwell.example", "API token", None),
}


# A workflow nobody told Tripwire about: it is discovered from its first run.
REFUNDS = {"id": "R-30101", "workflowId": "wf-refunds", "workflowData": {"name": "Refund requests to Stripe", "nodes": [
    {"name": "Typeform · New entry", "app": "Typeform", "type": "n8n-nodes-base.typeform", "parameters": {"operation": "New entry"}},
    {"name": "Stripe · Find charge", "app": "Stripe", "type": "n8n-nodes-base.stripe", "parameters": {"operation": "Find charge"}},
    {"name": "Stripe · Create refund", "app": "Stripe", "type": "n8n-nodes-base.stripe", "parameters": {"operation": "Create refund"}},
    {"name": "Google Sheets · Add row", "app": "Google Sheets", "type": "n8n-nodes-base.googlesheets", "parameters": {"operation": "Add row"}}]},
    "mode": "trigger", "status": "success", "startedAt": "2026-11-24T07:52:10.000Z", "customData": {"trigger": "ref_5c1f0a9e2b"},
    "data": {"resultData": {"runData": {n: [{"startTime": 0, "executionTime": 300 + i * 40, "executionStatus": "success", "inputOverride": {"main": [[{"json": {"email": "nora.kim41@example.com", "amount_cents": 12900}}]]},
                                             "data": {"main": [[{"json": {"id": f"x_{i}"}}]]}}] for i, n in enumerate(["Typeform · New entry", "Stripe · Find charge", "Stripe · Create refund", "Google Sheets · Add row"])},
                            "lastNodeExecuted": "Google Sheets · Add row"}}}
