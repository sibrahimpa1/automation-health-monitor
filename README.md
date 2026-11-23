# Tripwire: know when your Zaps and Make scenarios break

Zapier and Make automations fail quietly: a login expires, an app renames a field, a filter starts blocking everything, and nobody notices until a customer does. Tripwire watches every run, finds both loud and silent failures, groups them into a short list of incidents, explains each in plain language, and replays the lost runs without sending an email twice or creating a duplicate record.

**Live demo: https://sibrahimpa1.github.io/automation-health-monitor/**

The demo runs a simulated week at a made-up agency with no API key. Try this: open the [failure after an email went out](https://sibrahimpa1.github.io/automation-health-monitor/#incident/INC-111), propose the replay and see which steps it skips. Switch people in the bottom bar to see who may approve it.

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
- One alert per incident, routed by severity, with quiet hours.

## How it works

```
Zapier / Make webhook (signed)
  → normalise both formats into one run → store (retries are ignored)
  → classify errors in code, detect silent failures from behaviour
  → group by automation + step + cause, rank by severity and value
  → model drafts an explanation → code checks every step, status, app and field it names
  → plan → approve → replay through idempotent connectors → audit log
```

| Path | Role |
|---|---|
| `tripwire/normalize.py` | Zapier-style and Make-style payloads into one shape |
| `tripwire/detect.py` | Error classification and silent-failure detection |
| `tripwire/incidents.py` | Grouping, severity, status per automation |
| `tripwire/explain.py` | Model explanations, checked against the evidence |
| `tripwire/replay.py` | Per-run plans, idempotency keys, sandbox connectors |
| `tripwire/desk.py` | Incident states, permissions and approvals |
| `tripwire/alerts.py` | Routing, quiet hours, Slack payloads |
| `tripwire/api.py` | FastAPI service with signed webhooks |
| `tripwire/evals.py` | Scores everything against the planted faults |
| `tripwire/web/` | The console |

## Run it

```bash
python -m tripwire demo                # run the week, print the scorecard, build site/
python -m tripwire incident INC-111    # one incident: what broke, why, and the plan
pip install pytest fastapi httpx && python -m pytest -q
```

As a service:

```bash
pip install -e ".[live]"
export ANTHROPIC_API_KEY=... ZAPIER_WEBHOOK_SECRET=... MAKE_WEBHOOK_SECRET=...
TRIPWIRE_LIVE=1 TRIPWIRE_DB=tripwire.sqlite uvicorn tripwire.api:app --port 8000
```

Send runs to `/webhooks/zapier` or `/webhooks/make`, signing the raw body with HMAC-SHA256 in `X-Tripwire-Signature`. The payload formats here are modelled on each platform's run data, so a real account needs a small mapping in `normalize.py`, and the sandbox connectors in `replay.py` need replacing with calls to your apps. `X-User` stands in for your SSO.

## Design choices

- **Silent failures are the point.** A success status proves little, so Tripwire also checks what the runs actually did.
- **Code classifies, the model explains.** A wrong explanation is caught and replaced; a wrong classification would be a bug a test can see.
- **Error text is untrusted.** It's passed to the model as data.
- **A model outage never stops monitoring.** Explanations fall back to templates written in code.
- **One screen for on-call.** The wall answers "what's broken?" at a glance, and the keyboard reaches everything (`⌘K`, `1`–`6`, `J`/`K`).

## Data

Everything is synthetic: the company, people, automations, runs and errors. The faults are planted so results can be scored, as shown on the Proof page.

## License

MIT
