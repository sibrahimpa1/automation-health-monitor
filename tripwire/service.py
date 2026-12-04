"""The service around the monitor: runs arrive from Zapier, Make and n8n, incidents raise alerts, and
replays run, all as background jobs with roles and a hash-chained audit log.

- A webhook is checked (HMAC-SHA256 of the raw body in X-Tripwire-Signature) before it is read, then
  becomes an ingest job keyed by platform and run id, so a delivery retried by the platform is
  stored once. A payload that isn't a run goes to the error queue, not into the history.
- Webhooks get lost. Make and n8n keep an execution history with an API, so a poll job compares it
  with what arrived and backfills the gap. Zapier has no run-history API, so it relies on webhooks.
- Each incident gets one alert job, routed by severity and held in quiet hours, retried if Slack is
  down. A P1 also gets an escalation job: if nobody has acknowledged it when it comes due, the ops
  lead is paged.
- People act through the same incident desk as the console: acknowledge, verify the fix, propose a
  replay, approve (not your own plan), run it as a job. Every action and refusal is audited.
"""
from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timedelta

from . import world
from .alerts import DEFAULT_RULES, in_quiet, slack_payload
from .desk import Denied, Desk
from .detect import annotate
from .explain import explain
from .incidents import build
from .normalize import BadPayload, normalize
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store

log = logging.getLogger("tripwire")

USERS = {"ines": {"name": "Ines Moreau", "role": "Lead"}, "theo": {"name": "Theo Marsh", "role": "Specialist"},
         "priya": {"name": "Priya Raman", "role": "Owner"}, "sam": {"name": "Sam Whitfield", "role": "Owner"},
         "kai": {"name": "Kai Brennan", "role": "Viewer"}}
PERMISSIONS = {
    "incident.ack": ["Lead", "Specialist", "Owner"], "fix.verify": ["Lead", "Specialist"], "replay.propose": ["Lead", "Specialist"],
    "replay.approve": ["Lead", "Owner"], "replay.run": ["Lead", "Specialist"], "incident.close": ["Lead", "Specialist"],
    "errors.manage": ["Lead"], "settings.edit": ["Lead"], "read": ["Lead", "Specialist", "Owner", "Viewer"],
}
DEFAULT_SETTINGS = {"quiet_start": 20, "quiet_end": 7, "escalate_minutes": 30, "poll_minutes": 60, "max_attempts": 4,
                    "zapier_secret": "demo-zapier-secret", "make_secret": "demo-make-secret", "n8n_secret": "demo-n8n-secret"}
SECRETS = ("zapier_secret", "make_secret", "n8n_secret")
PLATFORMS = ("zapier", "make", "n8n")
POLLABLE = {"make": "GET /api/v2/scenarios/{id}/logs", "n8n": "GET /api/v1/executions?includeData=true"}
ENV = {"Zapier": ["ZAPIER_WEBHOOK_SECRET"], "Make": ["MAKE_API_TOKEN", "MAKE_WEBHOOK_SECRET"], "n8n": ["N8N_API_URL", "N8N_API_KEY", "N8N_WEBHOOK_SECRET"],
       "Slack": ["SLACK_WEBHOOK_URL"], "PagerDuty": ["PAGERDUTY_ROUTING_KEY"], "Claude": ["ANTHROPIC_API_KEY"]}


def sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def platform_of(p: dict) -> str:
    return "zapier" if "zap_id" in p else "make" if "scenarioId" in p else "n8n" if "workflowId" in p else "?"


def run_id(platform: str, p: dict):
    return p.get({"zapier": "id", "make": "imtId", "n8n": "id"}[platform])


class Service:
    def __init__(self, store=None, natives=None):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.adapters = {"Zapier": Mock("Zapier"), "Make": Mock("Make"), "n8n": Mock("n8n"), "Slack": Mock("Slack"),
                         "PagerDuty": Mock("PagerDuty"), "Claude": Mock("Claude (recorded explanations)")}
        self.history = natives if natives is not None else world.generate()[0]   # what each platform's API would list
        self._desk, self._count = None, -1
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        for k in SECRETS:   # a secret in the environment always wins over the demo default
            env = os.environ.get(k.split("_")[0].upper() + "_WEBHOOK_SECRET")
            if env:
                self.s.set_setting(k, env)
        self.jobs.handler("run.ingest")(lambda p, j: self._ingest(p["platform"], p["payload"], "webhook"))
        self.jobs.handler("platform.poll")(lambda p, j: self._poll(p["platform"]))
        self.jobs.handler("alert.send")(lambda p, j: self._alert(p))
        self.jobs.handler("alert.escalate")(lambda p, j: self._escalate(p))
        self.jobs.handler("replay.run")(lambda p, j: self._replay(p["incident"], p["user"]))

    # ---------------------------------------------------------------- helpers
    def now(self):
        return datetime.utcfromtimestamp(self.s.clock())

    def _need(self, who, perm, target):
        try:
            self.roles.require(who, perm)
        except Forbidden as e:
            self._deny(who, perm, target, str(e))
            raise

    def _deny(self, who, perm, target, why):
        self.audit.record(who, "denied", target, {"action": perm, "why": why}, role=USERS.get(who, {}).get("role"))
        log.warning("denied", extra={"ctx": {"who": who, "action": perm, "target": target}})

    def _do(self, who, action, target, detail=None):
        self.audit.record(who, action, target, detail, role=USERS.get(who, {}).get("role", "system"))
        log.info(action, extra={"ctx": {"who": who, "target": target}})

    # ---------------------------------------------------------------- runs in
    def webhook(self, platform, headers, body: bytes):
        if platform not in PLATFORMS:
            raise KeyError(platform)
        h = {k.lower(): v for k, v in headers.items()}
        if not hmac.compare_digest(sign(self.s.setting(f"{platform}_secret"), body), h.get("x-tripwire-signature", "")):
            self.audit.record("system", "webhook.refused", f"webhook:{platform}", {"why": "bad signature"}, role="system")
            log.warning("webhook refused", extra={"ctx": {"platform": platform}})
            raise PermissionError("Bad signature.")
        try:
            p = json.loads(body)
        except json.JSONDecodeError:
            p = {"raw": body.decode("utf-8", "replace")}
        rid = run_id(platform, p) if isinstance(p, dict) else None
        key = f"{platform}:{rid}" if rid else f"{platform}:body:{hashlib.sha1(body).hexdigest()[:12]}"
        r = self.jobs.enqueue("run.ingest", {"platform": platform, "payload": p}, key=key, max_attempts=self.s.setting("max_attempts"))
        if r["duplicate"]:
            self.s.put("webhooks", key + ":again", {"platform": platform, "run": rid}, status="duplicate")
        else:
            self.s.put("webhooks", key, {"platform": platform, "run": rid}, status="received")
        return r

    def _ingest(self, platform, payload, via):
        try:
            run = annotate(normalize(payload))
        except BadPayload as e:
            raise Permanent(str(e))
        if run["platform"] != platform:
            raise Permanent(f"A {run['platform']} run arrived on the {platform} endpoint.")
        if self.s.get("runs", run["id"]):
            return {"stored": False, "id": run["id"]}
        self.s.put("runs", run["id"], dict(run, via=via), status=via)
        return {"stored": True, "id": run["id"]}

    def poll(self, platform):
        if platform not in POLLABLE:
            raise ValueError("Zapier has no run-history API: Zapier runs arrive by webhook only.")
        slot = int(self.s.clock() // (60 * self.s.setting("poll_minutes")))
        return self.jobs.enqueue("platform.poll", {"platform": platform}, key=f"poll:{platform}:{slot}", max_attempts=self.s.setting("max_attempts"))

    def _poll(self, platform):
        listed = [n for n in self.history if platform_of(n) == platform]
        self.adapters["Make" if platform == "make" else "n8n"].call("list_executions", endpoint=POLLABLE[platform], returned=len(listed))
        filled = [x["id"] for x in (self._ingest(platform, n, "poll") for n in listed) if x["stored"]]
        self.s.put("polls", f"{platform}:{int(self.s.clock())}", {"platform": platform, "listed": len(listed), "backfilled": filled, "endpoint": POLLABLE[platform]}, status="done")
        if filled:
            log.warning("webhook gap backfilled", extra={"ctx": {"platform": platform, "runs": len(filled)}})
        return {"listed": len(listed), "backfilled": len(filled)}

    def runs(self):
        return [{k: v for k, v in r.items() if not k.startswith("_")} for r in self.s.list("runs", limit=100000)]

    # ---------------------------------------------------------------- incidents and alerts
    def desk(self):
        n = self.s.x("SELECT COUNT(*) FROM records WHERE collection='runs'").fetchone()[0]
        if n != self._count:
            runs = sorted(self.runs(), key=lambda r: (r["at"], r["id"]))
            old, d = self._desk, Desk(build(runs), runs)
            if old:
                for iid, st in old.state.items():
                    if iid in d.state and old.incidents[iid]["automation"] == d.incidents[iid]["automation"] and old.incidents[iid]["cause"] == d.incidents[iid]["cause"]:
                        d.state[iid] = st
                        d.plans.update({iid: old.plans[iid]} if iid in old.plans else {})
                        d.results.update({iid: old.results[iid]} if iid in old.results else {})
                d.apps = old.apps
            self._desk, self._count = d, n
        return self._desk

    def detect(self):
        """Queue one alert per incident (held in quiet hours unless P1) and an escalation per P1."""
        d, now, out = self.desk(), self.now(), []
        quiet = (self.s.setting("quiet_start"), self.s.setting("quiet_end"))
        for iid, inc in d.incidents.items():
            rule = DEFAULT_RULES[inc["severity"]]
            sig = f"{inc['automation']}:{inc['cause']}"
            if rule["channel"] == "digest" or (in_quiet(now.hour, quiet) and not rule["ignore_quiet"]):
                at = now.replace(hour=quiet[1], minute=0, second=0) + (timedelta(days=1) if now.hour >= quiet[1] else timedelta())
            else:
                at = now
            delay = (at - now).total_seconds()
            r = self.jobs.enqueue("alert.send", {"incident": iid, "sig": sig, "channel": rule["channel"], "due": at.strftime("%Y-%m-%dT%H:%M")},
                                  key=f"alert:{sig}", max_attempts=self.s.setting("max_attempts"), delay=delay)
            if not r["duplicate"]:
                out.append(iid)
                if inc["severity"] == "P1":
                    self.jobs.enqueue("alert.escalate", {"incident": iid, "sig": sig}, key=f"escalate:{sig}", delay=60 * self.s.setting("escalate_minutes"))
        return out

    def _alert(self, p):
        inc = self.desk().incidents[p["incident"]]
        payload = slack_payload(inc, explain(inc))
        if p["channel"] == "digest":
            self.adapters["Slack"].call("digest", text=payload["text"])
        else:
            self.adapters["Slack"].call("post", channel=p["channel"], text=payload["text"])
        a = world.BY_ID[inc["automation"]]
        self.s.put("alerts", p["incident"], {"incident": p["incident"], "severity": inc["severity"], "title": inc["title"], "channel": p["channel"],
                                             "mention": world.PEOPLE[a["owner"]][0] if DEFAULT_RULES[inc["severity"]]["mention_owner"] else None,
                                             "due": p["due"], "sent": self.now().strftime("%Y-%m-%dT%H:%M")}, status="sent")
        return {"sent": p["channel"]}

    def _escalate(self, p):
        st = self.desk().state[p["incident"]]
        if st["status"] != "open":
            who = next((x["who"] for x in st["log"] if x["what"] == "acknowledged"), None)
            self.s.put("escalations", p["incident"], {"incident": p["incident"], "outcome": f"not needed: acknowledged by {USERS[who]['name'] if who else 'someone'}"}, status="not needed")
            return {"paged": False}
        self.adapters["PagerDuty"].call("trigger", routing_key="ops", summary=self.desk().incidents[p["incident"]]["title"])
        self.s.put("escalations", p["incident"], {"incident": p["incident"], "outcome": f"nobody acknowledged it in {self.s.setting('escalate_minutes')} minutes: paged Ines Moreau (ops lead)",
                                                  "at": self.now().strftime("%Y-%m-%dT%H:%M")}, status="paged")
        self.audit.record("system", "escalated", f"incident:{p['incident']}", {"paged": "ines"}, role="system")
        return {"paged": True}

    # ---------------------------------------------------------------- the incident workflow
    def _desk_act(self, who, perm, iid, fn, *a):
        self._need(who, perm, f"incident:{iid}")
        try:
            r = fn(iid, who, *a)
        except Denied as e:
            self._deny(who, perm, f"incident:{iid}", str(e))
            raise
        self._do(who, perm, f"incident:{iid}")
        return r

    def ack(self, who, iid):
        return self._desk_act(who, "incident.ack", iid, self.desk().ack)

    def verify_fix(self, who, iid, note):
        return self._desk_act(who, "fix.verify", iid, self.desk().verify_fix, note)

    def propose(self, who, iid, notify=False):
        return self._desk_act(who, "replay.propose", iid, self.desk().propose, notify)

    def approve(self, who, iid):
        return self._desk_act(who, "replay.approve", iid, self.desk().approve)

    def close(self, who, iid, reason):
        return self._desk_act(who, "incident.close", iid, self.desk().close, reason)

    def run_replay(self, who, iid):
        self._need(who, "replay.run", f"incident:{iid}")
        d = self.desk()
        from .desk import gate
        why = gate(d.state[iid], d.incidents[iid], d.plans.get(iid), who)["run"]
        if why:
            self._deny(who, "replay.run", f"incident:{iid}", why)
            raise Denied(why)
        key = hashlib.sha1(json.dumps(d.plans[iid], sort_keys=True).encode()).hexdigest()[:10]
        self._do(who, "replay.queued", f"incident:{iid}", {"plan": key})
        return self.jobs.enqueue("replay.run", {"incident": iid, "user": who}, key=f"replay:{iid}:{key}", max_attempts=self.s.setting("max_attempts"))

    def _replay(self, iid, who):
        res = self.desk().run(iid, who)
        self.s.put("replays", iid, {"incident": iid, "by": who, **{k: res[k] for k in ("recovered", "already", "failed", "dead")}}, status=self.desk().state[iid]["status"])
        return {k: res[k] for k in ("recovered", "already", "failed", "dead")}

    # ---------------------------------------------------------------- admin
    def error_action(self, who, job_id, what):
        self._need(who, "errors.manage", f"job:{job_id}")
        (self.jobs.retry if what == "retry" else self.jobs.drop)(job_id, actor=who)

    def update_setting(self, who, key, value):
        self._need(who, "settings.edit", f"setting:{key}")
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        self.s.set_setting(key, value)
        self._do(who, "setting.changed", f"setting:{key}", {"value": "(set)" if key in SECRETS else value})

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        clean = lambda r: {k: v for k, v in r.items() if k != "_version"}  # noqa: E731
        d = self.desk()
        runs = self.runs()
        by = {}
        for r in runs:
            by.setdefault(r["platform"], {"webhook": 0, "poll": 0})[r["via"]] += 1
        return {"runs_by_platform": by, "webhooks": self.s.counts("webhooks"), "polls": [clean(p) for p in self.s.list("polls")],
                "alerts": [clean(a) for a in self.s.list("alerts")], "escalations": [clean(e) for e in self.s.list("escalations")],
                "replays": [clean(r) for r in self.s.list("replays")],
                "incidents": [{"id": i, "title": x["title"], "severity": x["severity"], "status": d.state[i]["status"]} for i, x in d.incidents.items()],
                "jobs": self.jobs.list(limit=120), "job_counts": self.jobs.counts(), "audit": self.audit.entries(limit=300), "audit_ok": self.audit.verify(),
                "integrations": self.integrations(), "roles": self.roles.matrix(), "users": USERS,
                "settings": {k: "(set)" if k in SECRETS else self.s.setting(k) for k in DEFAULT_SETTINGS}}


def demo_run(path=":memory:"):
    """Sunday evening, 21:00: Tripwire receives the week's runs. A Zapier delivery arrives twice and is
    stored once, a forged webhook is refused, a Make test bundle lands in the error queue, and an n8n
    webhook outage loses six executions that the poll backfills. Incidents raise alerts (Slack
    is down for the first one), P2s wait for the morning, and the two P1s nobody acknowledges page
    the ops lead. The HubSpot login incident is fixed, proposed, refused for self-approval, approved
    by its owner and replayed as a job; the dunning incident is replayed after the finance owner's
    approval. The Admin drops the dead job and tunes escalation."""
    from .platform import logs
    logs.setup()
    natives, _ = world.generate()
    clock = [float(calendar.timegm((2026, 11, 23, 21, 0, 0)))]
    svc = Service(Store(path, clock=lambda: clock[0]), natives=natives)
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731

    def hook(platform, payload, secret=None):
        body = json.dumps(payload).encode()
        return svc.webhook(platform, {"X-Tripwire-Signature": sign(secret or svc.s.setting(f"{platform}_secret"), body)}, body)

    def attempt(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, Denied, ValueError, PermissionError) as e:
            log.info("refused", extra={"ctx": {"action": getattr(fn, "__name__", "?"), "why": str(e)}})

    def drain(n=3):
        for _ in range(n):
            svc.jobs.run_due(limit=5000)
            tick(60)

    lost = [n for n in natives if n.get("workflowId") == "A-14" and "2026-11-22T09" <= n["startedAt"] < "2026-11-22T21"]
    for n in natives:
        p = "zapier" if "zap_id" in n else "make" if "scenarioId" in n else "n8n"
        if n not in lost:
            hook(p, n)
    hook("zapier", next(n for n in natives if "zap_id" in n))                  # Zapier retried a delivery
    attempt(hook, "make", natives[1], "wrong-secret")                         # forged
    hook("make", {"scenarioId": "A-02", "bundle": "test"})                    # a Make test bundle, not a run
    drain()
    attempt(svc.poll, "zapier")
    svc.poll("make")
    svc.poll("n8n")
    drain()
    svc.adapters["Slack"].fail_next(1, ConnectionError("Slack 503: service unavailable"))
    svc.detect()
    drain(2)
    d = svc.desk()
    p1 = [i for i, x in d.incidents.items() if x["severity"] == "P1"]
    late = {"INC-103", "INC-104"}
    attempt(svc.ack, "kai", p1[0])
    for iid in p1:
        if iid not in late:
            svc.ack("theo" if iid != "INC-107" else "sam", iid)
    tick(60 * 30)
    drain(2)
    svc.verify_fix("theo", "INC-107", "Reconnected the HubSpot account and ran the connection test.")
    svc.propose("theo", "INC-107")
    attempt(svc.approve, "theo", "INC-107")                                   # his own plan
    attempt(svc.approve, "priya", "INC-107")                                  # not her automation
    svc.approve("sam", "INC-107")
    svc.run_replay("theo", "INC-107")
    svc.ack("priya", "INC-111")
    svc.propose("ines", "INC-111")
    attempt(svc.run_replay, "theo", "INC-111")                                # sends emails: needs approval first
    attempt(svc.approve, "ines", "INC-111")                                   # her own plan
    svc.approve("priya", "INC-111")
    svc.run_replay("theo", "INC-111")
    drain(2)
    clock[0] = float(calendar.timegm((2026, 11, 24, 7, 0, 30)))
    drain(2)
    for j in svc.jobs.list("dead"):
        attempt(svc.error_action, "theo", j["id"], "drop")
        svc.error_action("ines", j["id"], "drop")
    attempt(svc.update_setting, "priya", "escalate_minutes", 20)
    svc.update_setting("ines", "escalate_minutes", 20)
    return svc
