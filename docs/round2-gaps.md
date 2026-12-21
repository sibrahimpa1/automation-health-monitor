# Round 2 audit: gaps against the serious-system bar

Audit of Tripwire after round 1. What works and stays: one run shape for Zapier, Make and n8n, loud and
silent failure detection scored against planted faults, checked explanations, per-run replay plans with
idempotency keys, approvals, quiet hours and escalation, polling backfill, the wall and the bottom dock.

## Gaps

1. **A restart forgets the work.** Incident state, plans, approvals and results live in memory; only runs,
   jobs and alerts survive. An approved replay is open and unapproved again after a deploy.
2. **Incident ids are ranks.** `INC-104` means "fourth in the list right now", so one new run can renumber
   incidents, drop their state and send people to the wrong page from an old Slack alert.
3. **A fixed problem that comes back is invisible.** New failures join an incident that is already resolved.
4. **The clock is the demo's.** Missed schedules are checked against a fixed Sunday evening, and only when
   a new run arrives, which is exactly what doesn't happen when a schedule stops.
5. **Unknown automations crash detection.** A run from a Zap that isn't in the built-in list raises a
   KeyError for every incident page. There is no way to register, review or assign an automation.
6. **Auth is a header.** `X-User` is trusted, and the worker, poll and detect endpoints ask for nothing. No
   API keys, revocation or rate limits. Webhook signatures have no timestamp, so an old one can be resent.
7. **Bad records are a dead end.** The plan says "needs a corrected record", and that is all: nobody can
   correct one here, and nothing suggests how.
8. **Connections exist only in the browser.** The page says production tests them on a schedule; the
   service has no such job, and an expired login is only noticed after runs fail.
9. **Alert rules are editable only in the demo.** The service uses constants; settings accept any value. The
   "morning digest" is one Slack call per incident, and there are no outgoing webhooks.
10. **The Docker image can't explain an incident.** `recordings/` isn't copied, so `GET /incidents/{id}`
    fails there. The Claude explainer and the live Slack call are written but never used.
11. **No worker, migrations, paging, run search or exports.** Jobs run only when someone calls an endpoint.
12. **The first run is one hint.** The wall is static: it shows the week but not how it unfolded.

## Plan

1. Platform: numbered migrations, hashed API keys, rate limits, timestamped webhook signatures both ways,
   settings with ranges, a worker process, packaging and Docker fixed.
2. Incidents that last: stable ids, state stored and restored, If-Match on actions, reopened when the
   problem returns, detection on the real clock.
3. An automation registry: new ones discovered from their first run, reviewed by a person, always
   needing approval to replay until then.
4. Smart feature: **the repair bench.** Rejected records get a suggested correction from rules in code and
   from the domains healthy records use; a person edits, previews and applies; each is replayed once.
5. Smart feature: **the connection watch.** Every login is tested on a schedule and its expiry is known, so
   the team hears days ahead which automations, runs and money it would stop.
6. A real morning digest, outgoing webhooks, paging, run search and CSV exports.
7. Console: play the week on the wall, a first-shift checklist that ticks itself, the repair bench, the expiry
   horizon, admin for keys, settings and the registry.
