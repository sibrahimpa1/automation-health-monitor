# Tripwire: automation monitoring and error handling for Zapier, Make and n8n

Zapier, Make and n8n automations fail quietly: a login expires, an app renames a field, a filter starts blocking everything, and nobody notices until a customer does. Tripwire watches every run, finds both loud and silent failures, groups them into a short list of incidents, explains each in plain language, and replays the lost runs without sending an email twice or creating a duplicate record.

**Live demo: https://sibrahimpa1.github.io/automation-health-monitor/**

The demo runs a simulated week at a made-up agency with no API key. Try this: open the [failure after an email went out](https://sibrahimpa1.github.io/automation-health-monitor/#incident/INC-111), propose the replay and see which steps it skips. Switch people in the bottom bar to see who may approve it. The **Sources** page shows each platform's real payload and how it is read; **Admin** shows the job queue, retries, alerts, roles and the audit log.

![The status wall](docs/screenshots/wall.png)

## What it catches

| Kind | Examples |
|---|---|
| **Silent failures** | Runs report success while writing a blank field; a filter that now stops every run; a scheduled run that never started |
| Connections | Expired logins, lost permissions, plan limits reached |
| App changes | A required field added or renamed, a folder or record that no longer exists |
| Transient | Rate limits, outages, timeouts where the action may or may not have happened |
| Data | Individual bad records that retrying can't fix, duplicates that are harmless |

## Replaying without doing anything twice

Every failed run gets its own plan, shown as a grid of runs against steps:

- **Steps that already happened are skipped.** If the reminder email went out and the CRM update failed, the replay starts at the CRM update.
- **Writes carry an idempotency key**, so running a replay twice changes nothing.
- **Timeouts are checked first**, because the record may already exist.
- **Old notifications are held by default.** Nobody gets a "new lead!" message about last Thursday unless you ask for it.
- **Bad records go to a dead-letter list** instead of being retried forever.
- **Rate-limited runs are paced** in small batches.

![A replay plan](docs/screenshots/replay.png)

## The workflow

```
open → acknowledged → fix verified → plan proposed → approved → replayed → resolved
```

- Nothing replays until the cause is fixed and the connection test passes.
- A plan that sends messages, touches $1,000 or more, or covers many runs needs a second person: the ops lead or that automation's owner. Whoever proposed it can't approve it.
- If an app goes down mid-replay, retry picks up only what failed.
- One alert per incident, routed by severity, with quiet hours. P2 and P3 alerts that land at night go out in the morning digest.
- A P1 nobody acknowledges within the escalation window pages the on-call lead through PagerDuty.

## The service

Underneath the console is a small production-shaped service (`tripwire/service.py`, `tripwire/platform/`):

- **SQLite store** for runs, incidents, alerts, settings and jobs.
- **Background jobs with retries and idempotency.** Every webhook delivery, poll, alert, escalation and replay is a job with a key. A retried delivery or a double-clicked replay runs once; a failed Slack post retries with backoff; a payload that can never work goes straight to the error list, where the lead retries or drops it.
- **Signed webhooks per platform** (HMAC-SHA256, secret per platform). A forged or mis-routed delivery is refused and logged.
- **Polling as a safety net.** Make's scenario logs and n8n's executions API are polled on a timer, so runs whose webhook never arrived are backfilled instead of lost.
- **Roles** checked on every action, and a **hash-chained audit log**: each entry carries the hash of the one before, so an edited or deleted entry breaks the chain and the Admin page shows where.
- **Adapters with mocks** for Zapier, Make, n8n, Slack, PagerDuty and Claude; the demo runs entirely on the mocks.
- **Structured JSON logs** and an evaluation suite scored against planted faults.

![Admin: jobs, alerts and escalations, roles, integrations](docs/screenshots/admin.png)

| Role | Can |
|---|---|
| Lead | Everything: acknowledge, verify fixes, propose, approve, run and close; manage the error list and settings |
| Specialist | Acknowledge, verify fixes, propose, run and close |
| Owner | Acknowledge, and approve replays of their own automations |
| Viewer | Read only |

## How it works

![Sources: each platform's payload and how it is read](docs/screenshots/sources.png)

```
Zapier / Make / n8n webhook (signed)   +   Make / n8n API poll (backfill)
  → job queue (idempotent, retried) → normalise every format into one run → store (retries are ignored)
  → classify errors in code, detect silent failures from behaviour
  → group by automation + step + cause, rank by severity and value
  → model drafts an explanation → code checks every step, status, app and field it names
  → plan → approve → replay through idempotent connectors → audit log
```

| Path | Role |
|---|---|
| `tripwire/normalize.py` | Zapier, Make and n8n payloads into one shape |
| `tripwire/detect.py` | Error classification and silent-failure detection |
| `tripwire/incidents.py` | Grouping, severity, status per automation |
| `tripwire/explain.py` | Model explanations, checked against the evidence |
| `tripwire/replay.py` | Per-run plans, idempotency keys, sandbox connectors |
| `tripwire/desk.py` | Incident states, permissions and approvals |
| `tripwire/alerts.py` | Routing, quiet hours, Slack payloads |
| `tripwire/service.py` | Jobs, webhooks, polling, alerts, escalation, roles and audit |
| `tripwire/platform/` | Store, job queue, roles, audit chain, mocks, logs |
| `tripwire/api.py` | FastAPI service with signed webhooks |
| `tripwire/evals.py` | Scores everything against the planted faults |
| `tripwire/web/` | The console |

## Run it

```bash
python -m tripwire demo                # run the week, print the scorecard, build site/
python -m tripwire incident INC-111    # one incident: what broke, why, and the plan
pip install pytest "fastapi<0.130" "httpx<0.29" && python -m pytest -q
```

As a service, with Docker:

```bash
cp .env.example .env
docker compose up --build              # http://localhost:8004/docs
```

Or directly:

```bash
pip install -e ".[live]"
TRIPWIRE_SERVICE=1 TRIPWIRE_DB=var/tripwire.db uvicorn tripwire.api:app --port 8000
```

| Endpoint | What it does |
|---|---|
| `POST /webhooks/{zapier\|make\|n8n}` | Signed run payloads, queued as jobs (a retried delivery is stored once) |
| `POST /api/poll/{make\|n8n}` | Backfill runs whose webhook never arrived |
| `POST /api/worker/run` | Process due jobs (run it on a timer) |
| `POST /api/detect` | Queue alerts and escalations for new incidents |
| `GET /incidents`, `GET /incidents/{id}` | Incidents with state, explanation, plan and result |
| `POST /incidents/{id}/ack\|verify\|plan\|approve\|run\|close` | The workflow, checked against roles |
| `GET /api/alerts`, `/api/errors`, `/api/audit`, `/api/logs`, `/api/health` | Admin |
| `POST /api/errors/{job}/retry\|drop`, `PUT /api/settings/{key}` | Lead only |

Point a Zapier "Webhooks by Zapier" step, a Make error handler or an n8n Error Trigger workflow at the matching webhook, signing the raw body with HMAC-SHA256 in `X-Tripwire-Signature`. The payload formats are modelled on each platform's run data; a real account needs its secrets and API tokens in `.env`, and the sandbox connectors in `replay.py` replaced with calls to your apps. `X-User` stands in for your SSO.

## Design choices

- **Silent failures are the point.** A success status proves little, so Tripwire also checks what the runs actually did.
- **Code classifies, the model explains.** A wrong explanation is caught and replaced; a wrong classification would be a bug a test can see.
- **Error text is untrusted.** It's passed to the model as data.
- **A model outage never stops monitoring.** Explanations fall back to templates written in code.
- **One screen for on-call.** The wall answers "what's broken?" at a glance, and the keyboard reaches everything (`⌘K`, `1`–`8`, `J`/`K`).

## Data

Everything is synthetic: the company, people, automations, runs and errors. The faults are planted so results can be scored, as shown on the Proof page.

## License

MIT
