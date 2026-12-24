# Tripwire

Monitoring and safe replay for Zapier, Make and n8n. It finds the automations that broke, including the ones that never raised an error, shows what changed just before, and recovers the lost runs without sending an email twice or creating a duplicate.

**[Live demo](https://sibrahimpa1.github.io/automation-health-monitor/)**, a simulated week at a made-up company. Good places to start: the [replay that stops at its first refused record](https://sibrahimpa1.github.io/automation-health-monitor/#incident/INC-108), the [failure after an email went out](https://sibrahimpa1.github.io/automation-health-monitor/#incident/INC-111), the [fire drills](https://sibrahimpa1.github.io/automation-health-monitor/#drills) and the [error budgets](https://sibrahimpa1.github.io/automation-health-monitor/#budgets). Switch people in the sidebar to see who may do what.

![Overview: the week's runs, one strip per automation and the incident that matters most](docs/screenshots/wall.png)

## What it does

- **Finds quiet failures.** Runs that report success while writing a blank field, a filter that now stops everything, a scheduled run that never started.
- **Names the change behind it.** Edits, app changes, logins, plan moves and outages go into one change log. Each incident lists its suspects with the evidence for and against; a run that got through after a change clears it. A person confirms the cause.
- **Pages only when it matters.** Each automation has a target and an error budget. A page goes out when a quarter of the week's budget is gone in six hours, a ticket when half is gone in two days. You can see what any other target would have done to the past week before you set it.
- **Runs fire drills.** Pick a fault and a moment, and it breaks an automation on paper: its own week goes back through the real detection and alert rules, and you see who would have heard, when, and how many runs were hit by then. A fault nobody hears about can be closed with a watch, a field that must never be empty or a longest silence, whose limit is chosen so that the past week would not have set it off.
- **Replays one record first.** Then one from every day and every different set of steps, then the rest. The first failure stops it, what was done stays done, and it goes on once the second problem is fixed.
- **Never does anything twice.** Steps that already happened are skipped, writes carry an idempotency key, timeouts are looked up before they are retried, runs the platform has since retried itself are left alone, and old notifications are held unless you ask for them.
- **Corrects refused records.** Rules suggest a correction for a malformed address, a person picks, and each one is replayed once.
- **Watches logins.** One that is about to lapse is announced once, with the automations it would stop.
- **Writes the report.** Impact, confirmed cause, timeline, response times and what is left to do, as Markdown, from the record alone.

![A replay stopped at the first record Xero refused](docs/screenshots/replay.png)

![Fire drills: how long until someone hears, for each automation and fault](docs/screenshots/drills.png)

![Error budgets, with a page or ticket marked where it went out](docs/screenshots/budgets.png)

## Run it

```bash
python -m tripwire demo                # run the week, print the scorecard, build site/index.html
python -m tripwire incident INC-111    # one incident in the terminal
pip install -e ".[dev]" && python -m pytest -q
```

As a service with a worker, on http://localhost:8004/docs:

```bash
cp .env.example .env
docker compose up --build
```

Without Docker:

```bash
pip install -e ".[live]"
TRIPWIRE_SERVICE=1 TRIPWIRE_DB=var/tripwire.db TRIPWIRE_BOOTSTRAP_KEY=trw_choose_a_long_secret uvicorn tripwire.api:app --port 8000
TRIPWIRE_DB=var/tripwire.db python -m tripwire worker --every 30
```

`TRIPWIRE_DEMO=1` starts it with the sample week. Otherwise it starts empty, refuses webhooks until their secrets are set, and learns automations from the runs that arrive.

## How it works

```
signed webhooks + polling → job queue → one run shape → classify, detect silent failures
  → group into incidents → rank suspects, track budgets → explain
  → fix and test → plan → approve → replay in stages → report
```

An incident moves through these states, and nothing replays before its cause is fixed and tested:

```
open → acknowledged → fix verified → plan proposed → approved → running → resolved
                                                                  ↳ stopped → fix verified → running
```

| Path | Role |
|---|---|
| `tripwire/normalize.py`, `detect.py`, `incidents.py` | Payloads into one shape, classification, grouping |
| `tripwire/changes.py`, `budgets.py`, `report.py` | Suspects, error budgets, the incident report |
| `tripwire/drill.py` | Fire drills and watches |
| `tripwire/replay.py`, `canary.py`, `repair.py` | Per-run plans, replay order, correction rules |
| `tripwire/desk.py` | Incident states and who may do what |
| `tripwire/service.py`, `platform/` | Jobs, webhooks, alerts, store and migrations, keys, audit |
| `tripwire/api.py` | HTTP API |
| `tripwire/web/`, `site.py` | The console, built into one HTML file |
| `tripwire/evals.py` | Scores everything against the planted faults |

| Endpoint | |
|---|---|
| `POST /webhooks/{zapier\|make\|n8n}`, `POST /webhooks/changes` | Signed runs and changes |
| `GET /incidents`, `GET /incidents/{id}` | Incidents with state and plan; `ETag` for `If-Match` |
| `POST /incidents/{id}/ack\|verify\|plan\|approve\|run\|halt\|close` | The workflow |
| `GET /incidents/{id}/suspects`, `PUT /incidents/{id}/cause`, `GET /incidents/{id}/report.md` | Cause and report |
| `GET /incidents/{id}/records`, `POST …/records/preview\|apply`, `POST …/records/{run}/drop` | Corrections |
| `GET\|POST /api/changes`, `GET /api/budgets?target=`, `PUT /api/budgets/{automation}` | Change log and budgets |
| `GET\|POST /api/drills`, `PUT /api/automations/{id}/watch` | Blind spots, one drill, watches |
| `GET /api/runs`, `/api/automations`, `/api/connections`, `/api/exports/{name}.csv` | Search, health, logins, exports |
| `/api/errors`, `/api/audit`, `/api/settings`, `/api/keys` | Administration |

Webhooks are signed `X-Tripwire-Signature: t=<unix>,v1=<HMAC-SHA256 of "t.body">` and refused after five minutes.

## Design choices

- **Code decides, the model drafts.** Classification, suspects, budgets and plans are rules a test can check. A model may word the explanation; code checks every step, status, app and field it names and writes its own version if one is wrong. If the model is down, monitoring goes on.
- **Two people for anything risky.** A plan that sends messages, touches $1,000 or more or covers many runs needs the ops lead or the automation's owner, and never the person who proposed it.
- **Every step is a saved job.** A replay continues after a restart. A worker that dies loses its lease and another takes over; delivery is at least once, so every write is keyed.
- **Incident ids stay put.** They come from what broke. A settled problem that comes back reopens as a new episode with only its new runs.
- **Closed by default.** Outgoing webhooks go only to public https addresses, checked at the moment of use. Bodies are capped at 1 MB. Actions are checked against roles and kept in a hash-chained audit log.
- **One set of rules.** The console's permissions, correction rules and report are ports of the Python ones, held equal by tests. Suspects, budgets and replay results are worked out in Python.

## Limits

- The app connectors in `replay.py` are a sandbox. A real installation needs one per app it replays into, and polling Make and n8n is simulated too. Slack, PagerDuty and outgoing webhooks have live adapters, used with `TRIPWIRE_LIVE=1`.
- Payload formats are modelled on each platform's run data and haven't been run against a real account.
- The hosted demo is a static page: its results are worked out by the Python code at build time, and what you do stays in your browser. Changes can be recorded through the API, not in the console.
- The explanations in the demo are sample text written for it, not model output. Two are wrong on purpose, to show the check. With `ANTHROPIC_API_KEY` set the service asks Claude.
- Times are UTC, schedules too: a daily run set in local time shifts by an hour when the clocks change.
- A drill covers the last seven days and four faults: an expired login, a blank field, a filter that stops everything, and silence. It assumes the fault hits every run after it starts. An automation needs ten runs in that week before a watch is suggested.
- SQLite and one machine. Suspects are ranked by rules, not learned from past incidents.
- All data is synthetic.

## License

MIT
