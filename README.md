# Tripwire: automation monitoring and error handling for Zapier, Make and n8n

Zapier, Make and n8n automations fail quietly: a login expires, an app renames a field, a filter starts blocking everything, and nobody notices until a customer does. Tripwire watches every run, finds both loud and silent failures, groups them into a short list of incidents, explains each in plain language, and replays the lost runs without sending an email twice or creating a duplicate record.

**Live demo: https://sibrahimpa1.github.io/automation-health-monitor/**

The demo runs a simulated week at a made-up agency with no API key. The **First shift** checklist on the wall walks you through it: play the week to see when each problem started, pick up the [failure after an email went out](https://sibrahimpa1.github.io/automation-health-monitor/#incident/INC-111), get its replay approved by someone else (switch people in the bottom bar), correct the rejected records on the [repair bench](https://sibrahimpa1.github.io/automation-health-monitor/#repair), and renew the [login that lapses first](https://sibrahimpa1.github.io/automation-health-monitor/#connections). **Sources** shows each platform's real payload; **Admin** shows jobs, alerts, keys, outgoing webhooks, incidents that came back and the morning digest.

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
- **Bad records go to the repair bench** instead of being retried forever (below).
- **Rate-limited runs are paced** in small batches.
- **One record first.** A replay starts with the record that costs least to get wrong, then one from every day and every different set of steps, then the rest. The first failure stops it. What it did stays done, and it goes on from there once the second problem is fixed.

![A replay plan](docs/screenshots/replay.png)

## What changed

Edits, app changes, logins, plan moves and outages arrive at `POST /webhooks/changes` (signed) or are typed in, and an edit nobody reported is noticed when a run shows other steps. For each incident they are ranked with the evidence for and against: when the change landed against the last good and first bad run, which step and field it touched, and whether runs got through after it, which clears it. A person confirms the cause.

## Error budgets

Each automation has a target, and the rest is its budget for the week. A page goes out when a quarter of it is gone in six hours and it is still failing; half gone in two days makes a ticket. `GET /api/budgets?target=0.95` replays the week at another target before anyone saves it. A P1 that stopped by itself no longer pages anyone.

## The report

`GET /incidents/{id}/report.md` writes the incident up from the record: impact, confirmed cause, timeline, response times and what is left to do.

## The repair bench

A record the app refused (a malformed email, say) fails again however often it is replayed. The bench lists each one with a suggested correction:

- **Rules in code, never a guess.** A "rule" fix undoes a slip with one answer: spaces, a doubled `@`, a comma for a dot. A "likely" fix (a missing `.com`, a one-letter typo) only points at a domain this automation's healthy records use five or more times, and a person has to choose it. An address with nothing to go on gets no suggestion.
- **Checked as you type**, by a browser port of the Python rules that a test keeps identical.
- **Preview, then apply.** Apply needs the token of the exact corrections previewed. Each record is then replayed once, from the step that refused it, with notifications held. One that can't be saved is dropped with a reason.

![The repair bench](docs/screenshots/repair.png)

## Logins before they lapse

Each login is tested on a schedule. One that fails puts its incident first; one that lapses within the warning window is announced once, with what it would stop: the automations, runs a day and money a day, counted from the last seven days. Renewing a login that still fails its test is refused.

![The expiry horizon](docs/screenshots/connections.png)

## The workflow

```
open → acknowledged → fix verified → plan proposed → approved → running → resolved
                                                                  ↳ stopped → fix verified → running
```

- Nothing replays until the cause is fixed and the connection test passes.
- A plan that sends messages, touches $1,000 or more, or covers many runs needs a second person: the ops lead or that automation's owner. Whoever proposed it can't approve it.
- A replay that stops says which app refused which record, and goes on only after that is fixed and tested.
- One alert per incident, routed by severity, with quiet hours. P2 and P3 alerts that land at night go out in the morning digest.
- A P1 nobody acknowledges within the escalation window pages the on-call lead through PagerDuty.
- An incident keeps its id and state across restarts. When a settled problem comes back, it reopens as a new episode with only the new runs, and alerts again.

## The service

Underneath the console is a small production-shaped service (`tripwire/service.py`, `tripwire/platform/`):

- **SQLite store** for runs, incidents, alerts, settings and jobs, with numbered migrations.
- **Incidents that survive a restart.** Ids come from what broke (automation, step, cause), so they never shift; state, plans and approvals are stored, and an incident that comes back reopens as a new episode.
- **An automation registry.** An automation Tripwire has never seen is added from its first run, and every replay of it needs approval until someone reviews which steps send.
- **Background jobs with retries and idempotency.** Every webhook delivery, poll, alert, escalation and replay is a job with a key. A retried delivery or a double-clicked replay runs once; a failed Slack post retries with backoff; a payload that can never work goes straight to the error list, where the lead retries or drops it.
- **Signed webhooks per platform**: `X-Tripwire-Signature: t=<unix>,v1=<HMAC-SHA256 of "t.body">`, refused when forged or more than five minutes old. Outgoing webhooks (incident opened, reopened, resolved; login failing or expiring; records repaired) are signed the same way.
- **API keys** (`trw_…`, stored hashed, revocable) carrying the user's role, with a rate limit per key. `X-User` works only behind your own SSO proxy with `TRIPWIRE_TRUST_X_USER=1`.
- **A worker** (`python -m tripwire worker`) runs due jobs, polls, login checks and the morning digest on a timer. Settings are checked against ranges.
- **Paged run search and CSV exports** of incidents, failed runs, repairs and the audit log, guarded against spreadsheet formula injection.
- **Polling as a safety net.** Make's scenario logs and n8n's executions API are polled on a timer, so runs whose webhook never arrived are backfilled instead of lost.
- **Roles** checked on every action, and a **hash-chained audit log**: each entry carries the hash of the one before, so an edited or deleted entry breaks the chain and the Admin page shows where.
- **Adapters with mocks** for Zapier, Make, n8n, Slack, PagerDuty and Claude; the demo runs entirely on the mocks.
- **Structured JSON logs** and an evaluation suite scored against planted faults.

![Admin: jobs, alerts and escalations, roles, integrations](docs/screenshots/admin.png)

Security and recovery, each covered by a test in `tests/test_security.py`:

- A real install starts without webhook secrets and refuses every webhook until they are set.
- Outgoing webhooks go only to public https addresses. The address is checked when it is used, the connection goes to the address that was checked, and redirects are refused.
- Request bodies are limited to 1 MB. Unreadable runs are parked, and one bad execution doesn't stop a poll.
- A job holds a lease, so another worker takes over when one dies. Delivery is at least once, and every write is keyed. Changes to incidents are transactions, also between the API and the worker.
- When someone edits an automation, its steps are matched by what they are, and its replays need approval until it is reviewed. Only the lead can move ownership or call a step harmless.
- `/healthz` and `/readyz` are open and say only yes or no. Logs, errors, settings and the audit log need the Lead or Specialist role.

| Role | Can |
|---|---|
| Lead | Everything: acknowledge, verify fixes, propose, approve, run and close; repair records, renew logins, review automations; manage errors, settings and keys |
| Specialist | Acknowledge, verify fixes, propose, run and close; repair records, renew logins, review automations |
| Owner | Acknowledge, approve replays of their own automations, export |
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
| `tripwire/changes.py` | Matching changes to incidents, with evidence |
| `tripwire/budgets.py` | Error budgets and the alerts they raise |
| `tripwire/canary.py` | The order a replay goes in |
| `tripwire/report.py` | The incident report |
| `tripwire/desk.py` | Incident states, permissions and approvals |
| `tripwire/alerts.py` | Routing, quiet hours, Slack payloads |
| `tripwire/repair.py` | Correction rules for refused records |
| `tripwire/connections.py` | Login tests, expiry forecast and blast radius |
| `tripwire/registry.py` | Automations discovered from their first run, and their review |
| `tripwire/service.py` | Jobs, webhooks, polling, alerts, digest, escalation, incidents across restarts, roles and audit |
| `tripwire/platform/` | Store and migrations, job queue, keys, rate limits, signatures, roles, audit chain, adapters, logs |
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
docker compose up --build              # API on http://localhost:8004/docs, plus the worker
```

Or directly:

```bash
pip install -e ".[live]"
TRIPWIRE_SERVICE=1 TRIPWIRE_DB=var/tripwire.db TRIPWIRE_BOOTSTRAP_KEY=trw_choose_a_long_secret uvicorn tripwire.api:app --port 8000
python -m tripwire worker --every 30
```

`TRIPWIRE_DEMO=1` starts the service with the sample week, moved so it ends yesterday. Without it the service starts empty and learns automations from the runs that arrive.

| Endpoint | What it does |
|---|---|
| `POST /webhooks/{zapier\|make\|n8n}` | Signed run payloads, queued as jobs (a retried delivery is stored once) |
| `POST /api/poll/{make\|n8n}` | Backfill runs whose webhook never arrived |
| `POST /api/worker/run` | Run due jobs, polls, login checks and the digest (what the worker does) |
| `GET /incidents`, `GET /incidents/{id}` | Incidents with state, episode, explanation and plan; `ETag` for `If-Match` |
| `POST /incidents/{id}/ack\|verify\|plan\|approve\|run\|halt\|close` | The workflow, checked against roles; a stale `If-Match` gets 412 |
| `GET /incidents/{id}/records`, `POST …/records/preview\|apply`, `POST …/records/{run}/drop` | The repair bench |
| `GET /incidents/{id}/suspects`, `PUT /incidents/{id}/cause` | What changed before it, with evidence; confirm or take back the cause |
| `POST /webhooks/changes`, `GET\|POST /api/changes` | The change log |
| `GET /api/budgets?target=`, `PUT /api/budgets/{automation}` | Error budgets, and what another target would have done |
| `GET /api/automations`, `PATCH /api/automations/{id}` | Health per automation; review a discovered one |
| `GET /api/runs?q=&automation=&status=&offset=` , `GET /api/runs/{id}` | Paged run search |
| `GET /api/connections`, `POST /api/connections/{app}/renew` | Logins, expiry forecast and blast radius |
| `GET /api/exports/{incidents\|failed-runs\|repairs\|audit}.csv` | Exports |
| `GET /api/digest`, `/api/alerts`, `/api/errors`, `/api/audit`, `/api/settings`, `/api/health` | Admin |
| `POST /api/keys`, `DELETE /api/keys/{id}`, `PUT /api/settings/{key}`, `POST /api/errors/{job}/retry\|drop` | Lead only |

Point a Zapier "Webhooks by Zapier" step, a Make error handler or an n8n Error Trigger workflow at the matching webhook, signed as above. The payload formats are modelled on each platform's run data; a real account needs its secrets and API tokens in `.env`, and the sandbox connectors in `replay.py` replaced with calls to your apps. With `TRIPWIRE_LIVE=1` and the keys set, Slack, PagerDuty and outgoing webhooks use the real endpoints.

## Design choices

- **Silent failures are the point.** A success status proves little, so Tripwire also checks what the runs actually did.
- **Code classifies, the model explains.** A wrong explanation is caught and replaced; a wrong classification would be a bug a test can see.
- **Error text is untrusted.** It's passed to the model as data.
- **A model outage never stops monitoring.** Explanations fall back to templates written in code.
- **One screen for on-call.** The wall answers "what's broken?" at a glance, and the keyboard reaches everything (`⌘K`, `1`–`9`, `J`/`K`, space to play the week).
- **Corrections are rules, approvals are people.** The bench suggests; a person picks, and apply only accepts what was previewed.

## Data

Everything is synthetic: the company, people, automations, runs and errors. The faults are planted so results can be scored, as shown on the Proof page.

## License

MIT
