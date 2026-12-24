"""The service around the monitor: runs arrive from Zapier, Make and n8n, incidents raise alerts, and
replays run, all as background jobs with roles and a hash-chained audit log.

- A webhook is checked (timestamped HMAC-SHA256 in X-Tripwire-Signature, five-minute window) before it
  is read, then becomes an ingest job keyed by platform and run id, so a delivery retried by the
  platform is stored once. A payload that isn't a run goes to the error queue, not into the history.
- Webhooks get lost. Make and n8n keep an execution history with an API, so a poll job compares it
  with what arrived and backfills the gap. Zapier has no run-history API, so it relies on webhooks.
- An incident keeps its id, state, plan and approvals across restarts. When a settled problem comes
  back, the incident reopens as a new episode with only the new runs in it.
- Each episode gets one alert job, routed by severity and held in quiet hours, retried if Slack is
  down. A P1 also gets an escalation job: if nobody has acknowledged it when it comes due, the ops
  lead is paged. A digest goes out every morning.
- Bad records are corrected on the repair bench and replayed once each. Connections are tested on a
  schedule and announced before their login lapses.
- People act through the same incident desk as the console. Every action and refusal is audited.
"""
from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import budgets as BG
from . import changes as CH
from . import connections as CN
from . import drill as DR
from . import registry as RG
from . import repair as RP
from . import report as RT
from . import world
from .alerts import DEFAULT_RULES, in_quiet, slack_payload, slack_text
from .desk import Denied, Desk, blank, gate
from .detect import annotate
from .explain import explain
from .incidents import SEV_ORDER, build, health, signature
from .normalize import BadPayload, normalize, when
from .platform import webhooks as WH
from .platform.adapters import LiveHook, LivePagerDuty, LiveSlack, Mock, pick
from .platform import egress
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.keys import ApiKeys
from .platform.ratelimit import RateLimiter
from .platform.store import Conflict, Store
from .replay import SandboxApps, execute

log = logging.getLogger("tripwire")

USERS = {"ines": {"name": "Ines Moreau", "role": "Lead"}, "theo": {"name": "Theo Marsh", "role": "Specialist"},
         "priya": {"name": "Priya Raman", "role": "Owner"}, "sam": {"name": "Sam Whitfield", "role": "Owner"},
         "kai": {"name": "Kai Brennan", "role": "Viewer"}}
PERMISSIONS = {
    "incident.ack": ["Lead", "Specialist", "Owner"], "fix.verify": ["Lead", "Specialist"], "replay.propose": ["Lead", "Specialist"],
    "replay.approve": ["Lead", "Owner"], "replay.run": ["Lead", "Specialist"], "incident.close": ["Lead", "Specialist"],
    "cause.confirm": ["Lead", "Specialist", "Owner"], "change.record": ["Lead", "Specialist", "Owner"], "budget.edit": ["Lead", "Owner"],
    "records.repair": ["Lead", "Specialist"], "connection.renew": ["Lead", "Specialist"], "automation.review": ["Lead", "Specialist"], "watch.edit": ["Lead", "Specialist", "Owner"],
    "monitor.run": ["Lead", "Specialist"], "errors.manage": ["Lead"], "settings.edit": ["Lead"], "keys.manage": ["Lead"],
    "export": ["Lead", "Specialist", "Owner"], "admin.read": ["Lead", "Specialist"], "read": ["Lead", "Specialist", "Owner", "Viewer"],
}
DEFAULT_SETTINGS = {"quiet_start": 20, "quiet_end": 7, "escalate_minutes": 30, "poll_minutes": 60, "check_minutes": 60, "warn_days": 7, "window_days": 30, "max_attempts": 4, "canary_wait_seconds": 0,
                    "rate_limit_per_minute": 120, "webhook_url": "https://hooks.brightwell.example/tripwire", "rules": DEFAULT_RULES,
                    "zapier_secret": "demo-zapier-secret", "make_secret": "demo-make-secret", "n8n_secret": "demo-n8n-secret", "changes_secret": "demo-changes-secret", "webhook_secret": "demo-outgoing-secret"}
RANGES = {"quiet_start": (0, 23), "quiet_end": (0, 23), "escalate_minutes": (5, 240), "poll_minutes": (5, 1440), "check_minutes": (5, 1440), "warn_days": (1, 60),
          "window_days": (7, 90), "max_attempts": (1, 10), "canary_wait_seconds": (0, 3600), "rate_limit_per_minute": (10, 6000)}
SECRETS = ("zapier_secret", "make_secret", "n8n_secret", "changes_secret", "webhook_secret")
DEMO_ONLY = SECRETS + ("webhook_url",)      # sample values that a real install must never start with
MAX_BODY = 1_000_000
PLATFORMS = ("zapier", "make", "n8n")
POLLABLE = {"make": "GET /api/v2/scenarios/{id}/logs", "n8n": "GET /api/v1/executions?includeData=true"}
EVENTS = {"incident.opened": "A new problem was found", "incident.reopened": "A settled problem came back", "incident.resolved": "Every affected run is recovered or settled",
          "replay.stopped": "A replay stopped at its first failure", "connection.failing": "A login no longer works", "connection.expiring": "A login lapses within the warning window", "records.repaired": "Corrected records were replayed"}
ENV = {"Zapier": ["ZAPIER_WEBHOOK_SECRET"], "Make": ["MAKE_API_TOKEN", "MAKE_WEBHOOK_SECRET"], "n8n": ["N8N_API_URL", "N8N_API_KEY", "N8N_WEBHOOK_SECRET"],
       "Slack": ["SLACK_WEBHOOK_URL"], "PagerDuty": ["PAGERDUTY_ROUTING_KEY"], "Claude": ["ANTHROPIC_API_KEY"], "Outgoing webhooks": ["TRIPWIRE_WEBHOOK_SECRET"]}


def check_setting(key, value):
    """The value to store. Raises ValueError with the allowed range or shape."""
    if key in RANGES:
        lo, hi = RANGES[key]
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise ValueError(f"{key} must be a whole number from {lo} to {hi}.")
    elif key == "webhook_url":
        if value:
            try:
                egress.check(value)
            except egress.Blocked as e:
                raise ValueError(f"webhook_url: {e} Leave it empty to turn outgoing webhooks off.")
    elif key == "rules":
        if not isinstance(value, dict) or set(value) != set(DEFAULT_RULES):
            raise ValueError("rules needs P1, P2 and P3.")
        for sev, r in value.items():
            if not isinstance(r, dict) or set(r) != {"channel", "mention_owner", "ignore_quiet"} or not isinstance(r["mention_owner"], bool) or not isinstance(r["ignore_quiet"], bool) \
                    or not (r["channel"] == "digest" or str(r["channel"]).startswith("#")):
                raise ValueError(f"{sev}: channel is \"digest\" or a #channel; mention_owner and ignore_quiet are true or false.")
        if value["P1"]["channel"] == "digest":
            raise ValueError("P1 can't wait for the digest.")
    elif key in SECRETS and (not isinstance(value, str) or len(value) < 16):
        raise ValueError("A webhook secret needs at least 16 characters.")
    return value


def sign(secret: str, body: bytes, ts: float) -> str:
    return WH.sign(secret, ts, body)


def platform_of(p: dict) -> str:
    return "zapier" if "zap_id" in p else "make" if "scenarioId" in p else "n8n" if "workflowId" in p else "?"


def run_id(platform: str, p: dict):
    return p.get({"zapier": "id", "make": "imtId", "n8n": "id"}[platform])


def _csv(header, rows):
    """CSV text. A cell a spreadsheet would run as a formula gets a leading apostrophe."""
    f = io.StringIO()
    w = csv.writer(f, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["'" + c if isinstance(c, str) and (c[:1] in ("\t", "\r", "\n") or c.lstrip()[:1] in ("=", "+", "-", "@")) else c for c in r])
    return f.getvalue()


class Service:
    """demo=True starts with the sample company's automations and run history; a real install starts
    empty and learns its automations from the runs that arrive."""

    def __init__(self, store=None, natives=None, demo=True, key_token=None):
        self.s, self.demo = store or Store(), demo
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.keys = ApiKeys(self.s, self.audit, token=key_token)
        self.limiter = RateLimiter(lambda: self.s.setting("rate_limit_per_minute"), self.s.clock)
        self.history = natives if natives is not None else world.generate()[0] if demo else []   # what each platform's API would list
        listing = {"list_executions": lambda platform, **_: [n for n in self.history if platform_of(n) == platform]}
        self.adapters = {"Zapier": Mock("Zapier"), "Make": Mock("Make", listing), "n8n": Mock("n8n", listing),
                         "Slack": pick("Slack", ENV["Slack"], Mock("Slack"), LiveSlack), "PagerDuty": pick("PagerDuty", ENV["PagerDuty"], Mock("PagerDuty"), LivePagerDuty),
                         "Claude": Mock("Claude (sample drafts)"), "Outgoing webhooks": pick("Outgoing webhooks", ENV["Outgoing webhooks"], Mock("Outgoing webhooks"), LiveHook)}
        self._desk, self._key = None, None
        self.refusals = RateLimiter(6, self.s.clock)
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None or not demo and k in DEMO_ONLY and self.s.setting(k) == v:
                self.s.set_setting(k, "" if not demo and k in DEMO_ONLY else v)
        for k in SECRETS:   # a secret in the environment always wins over the demo default
            env = os.environ.get("TRIPWIRE_WEBHOOK_SECRET" if k == "webhook_secret" else k.split("_")[0].upper() + "_WEBHOOK_SECRET")
            if env:
                self.s.set_setting(k, env)
        if demo and not self.s.counts("automations"):
            for a in world.AUTOMATIONS:
                self.s.put("automations", a["id"], {**a, "reviewed": True, "first_seen": None}, status="reviewed")
            for app, (account, auth, expires) in world.CONNECTIONS.items():
                self.s.put("connections", app, {"app": app, "account": account, "auth": auth, "expires": expires, "ok": True, "checked": None}, status="ok")
        self._load_autos()
        for kind, fn in {"run.ingest": lambda p, j: self._ingest(p["platform"], p["payload"], "webhook"), "platform.poll": lambda p, j: self._poll(p["platform"]),
                         "alert.send": lambda p, j: self._alert(p), "alert.escalate": lambda p, j: self._escalate(p), "digest.send": lambda p, j: self._digest(p["date"]),
                         "replay.run": lambda p, j: self._replay(p), "replay.stage": lambda p, j: self._replay(p),
                         "change.ingest": lambda p, j: self._store_change(p), "repair.run": lambda p, j: self._repair(p),
                         "connections.check": lambda p, j: self._check_connections(), "connection.warn": lambda p, j: self._warn(p),
                         "webhook.deliver": lambda p, j: self._deliver(p)}.items():
            self.jobs.handler(kind)(fn)

    # ---------------------------------------------------------------- helpers
    def now(self):
        return datetime.fromtimestamp(self.s.clock(), timezone.utc).replace(tzinfo=None)

    def stamp(self):
        return self.now().strftime("%Y-%m-%dT%H:%M")

    @contextmanager
    def _tx(self):
        """One change to incidents, saved whole. The API and the worker both change them, so the state is
        read again inside, and what is in memory is thrown away if the change fails."""
        with self.s.tx():
            try:
                yield
            except BaseException:
                self._desk = self._key = None
                raise

    def _need(self, who, perm, target):
        try:
            self.roles.require(who, perm)
        except Forbidden as e:
            self._deny(who, perm, target, str(e))
            raise

    @contextmanager
    def _deny_after(self, who, perm, target):
        """Audit a refusal after its transaction is rolled back, or the record of it would go too."""
        try:
            yield
        except Denied as e:
            self._deny(who, perm, target, str(e))
            raise

    def _deny(self, who, perm, target, why):
        self.audit.record(who, "denied", target, {"action": perm, "why": why}, role=USERS.get(who, {}).get("role"))
        log.warning("denied", extra={"ctx": {"who": who, "action": perm, "target": target}})

    def _do(self, who, action, target, detail=None):
        self.audit.record(who, action, target, detail, role=USERS.get(who, {}).get("role", "system"))
        log.info(action, extra={"ctx": {"who": who, "target": target}})

    def _event(self, name, ref, data):
        """Queue a signed webhook to the client's endpoint, once per event and reference."""
        if self.s.setting("webhook_url"):
            self.jobs.enqueue("webhook.deliver", {"event": name, "ref": ref, "data": data, "at": self.s.clock()}, key=f"hook:{name}:{ref}", max_attempts=self.s.setting("max_attempts"))

    def _deliver(self, p):
        body, url = WH.envelope(p["event"], p["data"], p["at"]), self.s.setting("webhook_url")
        if not url or not self.s.setting("webhook_secret"):
            return {"skipped": "outgoing webhooks are off"}
        sig = WH.sign(self.s.setting("webhook_secret"), self.s.clock(), body)
        self.adapters["Outgoing webhooks"].call("post", url=url, body=body.decode(), signature=sig)
        self.s.put("deliveries", f"{p['event']}:{p['ref']}", {"event": p["event"], "ref": p["ref"], "at": self.stamp(), "data": p["data"]}, status="delivered")
        return {"delivered": p["event"]}

    # ---------------------------------------------------------------- runs in
    def _read(self, platform, headers, body: bytes):
        """The signed body as JSON. Raises PermissionError when the signature, its age or the secret is wrong."""
        h = {k.lower(): v for k, v in headers.items()}
        try:
            secret = self.s.setting(f"{platform}_secret")
            if not secret:
                raise WH.BadSignature(f"no secret is set for {platform}")
            WH.verify(h.get("x-tripwire-signature", ""), body, secret, self.s.clock())
        except WH.BadSignature as e:
            if self.refusals.take(platform)[0]:       # anyone can send these, so they can't be allowed to fill the audit log
                self.audit.record("system", "webhook.refused", f"webhook:{platform}", {"why": str(e)}, role="system")
                log.warning("webhook refused", extra={"ctx": {"platform": platform, "why": str(e)}})
            raise PermissionError(f"Refused: {e}.")
        if len(body) > MAX_BODY:
            raise ValueError("The payload is larger than 1 MB.")
        try:
            p = json.loads(body)
        except (ValueError, RecursionError):
            p = {"raw": body[:2000].decode("utf-8", "replace")}
        return p

    def webhook(self, platform, headers, body: bytes):
        if platform not in PLATFORMS:
            raise KeyError(platform)
        p = self._read(platform, headers, body)
        rid = run_id(platform, p) if isinstance(p, dict) else None
        key = f"{platform}:{rid}" if isinstance(rid, (str, int)) and rid else f"{platform}:body:{hashlib.sha256(body).hexdigest()[:24]}"
        r = self.jobs.enqueue("run.ingest", {"platform": platform, "payload": p}, key=key, max_attempts=self.s.setting("max_attempts"))
        if r["duplicate"]:
            self.s.put("webhooks", key + ":again", {"platform": platform, "run": rid}, status="duplicate")
        else:
            self.s.put("webhooks", key, {"platform": platform, "run": rid}, status="received")
        return r

    def _ingest(self, platform, payload, via):
        try:
            if not isinstance(payload, dict):
                raise BadPayload("The payload isn't a JSON object.")
            run = normalize(payload)
        except BadPayload as e:
            raise Permanent(str(e))
        if run["platform"] != platform:
            raise Permanent(f"A {run['platform']} run arrived on the {platform} endpoint.")
        if run["at"] > (self.now() + timedelta(days=1)).strftime(world.FMT):
            raise Permanent("The run starts in the future. Check the sender's clock.")
        with self._tx():
            have = self.s.get("runs", run["id"])
            if have and have["platform"] != platform:        # run ids are only unique inside a platform
                run["id"] = f"{platform}:{run['id']}"
                have = self.s.get("runs", run["id"])
            if have:
                return {"stored": False, "id": run["id"]}
            if not self.s.get("automations", run["automation"]):
                self._discover(run, payload)
            elif run["automation"] not in self.autos:
                self._load_autos()
            changed = RG.reshaped(self.autos[run["automation"]], run)
            if changed:
                self._reshape(run, changed)
            self.s.put("runs", run["id"], dict(annotate(run, self.autos), via=via), status=via)
        return {"stored": True, "id": run["id"]}

    def _reshape(self, run, changed):
        """Someone edited the automation: a run shows other steps. Replays need approval until it is reviewed."""
        was = RG.shape(self.autos[run["automation"]]["steps"])
        self.s.put("automations", run["automation"], changed, status="changed")
        self._load_autos()
        before = max((r["at"] for r in self.s.list("runs", limit=1000000) if r["automation"] == run["automation"] and r["at"] < run["at"]), default=run["at"])
        new = [s for s in RG.shape(changed["steps"]) if s not in was]
        self._store_change({"id": f"seen:{run['id']}", "at": before, "kind": "edit", "who": "not recorded", "automation": run["automation"], "app": None, "step": None, "field": None,
                            "what": "The steps changed" + (f": added {', '.join(' '.join(s) for s in new)}" if new else ""), "before": " → ".join(s[0] for s in was)[:300],
                            "after": " → ".join(s["app"] for s in changed["steps"])[:300], "source": "seen in runs"})
        self._do("system", "automation.changed", f"automation:{run['automation']}", {"run": run["id"], "was": [" ".join(x) for x in was], "now": [" ".join(x) for x in RG.shape(changed["steps"])]})

    # ---------------------------------------------------------------- the change log
    def change_webhook(self, headers, body: bytes):
        """A signed change from the platforms' audit trails, a status page or a deploy script."""
        p = self._read("changes", headers, body)
        ref = p.get("id") if isinstance(p, dict) else None
        key = f"change:{ref}" if isinstance(ref, str) and ref else f"change:body:{hashlib.sha256(body).hexdigest()[:24]}"
        return self.jobs.enqueue("change.ingest", p if isinstance(p, dict) else {"raw": p}, key=key, max_attempts=self.s.setting("max_attempts"))

    def _store_change(self, p):
        self._load_autos()
        try:
            c = CH.clean(p, self.autos)
        except ValueError as e:
            raise Permanent(str(e))
        c["id"] = c["id"] or "chg_" + hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest()[:12]
        if self.s.get("changes", c["id"]):
            return {"stored": False, "id": c["id"]}
        self.s.put("changes", c["id"], {**c, "source": c["source"] or "webhook"}, status=c["kind"])
        return {"stored": True, "id": c["id"]}

    def record_change(self, who, change):
        self._need(who, "change.record", "changes")
        c = CH.clean({**change, "who": change.get("who") or USERS[who]["name"], "source": "typed in", "id": None}, self.autos)
        c["id"] = "chg_" + hashlib.sha256(json.dumps([c, self.s.clock()], sort_keys=True).encode()).hexdigest()[:12]
        self.s.put("changes", c["id"], c, status=c["kind"])
        self._do(who, "change.recorded", f"change:{c['id']}", {"what": c["what"]})
        return c

    def changes(self):
        """Every change in the window, newest first, with the incidents it probably caused."""
        since = (self.now() - timedelta(days=self.s.setting("window_days"))).strftime(world.FMT)
        cs = [{k: v for k, v in c.items() if not k.startswith("_")} for c in self.s.list("changes", limit=100000)]
        return sorted((c for c in cs if c["at"] >= since), key=lambda c: (c["at"], c["id"]), reverse=True)

    def suspects(self, iid):
        d = self._fresh(iid, None)
        cs = self.changes()
        return {"incident": iid, "window": CH.window(d.incidents[iid], list(d.runs.values())), "confirmed": d.state[iid].get("cause"),
                "suspects": CH.suspects(d.incidents[iid], list(d.runs.values()), cs, self.autos), "changes": {c["id"]: c for c in cs}}

    def confirm_cause(self, who, iid, change, expect=None):
        """Name the change that caused an incident, say that none of them did ("none"), or take it back (None)."""
        self._need(who, "cause.confirm", f"incident:{iid}")
        with self._tx():
            d = self._fresh(iid, expect)
            if change not in (None, "none") and not self.s.get("changes", change):
                raise ValueError("No such change.")
            st = d.state[iid]
            st["cause"] = {"change": change, "by": who, "at": self.stamp()} if change else None
            what = {None: "took back the confirmed cause", "none": "said none of the changes caused it"}.get(change) or f"confirmed the cause: {self.s.get('changes', change)['what']}"
            st["log"].append({"who": who, "what": what, "at": self.stamp()})
            self._save(iid)
        self._do(who, "cause.confirm", f"incident:{iid}", {"change": change})

    # ---------------------------------------------------------------- error budgets
    def budgets(self, target=None):
        """Every automation's budget. With `target`, what the week would have looked like at that target."""
        d = self.desk()
        return [{"automation": aid, "name": a["name"], "saved": BG.default_target(a), **BG.track(d.events.get(aid, []), target or BG.default_target(a), self.now(), a.get("per_day"))} for aid, a in self.autos.items()]

    def budget(self, aid):
        d, a = self.desk(), self.autos[aid]
        return BG.track(d.events.get(aid, []), BG.default_target(a), self.now(), a.get("per_day"))

    def set_target(self, who, aid, target):
        self._need(who, "budget.edit", f"automation:{aid}")
        target = BG.check_target(target)
        with self._deny_after(who, "budget.edit", f"automation:{aid}"), self._tx():
            self._load_autos()
            if aid not in self.autos:
                raise KeyError(aid)
            a = self.autos[aid]
            if USERS[who]["role"] != "Lead" and a["owner"] != who:
                raise Denied(f"Only the ops lead or {world.PEOPLE[a['owner']][0]} can change this target.")
            was = BG.default_target(a)
            self.s.put("automations", aid, {**a, "target": target}, status="reviewed" if a["reviewed"] else "discovered")
            self._load_autos()
        self._do(who, "budget.changed", f"automation:{aid}", {"was": was, "now": target})

    def poll(self, platform):
        if platform not in PLATFORMS:
            raise KeyError(platform)
        if platform not in POLLABLE:
            raise ValueError("Zapier has no run-history API: Zapier runs arrive by webhook only.")
        slot = int(self.s.clock() // (60 * self.s.setting("poll_minutes")))
        return self.jobs.enqueue("platform.poll", {"platform": platform}, key=f"poll:{platform}:{slot}", max_attempts=self.s.setting("max_attempts"))

    def _poll(self, platform):
        listed = self.adapters["Make" if platform == "make" else "n8n"].call("list_executions", platform=platform, endpoint=POLLABLE[platform])
        filled, unreadable = [], 0
        for n in listed:
            try:
                x = self._ingest(platform, n, "poll")
            except Permanent as e:          # one odd execution mustn't hide the ones after it
                unreadable += 1
                log.warning("unreadable run in the history", extra={"ctx": {"platform": platform, "why": str(e)}})
                continue
            if x["stored"]:
                filled.append(x["id"])
        self.s.put("polls", f"{platform}:{int(self.s.clock())}", {"platform": platform, "listed": len(listed), "backfilled": filled, "unreadable": unreadable, "endpoint": POLLABLE[platform]}, status="done")
        if filled:
            log.warning("webhook gap backfilled", extra={"ctx": {"platform": platform, "runs": len(filled)}})
        return {"listed": len(listed), "backfilled": len(filled)}

    def runs(self):
        """Runs inside the monitoring window, oldest first."""
        since = (self.now() - timedelta(days=self.s.setting("window_days"))).strftime(world.FMT)
        rs = [annotate({k: v for k, v in r.items() if not k.startswith("_")}, self.autos) for r in self.s.list("runs", limit=1000000) if r["at"] >= since]
        return sorted(rs, key=lambda r: (r["at"], r["id"]))

    # ---------------------------------------------------------------- the registry
    def _load_autos(self):
        self.autos = {a["id"]: {k: v for k, v in a.items() if not k.startswith("_")} for a in sorted(self.s.list("automations", limit=100000), key=lambda a: a["id"])}
        self._key = None

    def _discover(self, run, payload):
        a = RG.discover(run, payload, owner="ines")
        self.s.put("automations", a["id"], a, status="discovered")
        for s in a["steps"]:
            if s["app"] not in CN.BUILT_IN and not self.s.get("connections", s["app"]):
                self.s.put("connections", s["app"], {"app": s["app"], "account": "not recorded", "auth": "not recorded", "expires": None, "ok": True, "checked": None}, status="ok")
        self._load_autos()
        self._do("system", "automation.discovered", f"automation:{a['id']}", {"name": a["name"], "platform": a["platform"]})

    def review_automation(self, who, aid, change):
        self._need(who, "automation.review", f"automation:{aid}")
        self._load_autos()
        if aid not in self.autos:
            raise KeyError(aid)
        old, new = self.autos[aid], RG.edited(self.autos[aid], change, world.PEOPLE)
        vetted = old["reviewed"] or old.get("vetted")       # an edit that waits for its review doesn't loosen anything
        if USERS[who]["role"] != "Lead":
            # the owner approves replays and the effects decide which need approval, so whoever runs replays can't set either alone
            why = "Someone else has to make you the owner." if new["owner"] == who != old["owner"] else \
                "Only the ops lead can change the owner of a reviewed automation." if vetted and new["owner"] != old["owner"] else \
                "Only the ops lead can say a step no longer sends or writes." if vetted and any(RG.weaker(a["effect"], b["effect"]) for a, b in zip(old["steps"], new["steps"])) else \
                f"Only the ops lead or {world.PEOPLE[old['owner']][0]} can loosen a watch." if old["owner"] != who and any(set(a["required"]) - set(b["required"]) for a, b in zip(old["steps"], new["steps"])) else None
            if why:
                self._deny(who, "automation.review", f"automation:{aid}", why)
                raise Denied(why)
        self.s.put("automations", aid, new, status="reviewed")
        self._load_autos()
        self._do(who, "automation.reviewed", f"automation:{aid}", change)
        return new

    # ---------------------------------------------------------------- drills and watches
    def _week(self, aid):
        self.desk()
        if aid not in self.autos:
            raise KeyError(aid)
        a, since = self.autos[aid], (self.now() - timedelta(days=7)).strftime(world.FMT)
        return a, DR.heal(a, [r for r in self.runs() if r["automation"] == aid and r["at"] >= since], self.now())

    def coverage(self):
        """What is watched on every automation, and what would go wrong without anyone hearing."""
        self.desk()
        since = (self.now() - timedelta(days=7)).strftime(world.FMT)
        runs = [r for r in self.runs() if r["at"] >= since]
        return [{"name": a["name"], **DR.coverage(a, DR.heal(a, runs, self.now()), self.now())} for aid, a in self.autos.items()]

    def drill(self, aid, fault, at, field=None):
        """Break one automation on paper from `at` on and say who would have heard, and when."""
        a, healed = self._week(aid)
        if fault not in DR.FAULTS:
            raise ValueError(f"A fault is one of {', '.join(DR.FAULTS)}.")
        if not healed:
            raise ValueError("There are no runs from the last seven days to try this on.")
        at = when(at)
        if not healed[0]["at"][:10] <= at[:10] or at >= self.now().strftime(world.FMT):
            raise ValueError("Pick a moment in the last seven days.")
        hit = DR.drill(a, healed, fault, at, self.now(), field)
        return {"automation": aid, "fault": fault, "field": field, "at": at, "noticed": hit,
                **DR.reach(hit, DR.times_of(healed), at, self.now().strftime(world.FMT), self.s.setting("rules"), (self.s.setting("quiet_start"), self.s.setting("quiet_end")))}

    def set_watch(self, who, aid, field=None, on=True, quiet_hours=None):
        """Watch a field that must never be empty, or how long an automation may stay quiet (0 turns that off)."""
        self._need(who, "watch.edit", f"automation:{aid}")
        a, healed = self._week(aid)
        if (field is None) == (quiet_hours is None):
            raise ValueError("Name a field, or a number of quiet hours.")
        if quiet_hours is not None and (isinstance(quiet_hours, bool) or not isinstance(quiet_hours, int) or not 0 <= quiet_hours <= 168):
            raise ValueError("Quiet hours are a whole number from 1 to 168, or 0 for no limit.")
        if not isinstance(on, bool):
            raise ValueError("on is true or false.")
        looser = field is not None and not on or quiet_hours is not None and (a.get("quiet_hours") or 0) and (quiet_hours == 0 or quiet_hours > a["quiet_hours"])
        if looser and USERS[who]["role"] != "Lead" and a["owner"] != who:
            why = f"Only the ops lead or {world.PEOPLE[a['owner']][0]} can loosen a watch."
            self._deny(who, "watch.edit", f"automation:{aid}", why)
            raise Denied(why)
        with self._tx():
            self._load_autos()
            a = self.autos[aid]
            if field is not None:
                steps = [k for k, s in enumerate(a["steps"]) if field in s["required"]] if not on else [f["step"] for f in DR.fields(a, healed) if f["field"] == field]
                if not steps:
                    raise ValueError(f"{field} isn't watched." if not on else f"{field} isn't a field this automation always writes.")
                for k in steps:
                    a = DR.set_field(a, k, field, on)
            else:
                a = {**a, "quiet_hours": quiet_hours or None, "quiet_since": self.now().strftime(world.FMT)}
            self.s.put("automations", aid, a, status="reviewed" if a["reviewed"] else "discovered")
            self._load_autos()
        self._do(who, "watch.changed", f"automation:{aid}", {"field": field, "on": on} if field is not None else {"quiet_hours": quiet_hours})
        return DR.coverage(self.autos[aid], healed, self.now())

    # ---------------------------------------------------------------- incidents
    @staticmethod
    def _units(inc):
        return inc.get("missed") or inc["runs"]

    def _save(self, iid):
        d = self._desk
        self.s.put("incidents", iid, {"id": iid, "sig": signature(d.incidents[iid]), "state": d.state[iid], "plan": d.plans.get(iid), "result": d.results.get(iid)}, status=d.state[iid]["status"])
        self.s.put("sandbox", "apps", d.apps.dump())
        if self._key is not None:
            self._key = self._cache_key()

    def version(self, iid):
        self.desk()
        rec = self.s.get("incidents", iid)
        if rec is None:
            raise KeyError(iid)
        return rec["_version"]

    def desk(self):
        """The incidents as of now. Rebuilt when a run arrives, an automation changes or five minutes pass
        (a schedule that stopped sends nothing), with ids and state from the store."""
        # what the incidents depend on, so a change made by another process (the API or the worker) is seen
        key = self._cache_key()
        if self._desk is not None and key == self._key:
            return self._desk
        return self._rebuild()

    def _cache_key(self):
        return (tuple(self.s.x("SELECT COUNT(*), MAX(updated_at), SUM(version) FROM records WHERE collection IN ('runs', 'incidents', 'automations', 'sandbox')").fetchone()),
               int(self.s.clock() // 300))

    def _rebuild(self):
        with self._tx():
            self._load_autos()       # the worker may have discovered or changed one
            runs = self.runs()
            by, stored = {r["id"]: r for r in runs}, self.s.list("incidents", limit=100000)
            known, n = {r["sig"]: r for r in stored}, 101 + len(stored)
            built, fresh, back, gone = build(runs, self.now(), self.autos), [], [], []
            spent = BG.events(runs, built)        # before settled runs are left out: recovering one doesn't undo the wait
            for inc in built:
                rec = known.get(signature(inc))
                if rec:
                    inc["id"] = rec["id"]
                else:
                    inc["id"], n = f"INC-{n}", n + 1
                    fresh.append(inc["id"])
            d = Desk(built, runs, self.autos)
            d.events = spent
            for inc in built:
                rec, iid = known.get(signature(inc)), inc["id"]
                if not rec:
                    continue
                st = {**blank(), **rec["state"]}
                d.state[iid] = st
                if rec["plan"]:
                    d.plans[iid] = rec["plan"]
                if rec["result"]:
                    d.results[iid] = rec["result"]
                now_units = [u for u in self._units(inc) if u not in set(st["handled"])]
                if inc["cause"] == "gone_quiet" and not inc["ongoing"] and st["status"] not in ("resolved", "closed"):
                    st.update(status="resolved", settled=self._units(inc))
                    st["log"].append({"who": "system", "what": "resolved: it is running again", "at": self.stamp()})
                    gone.append(iid)
                if not now_units and st["status"] not in ("resolved", "closed"):        # the run that was missing came in late
                    st.update(status="resolved", blocked=None)
                    st["log"].append({"who": "system", "what": "resolved: nothing is left to recover", "at": self.stamp()})
                    gone.append(iid)
                if st["status"] in ("resolved", "closed"):
                    new = [u for u in now_units if u not in set(st.get("settled", []))]
                    if new:
                        self._reopen(d, inc, new)
                        now_units = new
                        back.append(iid)
                self._narrow(inc, now_units, by)
            saved = self.s.get("sandbox", "apps")
            if saved:
                d.apps.restore(saved)
            self._desk = d
            for iid in fresh + back + gone:
                self._save(iid)
            self._key = self._cache_key()
            for iid in back:
                self._do("system", "incident.reopened", f"incident:{iid}", {"episode": d.state[iid]["episode"], "runs": len(self._units(d.incidents[iid]))})
        return self._desk

    @staticmethod
    def _narrow(inc, units, by):
        """Keep only this episode's runs in the incident, and what follows from them."""
        if not units:
            return
        if inc.get("missed"):
            inc.update(missed=units, first=units[0], last=units[-1])
        elif len(units) != len(inc["runs"]):
            inc.update(runs=units, first=by[units[0]]["at"], last=by[units[-1]]["at"], value_cents=sum(by[u]["steps"][0]["input"].get("amount_cents", 0) for u in units))

    def _reopen(self, d, inc, new):
        st, iid = d.state[inc["id"]], inc["id"]
        st.update(status="open", fix_verified=False, proposed_by=None, approved_by=None, failed=0, blocked=None, cause=None, episode=st["episode"] + 1, handled=sorted(set(st["handled"]) | set(st.get("settled", []))), settled=[])
        st["log"].append({"who": "system", "what": f"came back: {len(new)} new since it was {'closed' if st['log'] and st['log'][-1]['what'].startswith('closed') else 'resolved'}", "at": self.stamp()})
        d.plans.pop(iid, None)
        d.results.pop(iid, None)

    def _settle(self, iid):
        """Remember which runs this episode dealt with, so only later ones can reopen it."""
        d = self._desk
        st, inc, p = d.state[iid], d.incidents[iid], d.plans.get(iid)
        if st["status"] == "resolved" and p:
            st["settled"] = [x["at"] if x["mode"] == "backfill" else x["run"] for x in p["items"]]
        else:
            st["settled"] = list(self._units(inc))
        self._save(iid)
        self._key = None      # runs that arrived while it was being fixed reopen it now
        if st["status"] == "resolved":
            self._event("incident.resolved", f"{iid}:{st['episode']}", {"incident": iid, "title": inc["title"], "episode": st["episode"], "runs": len(st["settled"])})

    def explanation(self, iid):
        """One explanation per episode, kept, so a page view never costs a model call."""
        d = self.desk()
        key = f"{iid}:{d.state[iid]['episode']}"
        e = self.s.get("explanations", key)
        if not e:
            if d.state[iid]["episode"] > 1:     # a sample draft describes the first time; say plainly that it is back
                from .explain import code_explanation
                e = code_explanation(d.incidents[iid], self.autos)
                e = {**e, "why": f"It came back after it was settled (episode {d.state[iid]['episode']}). " + e["why"], "source": "code", "rejected": []}
            else:
                self.adapters["Claude"].call("explain", incident=iid)
                e = explain(d.incidents[iid], autos=self.autos)
            self.s.put("explanations", key, e)
        return {k: v for k, v in e.items() if not k.startswith("_")}

    # ---------------------------------------------------------------- alerts
    def _hold(self, now, sev):
        """When an alert of this severity goes out."""
        rule, quiet = self.s.setting("rules")[sev], (self.s.setting("quiet_start"), self.s.setting("quiet_end"))
        if rule["channel"] == "digest" or (in_quiet(now.hour, quiet) and not rule["ignore_quiet"]):
            return now.replace(hour=quiet[1], minute=0, second=0, microsecond=0) + (timedelta(days=1) if now.hour >= quiet[1] else timedelta())
        return now

    def detect(self):
        """Queue one alert per incident episode (held in quiet hours unless P1), another when it becomes more
        serious, and an escalation per P1."""
        d, now, out = self.desk(), self.now(), []
        for iid, inc in d.incidents.items():
            st = d.state[iid]
            if st["status"] in ("resolved", "closed"):
                continue
            sig, at = f"{signature(inc)}:{st['episode']}", self._hold(now, inc["severity"])
            job = {"incident": iid, "episode": st["episode"], "severity": inc["severity"], "channel": self.s.setting("rules")[inc["severity"]]["channel"], "due": at.strftime("%Y-%m-%dT%H:%M")}
            send = lambda key: self.jobs.enqueue("alert.send", job, key=key, max_attempts=self.s.setting("max_attempts"), delay=(at - now).total_seconds())  # noqa: E731, B023
            r = send(f"alert:{sig}")
            if r["duplicate"]:
                told = [self.jobs.get(r["id"])["payload"].get("severity", "P1"), *(x for x in SEV_ORDER if self.jobs.find(f"alert:{sig}:{x}"))]
                if SEV_ORDER[inc["severity"]] < min(SEV_ORDER[x] for x in told):
                    send(f"alert:{sig}:{inc['severity']}")
                    out.append(iid)
            else:
                out.append(iid)
                self._event("incident.opened" if st["episode"] == 1 else "incident.reopened", f"{iid}:{st['episode']}",
                            {"incident": iid, "severity": inc["severity"], "title": inc["title"], "episode": st["episode"], "runs": len(self._units(inc))})
            if inc["severity"] == "P1":
                self.jobs.enqueue("alert.escalate", {"incident": iid, "episode": st["episode"]}, key=f"escalate:{sig}", delay=60 * self.s.setting("escalate_minutes"))
        return out

    def _current(self, p):
        """The incident's state, or None if this job is about an earlier episode or the incident is gone."""
        st = self.desk().state.get(p["incident"])
        return st if st and st["episode"] == p["episode"] else None

    def _alert(self, p):
        d, st = self.desk(), self._current(p)
        if not st or st["status"] in ("resolved", "closed"):       # it waited for the morning and somebody was faster
            return {"skipped": "already settled"}
        inc, again = d.incidents[p["incident"]], p["episode"] > 1
        if SEV_ORDER[inc["severity"]] < SEV_ORDER[p.get("severity", "P1")]:
            return {"skipped": f"replaced: it is {inc['severity']} now"}
        rule = self.s.setting("rules")[inc["severity"]]
        payload = slack_payload(inc, self.explanation(p["incident"]), self.autos)
        extra, top = [f"{self.budget(inc['automation'])['used']:.0%} of the week's error budget used"], next(iter(self.suspects(p["incident"])["suspects"]), None)
        if top and top["verdict"] == "likely":
            c = self.s.get("changes", top["change"])
            extra.append(f"Probably: {c['what']} ({c['who']}, {c['at'][:16].replace('T', ' ')})")
        payload["blocks"].append({"type": "context", "elements": [{"type": "mrkdwn", "text": slack_text(". ".join(extra))}]})
        text = ("Back again: " if again else "") + payload["text"]
        if p["channel"] != "digest":       # digest items go out together, in _digest
            self.adapters["Slack"].call("post", channel=p["channel"], text=text, blocks=payload["blocks"])
        a = self.autos[inc["automation"]]
        self.s.put("alerts", p["incident"] + (f":{p['episode']}" if again else ""), {
            "incident": p["incident"], "episode": p["episode"], "severity": inc["severity"], "title": ("Back again: " if again else "") + inc["title"], "channel": p["channel"],
            "mention": world.PEOPLE[a["owner"]][0] if rule["mention_owner"] else None, "due": p["due"], "sent": self.stamp()}, status="sent")
        return {"sent": p["channel"]}

    def _escalate(self, p):
        d, key = self.desk(), p["incident"] + (f":{p['episode']}" if p["episode"] > 1 else "")
        st = self._current(p)
        if not st or st["status"] in ("resolved", "closed") and not any(x["what"] == "acknowledged" for x in st["log"]):
            self.s.put("escalations", key, {"incident": p["incident"], "outcome": "not needed: it is settled"}, status="not needed")
            return {"paged": False}
        if st["status"] != "open":
            who = next((x["who"] for x in reversed(st["log"]) if x["what"] == "acknowledged"), None)
            self.s.put("escalations", key, {"incident": p["incident"], "outcome": f"not needed: acknowledged by {USERS[who]['name'] if who else 'someone'}"}, status="not needed")
            return {"paged": False}
        inc = d.incidents[p["incident"]]
        b = self.budget(inc["automation"])
        if not inc["ongoing"] and not b["firing"]:      # it stopped by itself: the runs still need recovering, but nobody has to wake up for it
            self.s.put("escalations", key, {"incident": p["incident"], "outcome": f"not paged: nothing has failed since {inc['last'][:16].replace('T', ' ')}"}, status="not needed")
            return {"paged": False}
        self.adapters["PagerDuty"].call("trigger", dedup_key=key, summary=d.incidents[p["incident"]]["title"])
        self.s.put("escalations", key, {"incident": p["incident"], "outcome": f"nobody acknowledged it in {self.s.setting('escalate_minutes')} minutes: paged Ines Moreau (ops lead)", "at": self.stamp()}, status="paged")
        self.audit.record("system", "escalated", f"incident:{p['incident']}", {"paged": "ines"}, role="system")
        return {"paged": True}

    def digest(self):
        """The morning digest, written by code from the store."""
        d, cs = self.desk(), self.connections()
        live = [(i, x) for i, x in d.incidents.items() if d.state[i]["status"] not in ("resolved", "closed")]
        since = (self.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        waiting = {i: n for i, x in live for n in [sum(1 for r in RP.rows(x, d.runs, {}, d.state[i]) if not r["repaired"] and not r["discarded"])] if x["cause"] == "bad_data" and n}
        return {"date": self.now().strftime("%Y-%m-%d"), "open": {s: sum(x["severity"] == s for _, x in live) for s in ("P1", "P2", "P3")},
                "quiet_items": [{"id": i, "title": x["title"]} for i, x in live if self.s.setting("rules")[x["severity"]]["channel"] == "digest"],
                "nobody_on_it": [i for i, x in live if d.state[i]["status"] == "open"], "recovered": sum(r["recovered"] + r["already"] for r in self.s.list("replays") if r.get("at", "") >= since),
                "records_waiting": waiting, "expiring": [CN.warning(c, self.autos) for c in cs if c["level"] in ("soon", "expired")],
                "failing": [c["app"] for c in cs if c["level"] == "failing"], "to_review": [a["name"] for a in self.autos.values() if not a["reviewed"]]}

    def _digest(self, date):
        g = self.digest()
        n = sum(g["open"].values())
        lines = [f"*Automations this morning:* {n} open ({', '.join(f'{v} {k}' for k, v in g['open'].items() if v) or 'none'}), {len(g['nobody_on_it'])} without anyone on them, {g['recovered']} runs recovered since yesterday."]
        lines += [f"• {x['id']} {x['title']}" for x in g["quiet_items"]]
        lines += [f"• {v} rejected records wait for a correction in {k}" for k, v in g["records_waiting"].items()]
        lines += [f"• {t}" for t in g["expiring"]] + ([f"• Failing logins: {', '.join(g['failing'])}"] if g["failing"] else [])
        lines += [f"• New automation to review: {x}" for x in g["to_review"]]
        self.adapters["Slack"].call("post", channel="#ops-alerts", text=slack_text("\n".join(lines)))
        self.s.put("digests", date, {**g, "text": "\n".join(lines), "at": self.stamp()}, status="sent")
        return {"lines": len(lines)}

    # ---------------------------------------------------------------- the schedule
    def tick(self):
        """Queue whatever is due: polls, connection checks, alerts, the digest. Safe to call at any time,
        because every job is keyed by its time slot."""
        for p in POLLABLE:
            self.poll(p)
        self.check_connections()
        self.detect()
        now = self.now()
        if now.hour >= self.s.setting("quiet_end"):
            self.jobs.enqueue("digest.send", {"date": now.strftime("%Y-%m-%d")}, key=f"digest:{now:%Y-%m-%d}", max_attempts=self.s.setting("max_attempts"))

    def work(self, limit=5000):
        """One pass of the worker: what has arrived, then what is due, then what that queued."""
        ran = len(self.jobs.run_due(limit))
        self.tick()
        ran += len(self.jobs.run_due(limit))
        self.detect()
        return ran + len(self.jobs.run_due(limit))

    # ---------------------------------------------------------------- the incident workflow
    def _fresh(self, iid, expect):
        d = self.desk()
        if iid not in d.incidents:
            raise KeyError(iid)
        if expect is not None and self.version(iid) != expect:
            raise Conflict(f"{iid} changed since you opened it. Reload and look again.")
        return d

    def _desk_act(self, who, perm, iid, name, *a, expect=None):
        self._need(who, perm, f"incident:{iid}")
        try:
            with self._tx():
                d = self._fresh(iid, expect)
                r = getattr(d, name)(iid, who, *a)
                d.state[iid]["log"][-1]["at"] = self.stamp()
                self._save(iid)
                if d.state[iid]["status"] == "closed":
                    self._settle(iid)
        except Denied as e:
            self._deny(who, perm, f"incident:{iid}", str(e))
            raise
        self._do(who, perm, f"incident:{iid}")
        return r

    def ack(self, who, iid, expect=None):
        return self._desk_act(who, "incident.ack", iid, "ack", expect=expect)

    def verify_fix(self, who, iid, note, expect=None):
        return self._desk_act(who, "fix.verify", iid, "verify_fix", note, expect=expect)

    def propose(self, who, iid, notify=False, expect=None):
        return self._desk_act(who, "replay.propose", iid, "propose", notify, expect=expect)

    def approve(self, who, iid, expect=None):
        return self._desk_act(who, "replay.approve", iid, "approve", expect=expect)

    def close(self, who, iid, reason, expect=None):
        return self._desk_act(who, "incident.close", iid, "close", reason, expect=expect)

    def run_replay(self, who, iid, expect=None):
        """Start a replay, or go on with one that stopped. A second click while it runs changes nothing."""
        self._need(who, "replay.run", f"incident:{iid}")
        with self._deny_after(who, "replay.run", f"incident:{iid}"), self._tx():
            d = self._fresh(iid, expect)
            st = d.state[iid]
            if st["status"] == "running":
                return {"status": "running", "duplicate": True}
            d.start(iid, who)
            st["log"][-1]["at"] = self.stamp()
            self._save(iid)
            self._do(who, "replay.queued", f"incident:{iid}", {"attempt": st["attempts"]})
            return self.jobs.enqueue("replay.run", {"incident": iid, "user": who, "attempt": st["attempts"]}, key=f"replay:{iid}:{st['episode']}:{st['attempts']}", max_attempts=self.s.setting("max_attempts"))

    def halt_replay(self, who, iid, expect=None):
        """Stop a replay between two batches. What it did stays done."""
        return self._desk_act(who, "replay.run", iid, "halt", expect=expect)

    def _replay(self, p):
        """One batch of one stage, saved with everything it did, and a job for the next. If the worker dies
        in the middle, the batch never happened as far as the state knows, and its writes are keyed."""
        iid, who, attempt = p["incident"], p["user"], p.get("attempt")
        with self._tx():
            d = self.desk()
            st, p = d.state.get(iid), d.plans.get(iid)
            if not st:
                return {"skipped": "the incident is gone"}
            if st["status"] != "running":
                return {"skipped": f"the replay is {st['status']}"}
            if attempt not in (None, st["attempts"]):       # it was stopped and started again: that chain carries on, not this one
                return {"skipped": "a later start took over"}
            seen, was = len(st["log"]), d.results[iid]["stage"]
            res = d.advance(iid, who, limit=p["batch"])
            for e in st["log"][seen:]:
                e["at"] = self.stamp()
            self._save(iid)
            out = {k: res[k] for k in ("recovered", "already", "failed", "dead", "waiting")}
            if st["status"] == "running":
                wait = p["delay_s"] if res["stage"] == was else self.s.setting("canary_wait_seconds")
                self.jobs.enqueue("replay.stage", {"incident": iid, "user": who, "attempt": st["attempts"]}, key=f"stage:{iid}:{st['episode']}:{st['attempts']}:{len(res['results'])}:{res['stage']}",
                                  max_attempts=self.s.setting("max_attempts"), delay=wait)
                return out
            if st["status"] == "stopped":
                self._event("replay.stopped", f"{iid}:{st['episode']}:{st['attempts']}", {"incident": iid, **out, **{k: st["blocked"][k] for k in ("app", "run", "stage")}})
            self.s.put("replays", iid if st["episode"] == 1 else f"{iid}:{st['episode']}", {"incident": iid, "by": who, "at": self.stamp(), **out}, status=st["status"])
            if st["status"] == "resolved":
                self._settle(iid)
        return out

    # ---------------------------------------------------------------- the repair bench
    def bench(self, iid):
        d = self._fresh(iid, None)
        inc = d.incidents[iid]
        if inc["cause"] != "bad_data":
            raise ValueError("Only rejected records need a correction. Replay this incident instead.")
        return RP.rows(inc, d.runs, RP.known_domains(list(d.runs.values()), inc["automation"]), d.state[iid])

    def repair_preview(self, iid, edits):
        """What would be replayed, and the token that applying it needs."""
        rows = self.bench(iid)
        bad = RP.problems(edits, rows)
        by = {r["run"]: r for r in rows}
        return {"incident": iid, "token": None if bad or not edits else RP.token(iid, edits), "problems": bad,
                "changes": [{"run": r, "before": by[r]["value"], "after": v} for r, v in sorted(edits.items()) if r in by]}

    def repair_apply(self, who, iid, edits, token):
        self._need(who, "records.repair", f"incident:{iid}")
        with self._deny_after(who, "records.repair", f"incident:{iid}"), self._tx():
            p, d = self.repair_preview(iid, edits), self.desk()
            why = "This incident is already settled." if d.state[iid]["status"] in ("resolved", "closed") else next(iter(p["problems"].values()), None) or \
                (None if edits else "Nothing to apply.") or (None if token == p["token"] else "The corrections changed after the preview. Preview them again.")
            if why:
                raise Denied(why)
            for c in p["changes"]:
                d.state[iid]["repaired"][c["run"]] = {"value": c["after"], "before": c["before"], "by": who, "at": self.stamp(), "result": "queued"}
                self.jobs.enqueue("repair.run", {"incident": iid, "run": c["run"], "user": who}, key=f"repair:{iid}:{c['run']}", max_attempts=self.s.setting("max_attempts"))
            if d.state[iid]["status"] == "open":
                d.state[iid]["status"] = "acknowledged"
            d.state[iid]["log"].append({"who": who, "what": f"corrected {len(p['changes'])} records", "at": self.stamp()})
            self._save(iid)
        self._do(who, "records.repair", f"incident:{iid}", {"records": len(p["changes"]), "token": token})
        return p["changes"]

    def repair_discard(self, who, iid, run, reason):
        self._need(who, "records.repair", f"incident:{iid}")
        with self._deny_after(who, "records.repair", f"incident:{iid}"), self._tx():
            row = next((r for r in self.bench(iid) if r["run"] == run), None)
            if row is None:
                raise KeyError(run)
            why = "Say why this record can be dropped." if not (reason or "").strip() else "Already settled." if row["repaired"] or row["discarded"] else None
            if why:
                raise Denied(why)
            d = self.desk()
            d.state[iid]["discarded"][run] = {"by": who, "reason": reason, "at": self.stamp()}
            d.state[iid]["log"].append({"who": who, "what": f"dropped {run}: {reason}", "at": self.stamp()})
            self._save(iid)
            self._finish_bench(iid)
        self._do(who, "record.discarded", f"incident:{iid}", {"run": run, "reason": reason})

    def _repair(self, p):
        with self._tx():
            d, iid, run = self.desk(), p["incident"], p["run"]
            inc, rec = d.incidents[iid], d.state[iid]["repaired"][run]
            if run not in d.retried:             # somebody may have put it through in the platform in the meantime
                res = execute(RP.one_plan(inc, d.runs[run]), inc, d.apps, self.autos)
                if res["failed"]:
                    raise ConnectionError(res["results"][0]["error"])
            rec["result"] = "recovered"
            self.s.put("repairs", f"{iid}:{run}", {"incident": iid, "run": run, "field": "email", **{k: rec[k] for k in ("before", "value", "by")}, "at": self.stamp()}, status="recovered")
            self._save(iid)
            self._finish_bench(iid)
        return {"run": run, "result": "recovered"}

    def _finish_bench(self, iid):
        d = self._desk
        st, inc = d.state[iid], d.incidents[iid]
        if all(r in st["discarded"] or st["repaired"].get(r, {}).get("result") == "recovered" for r in inc["runs"]):
            st["status"] = "resolved"
            d.plans.pop(iid, None)
            self._event("records.repaired", f"{iid}:{st['episode']}", {"incident": iid, "repaired": len(st["repaired"]), "dropped": len(st["discarded"])})
            self._settle(iid)

    # ---------------------------------------------------------------- the report
    def report(self, iid):
        """{facts, markdown} for one incident, from the record alone."""
        d = self._fresh(iid, None)
        inc, st, res = d.incidents[iid], d.state[iid], d.results.get(iid) or {}
        a, b = self.autos[inc["automation"]], self.budget(inc["automation"])
        name = lambda u: USERS[u]["name"] if u in USERS else "Tripwire"  # noqa: E731
        c = st.get("cause")
        change = self.s.get("changes", c["change"]) if c and c["change"] != "none" else None
        f = RT.facts(inc, st, res, d.plans.get(iid), a, world.PEOPLE[a["owner"]][0], b, change, name(c["by"]) if c else None, name)
        return {"facts": f, "markdown": RT.render(f)}

    # ---------------------------------------------------------------- connections
    def connections(self):
        now, warn, runs = self.now(), self.s.setting("warn_days"), list(self.desk().runs.values())
        rows = [{k: v for k, v in c.items() if not k.startswith("_")} for c in self.s.list("connections", limit=1000)]
        return CN.order([CN.forecast(c, self.autos, runs, now, warn) for c in rows])

    def check_connections(self):
        slot = int(self.s.clock() // (60 * self.s.setting("check_minutes")))
        return self.jobs.enqueue("connections.check", {}, key=f"connections:{slot}", max_attempts=self.s.setting("max_attempts"))

    def _login_ok(self, d, app):
        return d.apps.test(app) or not any(i["app"] == app and i["cause"] in CN.LOGIN_CAUSES and not d.state[k]["fix_verified"] for k, i in d.incidents.items())

    def _check_connections(self):
        """Test every login. A login that stops working, and one that will lapse soon, is announced once."""
        d, failing = self.desk(), []
        for c in self.s.list("connections", limit=1000):
            ok = self._login_ok(d, c["app"])
            self.s.put("connections", c["app"], {**{k: v for k, v in c.items() if not k.startswith("_")}, "ok": ok, "checked": self.stamp()}, status="ok" if ok else "failing")
            if not ok:
                failing.append(c["app"])
                if c["ok"]:
                    inc = next((k for k, i in d.incidents.items() if i["app"] == c["app"] and i["cause"] in CN.LOGIN_CAUSES), None)
                    self._do("system", "connection.failing", f"connection:{c['app']}", {"incident": inc})
                    self._event("connection.failing", f"{c['app']}:{self.stamp()}", {"app": c["app"], "incident": inc})
        soon = [c for c in self.connections() if c["level"] in ("soon", "expired")]
        for c in soon:
            at = self._hold(self.now(), "P2")
            self.jobs.enqueue("connection.warn", {"app": c["app"], "expires": c["expires"]}, key=f"warn:{c['app']}:{c['expires']}:{c['level']}", max_attempts=self.s.setting("max_attempts"),
                              delay=(at - self.now()).total_seconds())
        return {"failing": failing, "expiring": [c["app"] for c in soon]}

    def _warn(self, p):
        c = next((c for c in self.connections() if c["app"] == p["app"]), None)
        if not c or c["expires"] != p["expires"] or c["level"] not in ("soon", "expired"):
            return {"skipped": "renewed in the meantime"}
        text = CN.warning(c, self.autos)
        self.adapters["Slack"].call("post", channel="#ops-alerts", text=slack_text(text))
        self.s.put("warnings", f"{c['app']}:{c['expires']}", {"app": c["app"], "expires": c["expires"], "text": text, "sent": self.stamp()}, status="sent")
        self._event("connection.expiring", f"{c['app']}:{c['expires']}", {k: c[k] for k in ("app", "expires", "days_left", "used_by", "runs_per_day", "value_per_day_cents")})
        return {"warned": c["app"]}

    def renew_connection(self, who, app, expires=None):
        self._need(who, "connection.renew", f"connection:{app}")
        c = self.s.get("connections", app)
        if not c:
            raise KeyError(app)
        if expires:
            try:
                left = CN.days_left(expires, self.now())
            except (ValueError, TypeError):
                raise ValueError("The new expiry is a date like 2027-03-01, or empty if this login doesn't lapse.")
            if left <= 0:
                raise ValueError("The new expiry has to be in the future.")
        if not self._login_ok(self.desk(), app):
            why = f"{app} still fails its test. Fix the cause in its incident first."
            self._deny(who, "connection.renew", f"connection:{app}", why)
            raise Denied(why)
        self.s.put("connections", app, {**{k: v for k, v in c.items() if not k.startswith("_")}, "expires": expires or None, "ok": True, "checked": self.stamp()}, status="ok")
        self._do(who, "connection.renewed", f"connection:{app}", {"was": c["expires"], "now": expires or "doesn't lapse"})

    # ---------------------------------------------------------------- views, search, exports
    def automations(self):
        d, week = self.desk(), (self.now() - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        open_ = [i for k, i in d.incidents.items() if d.state[k]["status"] not in ("resolved", "closed")]
        recent = [r for r in d.runs.values() if r["at"] >= week.strftime(world.FMT)]
        h = health(recent, open_, self.autos, week)
        return [{**a, **h[aid]} for aid, a in self.autos.items()]

    def runs_page(self, automation=None, status=None, platform=None, q=None, offset=0, limit=25):
        bad = {r: k for k, i in self.desk().incidents.items() for r in i["runs"]}

        def match(r):
            if (automation and r["automation"] != automation) or (platform and r["platform"] != platform):
                return False
            if status and (r["id"] not in bad if status == "failed" else r["status"] != status):
                return False
            return not q or q.lower() in json.dumps([r["id"], r["trigger"], self.autos.get(r["automation"], {}).get("name"), [[s["input"], s["error"]] for s in r["steps"]]], ensure_ascii=False).lower()
        rows = [r for r in reversed(list(self.desk().runs.values())) if match(r)]
        offset, limit = max(0, int(offset)), max(1, min(int(limit), 200))
        items = [{**{k: r[k] for k in ("id", "automation", "platform", "at", "status", "trigger")}, "incident": bad.get(r["id"])} for r in rows[offset:offset + limit]]
        return {"items": items, "total": len(rows), "offset": offset, "limit": limit, "next": offset + limit if offset + limit < len(rows) else None}

    def audit_page(self, action=None, actor=None, offset=0, limit=50):
        rows = [a for a in self.audit.entries(limit=1000000) if (not action or a["action"] == action) and (not actor or a["actor"] == actor)]
        offset, limit = max(0, int(offset)), max(1, min(int(limit), 200))
        return {"items": rows[offset:offset + limit], "total": len(rows), "offset": offset, "limit": limit, "next": offset + limit if offset + limit < len(rows) else None}

    def export_csv(self, who, what):
        self._need(who, "export", f"export:{what}")
        d = self.desk()
        if what == "incidents":
            out = _csv(["id", "severity", "title", "automation", "owner", "status", "episode", "first", "last", "runs", "value"],
                       [[i, x["severity"], x["title"], self.autos[x["automation"]]["name"], world.PEOPLE[self.autos[x["automation"]]["owner"]][0], d.state[i]["status"], d.state[i]["episode"], x["first"], x["last"],
                         len(self._units(x)), x["value_cents"] / 100] for i, x in d.incidents.items()])
        elif what == "failed-runs":
            out = _csv(["run", "incident", "automation", "at", "trigger", "step", "app", "status", "error"],
                       [[r, i, self.autos[x["automation"]]["name"], d.runs[r]["at"], d.runs[r]["trigger"], x["step"] + 1, x["app"], (d.runs[r]["steps"][x["step"]]["error"] or {}).get("http"),
                         (d.runs[r]["steps"][x["step"]]["error"] or {}).get("message")] for i, x in d.incidents.items() for r in x["runs"]])
        elif what == "repairs":
            out = _csv(["incident", "run", "field", "before", "after", "by", "at"], [[r["incident"], r["run"], r["field"], r["before"], r["value"], r["by"], r["at"]] for r in self.s.list("repairs", limit=100000)])
        elif what == "audit":
            out = _csv(["seq", "at", "actor", "role", "action", "target", "detail", "hash"], [[a["seq"], a["at"], a["actor"], a["role"], a["action"], a["target"], json.dumps(a["detail"]), a["hash"]] for a in reversed(self.audit.entries(limit=1000000))])
        else:
            raise KeyError(what)
        self._do(who, "exported", f"export:{what}")
        return out

    # ---------------------------------------------------------------- admin
    def issue_key(self, who, user, label=""):
        self._need(who, "keys.manage", f"user:{user}")
        if user not in USERS:
            raise ValueError(f"Unknown user {user}.")
        return self.keys.issue(user, label, actor=who)

    def revoke_key(self, who, key_id):
        self._need(who, "keys.manage", f"key:{key_id}")
        self.keys.revoke(key_id, who)

    def error_action(self, who, job_id, what):
        self._need(who, "errors.manage", f"job:{job_id}")
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job["status"] != "dead":
            raise ValueError("Only a job in the error queue can be retried or dropped.")
        (self.jobs.retry if what == "retry" else self.jobs.drop)(job_id, actor=who)

    def update_setting(self, who, key, value):
        self._need(who, "settings.edit", f"setting:{key}")
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        try:
            check_setting(key, value)
        except ValueError as e:
            self.audit.record(who, "setting.refused", f"setting:{key}", {"why": str(e)}, role=USERS[who]["role"])
            raise
        self.s.set_setting(key, value)
        self._key = None
        self._do(who, "setting.changed", f"setting:{key}", {"value": "(set)" if key in SECRETS else value})

    def settings(self):
        return {k: {"value": "(set)" if k in SECRETS else self.s.setting(k), "allowed": f"{RANGES[k][0]} to {RANGES[k][1]}" if k in RANGES else "16 characters or more" if k in SECRETS else
                    "https address, or empty" if k == "webhook_url" else "channel, tag owner, ignore quiet hours"} for k in DEFAULT_SETTINGS}

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        clean = lambda r: {k: v for k, v in r.items() if k != "_version"}  # noqa: E731
        d = self.desk()
        by = {}
        for r in self.s.list("runs", limit=1000000):
            by.setdefault(r["platform"], {"webhook": 0, "poll": 0})[r["via"]] += 1
        return {"runs_by_platform": by, "webhooks": self.s.counts("webhooks"), "polls": [clean(p) for p in self.s.list("polls")],
                "alerts": [clean(a) for a in self.s.list("alerts")], "escalations": [clean(e) for e in self.s.list("escalations")],
                "replays": [clean(r) for r in self.s.list("replays")], "repairs": [clean(r) for r in self.s.list("repairs")], "digests": [clean(r) for r in self.s.list("digests")],
                "warnings": [clean(r) for r in self.s.list("warnings")], "deliveries": [clean(r) for r in self.s.list("deliveries")], "connections": self.connections(),
                "changes": self.changes(), "budgets": self.budgets(), "discovered": [a for a in self.autos.values() if a.get("first_seen")], "events": EVENTS, "schema_version": self.s.schema_version(),
                "keys": self.keys.list(), "incidents": [{"id": i, "title": x["title"], "severity": x["severity"], "status": d.state[i]["status"], "episode": d.state[i]["episode"], "log": d.state[i]["log"]} for i, x in d.incidents.items()],
                "jobs": self.jobs.list(limit=120), "job_counts": self.jobs.counts(), "audit": self.audit.entries(limit=400), "audit_ok": self.audit.verify(),
                "integrations": self.integrations(), "roles": self.roles.matrix(), "users": USERS, "settings": self.settings()}


def demo_run(path=":memory:", until=None):
    """Sunday evening, 21:00: Tripwire receives the week's runs. A Zapier delivery arrives twice and is
    stored once, a forged webhook and a replayed old one are refused, a Make test bundle lands in the
    error queue, and an n8n webhook outage loses six executions that the poll backfills. Incidents
    raise alerts (Slack is down for the first one), P2s wait for the morning, and the two P1s nobody
    acknowledges page the ops lead. The connection check finds two failing logins and two that lapse
    within a week. The HubSpot login incident is fixed, refused for self-approval, approved by its owner
    and replayed; the dunning incident after the finance owner's approval. The service restarts and
    forgets nothing. Theo corrects the six rejected unsubscribes on the repair bench. Monday morning the
    digest goes out, the Calendly login is renewed, a new n8n workflow is discovered and reviewed, and
    the HubSpot login fails again, so its incident comes back as a second episode.

    until="alerts" stops on Sunday evening once the alerts are out, before anyone has done anything: that is
    where the console starts."""
    from .platform import logs
    logs.setup()
    natives, _ = world.generate()
    clock = [float(calendar.timegm((2026, 11, 23, 21, 0, 0)))]
    store = Store(path, clock=lambda: clock[0])
    import random
    rnd = random.Random(1123)
    svc = Service(store, natives=natives, key_token=lambda: "".join(rnd.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(24)))
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731

    def hook(platform, payload, secret=None, age=0):
        body = json.dumps(payload).encode()
        return svc.webhook(platform, {"X-Tripwire-Signature": sign(secret or svc.s.setting(f"{platform}_secret"), body, clock[0] - age)}, body)

    def attempt(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except (Forbidden, Denied, ValueError, PermissionError, Conflict) as e:
            log.info("refused", extra={"ctx": {"action": getattr(fn, "__name__", "?"), "why": str(e)}})

    def drain(n=3):
        for _ in range(n):
            svc.jobs.run_due(limit=5000)
            tick(60)

    lead = svc.keys.issue("ines", "ops laptop", actor="system")
    svc.issue_key("ines", "theo", "on-call phone")
    attempt(svc.issue_key, "theo", "theo", "a second key for himself")
    k = svc.issue_key("ines", "kai", "BI dashboard, read only")
    svc.revoke_key("ines", k["id"])
    _ = lead
    for c in world.CHANGES:
        body = json.dumps({k: v for k, v in c.items() if k != "cause"}).encode()
        svc.change_webhook({"X-Tripwire-Signature": sign(svc.s.setting("changes_secret"), body, clock[0])}, body)
    lost = [n for n in natives if n.get("workflowId") == "A-14" and "2026-11-22T09" <= n["startedAt"] < "2026-11-22T21"]
    for n in natives:
        if n not in lost:
            hook(platform_of(n), n)
    hook("zapier", next(n for n in natives if "zap_id" in n))                  # Zapier retried a delivery
    attempt(hook, "make", natives[1], "wrong-secret-0000000")                 # forged
    attempt(hook, "zapier", natives[0], None, 3600)                           # a captured delivery sent again an hour later
    hook("make", {"scenarioId": "A-02", "bundle": "test"})                    # a Make test bundle, not a run
    drain()
    attempt(svc.poll, "zapier")
    svc.poll("make")
    svc.poll("n8n")
    drain()
    svc.adapters["Slack"].fail_next(1, ConnectionError("Slack 503: service unavailable"))
    svc.detect()
    svc.check_connections()
    drain(2)
    if until == "alerts":
        return svc
    d = svc.desk()
    p1 = [i for i, x in d.incidents.items() if x["severity"] == "P1"]
    late = {"INC-103", "INC-104"}
    attempt(svc.ack, "kai", p1[0])
    for iid in p1:
        if iid not in late:
            svc.ack("theo" if iid != "INC-107" else "sam", iid)
    tick(60 * 30)
    drain(2)
    v = svc.version("INC-107")
    svc.verify_fix("theo", "INC-107", "Reconnected the HubSpot account and ran the connection test.", expect=v)
    attempt(svc.propose, "ines", "INC-107", expect=v)                         # her page is out of date
    svc.propose("theo", "INC-107")
    attempt(svc.approve, "theo", "INC-107")                                   # his own plan
    attempt(svc.approve, "priya", "INC-107")                                  # not her automation
    svc.confirm_cause("sam", "INC-107", "C-09")
    svc.approve("sam", "INC-107")
    svc.run_replay("theo", "INC-107")
    svc.run_replay("theo", "INC-107")                                         # a double click
    svc.ack("priya", "INC-111")
    svc.propose("ines", "INC-111")
    attempt(svc.run_replay, "theo", "INC-111")                                # sends emails: needs approval first
    attempt(svc.approve, "ines", "INC-111")                                   # her own plan
    svc.approve("priya", "INC-111")
    svc.run_replay("theo", "INC-111")
    drain(2)
    svc.verify_fix("theo", "INC-108", "Made the folder again and pointed step 2 at it.")
    svc.propose("theo", "INC-108")
    svc.approve("priya", "INC-108")
    svc.run_replay("theo", "INC-108")                                         # stops: Xero refuses bills from the locked period
    drain(1)
    attempt(svc.run_replay, "theo", "INC-108")
    svc.verify_fix("theo", "INC-108", "Priya unlocked the period up to 19 Nov.")
    svc.run_replay("theo", "INC-108")
    drain(1)
    attempt(svc.set_target, "sam", "A-02", .95)                               # not his automation
    svc.set_target("priya", "A-12", .9)
    svc = Service(store, natives=natives, key_token=svc.keys._token)           # a deploy: the service restarts
    svc.adapters["Slack"].calls = []
    bench = svc.bench("INC-114")
    edits = {r["run"]: r["suggestion"]["value"] for r in bench if r["suggestion"]}
    attempt(svc.repair_apply, "sam", "INC-114", edits, None)                  # an owner can't
    first = svc.repair_preview("INC-114", edits)
    typed = next(r for r in bench if not r["suggestion"])
    attempt(svc.repair_apply, "theo", "INC-114", {**edits, typed["run"]: typed["value"]}, first["token"])
    edits[typed["run"]] = typed["value"] + "@example.com"
    attempt(svc.repair_apply, "theo", "INC-114", edits, first["token"])        # changed after the preview
    svc.repair_apply("theo", "INC-114", edits, svc.repair_preview("INC-114", edits)["token"])
    drain(2)
    clock[0] = float(calendar.timegm((2026, 11, 24, 7, 0, 30)))
    svc.tick()
    drain(2)
    attempt(svc.renew_connection, "theo", "Jira", "2027-06-01")               # still failing
    svc.renew_connection("theo", "Calendly", "2027-05-24")
    for j in svc.jobs.list("dead"):
        attempt(svc.error_action, "theo", j["id"], "drop")
        svc.error_action("ines", j["id"], "drop")
    attempt(svc.update_setting, "priya", "escalate_minutes", 20)
    attempt(svc.update_setting, "ines", "escalate_minutes", 0)
    svc.update_setting("ines", "escalate_minutes", 20)
    clock[0] = float(calendar.timegm((2026, 11, 24, 8, 12, 0)))
    new = world.REFUNDS
    hook("n8n", new)
    rng = random.Random(1124)
    again = [world.to_native(world._run(world.BY_ID["A-01"], datetime(2026, 11, 24, 8, 4 + k * 7), rng, 30001 + k, world.SCENARIOS[0])) for k in range(2)]
    for n in again:
        hook("zapier", n)
    drain(2)
    svc.tick()
    drain(3)
    attempt(svc.review_automation, "priya", new["workflowId"], {"owner": "priya"})
    svc.review_automation("theo", new["workflowId"], {"owner": "priya", "object": "refund request", "effects": ["read", "read", "send", "write"]})
    return svc
